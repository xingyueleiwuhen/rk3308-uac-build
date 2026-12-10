#!/usr/bin/env python3
# wb_patch_rk3308_nak.py
# Rockchip RK3308 dwc2 gadget fix: disable NAK interrupt after first ISO-IN token
# when GHWCFG2 MULTI_PROC_INT is not supported.
# Reference: Rockchip commit 15b317ff84dc09faa47995b1d973d96a6172fa4c
# "usb: dwc2: gadget: Disable nak interrupt when get first isoc in token"
#
# Root cause: RK3308 dwc2 does NOT support OTG_MULTI_PROC_INTRPT (GHWCFG2 bit20=0),
# so all device endpoints share one NAK mask/interrupt. dwc2_gadget_handle_nak()
# enables DIEPMSK_NAKMSK on ISO-IN enable but never clears it after the first
# token arrives. With ISO-IN + ISO-OUT + ADB bulk coexisting (dual-direction
# selftest), the shared NAK interrupt storms, EP0 cannot complete SET_INTERFACE,
# host times out with -110, ADB goes offline and the device re-enumerates.
import sys


def patch(path):
    with open(path, 'r', encoding='utf-8') as f:
        src = f.read()

    if 'WB: RK3308 nak-disable' in src:
        print('already patched')
        return True

    # 1. Add macro definition after #include "hw.h"
    marker = '#include "hw.h"\n'
    if marker not in src:
        print('ERROR: cannot find #include "hw.h" marker')
        return False
    if 'GHWCFG2_MULTI_PROC_INT' not in src:
        src = src.replace(
            marker,
            marker +
            '\n/* WB: RK3308 - GHWCFG2 MULTI_PROC_INT not supported on this SoC */\n'
            '#define GHWCFG2_MULTI_PROC_INT BIT(20)\n'
        )
        print('added GHWCFG2_MULTI_PROC_INT macro')
    else:
        print('macro already present')

    # 2. Patch dwc2_gadget_handle_nak: disable NAKMSK after first ISO-IN token
    old = '''		dwc2_hsotg_complete_request(hsotg, hs_ep,
					    get_ep_head(hs_ep), 0);
	}

	dwc2_gadget_incr_frame_num(hs_ep);
}'''

    new = '''		dwc2_hsotg_complete_request(hsotg, hs_ep,
					    get_ep_head(hs_ep), 0);
	}

	dwc2_gadget_incr_frame_num(hs_ep);

	/* WB: RK3308 nak-disable - after we have got the first isoc-in token,
	 * disable the NAK interrupt to avoid an interrupt storm. RK3308 does not
	 * support OTG_MULTI_PROC_INTRPT, so all endpoints share one NAK mask and
	 * interrupt; keeping NAKMSK enabled lets other endpoints trigger it forever.
	 */
	if (hs_ep->target_frame != TARGET_FRAME_INITIAL &&
	    !(dwc2_readl(hsotg->regs + GHWCFG2) & GHWCFG2_MULTI_PROC_INT)) {
		u32 mask;
		mask = dwc2_readl(hsotg->regs + DIEPMSK);
		mask &= ~DIEPMSK_NAKMSK;
		dwc2_writel(mask, hsotg->regs + DIEPMSK);
	}
}'''

    if old not in src:
        print('ERROR: cannot find handle_nak end marker')
        return False

    src = src.replace(old, new, 1)
    print('patched dwc2_gadget_handle_nak')

    with open(path, 'w', encoding='utf-8') as f:
        f.write(src)

    print('patched successfully')
    return True


if __name__ == '__main__':
    if len(sys.argv) < 2:
        print('usage: wb_patch_rk3308_nak.py <dwc2_gadget.c>')
        sys.exit(1)
    ok = patch(sys.argv[1])
    sys.exit(0 if ok else 1)
