#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WB Stage1f s1d14: recover stalled UAC2 isoc-IN arm race in NAK handler.

s1d12/s1d13 trace root cause (WBTR, 2026-12-17):
  start_req() arms an isoc-IN (interval==1) request by sampling
  DSTS.SOFFN, computing target_frame = frame+1 and setting
  SETODDFR/SETEVENFR + EPENA. If the USB microframe boundary passes between
  that sample and the DIEPCTL write (~2 us window), the core accepts
  EPENA=1 / PKTCNT=1 / XFERSIZE=24 but never schedules the packet:
    - host IN token every 125 us raises DXEPINT_NAKINTRPT (0x2000)
    - DIEPTSIZ.XFERSIZE stays 24, EPCTL stays 0x81848018
    - target_frame stays == frameno, because handle_nak() only increments it
  The endpoint stays stuck until a coalesced NAK event lets target_frame
  lag and the global INCOMPL_SOIN handler issues SNAK+EPDIS; the EPDISBLD
  progress path then re-arms correctly. Observed stalls 60-1700 ms.

Fix (mirrors mainline dwc2 handle_nak semantics for isoc-IN):
  In dwc2_gadget_handle_nak(), for interval==1 with an active request, if
  target_frame has already elapsed (token arrived at/after the programmed
  target frame yet the core sent ZLP/NAK), force SNAK+EPDIS on the endpoint
  and return. The existing EPDISBLD progress path then re-arms the same
  request with a fresh target_frame/parity within one microframe. Benign
  arm-race NAKs (token in frame < target_frame) are left unchanged, so the
  normal fast path is untouched.

Usage: wb_patch_s1d14_nakfix.py <gadget.c>
Applied after s1d13.
"""
import sys

GD = sys.argv[1]
MARK = 'WB Stage1f s1d14 nakfix'
g = open(GD, encoding='utf-8', newline='').read().replace('\r\n', '\n')
if MARK in g:
    print('SKIP: already patched')
    sys.exit(0)


def rep(old, new, tag, count=1):
    global g
    n = g.count(old)
    if n != count:
        raise SystemExit('ERROR %s count=%d (want %d): %r' % (tag, n, count, old[:90]))
    g = g.replace(old, new, 1)


rep('\t\tdwc2_hsotg_complete_request(hsotg, hs_ep,\n'
    '\t\t\t\t\t    get_ep_head(hs_ep), 0);\n'
    '\t}\n'
    '\n'
    '\tdwc2_gadget_incr_frame_num(hs_ep);\n'
    '}\n',
    '\t\tdwc2_hsotg_complete_request(hsotg, hs_ep,\n'
    '\t\t\t\t\t    get_ep_head(hs_ep), 0);\n'
    '\t}\n'
    '\n'
    '\t/* ' + MARK + ': if the host IN token arrives at/after the target\n'
    '\t * frame while a request is still armed but the core answered with\n'
    '\t * NAK/ZLP (TXFIFO never filled: arm raced the microframe boundary),\n'
    '\t * force SNAK+EPDIS so the EPDISBLD progress path re-arms the same\n'
    '\t * request with a fresh target frame instead of NAKing forever.\n'
    '\t */\n'
    '\tif (hs_ep->interval == 1 && hs_ep->req &&\n'
    '\t    dwc2_gadget_target_frame_elapsed(hs_ep)) {\n'
    '\t\tu32 wb_ctrl = dwc2_readl(hsotg->regs + DIEPCTL(hs_ep->index));\n'
    '\t\tif (wb_ctrl & DXEPCTL_EPENA) {\n'
    '\t\t\tif (hs_ep->index == 3)\n'
    '\t\t\t\twbtr(26, wb_ctrl, hs_ep->target_frame,\n'
    '\t\t\t\t     dwc2_hsotg_read_frameno(hsotg), hs_ep->interval);\n'
    '\t\t\twb_ctrl |= DXEPCTL_SNAK;\n'
    '\t\t\twb_ctrl |= DXEPCTL_EPDIS;\n'
    '\t\t\tdwc2_writel(wb_ctrl,\n'
    '\t\t\t\t     hsotg->regs + DIEPCTL(hs_ep->index));\n'
    '\t\t\treturn;\n'
    '\t\t}\n'
    '\t}\n'
    '\n'
    '\tdwc2_gadget_incr_frame_num(hs_ep);\n'
    '}\n',
    'nakfix')

open(GD, 'w', encoding='utf-8', newline='').write(g)
print('OK: s1d14 nakfix installed')
