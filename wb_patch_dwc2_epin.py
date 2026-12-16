#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WB Stage1d: stop isoc-IN EPDISBLD from prematurely retiring the active request.

Measured on RK3308: host capture runs one isoc IN packet per 1ms (ep3in,
bInterval=4), yet dwc2 raises EPDISBLD on ep3in ~3970/s and the handler calls
dwc2_hsotg_complete_in() each time. Every call advances the gadget ALSA hw_ptr
by a full request (192B), so card2 playback is consumed ~5x realtime and the
host receives 1ms slices with 4ms skipped.

Fix: for isoc IN, EPDISBLD must not complete an in-flight request; real
completions arrive via XFERCOMPL. If no request is active, kick the queue.
Runtime switch wb_iso_in_epdis_skip (default 1; 0 keeps legacy behaviour).
Also because hs_epin_desc is switched to bInterval=1, the EPDISBLD storm
should drop to the real packet rate; this guard prevents double-completion
when XFERCOMPL and EPDISBLD are reported together.
"""
import sys

MARK = 'WB Stage1d: iso-in EPDISBLD guard'
path = sys.argv[1]
s = open(path, encoding='utf-8', newline='').read().replace('\r\n', '\n')
if MARK in s:
    print('SKIP: already patched')
    sys.exit(0)

inc_anchor = '#include "hw.h"\n'
if s.count(inc_anchor) != 1:
    raise SystemExit('ERROR: hw.h include anchor count=%d' % s.count(inc_anchor))
inc_new = ('#include "hw.h"\n\n'
           '/* ' + MARK + ': 0=legacy complete_in, 1=skip complete_in for active request */\n'
           'static int wb_iso_in_epdis_skip = 1;\n'
           'module_param(wb_iso_in_epdis_skip, int, 0644);\n')
s = s.replace(inc_anchor, inc_new, 1)

old_block = '''\tif (dir_in) {
\t\tint epctl = dwc2_readl(hsotg->regs + epctl_reg);

\t\tdwc2_hsotg_txfifo_flush(hsotg, hs_ep->fifo_index);

\t\tif (hs_ep->isochronous) {
\t\t\tif (list_empty(&hs_ep->queue)) {
\t\t\t\t/* WB: epdisbld storm - nothing to send, stop the core
\t\t\t\t * from re-raising EPDISBLD every microframe. ep_queue()
\t\t\t\t * unmasks this endpoint again when work arrives.
\t\t\t\t */
\t\t\t\tdwc2_hsotg_ctrl_epint(hsotg, hs_ep->index, 1, 0);
\t\t\t\treturn;
\t\t\t}
\t\t\tdwc2_hsotg_complete_in(hsotg, hs_ep);
\t\t\treturn;
\t\t}
'''
new_block = '''\tif (dir_in) {
\t\tint epctl = dwc2_readl(hsotg->regs + epctl_reg);

\t\tif (hs_ep->isochronous) {
\t\t\tif (list_empty(&hs_ep->queue)) {
\t\t\t\t/* WB: epdisbld storm - nothing to send, stop the core
\t\t\t\t * from re-raising EPDISBLD every microframe. ep_queue()
\t\t\t\t * unmasks this endpoint again when work arrives.
\t\t\t\t */
\t\t\t\tdwc2_hsotg_ctrl_epint(hsotg, hs_ep->index, 1, 0);
\t\t\t\treturn;
\t\t\t}
\t\t\tif (wb_iso_in_epdis_skip) {
\t\t\t\t/* WB Stage1d: iso-in EPDISBLD guard - never retire an
\t\t\t\t * in-flight request here; XFERCOMPL does real completions.
\t\t\t\t */
\t\t\t\tif (!hs_ep->req)
\t\t\t\t\tdwc2_gadget_start_next_request(hs_ep);
\t\t\t\treturn;
\t\t\t}
\t\t\tdwc2_hsotg_txfifo_flush(hsotg, hs_ep->fifo_index);
\t\t\tdwc2_hsotg_complete_in(hsotg, hs_ep);
\t\t\treturn;
\t\t}

\t\tdwc2_hsotg_txfifo_flush(hsotg, hs_ep->fifo_index);
'''
if s.count(old_block) != 1:
    raise SystemExit('ERROR: dir_in isoc block count=%d' % s.count(old_block))
s = s.replace(old_block, new_block, 1)

# Unmask the endpoint interrupt whenever a new request is queued: the storm
# patch masks EPINT when the queue drains, and for isoc IN the first request
# (target_frame INITIAL) does not go through start_req(), so without this the
# endpoint stays interrupt-masked and streaming deadlocks after alt1.
q_anchor = ('\tfirst = list_empty(&hs_ep->queue);\n'
            '\tlist_add_tail(&hs_req->queue, &hs_ep->queue);\n'
            '\n'
            '\tif (first) {\n')
if s.count(q_anchor) != 1:
    raise SystemExit('ERROR: ep_queue list anchor count=%d' % s.count(q_anchor))
q_new = ('\tfirst = list_empty(&hs_ep->queue);\n'
         '\tlist_add_tail(&hs_req->queue, &hs_ep->queue);\n'
         '\n'
         '\t/* WB Stage1d: iso-in EPDISBLD guard - make sure a queued request\n'
         '\t * wakes the endpoint even if EPINT was masked when queue was empty.\n'
         '\t */\n'
         '\tif (hs_ep->isochronous && hs_ep->dir_in)\n'
         '\t\tdwc2_hsotg_ctrl_epint(hs, hs_ep->index, 1, 1);\n'
         '\n'
         '\tif (first) {\n')
s = s.replace(q_anchor, q_new, 1)

# Only consider TX FIFOs actually configured in DT (g_tx_fifo_sz[i] != 0).
# num_of_eps=10 on RK3308 but the DT configures only 6 TX FIFOs; reading
# DPTXFSIZN(i) beyond the real count aliases earlier registers and previously
# made ep3in (mps=24) pick phantom FIFO idx=8 (TXFNUM=8) -> DMA could not move
# data, no XFERCOMPL, host capture got zero packets.
fifo_anchor = ('\t\tfor (i = 1; i < hsotg->num_of_eps; ++i) {\n'
               '\t\t\tif (hsotg->fifo_map & (1<<i))\n'
               '\t\t\t\tcontinue;\n'
               '\t\t\tval = dwc2_readl(hsotg->regs + DPTXFSIZN(i));\n')
if s.count(fifo_anchor) != 1:
    raise SystemExit('ERROR: fifo loop anchor count=%d' % s.count(fifo_anchor))
fifo_new = ('\t\tfor (i = 1; i < hsotg->num_of_eps; ++i) {\n'
            '\t\t\t/* WB Stage1d: skip TX FIFO slots not configured in DT */\n'
            '\t\t\tif (!hsotg->g_tx_fifo_sz[i])\n'
            '\t\t\t\tcontinue;\n'
            '\t\t\tif (hsotg->fifo_map & (1<<i))\n'
            '\t\t\t\tcontinue;\n'
            '\t\t\tval = dwc2_readl(hsotg->regs + DPTXFSIZN(i));\n')
s = s.replace(fifo_anchor, fifo_new, 1)
open(path, 'w', encoding='utf-8', newline='').write(s)
print('OK: dwc2 iso-in EPDISBLD guard installed')
