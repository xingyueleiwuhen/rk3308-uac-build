#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
为 Rockchip 4.4.143 的老版 f_uac2.c 移植 UAC2 隐式反馈（implicit feedback）端点。
参考主线 v6.1 u_audio.c + f_uac2.c 的实现，适配老版“ALSA 内嵌在 f_uac2.c”的结构。

用法： python wb_patch_feedback.py <f_uac2.c 路径>
所有锚点均带断言，命中数不为 1 即报错退出，绝不静默改错。
"""
import sys
import os

WB_DEBUG = os.environ.get('WB_DEBUG', '1') == '1'

FEEDBACK_HELPERS = r'''
/* ---------- WorkBuddy: UAC2 implicit feedback (ported from mainline u_audio.c) ---------- */

static void
uac2_set_fback_frequency(enum usb_device_speed speed,
			 struct usb_ep *out_ep,
			 unsigned long long freq,
			 void *buf)
{
	u32 ff = 0;
	const struct usb_endpoint_descriptor *ep_desc;

	/*
	 * Because the pitch base is 1000000, the final divider here
	 * will be 1000 * 1000000 = 1953125 << 9
	 *
	 * Instead of dealing with big numbers lets fold this 9 left shift
	 */
	if (speed == USB_SPEED_FULL) {
		/*
		 * Full-speed feedback endpoints report frequency
		 * in samples/frame
		 * Format is encoded in Q10.10 left-justified in the 24 bits,
		 * so that it has a Q10.14 format.
		 */
		freq <<= 5;
	} else {
		/*
		 * High-speed feedback endpoints report frequency
		 * in samples/microframe.
		 * Format is encoded in Q12.13 fitted into four bytes so that
		 * the binary point is located between the second and the third
		 * byte fromat (that is Q16.16)
		 */
		ep_desc = out_ep->desc;
		freq <<= 4 + (ep_desc->bInterval - 1);
	}

	ff = DIV_ROUND_CLOSEST_ULL((freq * 1000000ULL), 1953125);

	*(__le32 *)buf = cpu_to_le32(ff);
}

static void
agdev_iso_fback_complete(struct usb_ep *ep, struct usb_request *req)
{
	struct uac2_rtd_params *prm = req->context;
	struct snd_uac2_chip *uac2 = prm->uac2;
	struct audio_dev *agdev = uac2_to_agdev(uac2);
	int status = req->status;

	/* i/f shutting down */
	if (!prm->fb_ep_enabled) {
		kfree(req->buf);
		usb_ep_free_request(ep, req);
		return;
	}

	if (req->status == -ESHUTDOWN)
		return;

	if (req->status == -ECONNRESET || req->status == -ECONNREFUSED)
		return;

	if (status)
		pr_debug("%s: iso_complete status(%d) %d/%d\n",
			__func__, status, req->actual, req->length);

	uac2_set_fback_frequency(agdev->gadget->speed, agdev->out_ep,
				 prm->srate, req->buf);

	if (usb_ep_queue(ep, req, GFP_ATOMIC))
		dev_err(&uac2->pdev.dev, "%d Error!\n", __LINE__);
}

static void
free_ep_fback(struct audio_dev *agdev, struct uac2_rtd_params *prm)
{
	struct usb_ep *ep = agdev->in_ep_fback;

	if (!prm->fb_ep_enabled || !ep)
		return;

	prm->fb_ep_enabled = false;

	if (prm->req_fback) {
		if (usb_ep_dequeue(ep, prm->req_fback)) {
			kfree(prm->req_fback->buf);
			usb_ep_free_request(ep, prm->req_fback);
		}
		prm->req_fback = NULL;
	}

	usb_ep_disable(ep);
}

'''

FBACK_DESC = r'''/* STD AS ISO IN Feedback Endpoint */
static struct usb_endpoint_descriptor fs_epin_fback_desc = {
	.bLength = USB_DT_ENDPOINT_SIZE,
	.bDescriptorType = USB_DT_ENDPOINT,

	.bEndpointAddress = USB_DIR_IN,
	.bmAttributes = USB_ENDPOINT_XFER_ISOC | USB_ENDPOINT_USAGE_FEEDBACK,
	.wMaxPacketSize = cpu_to_le16(3),
	.bInterval = 1,
};

static struct usb_endpoint_descriptor hs_epin_fback_desc = {
	.bLength = USB_DT_ENDPOINT_SIZE,
	.bDescriptorType = USB_DT_ENDPOINT,

	.bmAttributes = USB_ENDPOINT_XFER_ISOC | USB_ENDPOINT_USAGE_FEEDBACK,
	.wMaxPacketSize = cpu_to_le16(4),
	.bInterval = 4,
};

'''


def replace_once(s, old, new, tag):
    n = s.count(old)
    assert n == 1, '%s: expect 1 hit, got %d' % (tag, n)
    return s.replace(old, new, 1)


def patch(s):
    # 0) 前置校验：确认是未被改过同步类型的老版源码
    assert 'USB_ENDPOINT_SYNC_ADAPTIVE' not in s, 'source already patched (ADAPTIVE found)'
    assert 'fs_epin_fback_desc' not in s, 'source already has feedback ep'

    # 1) USB_ENDPOINT_USAGE_FEEDBACK 兜底宏（4.4 的 ch9.h 可能没有该定义）
    s = replace_once(
        s,
        '#define OVFLW_CTRL\t10\n',
        '#define OVFLW_CTRL\t10\n\n'
        '#ifndef USB_ENDPOINT_USAGE_FEEDBACK\n'
        '#define USB_ENDPOINT_USAGE_FEEDBACK\t0x10\n'
        '#endif\n',
        'usage-feedback macro',
    )

    # 2) uac2_rtd_params：反馈端点状态 + 采样率
    s = replace_once(
        s,
        '\tunsigned max_psize;\n\tstruct uac2_req ureq[USB_XFERS];\n\n\tspinlock_t lock;\n',
        '\tunsigned max_psize;\n\tstruct uac2_req ureq[USB_XFERS];\n\n'
        '\t/* implicit feedback endpoint state */\n'
        '\tbool fb_ep_enabled;\n'
        '\tstruct usb_request *req_fback;\n'
        '\tunsigned int srate;\n\n'
        '\tspinlock_t lock;\n',
        'rtd_params fields',
    )

    # 3) audio_dev：反馈端点 + gadget 指针
    s = replace_once(
        s,
        '\tstruct usb_ep *in_ep, *out_ep;\n\tstruct usb_function func;\n',
        '\tstruct usb_ep *in_ep, *out_ep, *in_ep_fback;\n'
        '\tstruct usb_gadget *gadget;\n'
        '\tstruct usb_function func;\n',
        'audio_dev fields',
    )

    # 4) 反馈实现（放在 agdev_iso_complete 之前，依赖 uac2_to_agdev 已定义）
    s = replace_once(
        s,
        'static void\nagdev_iso_complete(struct usb_ep *ep, struct usb_request *req)\n',
        FEEDBACK_HELPERS + 'static void\nagdev_iso_complete(struct usb_ep *ep, struct usb_request *req)\n',
        'feedback helpers',
    )

    # 5) 反馈端点描述符（插在 AS IN 接口描述符之前）
    s = replace_once(
        s,
        '/* Audio Streaming IN Interface - Alt0 */\n',
        FBACK_DESC + '/* Audio Streaming IN Interface - Alt0 */\n',
        'fback descriptors',
    )

    # 6) AS OUT Alt1 的 bNumEndpoints 1 -> 2（out + feedback）
    marker = 'static struct usb_interface_descriptor std_as_out_if1_desc = {'
    i = s.index(marker)
    j = s.index('};', i)
    blk = s[i:j]
    assert blk.count('.bNumEndpoints = 1,') == 1, 'as_out_if1 bNumEndpoints anchor not unique'
    s = s[:i] + blk.replace('.bNumEndpoints = 1,', '.bNumEndpoints = 2,', 1) + s[j:]

    # 7) 描述符数组加入 feedback 端点（FS / HS 各一处）
    s = replace_once(
        s,
        '\t(struct usb_descriptor_header *)&fs_epout_desc,\n'
        '\t(struct usb_descriptor_header *)&as_iso_out_desc,\n',
        '\t(struct usb_descriptor_header *)&fs_epout_desc,\n'
        '\t(struct usb_descriptor_header *)&as_iso_out_desc,\n'
        '\t(struct usb_descriptor_header *)&fs_epin_fback_desc,\n',
        'fs desc array',
    )
    s = replace_once(
        s,
        '\t(struct usb_descriptor_header *)&hs_epout_desc,\n'
        '\t(struct usb_descriptor_header *)&as_iso_out_desc,\n',
        '\t(struct usb_descriptor_header *)&hs_epout_desc,\n'
        '\t(struct usb_descriptor_header *)&as_iso_out_desc,\n'
        '\t(struct usb_descriptor_header *)&hs_epin_fback_desc,\n',
        'hs desc array',
    )

    # 8) bind：autoconfig 端点 —— 关键顺序：先音频 IN，再 feedback
    #    dwc2 的 g-tx-fifo-size=(256,128,128,64,32,16) 表示 EP3=512B、EP5=128B；
    #    音频 IN 每 ms 需 192B，必须占 EP3；feedback 只需 4B，放 EP5。
    s = replace_once(
        s,
        '\tagdev->in_ep = usb_ep_autoconfig(gadget, &fs_epin_desc);\n'
        '\tif (!agdev->in_ep) {\n'
        '\t\tdev_err(dev, "%s:%d Error!\\n", __func__, __LINE__);\n'
        '\t\treturn ret;\n'
        '\t}\n',
        '\tagdev->in_ep = usb_ep_autoconfig(gadget, &fs_epin_desc);\n'
        '\tif (!agdev->in_ep) {\n'
        '\t\tdev_err(dev, "%s:%d Error!\\n", __func__, __LINE__);\n'
        '\t\treturn ret;\n'
        '\t}\n\n'
        '\t/* feedback EP must be autoconfigured AFTER the audio IN ep, so that\n'
        '\t * the audio IN ep keeps the larger TX FIFO (EP3=512B, EP5=128B).\n'
        '\t */\n'
        '\tagdev->in_ep_fback = usb_ep_autoconfig(gadget, &fs_epin_fback_desc);\n'
        '\tif (!agdev->in_ep_fback) {\n'
        '\t\tdev_err(dev, "%s:%d Error!\\n", __func__, __LINE__);\n'
        '\t\treturn ret;\n'
        '\t}\n',
        'bind autoconfig fback after in_ep',
    )

    # 9) bind：HS 反馈端点地址回填 + 保存 gadget
    s = replace_once(
        s,
        '\ths_epout_desc.bEndpointAddress = fs_epout_desc.bEndpointAddress;\n'
        '\ths_epin_desc.bEndpointAddress = fs_epin_desc.bEndpointAddress;\n',
        '\ths_epout_desc.bEndpointAddress = fs_epout_desc.bEndpointAddress;\n'
        '\ths_epin_desc.bEndpointAddress = fs_epin_desc.bEndpointAddress;\n'
        '\ths_epin_fback_desc.bEndpointAddress =\n'
        '\t\t\t\t\tfs_epin_fback_desc.bEndpointAddress;\n\n'
        '\tagdev->gadget = gadget;\n',
        'bind hs fback addr',
    )

    # 10) set_alt alt==0 分支：释放反馈端点
    s = replace_once(
        s,
        '\tif (alt == 0) {\n\t\tfree_ep(prm, ep);\n\t\treturn 0;\n\t}\n',
        '\tif (alt == 0) {\n\t\tfree_ep_fback(agdev, prm);\n\t\tfree_ep(prm, ep);\n\t\treturn 0;\n\t}\n',
        'set_alt alt0 free',
    )

    # 11) set_alt alt==1 末尾：启动反馈端点（仅 AS OUT）
    FEEDBACK_START = r'''
	if (ep == agdev->out_ep && agdev->in_ep_fback && !prm->fb_ep_enabled) {
		struct usb_ep *epf = agdev->in_ep_fback;
		struct usb_request *reqf;
		unsigned int flen;

		config_ep_by_speed(gadget, fn, epf);
		prm->srate = agdev_to_uac2_opts(agdev)->c_srate;
		prm->fb_ep_enabled = true;
		if (usb_ep_enable(epf)) {
			dev_err(dev, "%s:%d fback ep enable failed\n",
				__func__, __LINE__);
			prm->fb_ep_enabled = false;
			return 0;
		}

		/* feedback payload is 3 bytes @FS / 4 bytes @HS, always write 4 */
		flen = max_t(unsigned int, epf->maxpacket, 4);
		reqf = usb_ep_alloc_request(epf, GFP_ATOMIC);
		if (!reqf) {
			prm->fb_ep_enabled = false;
			usb_ep_disable(epf);
			return -ENOMEM;
		}

		prm->req_fback = reqf;
		reqf->zero = 0;
		reqf->context = prm;
		reqf->length = epf->maxpacket;
		reqf->complete = agdev_iso_fback_complete;
		reqf->buf = kzalloc(flen, GFP_ATOMIC);
		if (!reqf->buf) {
			usb_ep_free_request(epf, reqf);
			prm->req_fback = NULL;
			prm->fb_ep_enabled = false;
			usb_ep_disable(epf);
			return -ENOMEM;
		}

		uac2_set_fback_frequency(gadget->speed, agdev->out_ep,
					 prm->srate, reqf->buf);

		if (usb_ep_queue(epf, reqf, GFP_ATOMIC))
			dev_err(dev, "%s:%d Error!\n", __func__, __LINE__);
	}

	return 0;
}
'''
    s = replace_once(
        s,
        '\t\tif (usb_ep_queue(ep, prm->ureq[i].req, GFP_ATOMIC))\n'
        '\t\t\tdev_err(dev, "%s:%d Error!\\n", __func__, __LINE__);\n'
        '\t}\n\n\treturn 0;\n}\n',
        '\t\tif (usb_ep_queue(ep, prm->ureq[i].req, GFP_ATOMIC))\n'
        '\t\t\tdev_err(dev, "%s:%d Error!\\n", __func__, __LINE__);\n'
        '\t}\n' + FEEDBACK_START,
        'set_alt feedback start',
    )

    # 12) afunc_disable：释放反馈端点
    s = replace_once(
        s,
        '\tfree_ep(&uac2->c_prm, agdev->out_ep);\n\tagdev->as_out_alt = 0;\n',
        '\tfree_ep_fback(agdev, &uac2->c_prm);\n'
        '\tfree_ep(&uac2->c_prm, agdev->out_ep);\n\tagdev->as_out_alt = 0;\n',
        'disable free fback',
    )

    # 13) 主音频端点 enable 失败要报错（老代码静默忽略返回值，掩盖 FIFO 不足）
    WB_OK_LOG = ('\tdev_info(dev, "WB: ep ok %s maxpacket=%d intf=%u alt=%u\\n",\n'
                 '\t\t ep->name, ep->maxpacket, intf, alt);\n') if WB_DEBUG else ''
    s = replace_once(
        s,
        '\tprm->ep_enabled = true;\n\tusb_ep_enable(ep);\n',
        '\tprm->ep_enabled = true;\n'
        '\tif (usb_ep_enable(ep)) {\n'
        '\t\tdev_err(dev, "%s:%d ep enable failed (ep=%s maxpacket=%d)\\n",\n'
        '\t\t\t__func__, __LINE__, ep->name, ep->maxpacket);\n'
        '\t\tprm->ep_enabled = false;\n'
        '\t\treturn -ENODEV;\n'
        '\t}\n'
        + WB_OK_LOG,
        'set_alt main ep enable check',
    )

    # 14) set_alt 入口打印接口/alt，便于对齐主机侧 SET_INTERFACE 时序
    if WB_DEBUG:
        s = replace_once(
            s,
            '\tstruct uac2_rtd_params *prm;\n\tint req_len, i;\n',
            '\tstruct uac2_rtd_params *prm;\n\tint req_len, i;\n\n'
            '\tdev_info(dev, "WB: set_alt intf=%u alt=%u (ac=%u out=%u in=%u)\\n",\n'
            '\t\t intf, alt, agdev->ac_intf, agdev->as_out_intf,\n'
            '\t\t agdev->as_in_intf);\n',
            'set_alt entry log',
        )

    return s


def main():
    path = sys.argv[1]
    src = open(path, encoding='utf-8', newline='').read().replace('\r\n', '\n')
    out = patch(src)
    open(path, 'w', encoding='utf-8', newline='').write(out)
    print('PATCH FEEDBACK OK  %s  %d bytes -> %d bytes' % (path, len(src), len(out)))
    print('  fs_epin_fback_desc   : %d' % out.count('fs_epin_fback_desc'))
    print('  fb_ep_enabled        : %d' % out.count('fb_ep_enabled'))
    print('  agdev_iso_fback_complete : %d' % out.count('agdev_iso_fback_complete'))


if __name__ == '__main__':
    main()
