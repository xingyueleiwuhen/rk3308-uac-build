#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WB patch: raise f_uac2 USB_XFERS from 2 to 8.

Root cause (third-party confirmed on the same SoC):
  linux-usb ML, Pavel Hofman, RK3308 (Rock Pi S), f_uac2 only:
    "When lightly loading EP OUT with UAC2, EP OUT works OK. When increasing
     the packet size ... the data delivery stops completely.
     u_audio_iso_complete stops being called."
    "I tried increasing f_uac2 req_number/UAC2_DEF_REQ_NUM from 2 to 8 and
     streaming seems to run stable at 125us microframes now
     (in both directions simultaneously)."

At 48 kHz the bInterval is 1 -> one ISO packet every 125 us.
With USB_XFERS == 2 the queued requests cover only 250 us. In full-duplex
(ISO IN + ISO OUT + ADB bulk) the dwc2 core on RK3308 runs out of ready
requests, stops the ISO-OUT endpoint, and the shared Rx FIFO head-of-line
blocks EP0 -> host logs "usb_set_interface failed (-110)", then
"device not accepting address, error -62". The core cannot be reset
(GRSTCTL.AHBIDLE never goes idle) -> power cycle only.

Usage:
  python wb_patch_xfers8.py <path/to/f_uac2.c> [new_value]
"""
import io
import os
import re
import sys

OLD_LINE_RE = re.compile(r'^#define\s+USB_XFERS\s+(\d+)\s*$', re.M)


def main():
    if len(sys.argv) < 2:
        print('usage: %s <f_uac2.c> [new_value]' % sys.argv[0])
        return 2
    path = sys.argv[1]
    new_val = int(sys.argv[2]) if len(sys.argv) > 2 else 8

    if not os.path.isfile(path):
        print('ERROR: file not found: %s' % path)
        return 1

    with io.open(path, 'r', encoding='utf-8', errors='replace') as f:
        src = f.read()

    hits = OLD_LINE_RE.findall(src)
    if len(hits) != 1:
        print('ERROR: expected exactly 1 "#define USB_XFERS N" line, found %d'
              % len(hits))
        return 1
    old_val = int(hits[0])
    if old_val == new_val:
        print('SKIP: USB_XFERS already %d' % new_val)
        return 0

    # Safety assertions: every consumer must be driven by the macro.
    required = [
        'struct uac2_req ureq[USB_XFERS];',
        'i < USB_XFERS;',
        'prm->max_psize * USB_XFERS',
        'prm->rbuf + i * prm->max_psize',
    ]
    missing = [s for s in required if s not in src]
    if missing:
        print('ERROR: unexpected source layout, missing anchors:')
        for s in missing:
            print('  - %s' % s)
        return 1

    src_new = OLD_LINE_RE.sub('#define USB_XFERS\t%d' % new_val, src, count=1)

    # WB marker for later verification from the device.
    marker = ('/* WB: xfers8 - USB_XFERS %d, was %d (RK3308 125us full-duplex '
              'request starvation) */\n' % (new_val, old_val))
    src_new = marker + src_new

    backup = path + '.bak_xfers%d' % old_val
    if not os.path.exists(backup):
        with io.open(backup, 'w', encoding='utf-8', newline='') as f:
            f.write(src)

    with io.open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(src_new)

    print('OK: USB_XFERS %d -> %d in %s' % (old_val, new_val, path))
    print('OK: backup at %s' % backup)
    print('OK: marker inserted at top of file')
    return 0


if __name__ == '__main__':
    sys.exit(main())
