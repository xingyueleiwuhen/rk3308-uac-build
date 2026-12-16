#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WB Stage1d v2: isoc-IN EPDISBLD handling driven by real transfer progress.

History / measurements on RK3308 (dwc2, kernel 4.4.143):

v1 (skip=1) simply ignored EPDISBLD while a request was active. That kept the
old EPDISBLD storm (bInterval=4 -> 192B packets) from double-completing a
request, but once hs_epin_desc.bInterval=1 was in place the storm was gone
(only a rare EPDISBLD now), and ignoring it deadlocks the endpoint:

  - core completes an isoc-IN transfer (DMA 24B -> DIEPDMA+24, DIEPTSIZ.XFERSIZE=0)
    and clears EPENA; or INCOMPL_SOIN (missed/corrupted microframe token) makes
    the driver SNAK+EPDIS the endpoint while XFERSIZE still holds the request.
  - EPDISBLD arrives with hs_ep->req still pointing at the head request.
    v1 saw hs_ep->req != NULL, returned, left EPENA=0 forever: all 8 f_uac2
    requests stay queued with status -EINPROGRESS and host capture hw_ptr
    freezes (observed: host pcm0c hw_ptr stuck, card2 pcm0p hw_ptr=0
    appl_ptr=192 on every subsequent open).

v2 rule for isoc IN EPDISBLD (wb_iso_in_epdis_skip=1):
  1. If EPENA is already set, XFERCOMPL handled the completion and re-armed the
     next request in this same interrupt -> nothing to do.
  2. If there is no active request (hs_ep->req == NULL): start next queued
     request (or keep the empty-queue epint mask from the storm patch).
  3. If active: read DIEPTSIZ.XFERSIZE:
       - xfersize < size_loaded  -> the request moved data (or was fully sent
         to the FIFO): flush TX FIFO and retire it via complete_in(), which
         requeues and arms the next request.
       - xfersize == size_loaded -> nothing moved yet (endpoint disabled before
         the packet went out): flush, clear hs_ep->req and re-arm the same
         head request with a fresh target frame.
  Every event is counted and rate-limit printed so the real rate stays visible.

wb_iso_in_epdis_skip=0 keeps the legacy unconditional complete_in() path.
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
           '/* ' + MARK + ': 0=legacy complete_in, 1=progress-based isoc-in EPDISBLD */\n'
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
\t\t\t\t/* WB Stage1d v2: iso-in EPDISBLD - decide by real
\t\t\t\t * transfer progress instead of blindly ignoring or
\t\t\t\t * blindly completing. See header comment.
\t\t\t\t */
\t\t\t\tu32 wb_epsize = dwc2_readl(hsotg->regs + DIEPTSIZ(idx));
\t\t\t\tu32 wb_xfersize = DXEPTSIZ_XFERSIZE_GET(wb_epsize);
\t\t\t\tstatic unsigned long wb_epd_iso_cnt;

\t\t\t\twb_epd_iso_cnt++;
\t\t\t\tif ((u32)epctl & DXEPCTL_EPENA) {
\t\t\t\t\t/* XFERCOMPL already retired the request and
\t\t\t\t\t * re-armed the next one in this same int.
\t\t\t\t\t */
\t\t\t\t\treturn;
\t\t\t\t}
\t\t\t\tif (!hs_ep->req) {
\t\t\t\t\tif (hs_ep->interval == 1)
\t\t\t\t\t\tprintk_ratelimited(KERN_INFO
\t\t\t\t\t\t\t"WB: epdisbld_iso_in ep=%s no-req rearm cnt=%lu\\n",
\t\t\t\t\t\t\ths_ep->name, wb_epd_iso_cnt);
\t\t\t\t\tdwc2_gadget_start_next_request(hs_ep);
\t\t\t\t\treturn;
\t\t\t\t}
\t\t\t\tif (hs_ep->interval == 1)
\t\t\t\t\tprintk_ratelimited(KERN_INFO
\t\t\t\t\t\t"WB: epdisbld_iso_in ep=%s xfersize=%u loaded=%u cnt=%lu\\n",
\t\t\t\t\t\ths_ep->name, wb_xfersize,
\t\t\t\t\t\ths_ep->size_loaded, wb_epd_iso_cnt);
\t\t\t\tif (wb_xfersize < hs_ep->size_loaded ||
\t\t\t\t    !hs_ep->size_loaded) {
\t\t\t\t\t/* data moved (or zero-length req): retire */
\t\t\t\t\tdwc2_hsotg_txfifo_flush(hsotg,
\t\t\t\t\t\ths_ep->fifo_index);
\t\t\t\t\tdwc2_hsotg_complete_in(hsotg, hs_ep);
\t\t\t\t} else {
\t\t\t\t\t/* nothing moved yet: re-arm same request */
\t\t\t\t\tdwc2_hsotg_txfifo_flush(hsotg,
\t\t\t\t\t\ths_ep->fifo_index);
\t\t\t\t\ths_ep->req = NULL;
\t\t\t\t\tdwc2_gadget_start_next_request(hs_ep);
\t\t\t\t}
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
print('OK: dwc2 iso-in EPDISBLD v2 installed')
