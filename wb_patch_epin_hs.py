#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WB Stage1d: set hs_epin_desc.bInterval = 1 (HS isoc IN 125us standard).

Rockchip 4.4 f_uac2 uses bInterval=4 (1ms, 192B/packet) for HS. The dwc2 core
on RK3308 only does even/odd-microframe scheduling, so it transfers requests
every 2 microframes (4000/s) instead of 1000/s, draining the gadget playback
ring 4-5x faster than realtime (host hears 1ms slices with 4ms skipped).
HS UAC2 standard is bInterval=1 (24B per 125us microframe); set_ep_max_packet_size()
recomputes wMaxPacketSize to 24 automatically.
"""
import sys

MARK = '/* WB Stage1d: hs_epin_desc bInterval=1 */'
path = sys.argv[1]
s = open(path, encoding='utf-8', newline='').read().replace('\r\n', '\n')
if MARK in s:
    print('SKIP: already patched')
    sys.exit(0)
key = 'static struct usb_endpoint_descriptor hs_epin_desc = {'
i = s.find(key)
if i < 0:
    raise SystemExit('ERROR: hs_epin_desc block not found')
j = s.find('};', i)
if j < 0:
    raise SystemExit('ERROR: hs_epin_desc end not found')
block = s[i:j]
if '.bInterval = 4,' not in block:
    raise SystemExit('ERROR: .bInterval = 4 not found in hs_epin_desc')
newblock = block.replace('.bInterval = 4,', '.bInterval = 1,\t' + MARK, 1)
s = s[:i] + newblock + s[j:]
open(path, 'w', encoding='utf-8', newline='').write(s)
print('OK: hs_epin_desc bInterval 4 -> 1')
