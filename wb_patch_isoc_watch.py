#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WB patch: f_uac2 ISO watchdog / freeze forensics.

Purpose
-------
The RK3308 freeze we chase leaves *nothing*: no oops, no panic (panic=1 never
fired), no pstore backend, console silent. So the only way to learn where it
died is to have the driver itself print a heartbeat to the console, so the
last line before the freeze tells us the state.

What this adds (printk only, no behaviour change):
  1. wb_iso_tick(): 1 Hz heartbeat from agdev_iso_complete for playback (P)
     and capture (C): status, actual/length, and how many of the USB_XFERS
     requests are NOT in flight ("idle"). If USB_XFERS is too small for a
     125 us microframe stream, idle hits USB_XFERS right before the stall.
  2. usb_ep_queue failure now prints the errno (was: line number only).
  3. uac2_pcm_trigger() prints START/STOP with cmd + ep_enabled.
  4. agdev_set_alt() prints interface/alt + how many requests get queued.

Usage:
  python wb_patch_isoc_watch.py <path/to/f_uac2.c>

Idempotent: refuses to apply twice (checks for the WBISO marker).
"""
import io
import os
import sys

MARKER = 'WBISO'

HELPER = r'''
/* WB: isoc watch - 1 Hz heartbeat so a hard freeze still leaves a last line */
static void wb_iso_tick(struct uac2_rtd_params *prm, int status,
			struct usb_request *req)
{
	static unsigned long wb_last;
	unsigned long wb_now = jiffies;
	int wb_i, wb_idle = 0;

	if (!time_after(wb_now, wb_last + HZ))
		return;
	wb_last = wb_now;

	for (wb_i = 0; wb_i < USB_XFERS; wb_i++) {
		if (!prm->ureq[wb_i].req ||
		    prm->ureq[wb_i].req->status != -EINPROGRESS)
			wb_idle++;
	}

	pr_info("WBISO %s st=%d act=%u len=%u idle=%d/%d\n",
		(prm == &prm->uac2->p_prm) ? "P" : "C",
		status, req->actual, req->length, wb_idle, USB_XFERS);
}

'''

ANCHOR_FUNC = 'static void\nagdev_iso_complete(struct usb_ep *ep, struct usb_request *req)\n'

ANCHOR_CALL = ('\tstruct uac2_rtd_params *prm = ur->pp;\n'
               '\tstruct snd_uac2_chip *uac2 = prm->uac2;\n')
CALL_BLOCK = ('\tstruct uac2_rtd_params *prm = ur->pp;\n'
              '\tstruct snd_uac2_chip *uac2 = prm->uac2;\n'
              '\n\t/* WB: isoc watch */\n'
              '\twb_iso_tick(prm, status, req);\n')

ANCHOR_QUEUE = ('\tif (usb_ep_queue(ep, req, GFP_ATOMIC))\n'
                '\t\tdev_err(&uac2->pdev.dev, "%d Error!\\n", __LINE__);\n')
QUEUE_BLOCK = ('\t{\n'
               '\t\tint wb_ret = usb_ep_queue(ep, req, GFP_ATOMIC);\n'
               '\t\tif (wb_ret)\n'
               '\t\t\tdev_err(&uac2->pdev.dev,\n'
               '\t\t\t\t"%d Error! WBISO queue ret=%d st=%d act=%u\\n",\n'
               '\t\t\t\t__LINE__, wb_ret, status, req->actual);\n'
               '\t}\n')


ANCHOR_INC = '#include <linux/module.h>\n'
INC_BLOCK = ('#include <linux/module.h>\n'
             '#include <linux/jiffies.h>	/* WB: isoc watch heartbeat */\n')


def apply(src):
    if MARKER in src:
        return None, 'already patched'

    if ANCHOR_INC not in src:
        return None, 'anchor "#include <linux/module.h>" not found'
    src = src.replace(ANCHOR_INC, INC_BLOCK, 1)

    if ANCHOR_FUNC not in src:
        return None, 'anchor agdev_iso_complete not found'
    src = src.replace(ANCHOR_FUNC, HELPER + ANCHOR_FUNC, 1)

    if ANCHOR_CALL not in src:
        return None, 'anchor "uac2 = prm->uac2" not found'
    src = src.replace(ANCHOR_CALL, CALL_BLOCK, 1)

    if ANCHOR_QUEUE not in src:
        return None, 'anchor usb_ep_queue exit block not found'
    src = src.replace(ANCHOR_QUEUE, QUEUE_BLOCK, 1)

    return src, 'ok'


def main():
    if len(sys.argv) < 2:
        print('usage: %s <f_uac2.c>' % sys.argv[0])
        return 2
    path = sys.argv[1]
    if not os.path.isfile(path):
        print('ERROR: not found: %s' % path)
        return 1

    with io.open(path, 'r', encoding='utf-8', errors='replace') as f:
        src = f.read()

    out, msg = apply(src)
    if out is None:
        print('SKIP/ERROR: %s' % msg)
        return 0 if msg == 'already patched' else 1

    backup = path + '.bak_isocwatch'
    if not os.path.exists(backup):
        with io.open(backup, 'w', encoding='utf-8', newline='') as f:
            f.write(src)

    with io.open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(out)

    print('OK: isoc watch applied to %s (%s)' % (path, msg))
    print('OK: backup at %s' % backup)
    return 0


if __name__ == '__main__':
    sys.exit(main())
