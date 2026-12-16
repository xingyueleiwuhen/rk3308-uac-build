#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WB Stage1f s1f1: production (no-trace) isoc-IN NAK stall recovery.

Same functional fix as s1d14, without the s1d12/s1d13 trace hooks:
  In dwc2_gadget_handle_nak(), for interval==1 with an active request, if
  target_frame has already elapsed (the host IN token arrived at/after the
  programmed target frame yet the core answered NAK/ZLP because the arm
  raced the microframe boundary), force SNAK+EPDIS. The existing EPDISBLD
  progress path then re-arms the same request with a fresh target frame and
  parity within one microframe. Benign arm-race NAKs (token in frame <
  target_frame) are untouched.

Usage: wb_patch_s1f1_nakfix_clean.py <gadget.c>
Applied after s1d11 (or after s1d14, equivalent effect).
"""
import sys

GD = sys.argv[1]
MARK = 'WB Stage1f s1f1 nakfix'
g = open(GD, encoding='utf-8', newline='').read().replace('\r\n', '\n')
if MARK in g or 'WB Stage1f s1d14 nakfix' in g:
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
print('OK: s1f1 nakfix clean installed')
