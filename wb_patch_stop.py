# -*- coding: utf-8 -*-
"""
WB: 修「停止后再播放必然失败」。

现象（IPBox 侧）：第二次 aplay 报
    cannot get freq (v2/v3): err -110
    usb_set_interface failed (-110)
设备侧无任何报错。

推断：alt=0 时 free_ep() 走 usb_ep_disable() -> dwc2 stop_xfr 会 flush FIFO，
一旦超时控制器状态机被拖死，ep0 不再响应任何控制请求（主机侧表现为 -110）。
本补丁改为「停流只 dequeue，不 disable」，并在下一次 alt=1 时复用已使能端点。

标注：这是基于推断的修法，必须实测定论。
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

# 1) 新增 wb_stop_xfers：只 dequeue + free request，保留端点使能
s = once(
    s,
    '\tif (usb_ep_disable(ep))\n'
    '\t\tdev_err(&uac2->pdev.dev,\n'
    '\t\t\t"%s:%d Error!\\n", __func__, __LINE__);\n'
    '}\n',
    '\tif (usb_ep_disable(ep))\n'
    '\t\tdev_err(&uac2->pdev.dev,\n'
    '\t\t\t"%s:%d Error!\\n", __func__, __LINE__);\n'
    '}\n'
    '\n'
    '/* WB: 停止数据流但不 disable 端点。\n'
    ' * dwc2 在 disable 时会 flush FIFO，超时会把 ep0 拖死，\n'
    ' * 导致主机后续 SET_INTERFACE / GET_CUR 全部 -110。\n'
    ' */\n'
    'static void\n'
    'wb_stop_xfers(struct uac2_rtd_params *prm, struct usb_ep *ep)\n'
    '{\n'
    '\tint i;\n'
    '\n'
    '\tfor (i = 0; i < USB_XFERS; i++) {\n'
    '\t\tif (prm->ureq[i].req) {\n'
    '\t\t\tusb_ep_dequeue(ep, prm->ureq[i].req);\n'
    '\t\t\tusb_ep_free_request(ep, prm->ureq[i].req);\n'
    '\t\t\tprm->ureq[i].req = NULL;\n'
    '\t\t}\n'
    '\t}\n'
    '}\n',
    'wb_stop_xfers',
)

# 2) alt=0：不再 free_ep / free_ep_fback
s = once(
    s,
    '\tif (alt == 0) {\n'
    '\t\tfree_ep_fback(agdev, prm);\n'
    '\t\tfree_ep(prm, ep);\n'
    '\t\treturn 0;\n'
    '\t}\n',
    '\tif (alt == 0) {\n'
    '\t\t/* WB: 只停队列，保留端点使能，避免 dwc2 flush 超时拖死 ep0 */\n'
    '\t\tdev_info(dev, "WB: alt0 stop %s (no disable)\\n", ep->name);\n'
    '\t\twb_stop_xfers(prm, ep);\n'
    '\t\tif (ep == agdev->out_ep)\n'
    '\t\t\tfree_ep_fback(agdev, prm);\n'
    '\t\treturn 0;\n'
    '\t}\n',
    'alt0',
)

# 3) alt=1：enable 幂等
s = once(
    s,
    '\tprm->ep_enabled = true;\n'
    '\tif (usb_ep_enable(ep)) {\n'
    '\t\tdev_err(dev, "%s:%d ep enable failed (ep=%s maxpacket=%d)\\n",\n'
    '\t\t\t__func__, __LINE__, ep->name, ep->maxpacket);\n'
    '\t\tprm->ep_enabled = false;\n'
    '\t\treturn -ENODEV;\n'
    '\t}\n',
    '\tif (!prm->ep_enabled) {\n'
    '\t\tif (usb_ep_enable(ep)) {\n'
    '\t\t\tdev_err(dev, "%s:%d ep enable failed (ep=%s maxpacket=%d)\\n",\n'
    '\t\t\t\t__func__, __LINE__, ep->name, ep->maxpacket);\n'
    '\t\t\treturn -ENODEV;\n'
    '\t\t}\n'
    '\t\tprm->ep_enabled = true;\n'
    '\t\tdev_info(dev, "WB: ep_on %s\\n", ep->name);\n'
    '\t} else {\n'
    '\t\tdev_info(dev, "WB: ep_reuse %s\\n", ep->name);\n'
    '\t}\n',
    'enable idempotent',
)

save(P, s)
print('WB STOPFIX PATCH OK bytes=%d' % len(s))
print('checks: wb_stop_xfers=%d, alt0_no_disable=%d, ep_reuse=%d'
      % (s.count('wb_stop_xfers'), s.count('WB: alt0 stop'), s.count('WB: ep_reuse')))
print('braces balance =', s.count('{') - s.count('}'))
