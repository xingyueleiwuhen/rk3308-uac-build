#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WB Stage1f s1f2: incomplete-iso-in handler must not disable 125us ep3in;
restore incomplete-iso-out handler changed by the mis-targeted s1d10 patch.

Root cause found via s1d12 trace: GINTSTS.INCOMPL_SOIN is a global interrupt
(raised ~4000/s alongside INCOMPL_SOOUT by the feedback endpoint traffic).
dwc2_gadget_handle_incomplete_isoc_in() loops over all IN endpoints and does
SNAK+EPDIS on ep3in whenever EPENA=1 and target_frame elapsed. For the 125us
(interval==1) endpoint target_frame is almost always the current microframe,
so this disables ep3in ~9-20 times/s while its packet is already in the TX
FIFO. The EPDISBLD progress path then flushes the prefetched 24B and
"completes" it (ev13 MOVED), causing spurious packet loss on UAC2 IN.

s1d10 intended to skip interval==1 in this handler but its anchor matched the
OUT handler instead (changing incomplete-iso-out behavior for interval==1).
This patch:
  1. excludes interval==1 endpoints from the proactive SNAK+EPDIS in
     dwc2_gadget_handle_incomplete_isoc_in (real failures are recovered by
     the s1d14 NAK elapsed path / EPDISBLD progress path);
  2. restores the original dwc2_gadget_handle_incomplete_isoc_out logic.

Usage: wb_patch_s1f2_incompl_fix.py <gadget.c>
Applied after s1d11 (works with or without s1d12-s1d14).
"""
import sys

GD = sys.argv[1]
MARK = 'WB Stage1f s1f2 incompl_fix'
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


# 1) incomplete-isoc-IN: skip interval==1 endpoints
rep('\t\tif ((epctrl & DXEPCTL_EPENA) && hs_ep->isochronous &&\n'
    '\t\t    dwc2_gadget_target_frame_elapsed(hs_ep)) {\n',
    '\t\t/* ' + MARK + ': interval==1 (125us) endpoint. A global INCOMPL_SOIN\n'
    '\t\t * (often from the feedback endpoint) must not proactively disable\n'
    '\t\t * ep3in while its FIFO packet is ready. Real failures are recovered\n'
    '\t\t * via the NAK elapsed path / EPDISBLD progress path.\n'
    '\t\t */\n'
    '\t\tif ((epctrl & DXEPCTL_EPENA) && hs_ep->isochronous &&\n'
    '\t\t    hs_ep->interval != 1 &&\n'
    '\t\t    dwc2_gadget_target_frame_elapsed(hs_ep)) {\n',
    'incompl-in')

# 2) restore incomplete-isoc-OUT original logic (undo mis-targeted s1d10)
rep('\t\tif ((epctrl & DXEPCTL_EPENA) && hs_ep->isochronous &&\n'
    '\t\t    hs_ep->interval == 1 &&\n'
    '\t\t    dwc2_gadget_target_frame_elapsed(hs_ep)) {\n'
    '\t\t\t/* WB Stage1d s1d10 incompl skip: do not let a global INCOMPL_SOIN from another\n'
    '\t\t\t * endpoint (e.g. feedback ep5in during host playback) disable\n'
    '\t\t\t * the 125us capture endpoint while its FIFO packet is ready.\n'
    '\t\t\t */\n'
    '\t\t\tprintk_ratelimited(KERN_INFO\n'
    '\t\t\t\t"WB: incompl_soin skip %s ctl=0x%x tf=%u\\n",\n'
    '\t\t\t\ths_ep->name, epctrl, hs_ep->target_frame);\n'
    '\t\t} else if ((epctrl & DXEPCTL_EPENA) && hs_ep->isochronous &&\n'
    '\t\t    hs_ep->interval != 1 &&\n'
    '\t\t    dwc2_gadget_target_frame_elapsed(hs_ep)) {\n'
    '\t\t\t/* Unmask GOUTNAKEFF interrupt */\n',
    '\t\tif ((epctrl & DXEPCTL_EPENA) && hs_ep->isochronous &&\n'
    '\t\t    dwc2_gadget_target_frame_elapsed(hs_ep)) {\n'
    '\t\t\t/* Unmask GOUTNAKEFF interrupt */\n',
    'incompl-out')

open(GD, 'w', encoding='utf-8', newline='').write(g)
print('OK: s1f2 incompl_fix installed')
