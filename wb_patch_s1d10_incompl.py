#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WB Stage1d s1d10: stop incomplete-iso-in handler from collaterally
disabling the interval==1 capture endpoint (ep3in).

Observation on s1d8/s1d9: while host playback is active (ep4out + feedback
ep5in enabled), ep3in raises EPDISBLD bursts (45+ in a second). Every
EPDISBLD with XFERSIZE=0/loaded=24 makes the recovery path flush the TX FIFO
and discard 24 B, which shows up in the host recording as 2-sample zero gaps.
GINTSTS_INCOMPL_SOIN is global: dwc2_gadget_handle_incomplete_isoc_in() loops
over all IN endpoints and does SNAK+EPDIS on any isoc IN endpoint with
EPENA=1 and target_frame elapsed, even if the incomplete transfer belongs to
another endpoint (feedback ep5in). For interval==1 endpoints the target frame
is just the next microframe, so this proactively kills ep3in while its data
is already loaded in the FIFO.

Fix: exclude interval==1 endpoints from the proactive disable in this
handler; if ep3in itself ever gets disabled by the core, its EPDISBLD path
(Stage1d v2 progress-based recovery) still handles it. Keep a rate-limited
diagnostic count.

Usage: wb_patch_s1d10_incompl.py <gadget.c>
Applied after s1d9.
"""
import sys
MARK = 'WB Stage1d s1d10 incompl skip'
path = sys.argv[1]
s = open(path, encoding='utf-8', newline='').read().replace('\r\n', '\n')
if MARK in s:
    print('SKIP: already patched'); sys.exit(0)
old = (
    '\t\tif ((epctrl & DXEPCTL_EPENA) && hs_ep->isochronous &&\n'
    '\t\t    dwc2_gadget_target_frame_elapsed(hs_ep)) {\n'
    '\t\t\t/* Unmask GOUTNAKEFF interrupt */\n'
)
new = (
    '\t\tif ((epctrl & DXEPCTL_EPENA) && hs_ep->isochronous &&\n'
    '\t\t    hs_ep->interval == 1 &&\n'
    '\t\t    dwc2_gadget_target_frame_elapsed(hs_ep)) {\n'
    '\t\t\t/* ' + MARK + ': do not let a global INCOMPL_SOIN from another\n'
    '\t\t\t * endpoint (e.g. feedback ep5in during host playback) disable\n'
    '\t\t\t * the 125us capture endpoint while its FIFO packet is ready.\n'
    '\t\t\t */\n'
    '\t\t\tprintk_ratelimited(KERN_INFO\n'
    '\t\t\t\t"WB: incompl_soin skip %s ctl=0x%x tf=%u\\n",\n'
    '\t\t\t\ths_ep->name, epctrl, hs_ep->target_frame);\n'
    '\t\t} else if ((epctrl & DXEPCTL_EPENA) && hs_ep->isochronous &&\n'
    '\t\t    hs_ep->interval != 1 &&\n'
    '\t\t    dwc2_gadget_target_frame_elapsed(hs_ep)) {\n'
    '\t\t\t/* Unmask GOUTNAKEFF interrupt */\n'
)
if s.count(old) != 1:
    raise SystemExit('ERROR anchor count=%d' % s.count(old))
s = s.replace(old, new, 1)
open(path, 'w', encoding='utf-8', newline='').write(s)
print('OK: s1d10 incompl skip installed')
