#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WB Stage1d s1d13: trace-ring auto-freeze at stall recovery + DMA readback.

Builds on s1d12. When a playback ISO completion (ev 42) arrives after an
event-time gap > 30 ms, the ring keeps recording 30 more events and then
freezes itself, so the dump contains the complete stall + recovery edge
without relying on user-space timing.

Also adds ev 25 in start_req (ep3in): DIEPDMA, DTXFSTS(fifo_index),
DIEPTSIZ and fifo_index|frameno<<8 after the EPENA write.

Usage: wb_patch_s1d13_autofreeze.py <gadget.c>
Applied after s1d12.
"""
import sys

GD = sys.argv[1]
MARK = 'WB Stage1d s1d13 autofreeze'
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


rep('static u32 wbtr_dump_len;\n',
    'static u32 wbtr_dump_len;\n'
    '/* ' + MARK + ' */\n'
    'static u64 wbtr_last_p;\n'
    'static int wbtr_freeze_countdown;\n',
    'globals')

rep('\tr->c = c;\n\tr->d = d;\n}\n',
    '\tr->c = c;\n\tr->d = d;\n'
    '\tif (ev == 42) {\n'
    '\t\tif (wbtr_last_p && r->ts - wbtr_last_p > 30000000ULL)\n'
    '\t\t\twbtr_freeze_countdown = 30;\n'
    '\t\twbtr_last_p = r->ts;\n'
    '\t}\n'
    '\tif (wbtr_freeze_countdown > 0 && --wbtr_freeze_countdown == 0)\n'
    '\t\twbtr_frozen = 1;\n'
    '}\n',
    'wbtr')

rep('\t\tatomic_set(&wbtr_pos, 0);\n'
    '\t\twbtr_dump_len = 0;\n'
    '\t\tmemset(wbtr_evcnt, 0, sizeof(wbtr_evcnt));\n',
    '\t\tatomic_set(&wbtr_pos, 0);\n'
    '\t\twbtr_dump_len = 0;\n'
    '\t\twbtr_last_p = 0;\n'
    '\t\twbtr_freeze_countdown = 0;\n'
    '\t\tmemset(wbtr_evcnt, 0, sizeof(wbtr_evcnt));\n',
    'reset')

rep('\tif (dir_in && index == 3) {\n'
    '\t\twbtr(3, length, epsize, hs_ep->target_frame, ctrl);\n'
    '\t\twbtr(4, dwc2_readl(hsotg->regs + epctrl_reg),\n'
    '\t\t     dwc2_readl(hsotg->regs + epsize_reg), length, 0);\n'
    '\t}\n',
    '\tif (dir_in && index == 3) {\n'
    '\t\twbtr(3, length, epsize, hs_ep->target_frame, ctrl);\n'
    '\t\twbtr(4, dwc2_readl(hsotg->regs + epctrl_reg),\n'
    '\t\t     dwc2_readl(hsotg->regs + epsize_reg), length, 0);\n'
    '\t\twbtr(25, dwc2_readl(hsotg->regs + DIEPDMA(index)),\n'
    '\t\t     dwc2_readl(hsotg->regs + DTXFSTS(hs_ep->fifo_index)),\n'
    '\t\t     dwc2_readl(hsotg->regs + DIEPTSIZ(index)),\n'
    '\t\t     (hs_ep->fifo_index & 0xff) |\n'
    '\t\t     (dwc2_hsotg_read_frameno(hsotg) << 8));\n'
    '\t}\n',
    'ev25')

open(GD, 'w', encoding='utf-8', newline='').write(g)
print('OK: s1d13 autofreeze installed')
