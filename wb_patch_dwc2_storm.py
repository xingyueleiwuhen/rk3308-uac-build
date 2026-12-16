#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WB patch: dwc2 EPDisbld storm - rate limit the print, silence idle ISOC IN.

Background (measured on this board):
  The EPDisbld debug print produced 818,239 lines in 7 minutes (~1950 lines/s),
  i.e. the 1.5 Mbaud console was saturated from IRQ context with the dwc2 lock
  held. That is the most plausible cause of the "total freeze with a silent
  console" we chased: the real interrupt rate is higher than the print rate, so
  printk itself became the bottleneck and starved the system.

  Also `dwc2_gadget_handle_ep_disabled()` for an ISOC IN endpoint with an empty
  queue calls dwc2_hsotg_complete_in(), which finds no request, prints
  "XferCompl but no req" and returns - leaving the endpoint disabled and its
  interrupt still unmasked, so the core raises EPDISBLD again next microframe.

What this patch does (3 things, deliberately conservative):
  1. The EPDisbld print becomes rate limited and prints the correct fields
     (the old one passed 4 args for 3 specifiers: 'idx=' showed hs_ep->name).
     A running counter is included so the true event rate stays visible.
  2. ISOC IN + empty queue: mask that endpoint's interrupt instead of waiting
     for the core to re-raise it forever. `dwc2_hsotg_ep_queue()` already calls
     dwc2_hsotg_ctrl_epint(..., 1) when a new request arrives, so it unmasks
     itself. Normal completion semantics are NOT touched.
  3. No other behaviour change.

Usage:
  python wb_patch_dwc2_storm.py <path/to/drivers/usb/dwc2/gadget.c>
Idempotent: refuses to apply twice.
"""
import io
import os
import sys

MARKER = 'WB: epdisbld storm'

OLD_PRINT = ('\tdev_info(hsotg->dev, "WBDBG: EPDisbld %s idx=%d dir_in=%d\\n",\n'
             '\t\t __func__, hs_ep->name, idx, dir_in);\n')

NEW_PRINT = ('\t/* WB: epdisbld storm - rate limited, correct fields, keep a counter */\n'
             '\t{\n'
             '\t\tstatic unsigned long wb_epd_cnt;\n'
             '\t\t/* Stage1d: interval>1 isoc-IN (feedback ep) completes via\n'
             '\t\t * EPDISBLD every ms; keep it out of the console. */\n'
             '\t\tif (!hs_ep->isochronous || hs_ep->interval == 1) {\n'
             '\t\t\twb_epd_cnt++;\n'
             '\t\t\tprintk_ratelimited(KERN_INFO\n'
             '\t\t\t\t"WBDBG: EPDisbld ep=%s idx=%d dir_in=%d cnt=%lu\\n",\n'
             '\t\t\t\ths_ep->name, idx, dir_in, wb_epd_cnt);\n'
             '\t\t}\n'
             '\t}\n')

OLD_ISO = ('\t\tif (hs_ep->isochronous) {\n'
           '\t\t\tdwc2_hsotg_complete_in(hsotg, hs_ep);\n'
           '\t\t\treturn;\n'
           '\t\t}\n')

NEW_ISO = ('\t\tif (hs_ep->isochronous) {\n'
           '\t\t\tif (list_empty(&hs_ep->queue)) {\n'
           '\t\t\t\t/* WB: epdisbld storm - nothing to send, stop the core\n'
           '\t\t\t\t * from re-raising EPDISBLD every microframe. ep_queue()\n'
           '\t\t\t\t * unmasks this endpoint again when work arrives.\n'
           '\t\t\t\t */\n'
           '\t\t\t\tdwc2_hsotg_ctrl_epint(hsotg, hs_ep->index, 1, 0);\n'
           '\t\t\t\treturn;\n'
           '\t\t\t}\n'
           '\t\t\tdwc2_hsotg_complete_in(hsotg, hs_ep);\n'
           '\t\t\treturn;\n'
           '\t\t}\n')


def main():
    if len(sys.argv) < 2:
        print('usage: %s <gadget.c>' % sys.argv[0])
        return 2
    path = sys.argv[1]
    if not os.path.isfile(path):
        print('ERROR: not found: %s' % path)
        return 1

    with io.open(path, 'r', encoding='utf-8', errors='replace') as f:
        src = f.read()

    if MARKER in src:
        print('SKIP: already patched')
        return 0

    n_print = src.count(OLD_PRINT)
    n_iso = src.count(OLD_ISO)
    print('anchor counts: print=%d iso=%d' % (n_print, n_iso))
    if n_print != 1:
        print('ERROR: EPDisbld print anchor not unique/found')
        return 1
    if n_iso != 1:
        print('ERROR: ISOC dir_in branch anchor not unique/found')
        return 1

    orig = src
    src = src.replace(OLD_PRINT, NEW_PRINT, 1)
    src = src.replace(OLD_ISO, NEW_ISO, 1)

    backup = path + '.bak_storm'
    if not os.path.exists(backup):
        with io.open(backup, 'w', encoding='utf-8', newline='') as f:
            f.write(orig)

    with io.open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(src)

    print('OK: storm patch applied to %s' % path)
    print('OK: marker "%s" present' % MARKER)
    return 0


if __name__ == '__main__':
    sys.exit(main())
