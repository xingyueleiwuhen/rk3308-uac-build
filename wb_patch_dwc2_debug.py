#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
给 dwc2 gadget 驱动加诊断日志：端点使能/禁用/停止时的 mps、mc、FIFO 分配。
只加 dev_info，不改逻辑，用于定位 UAC2 IN 端点传输异常。

用法: python wb_patch_dwc2_debug.py <drivers/usb/dwc2/gadget.c>
"""
import sys


def once(s, old, new, tag):
    n = s.count(old)
    assert n == 1, '%s: expect 1 hit, got %d' % (tag, n)
    return s.replace(old, new, 1)


def after(s, anchor, old, new, tag):
    """在 anchor 之后找到第一处 old 并替换（用于避开空白差异）"""
    assert s.count(anchor) == 1, '%s: anchor count %d' % (tag, s.count(anchor))
    i = s.index(anchor) + len(anchor)
    j = s.find(old, i)
    assert j != -1, '%s: target not found after anchor' % tag
    return s[:j] + new + s[j + len(old):]


def patch(s):
    assert 'WB: ep_enable' not in s, 'source already patched'

    # 1) ep_enable 入口：dev_dbg -> dev_info（WB 前缀便于 dmesg 过滤）
    s = once(
        s,
        '\tdev_dbg(hsotg->dev,\n'
        '\t\t"%s: ep %s: a 0x%02x, attr 0x%02x, mps 0x%04x, intr %d\\n",\n'
        '\t\t__func__, ep->name, desc->bEndpointAddress, desc->bmAttributes,\n'
        '\t\tdesc->wMaxPacketSize, desc->bInterval);\n',
        '\tdev_info(hsotg->dev,\n'
        '\t\t"WB: ep_enable %s addr=0x%02x attr=0x%02x mps=%u intr=%d\\n",\n'
        '\t\tep->name, desc->bEndpointAddress, desc->bmAttributes,\n'
        '\t\tdesc->wMaxPacketSize, desc->bInterval);\n',
        'ep_enable log',
    )

    # 2) FIFO 分配结果上报
    s = once(
        s,
        'hs_ep->fifo_size = fifo_size;',
        'hs_ep->fifo_size = fifo_size;\n'
        '\t\tdev_info(hsotg->dev,\n'
        '\t\t\t "WB: fifo %s mps=%u mc=%u need=%u -> idx=%u size=%u\\n",\n'
        '\t\t\t ep->name, mps, hs_ep->mc, size, fifo_index, fifo_size);',
        'fifo assign log',
    )

    # 3) ep_disable 入口：dev_dbg -> dev_info，并打印 ep 名
    s = once(
        s,
        '\tdev_dbg(hsotg->dev, "%s(ep %p)\\n", __func__, ep);\n',
        '\tdev_info(hsotg->dev,\n'
        '\t\t"WB: ep_disable %s idx=%d dir_in=%d fifo=%d\\n",\n'
        '\t\tep->name, hs_ep->index, dir_in, hs_ep->fifo_index);\n',
        'ep_disable log',
    )

    # 4) ep_stop_xfr 的 flush 超时打印 ep 与 fifo 索引
    s = once(
        s,
        '"%s: timeout flushing fifos\\n"',
        '"WB: %s timeout flushing fifos ep=%s idx=%d fifo=%d\\n"',
        'flush timeout fmt',
    )
    s = after(
        s,
        '"WB: %s timeout flushing fifos ep=%s idx=%d fifo=%d\\n"',
        '__func__);',
        '__func__, hs_ep->name, hs_ep->index, hs_ep->fifo_index);',
        'flush timeout args',
    )

    return s


if __name__ == '__main__':
    p = sys.argv[1]
    src = open(p, encoding='utf-8', newline='').read().replace('\r\n', '\n')
    out = patch(src)
    open(p, 'w', encoding='utf-8', newline='').write(out)
    print('PATCH DWC2 DEBUG OK  %d -> %d bytes' % (len(src), len(out)))
    print('  WB tags: %d' % out.count('WB:'))
    assert out.count('{') - out.count('}') == 0, 'brace imbalance'
