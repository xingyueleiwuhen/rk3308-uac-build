#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WB patch: dwc2_hsotg_ep_stop_xfr busy-waits for TX FIFO flush on the WRONG polarity.

Problem
-------
    dwc2_writel(GRSTCTL_TXFNUM(fifo) | GRSTCTL_TXFFLSH, GRSTCTL);
    if (dwc2_hsotg_wait_bit_set(hsotg, GRSTCTL, GRSTCTL_TXFFLSH, 100))
        dev_warn(... "timeout flushing fifos" ...);

GRSTCTL.TXFFLSH is a self-clearing "flush in progress" flag: hardware raises it
while flushing and clears it when done. So:

  * waiting for the bit to read HIGH returns immediately while the flush is still
    running -> the caller continues with a busy FIFO (stale bytes stay queued for
    the next packet), and
  * if the flush already completed before the first read, the bit reads LOW and
    the loop spins the full 100 us and then reports a bogus timeout.

That bogus "timeout flushing fifos ep=ep1in" was observed right before the
device dropped off the bus (09:05 run), so the missing real wait is a plausible
contributor to the disconnect on stream stop.

Fix
---
Wait for the bit to go LOW with a proper 1 ms budget. Warn only on a real
timeout. Nothing else changes.

Usage:
  python wb_patch_dwc2_flushwait.py <path/to/drivers/usb/dwc2/gadget.c>
Idempotent.
"""
import io
import os
import sys

MARKER = 'WB: flushwait'

OLD = ('\t\t\t/* Wait for fifo flush */\n'
       '\t\t\tif (dwc2_hsotg_wait_bit_set(hsotg, GRSTCTL,\n'
       '\t\t\t\t\t\t\tGRSTCTL_TXFFLSH, 100))\n'
       '\t\t\t\tdev_warn(hsotg->dev,\n'
       '\t\t\t\t\t"WBDBG: %s timeout flushing fifos ep=%s idx=%d fifo=%d\\n",\n'
       '\t\t\t\t\t__func__, hs_ep->name, hs_ep->index, hs_ep->fifo_index);\n')

NEW = ('\t\t\t/* WB: flushwait - TXFFLSH is self clearing (raised while the\n'
       '\t\t\t * flush runs, cleared when done). The old wait_bit_set() returned\n'
       '\t\t\t * immediately while still busy, and reported a bogus timeout when\n'
       '\t\t\t * the flush had already finished. Wait for it to go LOW.\n'
       '\t\t\t */\n'
       '\t\t\t{\n'
       '\t\t\t\tint wb_flush_wait = 1000;\n'
       '\n'
       '\t\t\t\twhile ((dwc2_readl(hsotg->regs + GRSTCTL) &\n'
       '\t\t\t\t\tGRSTCTL_TXFFLSH) && --wb_flush_wait)\n'
       '\t\t\t\t\tudelay(1);\n'
       '\n'
       '\t\t\t\tif (!wb_flush_wait)\n'
       '\t\t\t\t\tdev_warn(hsotg->dev,\n'
       '\t\t\t\t\t\t"WBDBG: flushwait real timeout ep=%s idx=%d fifo=%d\\n",\n'
       '\t\t\t\t\t\ths_ep->name, hs_ep->index, hs_ep->fifo_index);\n'
       '\t\t\t}\n')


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
    n = src.count(OLD)
    print('anchor count:', n)
    if n != 1:
        print('ERROR: flush-wait anchor not unique/found')
        return 1
    orig = src
    src = src.replace(OLD, NEW, 1)
    backup = path + '.bak_flushwait'
    if not os.path.exists(backup):
        with io.open(backup, 'w', encoding='utf-8', newline='') as f:
            f.write(orig)
    with io.open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(src)
    print('OK: flushwait patch applied')
    return 0


if __name__ == '__main__':
    sys.exit(main())
