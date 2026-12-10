# -*- coding: utf-8 -*-
"""
WB: 修「音频流启动/停止时内核 panic（use-after-free）」。

现象（RK3308 侧，console-ramoops 实证）：
    snd_uac2: set_alt intf=2 alt=1 -> ep_on ep1in -> ep ok ep1in
    Internal error: Oops - SP/PC alignment exception
    PC is at 0x3fffffffff
    LR is at usb_gadget_giveback_request+0x10
    Kernel panic - not syncing: Fatal exception in interrupt
    Rebooting in 1 seconds..

根因：
    wb_stop_xfers()（由 wb_patch_stop.py 引入）在 alt=0 时执行
    usb_ep_dequeue() + usb_ep_free_request()。dwc2 的 ep_dequeue 会同步
    调用 complete（status=-ECONNRESET）；而 agdev_iso_complete() 的
    exit 分支无条件 usb_ep_queue() 把请求重新挂回 dwc2 队列。随后
    wb_stop_xfers 立刻 free 掉该请求，dwc2 之后对该已释放内存再次
    giveback，req->complete 变成垃圾值 0x3fffffffff，触发 panic。

修法：
    在 agdev_iso_complete() 中，遇到 -ECONNRESET / -ECONNREFUSED
    （dequeue/复位）直接返回，绝不重新入队。free 之后 dwc2 队列不再
    持有该请求，use-after-free 消除。

注意：本补丁必须叠加在 wb_patch_stop.py 之后（两者共同构成完整修复）。
"""
import sys

P = sys.argv[1] if len(sys.argv) > 1 else 'f_uac2.c'


def load(p):
    return open(p, encoding='utf-8', newline='').read().replace('\r\n', '\n')


def save(p, s):
    open(p, 'w', encoding='utf-8', newline='').write(s)


def once(s, old, new, tag):
    n = s.count(old)
    if n != 1:
        raise SystemExit('ANCHOR FAIL [%s] count=%d' % (tag, n))
    return s.replace(old, new, 1)


s = load(P)

# agdev_iso_complete: 遇到 dequeue/reset 绝不重新入队
s = once(
    s,
    '\t/* i/f shutting down */\n'
    '\tif (!prm->ep_enabled || req->status == -ESHUTDOWN)\n'
    '\t\treturn;\n',
    '\t/* i/f shutting down */\n'
    '\tif (!prm->ep_enabled || req->status == -ESHUTDOWN)\n'
    '\t\treturn;\n'
    '\n'
    '\t/*\n'
    '\t * WB fix: wb_stop_xfers() dequeues and frees the request while\n'
    '\t * ep_enabled is still true. dwc2 ep_dequeue synchronously calls us\n'
    '\t * with status -ECONNRESET; if we re-queue here the request will be\n'
    '\t * freed by the caller and dwc2 later giveback()s it again, hitting\n'
    '\t * freed memory (complete == 0x3fffffffff) and panicking the kernel.\n'
    '\t * Never re-queue on dequeue/reset.\n'
    '\t */\n'
    '\tif (req->status == -ECONNRESET || req->status == -ECONNREFUSED)\n'
    '\t\treturn;\n',
    'iso_reset_no_requeue',
)

save(P, s)
print('WB ISO-RESET PATCH OK bytes=%d' % len(s))
print('checks: ECONNRESET_guard=%d, ECONNREFUSED=%d'
      % (s.count('req->status == -ECONNRESET'), s.count('req->status == -ECONNREFUSED')))
print('braces balance =', s.count('{') - s.count('}'))
