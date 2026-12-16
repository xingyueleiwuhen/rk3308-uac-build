#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WB Stage1d outdone diagnostics: log bogus size_done in dwc2 handle_outdone.

Forensics (pstore, 2026-12-16): the isoc-OUT completion path produced a huge
req->actual. handle_outdone() computes

    size_done = hs_ep->size_loaded - size_left;
    size_done += hs_ep->last_load;

(unsigned underflow if size_left > size_loaded or last_load is stale).
Log the raw registers (DOEPTSIZ raw, size_left, size_loaded, last_load,
req->length, size_done) with printk_ratelimited and clamp size_done to
req->length so a single bad completion cannot poison the ALSA ring memcpy.

Applied after wb_patch_dwc2_epin.py.
"""
import sys

MARK = 'WB Stage1d outdiag'
path = sys.argv[1]
s = open(path, encoding='utf-8', newline='').read().replace('\r\n', '\n')
if MARK in s:
    print('SKIP: already patched')
    sys.exit(0)

anchor = ('\t\tsize_done = hs_ep->size_loaded - size_left;\n'
          '\t\tsize_done += hs_ep->last_load;\n'
          '\n'
          '\t\treq->actual = size_done;\n'
          '\t}\n')
if s.count(anchor) != 1:
    raise SystemExit('ERROR: outdone anchor count=%d' % s.count(anchor))

new = ('\t\tsize_done = hs_ep->size_loaded - size_left;\n'
       '\t\tsize_done += hs_ep->last_load;\n'
       '\n'
       '\t\t/* ' + MARK + ': log/clamp bogus size_done (unsigned underflow) */\n'
       '\t\tif (size_done > req->length) {\n'
       '\t\t\tprintk_ratelimited(KERN_ERR\n'
       '\t\t\t\t"WB: outdone ep=%s epsize=0x%x size_left=%u loaded=%u last=%u len=%u done=%u\\n",\n'
       '\t\t\t\ths_ep->name, epsize, size_left,\n'
       '\t\t\t\ths_ep->size_loaded, hs_ep->last_load,\n'
       '\t\t\t\treq->length, size_done);\n'
       '\t\t\tsize_done = req->length;\n'
       '\t\t}\n'
       '\n'
       '\t\treq->actual = size_done;\n'
       '\t}\n')
s = s.replace(anchor, new, 1)
open(path, 'w', encoding='utf-8', newline='').write(s)
print('OK: outdone diagnostics installed')
