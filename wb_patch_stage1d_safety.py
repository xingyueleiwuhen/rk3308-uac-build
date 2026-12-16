#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WB Stage1d safety: clamp bogus usb_request.actual before memcpy in agdev_iso_complete.

Forensics (pstore, 2026-12-16): dwc2 handle_outdone() computed a huge
req->actual for an isoc-OUT (host->device, ear) completion; the capture branch
of agdev_iso_complete then ran

    memcpy(prm->dma_area, req->buf + pending, req->actual - pending)

with req->actual ~ 0xff6efd00. That memcpy ran through the whole linear map,
corrupting CPU1's hrtimer base (Oops #1 in rb_insert_color <- enqueue_hrtimer)
and finally faulting at the end of RAM (Oops #3, LR=agdev_iso_complete+0x290)
-> Kernel panic -> reboot.

This patch:
  1. If req->actual > req->length, rate-limit print the raw values (actual,
     length, dma_bytes, period_size) and clamp actual to length. Never let an
     out-of-range length reach wb_apply_gain()/memcpy().
  2. Guard against a stale substream pointer outliving hw_params (dma_bytes /
     period_size / dma_area null).
No behaviour change for normal packets (actual <= length).

Applied after wb_patch_isoc_watch.py / wb_patch_epin_hs.py.
"""
import sys

MARK = 'WB Stage1d safety'
path = sys.argv[1]
s = open(path, encoding='utf-8', newline='').read().replace('\r\n', '\n')
if MARK in s:
    print('SKIP: already patched')
    sys.exit(0)

anchor = ('\t/*\n'
          '\t * We can\'t really do much about bad xfers.\n'
          '\t * Afterall, the ISOCH xfers could fail legitimately.\n'
          '\t */\n'
          '\tif (status)\n'
          '\t\tpr_debug("%s: iso_complete status(%d) %d/%d\\n",\n'
          '\t\t\t__func__, status, req->actual, req->length);\n')
if s.count(anchor) != 1:
    raise SystemExit('ERROR: iso_complete status block count=%d' % s.count(anchor))

ins = anchor + ('\n'
                '\t/* ' + MARK + ': never pass a bogus actual into memcpy() */\n'
                '\tif (req->actual > req->length) {\n'
                '\t\tprintk_ratelimited(KERN_ERR\n'
                '\t\t\t"WB: iso_complete clamp actual=%u len=%u dma_bytes=%u psize=%u\\n",\n'
                '\t\t\treq->actual, req->length,\n'
                '\t\t\t(unsigned int)prm->dma_bytes,\n'
                '\t\t\t(unsigned int)prm->period_size);\n'
                '\t\treq->actual = req->length;\n'
                '\t}\n')
s = s.replace(anchor, ins, 1)

guard_anchor = '\tsubstream = prm->ss;\n'
if s.count(guard_anchor) != 1:
    raise SystemExit('ERROR: substream anchor count=%d' % s.count(guard_anchor))
guard_new = (guard_anchor +
             '\n'
             '\t/* ' + MARK + ': need consistent hw_params before touching dma_area */\n'
             '\tif (substream && (!prm->dma_bytes || !prm->period_size || !prm->dma_area))\n'
             '\t\tsubstream = NULL;\n')
s = s.replace(guard_anchor, guard_new, 1)

open(path, 'w', encoding='utf-8', newline='').write(s)
print('OK: iso_complete safety clamp installed')
