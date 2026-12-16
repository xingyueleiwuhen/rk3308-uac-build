#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WB Stage1d s1d8: silence hot-path dev_info/pr_info logs (IRQ-context console).

Measured on s1d7: set_alt alt=1/alt=0 runs inside the dwc2 IRQ handler
(ep0 setup giveback). The debug dev_info lines (set_alt / ep_on / ep ok /
ep_enable / fifo / alt0 stop / ep_disable dump_stack) go synchronously to the
serial console, blocking the IRQ path for several ms. Host isoc-OUT packets
keep arriving every 1 ms, so two packets get processed against one armed
TSIZ -> DOEPTSIZ.XFERSIZE wraps 0 - 192 = 0x7ff40 (WB: outdone ... done=
4294443392) exactly at every aplay open/close.

This patch converts all hot-path debug logs to dev_dbg/pr_debug (no console
output at default loglevel), removes the dump_stack() calls from ep_disable /
kill_all_requests / disconnect, and keeps only anomaly prints (outdone clamp,
iso_complete clamp, epdisbld for interval==1, WBISO suspicious).

Usage: wb_patch_s1d8_quiet.py <f_uac2.c> <dwc2/gadget.c>
Applied last (after s1d7 silence / safety / outdiag).
"""
import sys

FU = sys.argv[1]
GD = sys.argv[2]


def patch(path, pairs, tag):
    s = open(path, encoding='utf-8', newline='').read().replace('\r\n', '\n')
    if 'WB: s1d8 quiet' in s:
        print('SKIP %s already quiet' % tag)
        return
    for i, (old, new) in enumerate(pairs):
        n = s.count(old)
        if n != 1:
            raise SystemExit('ERROR %s anchor[%d] count=%d: %r' % (tag, i, n, old[:80]))
        s = s.replace(old, new, 1)
    s = s.replace('\n', '\n', 1)
    open(path, 'w', encoding='utf-8', newline='').write(s)
    print('OK %s: %d log sites silenced' % (tag, len(pairs)))


fu_pairs = [
    ('\tdev_info(dev, "WB: set_alt intf=%u alt=%u (ac=%u out=%u in=%u)\\n",',
     '\tdev_dbg(dev, "WB: set_alt intf=%u alt=%u (ac=%u out=%u in=%u)\\n",'),
    ('\t\tdev_info(dev, "WB: alt0 stop %s (no disable)\\n", ep->name);',
     '\t\tdev_dbg(dev, "WB: alt0 stop %s (no disable)\\n", ep->name);'),
    ('\t\tdev_info(dev, "WB: ep_on %s\\n", ep->name);',
     '\t\tdev_dbg(dev, "WB: ep_on %s\\n", ep->name);'),
    ('\t\tdev_info(dev, "WB: ep_reuse %s\\n", ep->name);',
     '\t\tdev_dbg(dev, "WB: ep_reuse %s\\n", ep->name);'),
    ('\tdev_info(dev, "WB: ep ok %s maxpacket=%d intf=%u alt=%u\\n",',
     '\tdev_dbg(dev, "WB: ep ok %s maxpacket=%d intf=%u alt=%u\\n",'),
    ('\t\tdev_info(&cdev->gadget->dev, "WB: FU %s mute=%d\\n",',
     '\t\tdev_dbg(&cdev->gadget->dev, "WB: FU %s mute=%d\\n",'),
    ('\t\tdev_info(&cdev->gadget->dev,\n\t\t\t "WB: FU %s volume=%d (1/256 dB)\\n",',
     '\t\tdev_dbg(&cdev->gadget->dev,\n\t\t\t "WB: FU %s volume=%d (1/256 dB)\\n",'),
    ('\t\tpr_info("WB: PU agc enable=%d\\n", prm->wb_agc_enable);',
     '\t\tpr_debug("WB: s1d8 quiet PU agc enable=%d\\n", prm->wb_agc_enable);'),
    ('\t\tpr_info("WB: PU agc ratio=%d\\n", u);',
     '\t\tpr_debug("WB: s1d8 quiet PU agc ratio=%d\\n", u);'),
    ('\t\tpr_info("WB: PU agc thr=%d (1/256 dB) lin=%u\\n", t,',
     '\t\tpr_debug("WB: s1d8 quiet PU agc thr=%d (1/256 dB) lin=%u\\n", t,'),
    ('\t\tpr_info("WB: PU agc attack=%d (1/256 ms) coef=%d\\n", u,',
     '\t\tpr_debug("WB: s1d8 quiet PU agc attack=%d (1/256 ms) coef=%d\\n", u,'),
    ('\t\tpr_info("WB: PU agc release=%d (1/256 ms) coef=%d\\n", u,',
     '\t\tpr_debug("WB: s1d8 quiet PU agc release=%d (1/256 ms) coef=%d\\n", u,'),
    ('\t\tpr_info("WB: XU refresh done\\n");',
     '\t\tpr_debug("WB: s1d8 quiet XU refresh done\\n");'),
    ('\t\t\tpr_info("WB: XU set sel=%d ch=%d val=%d err=%d\\n",',
     '\t\t\tpr_debug("WB: s1d8 quiet XU set sel=%d ch=%d val=%d err=%d\\n",'),
    ('\t\tpr_info("WB: XU no codec card found (gave up after %d tries)\\n",',
     '\t\tpr_debug("WB: s1d8 quiet XU no codec card found (gave up after %d tries)\\n",'),
]

gd_pairs = [
    ('\tdev_info(hsotg->dev,\n'
     '\t\t"WBDBG: ep_enable %s addr=0x%02x attr=0x%02x mps=%u intr=%d dir_in=%d idx=%d\\n",',
     '\tdev_dbg(hsotg->dev,\n'
     '\t\t"WBDBG: ep_enable %s addr=0x%02x attr=0x%02x mps=%u intr=%d dir_in=%d idx=%d\\n",'),
    ('\t\tdev_info(hsotg->dev,\n'
     '\t\t\t "WBDBG: fifo %s mps=%u mc=%u need=%u -> idx=%u size=%u\\n",',
     '\t\tdev_dbg(hsotg->dev,\n'
     '\t\t\t "WBDBG: fifo %s mps=%u mc=%u need=%u -> idx=%u size=%u\\n",'),
    ('\tdev_info(hsotg->dev,\n'
     '\t\t"WBDBG: ep_disable %s idx=%d dir_in=%d fifo=%d\\n",\n'
     '\t\tep->name, hs_ep->index, dir_in, hs_ep->fifo_index);\n'
     '\tif (hs_ep->index)\n'
     '\t\tdump_stack();\n',
     '\tdev_dbg(hsotg->dev,\n'
     '\t\t"WBDBG: ep_disable %s idx=%d dir_in=%d fifo=%d\\n",\n'
     '\t\tep->name, hs_ep->index, dir_in, hs_ep->fifo_index);\n'),
    ('\tif (ep->index)\n'
     '\t\tdev_info(hsotg->dev,\n'
     '\t\t\t "WBDBG: kill_all_requests %s idx=%d dir_in=%d result=%d\\n",\n'
     '\t\t\t ep->name, ep->index, ep->dir_in, result);\n'
     '\tif (ep->index && result == -ESHUTDOWN)\n'
     '\t\tdump_stack();\n',
     '\tif (ep->index)\n'
     '\t\tdev_dbg(hsotg->dev,\n'
     '\t\t\t "WBDBG: kill_all_requests %s idx=%d dir_in=%d result=%d\\n",\n'
     '\t\t\t ep->name, ep->index, ep->dir_in, result);\n'),
    ('\tdev_info(hsotg->dev, "WBDBG: disconnect called\\n");\n'
     '\tdump_stack();\n',
     '\tdev_dbg(hsotg->dev, "WBDBG: disconnect called\\n");\n'),
]

patch(FU, fu_pairs, 'f_uac2.c')
patch(GD, gd_pairs, 'gadget.c')
