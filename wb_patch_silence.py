#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WB patch: silence the two high-rate debug prints, keep failure paths.

Must be applied AFTER wb_patch_isoc_watch.py and wb_patch_dwc2_storm.py.

Measured on this board (uptime 11,279 s):
  - WBISO heartbeat: 1 line/s from agdev_iso_complete (pr_info)
  - WBDBG EPDisbld: ~2 lines/s after printk_ratelimited; real event rate
    ~3,132/s (counter 38,377,564 -> 39,790,192 over 451 s)
CPU impact measured negligible (idle 88%, irq ~0%), so this patch is log
hygiene, NOT a performance fix.

What it changes (2 spots only):
  1. WBISO: print only when suspicious (status != 0, or all USB_XFERS idle).
  2. EPDisbld: print 1 line per 100000 events (~32 s at 3.1k/s).
  3. Error path "WBISO queue ret=" is untouched.

Usage:
  python wb_patch_silence.py <kernel/drivers/usb/gadget/function/f_uac2.c> \
                             <kernel/drivers/usb/dwc2/gadget.c>
Idempotent: second run reports SKIP.
"""
import io
import os
import sys

MARKER = 'WB: silence'

OLD_WBISO = ('\tpr_info("WBISO %s st=%d act=%u len=%u idle=%d/%d\\n",\n'
             '\t\t(prm == &prm->uac2->p_prm) ? "P" : "C",\n'
             '\t\tstatus, req->actual, req->length, wb_idle, USB_XFERS);\n')

NEW_WBISO = ('\t/* WB: silence - only when suspicious */\n'
             '\tif (status || wb_idle >= USB_XFERS)\n'
             '\t\tpr_info("WBISO %s st=%d act=%u len=%u idle=%d/%d\\n",\n'
             '\t\t\t(prm == &prm->uac2->p_prm) ? "P" : "C",\n'
             '\t\t\tstatus, req->actual, req->length, wb_idle, USB_XFERS);\n')

OLD_EPD = ('\t\twb_epd_cnt++;\n'
           '\t\tprintk_ratelimited(KERN_INFO\n'
           '\t\t\t"WBDBG: EPDisbld ep=%s idx=%d dir_in=%d cnt=%lu\\n",\n'
           '\t\t\ths_ep->name, idx, dir_in, wb_epd_cnt);\n')

NEW_EPD = ('\t\twb_epd_cnt++;\n'
           '\t\t/* WB: silence - 1 line per 100k events */\n'
           '\t\tif (wb_epd_cnt % 100000UL == 1UL)\n'
           '\t\t\tprintk_ratelimited(KERN_INFO\n'
           '\t\t\t\t"WBDBG: EPDisbld ep=%s idx=%d dir_in=%d cnt=%lu\\n",\n'
           '\t\t\t\ths_ep->name, idx, dir_in, wb_epd_cnt);\n')


def patch(path, old, new, label):
    if not os.path.isfile(path):
        print('ERROR: not found: %s' % path)
        return 1
    with io.open(path, 'r', encoding='utf-8', errors='replace') as f:
        src = f.read()
    n = src.count(old)
    if n == 0 and new in src:
        print('SKIP: %s already silenced' % label)
        return 0
    if n != 1:
        print('ERROR: %s anchor count=%d (need 1)' % (label, n))
        return 1
    out = src.replace(old, new, 1)
    with io.open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(out)
    print('OK: %s silenced (%d -> %d bytes)' % (label, len(src), len(out)))
    return 0


def main():
    if len(sys.argv) < 3:
        print('usage: %s <f_uac2.c> <dwc2/gadget.c>' % sys.argv[0])
        return 2
    rc = patch(sys.argv[1], OLD_WBISO, NEW_WBISO, 'WBISO heartbeat')
    rc |= patch(sys.argv[2], OLD_EPD, NEW_EPD, 'WBDBG EPDisbld')
    if rc == 0:
        print('OK: silence patch complete, marker "%s"' % MARKER)
    return rc


if __name__ == '__main__':
    sys.exit(main())
