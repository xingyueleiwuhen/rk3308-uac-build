#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
在 dwc2_gadget.c（可已打 CNAK 补丁）上叠加诊断日志，定位 ep1 被谁 disable/kill。
只加 dev_info/dump_stack，不改控制流。

用法: python wb_patch_dwc2_dbg_ep1.py <drivers/usb/dwc2/gadget.c>
"""
import sys


def once(s, old, new, tag):
    n = s.count(old)
    assert n == 1, '%s: expect 1 hit, got %d' % (tag, n)
    return s.replace(old, new, 1)


def maybe_once(s, old, new, tag):
    n = s.count(old)
    if n == 0:
        print('SKIP (not found, maybe already patched): %s' % tag)
        return s
    assert n == 1, '%s: expect 1 hit, got %d' % (tag, n)
    return s.replace(old, new, 1)


def patch(s):
    assert 'WBDBG:' not in s, 'source already has WBDBG patch'

    # 0) ensure dump_stack available (linux/kernel.h usually present; add include guard)
    if '#include <linux/kernel.h>' not in s:
        s = once(s,
                 '#include <linux/io.h>\n',
                 '#include <linux/io.h>\n#include <linux/kernel.h>\n',
                 'add linux/kernel.h')

    # 1) ep_enable entry log (replace dev_dbg)
    s = maybe_once(
        s,
        '\tdev_dbg(hsotg->dev,\n'
        '\t\t"%s: ep %s: a 0x%02x, attr 0x%02x, mps 0x%04x, intr %d\\n",\n'
        '\t\t__func__, ep->name, desc->bEndpointAddress, desc->bmAttributes,\n'
        '\t\tdesc->wMaxPacketSize, desc->bInterval);\n',
        '\tdev_info(hsotg->dev,\n'
        '\t\t"WBDBG: ep_enable %s addr=0x%02x attr=0x%02x mps=%u intr=%d dir_in=%d idx=%d\\n",\n'
        '\t\tep->name, desc->bEndpointAddress, desc->bmAttributes,\n'
        '\t\tdesc->wMaxPacketSize, desc->bInterval, dir_in, index);\n',
        'ep_enable log',
    )

    # 2) FIFO assign log
    s = maybe_once(
        s,
        'hs_ep->fifo_size = fifo_size;',
        'hs_ep->fifo_size = fifo_size;\n'
        '\t\tdev_info(hsotg->dev,\n'
        '\t\t\t "WBDBG: fifo %s mps=%u mc=%u need=%u -> idx=%u size=%u\\n",\n'
        '\t\t\t ep->name, mps, hs_ep->mc, size, fifo_index, fifo_size);',
        'fifo assign log',
    )

    # 3) ep_disable entry: log + dump_stack for non-ep0
    s = once(
        s,
        '\tdev_dbg(hsotg->dev, "%s(ep %p)\\n", __func__, ep);\n',
        '\tdev_info(hsotg->dev,\n'
        '\t\t"WBDBG: ep_disable %s idx=%d dir_in=%d fifo=%d\\n",\n'
        '\t\tep->name, hs_ep->index, dir_in, hs_ep->fifo_index);\n'
        '\tif (hs_ep->index)\n'
        '\t\tdump_stack();\n',
        'ep_disable log+stack',
    )

    # 4) kill_all_requests: log when killing non-ep0 requests (this is the ESHUTDOWN source)
    s = once(
        s,
        'static void kill_all_requests(struct dwc2_hsotg *hsotg,\n'
        '\t\t\t      struct dwc2_hsotg_ep *ep,\n'
        '\t\t\t      int result)\n'
        '{\n'
        '\tstruct dwc2_hsotg_req *req, *treq;\n'
        '\tunsigned size;\n'
        '\n'
        '\tep->req = NULL;\n',
        'static void kill_all_requests(struct dwc2_hsotg *hsotg,\n'
        '\t\t\t      struct dwc2_hsotg_ep *ep,\n'
        '\t\t\t      int result)\n'
        '{\n'
        '\tstruct dwc2_hsotg_req *req, *treq;\n'
        '\tunsigned size;\n'
        '\n'
        '\tif (ep->index)\n'
        '\t\tdev_info(hsotg->dev,\n'
        '\t\t\t "WBDBG: kill_all_requests %s idx=%d dir_in=%d result=%d\\n",\n'
        '\t\t\t ep->name, ep->index, ep->dir_in, result);\n'
        '\tif (ep->index && result == -ESHUTDOWN)\n'
        '\t\tdump_stack();\n'
        '\n'
        '\tep->req = NULL;\n',
        'kill_all_requests log+stack',
    )

    # 5) ep_stop_xfr flush timeout include ep name
    s = maybe_once(
        s,
        '"%s: timeout flushing fifos\\n"',
        '"WBDBG: %s timeout flushing fifos ep=%s idx=%d fifo=%d\\n"',
        'flush timeout fmt',
    )
    # fix args for timeout if format was replaced
    if 'WBDBG: %s timeout flushing fifos ep=%s idx=%d fifo=%d' in s and \
       '__func__, hs_ep->name, hs_ep->index, hs_ep->fifo_index);' not in s:
        s = once(s,
                 '"WBDBG: %s timeout flushing fifos ep=%s idx=%d fifo=%d\\n",\n'
                 '\t\t\t\t\t__func__);',
                 '"WBDBG: %s timeout flushing fifos ep=%s idx=%d fifo=%d\\n",\n'
                 '\t\t\t\t\t__func__, hs_ep->name, hs_ep->index, hs_ep->fifo_index);',
                 'flush timeout args')

    # 6) handle_ep_disabled log
    s = maybe_once(
        s,
        '\tdev_dbg(hsotg->dev, "%s: EPDisbld\\n", __func__);\n',
        '\tdev_info(hsotg->dev, "WBDBG: EPDisbld %s idx=%d dir_in=%d\\n",\n'
        '\t\t __func__, hs_ep->name, idx, dir_in);\n',
        'EPDisbld log',
    )

    # 7) disconnect log
    s = maybe_once(
        s,
        'void dwc2_hsotg_disconnect(struct dwc2_hsotg *hsotg)\n'
        '{\n'
        '\tunsigned ep;\n'
        '\n'
        '\tif (!hsotg->connected)\n'
        '\t\treturn;\n',
        'void dwc2_hsotg_disconnect(struct dwc2_hsotg *hsotg)\n'
        '{\n'
        '\tunsigned ep;\n'
        '\n'
        '\tif (!hsotg->connected)\n'
        '\t\treturn;\n'
        '\n'
        '\tdev_info(hsotg->dev, "WBDBG: disconnect called\\n");\n'
        '\tdump_stack();\n',
        'disconnect log+stack',
    )

    return s


if __name__ == '__main__':
    p = sys.argv[1]
    src = open(p, encoding='utf-8', newline='').read().replace('\r\n', '\n')
    out = patch(src)
    open(p, 'w', encoding='utf-8', newline='').write(out)
    print('PATCH DWC2 DBG EP1 OK  %d -> %d bytes' % (len(src), len(out)))
    print('  WBDBG tags: %d' % out.count('WBDBG:'))
    assert out.count('{') - out.count('}') == 0, 'brace imbalance'
