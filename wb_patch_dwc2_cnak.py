#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
给 dwc2 gadget 驱动 ep_enable 追加 CNAK：
在非控制端点使能时清除 NAK，使端点立即可收发数据。
不加 CNAK 时，dwc2 重新 enable 后端点保持 NAK，主机 OUT/IN 事务
失败并上报 -ENODEV，表现为 aplay underrun / prepare -EIO。

用法: python wb_patch_dwc2_cnak.py <drivers/usb/dwc2/gadget.c>
"""
import sys


def once(s, old, new, tag):
    n = s.count(old)
    assert n == 1, '%s: expect 1 hit, got %d' % (tag, n)
    return s.replace(old, new, 1)


def patch(s):
    assert 'WB: clear NAK on enable' not in s, 'source already patched'

    s = once(
        s,
        '\t/* for non control endpoints, set PID to D0 */\n'
        '\tif (index && !hs_ep->isochronous)\n'
        '\t\tepctrl |= DXEPCTL_SETD0PID;\n'
        '\n'
        '\tdev_dbg(hsotg->dev, "%s: write DxEPCTL=0x%08x\\n",\n',
        '\t/* for non control endpoints, set PID to D0 */\n'
        '\tif (index && !hs_ep->isochronous)\n'
        '\t\tepctrl |= DXEPCTL_SETD0PID;\n'
        '\n'
        '\t/* WB: clear NAK on enable so endpoint accepts data immediately. */\n'
        '\t/* Without this, dwc2 keeps NAK after re-enable and host OUT/IN */\n'
        '\t/* transactions fail (-ENODEV) -> aplay underrun / prepare -EIO. */\n'
        '\tepctrl |= DXEPCTL_CNAK;\n'
        '\n'
        '\tdev_dbg(hsotg->dev, "%s: write DxEPCTL=0x%08x\\n",\n',
        'dwc2 ep_enable add CNAK',
    )

    return s


if __name__ == '__main__':
    p = sys.argv[1]
    src = open(p, encoding='utf-8', newline='').read().replace('\r\n', '\n')
    out = patch(src)
    open(p, 'w', encoding='utf-8', newline='').write(out)
    print('PATCH DWC2 CNAK OK  %d -> %d bytes' % (len(src), len(out)))
    assert out.count('{') - out.count('}') == 0, 'brace imbalance'
