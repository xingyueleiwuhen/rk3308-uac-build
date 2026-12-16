#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WB Stage1d s1d7: silence the 1 Hz WBISO heartbeat printed from IRQ context.

wb_patch_isoc_watch.py emits pr_info("WBISO ...") at most once per second from
agdev_iso_complete(), which runs in the dwc2 IRQ handler (giveback). On this
board printk to the serial console inside IRQ costs a few hundred microseconds
- enough to miss the next 125 us isoc-IN window on ep3in (-> the ~0.15/s
epdisbld_iso_in events) and to delay isoc-OUT completions (-> the rare
XFERSIZE 0-192 wraparound caught by the s1d5 clamp, epsize=0x7ff40).

Keep the line only when suspicious: completion status != 0, or every request
is idle. Error path "WBISO queue ret=" is untouched.

Applied after wb_patch_isoc_watch.py.
"""
import sys

MARK = 'WB: silence WBISO'
path = sys.argv[1]
s = open(path, encoding='utf-8', newline='').read().replace('\r\n', '\n')
if MARK in s:
    print('SKIP: already patched')
    sys.exit(0)

old = ('\tpr_info("WBISO %s st=%d act=%u len=%u idle=%d/%d\\n",\n'
       '\t\t(prm == &prm->uac2->p_prm) ? "P" : "C",\n'
       '\t\tstatus, req->actual, req->length, wb_idle, USB_XFERS);\n')
if s.count(old) != 1:
    raise SystemExit('ERROR: WBISO heartbeat anchor count=%d' % s.count(old))

new = ('\t/* ' + MARK + ': only print when suspicious (status!=0 or all idle) */\n'
       '\tif (status || wb_idle >= USB_XFERS)\n'
       '\t\tpr_info("WBISO %s st=%d act=%u len=%u idle=%d/%d\\n",\n'
       '\t\t\t(prm == &prm->uac2->p_prm) ? "P" : "C",\n'
       '\t\t\tstatus, req->actual, req->length, wb_idle, USB_XFERS);\n')
s = s.replace(old, new, 1)
open(path, 'w', encoding='utf-8', newline='').write(s)
print('OK: WBISO heartbeat silenced')
