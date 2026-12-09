# -*- coding: utf-8 -*-
"""
WB: add UAC2 Feature Unit (master channel only) with volume + mute,
    and apply the digital gain on the gadget side so host controls really work.

Target: RK3308 4.4 f_uac2.c (ALSA embedded, no u_audio.c split)
"""
import sys

P = sys.argv[1] if len(sys.argv) > 1 else 'f_uac2.c'


def load(p):
    s = open(p, encoding='utf-8', newline='').read()
    return s.replace('\r\n', '\n')


def save(p, s):
    open(p, 'w', encoding='utf-8', newline='').write(s)


def once(s, old, new, tag):
    n = s.count(old)
    if n != 1:
        raise SystemExit('ANCHOR FAIL [%s] count=%d' % (tag, n))
    return s.replace(old, new, 1)


s = load(P)

# ---------------------------------------------------------------- gain table
vals = []
for i in range(61):
    vals.append(max(1, int(round(32768.0 * (10.0 ** (-i / 20.0))))))
lines = []
for i in range(0, 61, 10):
    lines.append('\t' + ', '.join(str(v) for v in vals[i:i + 10]) + ',')
tbl = '\n'.join(lines)

# ---------------------------------------------------------------- 1) macros
s = once(
    s,
    '#define OVFLW_CTRL\t10\n',
    '#define OVFLW_CTRL\t10\n'
    '\n'
    '/* WB: Feature Unit (UAC2 4.9.3) control selectors */\n'
    '#define FU_MUTE_CTRL\t0\n'
    '#define FU_VOL_CTRL\t2\n'
    '\n'
    '#define WB_FU_VOL_MIN\t(-15360)\t/* -60 dB, unit 1/256 dB */\n'
    '#define WB_FU_VOL_MAX\t0\t/* 0 dB */\n'
    '#define WB_FU_VOL_RES\t256\t/* 1 dB step */\n'
    '#define WB_FU_ATT_DB_MAX\t60\n',
    'ctrl selectors',
)

# ---------------------------------------------------------------- 2) unit IDs
s = once(
    s,
    '#define USB_IN_CLK_ID\t6\n',
    '#define USB_IN_CLK_ID\t6\n'
    '/* WB: two Feature Units */\n'
    '#define USB_OUT_FU_ID\t7\t/* host -> device (playback) */\n'
    '#define USB_IN_FU_ID\t8\t/* device -> host (capture) */\n',
    'fu ids',
)

# ---------------------------------------------------------------- 3) prm fields
# 用 spinlock 作为锚点，兼容 feedback 补丁已插入 fb_* 字段的情形
s = once(
    s,
    '\tspinlock_t lock;\n};\n',
    '\t/* WB: UAC2 Feature Unit state (master channel) */\n'
    '\tbool wb_fu_present;\n'
    '\tbool wb_mute;\n'
    '\ts16 wb_volume_min, wb_volume_max, wb_volume_res, wb_volume;\n'
    '\tunsigned int wb_ssize;\n'
    '\n'
    '\tspinlock_t lock;\n};\n',
    'prm fields',
)

# ---------------------------------------------------------------- 4) gain fn
gain_fn = (
    '/* WB: Q15 linear gain for 0 .. -60 dB attenuation (index = dB) */\n'
    'static const u16 wb_fu_gain_tbl[WB_FU_ATT_DB_MAX + 1] = {\n'
    + tbl + '\n'
    '};\n'
    '\n'
    'static void wb_apply_gain(void *buf, unsigned int len,\n'
    '\t\t\t  struct uac2_rtd_params *prm)\n'
    '{\n'
    '\ts16 *pcm = buf;\n'
    '\tunsigned int i, samples;\n'
    '\tint att_db;\n'
    '\tu16 coeff;\n'
    '\n'
    '\tif (!prm->wb_fu_present || !len)\n'
    '\t\treturn;\n'
    '\n'
    '\t/* only 16-bit samples are handled; other formats pass through */\n'
    '\tif (prm->wb_ssize != 2)\n'
    '\t\treturn;\n'
    '\n'
    '\tif (prm->wb_mute) {\n'
    '\t\tmemset(buf, 0, len);\n'
    '\t\treturn;\n'
    '\t}\n'
    '\n'
    '\tif (prm->wb_volume >= 0)\n'
    '\t\treturn;\n'
    '\n'
    '\tatt_db = (-prm->wb_volume + 255) / 256;\n'
    '\tif (att_db > WB_FU_ATT_DB_MAX)\n'
    '\t\tatt_db = WB_FU_ATT_DB_MAX;\n'
    '\n'
    '\tcoeff = wb_fu_gain_tbl[att_db];\n'
    '\tif (coeff >= 32768)\n'
    '\t\treturn;\n'
    '\n'
    '\tsamples = len >> 1;\n'
    '\tfor (i = 0; i < samples; i++)\n'
    '\t\tpcm[i] = (s16)(((int)pcm[i] * (int)coeff) >> 15);\n'
    '}\n'
    '\n'
)
s = once(
    s,
    'static void\nagdev_iso_complete(struct usb_ep *ep, struct usb_request *req)\n',
    gain_fn +
    'static void\nagdev_iso_complete(struct usb_ep *ep, struct usb_request *req)\n',
    'gain fn',
)

# ---------------------------------------------------------------- 5) FU descs
fu_descs = (
    '/* WB: Feature Unit descriptors, master channel only (10 bytes each) */\n'
    'struct wb_fu_desc {\n'
    '\t__u8 bLength;\n'
    '\t__u8 bDescriptorType;\n'
    '\t__u8 bDescriptorSubtype;\n'
    '\t__u8 bUnitID;\n'
    '\t__u8 bSourceID;\n'
    '\t__le32 bmaControls;\n'
    '\t__u8 iFeature;\n'
    '} __packed;\n'
    '\n'
    'static struct wb_fu_desc out_fu_desc = {\n'
    '\t.bLength = sizeof(struct wb_fu_desc),\n'
    '\t.bDescriptorType = USB_DT_CS_INTERFACE,\n'
    '\t.bDescriptorSubtype = UAC_FEATURE_UNIT,\n'
    '\t.bUnitID = USB_OUT_FU_ID,\n'
    '\t.bSourceID = USB_OUT_IT_ID,\n'
    '\t.bmaControls = 0,\n'
    '\t.iFeature = 0,\n'
    '};\n'
    '\n'
    'static struct wb_fu_desc in_fu_desc = {\n'
    '\t.bLength = sizeof(struct wb_fu_desc),\n'
    '\t.bDescriptorType = USB_DT_CS_INTERFACE,\n'
    '\t.bDescriptorSubtype = UAC_FEATURE_UNIT,\n'
    '\t.bUnitID = USB_IN_FU_ID,\n'
    '\t.bSourceID = IO_IN_IT_ID,\n'
    '\t.bmaControls = 0,\n'
    '\t.iFeature = 0,\n'
    '};\n'
    '\n'
)
s = once(
    s,
    '\t.bSourceID = USB_OUT_IT_ID,\n'
    '\t.bCSourceID = USB_OUT_CLK_ID,\n'
    '\t.bmControls = (CONTROL_RDWR << COPY_CTRL),\n'
    '};\n'
    '\n'
    'static struct uac2_ac_header_descriptor ac_hdr_desc = {\n',
    '\t.bSourceID = USB_OUT_IT_ID,\n'
    '\t.bCSourceID = USB_OUT_CLK_ID,\n'
    '\t.bmControls = (CONTROL_RDWR << COPY_CTRL),\n'
    '};\n'
    '\n'
    + fu_descs +
    'static struct uac2_ac_header_descriptor ac_hdr_desc = {\n',
    'fu descs',
)

# ---------------------------------------------------------------- 6) rewire topology
# 注意：必须带 bCSourceID 上下文，否则会命中 in_fu_desc 的 bSourceID
s = once(
    s,
    '\t.bSourceID = IO_IN_IT_ID,\n\t.bCSourceID = USB_IN_CLK_ID,\n',
    '\t.bSourceID = USB_IN_FU_ID,\n\t.bCSourceID = USB_IN_CLK_ID,\n',
    'rewire in',
)
s = once(
    s,
    '\t.bSourceID = USB_OUT_IT_ID,\n\t.bCSourceID = USB_OUT_CLK_ID,\n',
    '\t.bSourceID = USB_OUT_FU_ID,\n\t.bCSourceID = USB_OUT_CLK_ID,\n',
    'rewire out',
)

# ---------------------------------------------------------------- 7) total length
s = once(
    s,
    '\t\t\t + sizeof usb_out_it_desc + sizeof io_in_it_desc\n'
    '\t\t\t+ sizeof usb_in_ot_desc + sizeof io_out_ot_desc,\n',
    '\t\t\t + sizeof usb_out_it_desc + sizeof io_in_it_desc\n'
    '\t\t\t+ sizeof usb_in_ot_desc + sizeof io_out_ot_desc\n'
    '\t\t\t+ sizeof out_fu_desc + sizeof in_fu_desc,\n',
    'wTotalLength',
)

# ---------------------------------------------------------------- 8) descriptor arrays
old_arr = '\t(struct usb_descriptor_header *)&io_out_ot_desc,\n'
new_arr = ('\t(struct usb_descriptor_header *)&io_out_ot_desc,\n'
           '\t(struct usb_descriptor_header *)&out_fu_desc,\n'
           '\t(struct usb_descriptor_header *)&in_fu_desc,\n')
cnt = s.count(old_arr)
if cnt != 2:
    raise SystemExit('ANCHOR FAIL [desc arrays] count=%d' % cnt)
s = s.replace(old_arr, new_arr)

# ---------------------------------------------------------------- 9) lay2 range
s = once(
    s,
    'struct cntrl_range_lay3 {\n'
    '\t__u16\twNumSubRanges;\n'
    '\t__u32\tdMIN;\n'
    '\t__u32\tdMAX;\n'
    '\t__u32\tdRES;\n'
    '} __packed;\n',
    'struct cntrl_range_lay3 {\n'
    '\t__u16\twNumSubRanges;\n'
    '\t__u32\tdMIN;\n'
    '\t__u32\tdMAX;\n'
    '\t__u32\tdRES;\n'
    '} __packed;\n'
    '\n'
    '/* WB: UAC2 volume RANGE layout (1/256 dB units, 16-bit) */\n'
    'struct wb_cntrl_range_lay2 {\n'
    '\t__le16\twNumSubRanges;\n'
    '\t__le16\twMIN;\n'
    '\t__le16\twMAX;\n'
    '\t__le16\twRES;\n'
    '} __packed;\n',
    'lay2',
)

# ---------------------------------------------------------------- 10) GET CUR
s = once(
    s,
    '\tif (control_selector == UAC2_CS_CONTROL_SAM_FREQ) {\n'
    '\t\tstruct cntrl_cur_lay3 c;\n'
    '\t\tmemset(&c, 0, sizeof(struct cntrl_cur_lay3));\n',
    '\tif (entity_id == USB_OUT_FU_ID || entity_id == USB_IN_FU_ID) {\n'
    '\t\tstruct uac2_rtd_params *prm_fu;\n'
    '\t\tunsigned int is_pb;\n'
    '\n'
    '\t\tis_pb = (entity_id == USB_IN_FU_ID) ? 1 : 0;\n'
    '\t\tprm_fu = is_pb ? &uac2->p_prm : &uac2->c_prm;\n'
    '\n'
    '\t\tif (control_selector == UAC_FU_MUTE) {\n'
    '\t\t\t*(u8 *)req->buf = prm_fu->wb_mute ? 1 : 0;\n'
    '\t\t\tvalue = min_t(unsigned int, w_length, 1);\n'
    '\t\t} else if (control_selector == UAC_FU_VOLUME) {\n'
    '\t\t\t__le16 v = cpu_to_le16(prm_fu->wb_volume);\n'
    '\n'
    '\t\t\tvalue = min_t(unsigned int, w_length, sizeof(v));\n'
    '\t\t\tmemcpy(req->buf, &v, value);\n'
    '\t\t} else {\n'
    '\t\t\tdev_err(&uac2->pdev.dev,\n'
    '\t\t\t\t"%s:%d fu selector=%d TODO!\\n",\n'
    '\t\t\t\t__func__, __LINE__, control_selector);\n'
    '\t\t}\n'
    '\t} else if (control_selector == UAC2_CS_CONTROL_SAM_FREQ) {\n'
    '\t\tstruct cntrl_cur_lay3 c;\n'
    '\t\tmemset(&c, 0, sizeof(struct cntrl_cur_lay3));\n',
    'get cur fu',
)

# ---------------------------------------------------------------- 11) GET RANGE
s = once(
    s,
    '\tif (control_selector == UAC2_CS_CONTROL_SAM_FREQ) {\n'
    '\t\tif (entity_id == USB_IN_CLK_ID)\n'
    '\t\t\tr.dMIN = p_srate;\n',
    '\tif (entity_id == USB_OUT_FU_ID || entity_id == USB_IN_FU_ID) {\n'
    '\t\tif (control_selector == UAC_FU_VOLUME) {\n'
    '\t\t\tstruct wb_cntrl_range_lay2 r2;\n'
    '\n'
    '\t\t\tr2.wNumSubRanges = cpu_to_le16(1);\n'
    '\t\t\tr2.wMIN = cpu_to_le16(WB_FU_VOL_MIN);\n'
    '\t\t\tr2.wMAX = cpu_to_le16(WB_FU_VOL_MAX);\n'
    '\t\t\tr2.wRES = cpu_to_le16(WB_FU_VOL_RES);\n'
    '\n'
    '\t\t\tvalue = min_t(unsigned int, w_length, sizeof(r2));\n'
    '\t\t\tmemcpy(req->buf, &r2, value);\n'
    '\t\t} else {\n'
    '\t\t\tdev_err(&uac2->pdev.dev,\n'
    '\t\t\t\t"%s:%d fu selector=%d TODO!\\n",\n'
    '\t\t\t\t__func__, __LINE__, control_selector);\n'
    '\t\t}\n'
    '\t} else if (control_selector == UAC2_CS_CONTROL_SAM_FREQ) {\n'
    '\t\tif (entity_id == USB_IN_CLK_ID)\n'
    '\t\t\tr.dMIN = p_srate;\n',
    'get range fu',
)

# ---------------------------------------------------------------- 12) SET CUR
old_out = (
    'static int\n'
    'out_rq_cur(struct usb_function *fn, const struct usb_ctrlrequest *cr)\n'
    '{\n'
    '\tu16 w_length = le16_to_cpu(cr->wLength);\n'
    '\tu16 w_value = le16_to_cpu(cr->wValue);\n'
    '\tu8 control_selector = w_value >> 8;\n'
    '\n'
    '\tif (control_selector == UAC2_CS_CONTROL_SAM_FREQ)\n'
    '\t\treturn w_length;\n'
    '\n'
    '\treturn -EOPNOTSUPP;\n'
    '}\n'
)
new_out = (
    'static struct usb_ctrlrequest wb_fu_cr;\n'
    'static struct audio_dev *wb_fu_agdev;\n'
    '\n'
    'static void\n'
    'wb_fu_complete(struct usb_ep *ep, struct usb_request *req)\n'
    '{\n'
    '\tstruct usb_composite_dev *cdev = req->context;\n'
    '\tstruct audio_dev *agdev = wb_fu_agdev;\n'
    '\tstruct snd_uac2_chip *uac2;\n'
    '\tstruct uac2_rtd_params *prm;\n'
    '\tu16 w_index = le16_to_cpu(wb_fu_cr.wIndex);\n'
    '\tu16 w_value = le16_to_cpu(wb_fu_cr.wValue);\n'
    '\tu8 entity_id = (w_index >> 8) & 0xff;\n'
    '\tu8 sel = w_value >> 8;\n'
    '\tunsigned int is_pb;\n'
    '\n'
    '\tif (!agdev || !cdev)\n'
    '\t\treturn;\n'
    '\n'
    '\tif (req->status)\n'
    '\t\tgoto done;\n'
    '\n'
    '\tuac2 = &agdev->uac2;\n'
    '\tis_pb = (entity_id == USB_IN_FU_ID) ? 1 : 0;\n'
    '\tprm = is_pb ? &uac2->p_prm : &uac2->c_prm;\n'
    '\n'
    '\tif (sel == UAC_FU_MUTE) {\n'
    '\t\tprm->wb_mute = (*(u8 *)req->buf) ? true : false;\n'
    '\t\tdev_info(&cdev->gadget->dev, "WB: FU %s mute=%d\\n",\n'
    '\t\t\t is_pb ? "cap" : "play", prm->wb_mute);\n'
    '\t} else if (sel == UAC_FU_VOLUME) {\n'
    '\t\ts16 v = (s16)le16_to_cpu(*(__le16 *)req->buf);\n'
    '\n'
    '\t\tif (v < prm->wb_volume_min)\n'
    '\t\t\tv = prm->wb_volume_min;\n'
    '\t\tif (v > prm->wb_volume_max)\n'
    '\t\t\tv = prm->wb_volume_max;\n'
    '\t\tprm->wb_volume = v;\n'
    '\t\tdev_info(&cdev->gadget->dev,\n'
    '\t\t\t "WB: FU %s volume=%d (1/256 dB)\\n",\n'
    '\t\t\t is_pb ? "cap" : "play", v);\n'
    '\t}\n'
    '\n'
    'done:\n'
    '\tcdev->setup_pending = false;\n'
    '}\n'
    '\n'
    'static int\n'
    'out_rq_cur(struct usb_function *fn, const struct usb_ctrlrequest *cr)\n'
    '{\n'
    '\tstruct usb_request *req = fn->config->cdev->req;\n'
    '\tu16 w_length = le16_to_cpu(cr->wLength);\n'
    '\tu16 w_index = le16_to_cpu(cr->wIndex);\n'
    '\tu16 w_value = le16_to_cpu(cr->wValue);\n'
    '\tu8 entity_id = (w_index >> 8) & 0xff;\n'
    '\tu8 control_selector = w_value >> 8;\n'
    '\n'
    '\tif ((entity_id == USB_OUT_FU_ID || entity_id == USB_IN_FU_ID) &&\n'
    '\t    (control_selector == UAC_FU_MUTE ||\n'
    '\t     control_selector == UAC_FU_VOLUME)) {\n'
    '\t\twb_fu_cr = *cr;\n'
    '\t\twb_fu_agdev = func_to_agdev(fn);\n'
    '\t\treq->complete = wb_fu_complete;\n'
    '\t\treturn w_length;\n'
    '\t}\n'
    '\n'
    '\tif (control_selector == UAC2_CS_CONTROL_SAM_FREQ)\n'
    '\t\treturn w_length;\n'
    '\n'
    '\treturn -EOPNOTSUPP;\n'
    '}\n'
)
s = once(s, old_out, new_out, 'set cur fu')

# ---------------------------------------------------------------- 13) apply gain in data path
old_copy = (
    '\tif (substream->stream == SNDRV_PCM_STREAM_PLAYBACK) {\n'
    '\t\tif (unlikely(pending < req->actual)) {\n'
    '\t\t\tmemcpy(req->buf, prm->dma_area + hw_ptr, pending);\n'
    '\t\t\tmemcpy(req->buf + pending, prm->dma_area,\n'
    '\t\t\t       req->actual - pending);\n'
    '\t\t} else {\n'
    '\t\t\tmemcpy(req->buf, prm->dma_area + hw_ptr, req->actual);\n'
    '\t\t}\n'
    '\t} else {\n'
    '\t\tif (unlikely(pending < req->actual)) {\n'
    '\t\t\tmemcpy(prm->dma_area + hw_ptr, req->buf, pending);\n'
    '\t\t\tmemcpy(prm->dma_area, req->buf + pending,\n'
    '\t\t\t       req->actual - pending);\n'
    '\t\t} else {\n'
    '\t\t\tmemcpy(prm->dma_area + hw_ptr, req->buf, req->actual);\n'
    '\t\t}\n'
    '\t}\n'
)
new_copy = (
    '\tif (substream->stream == SNDRV_PCM_STREAM_PLAYBACK) {\n'
    '\t\tif (unlikely(pending < req->actual)) {\n'
    '\t\t\tmemcpy(req->buf, prm->dma_area + hw_ptr, pending);\n'
    '\t\t\tmemcpy(req->buf + pending, prm->dma_area,\n'
    '\t\t\t       req->actual - pending);\n'
    '\t\t} else {\n'
    '\t\t\tmemcpy(req->buf, prm->dma_area + hw_ptr, req->actual);\n'
    '\t\t}\n'
    '\t\t/* WB: device -> host stream, apply capture-side FU gain */\n'
    '\t\twb_apply_gain(req->buf, req->actual, prm);\n'
    '\t} else {\n'
    '\t\t/* WB: host -> device stream, apply playback-side FU gain */\n'
    '\t\twb_apply_gain(req->buf, req->actual, prm);\n'
    '\t\tif (unlikely(pending < req->actual)) {\n'
    '\t\t\tmemcpy(prm->dma_area + hw_ptr, req->buf, pending);\n'
    '\t\t\tmemcpy(prm->dma_area, req->buf + pending,\n'
    '\t\t\t       req->actual - pending);\n'
    '\t\t} else {\n'
    '\t\t\tmemcpy(prm->dma_area + hw_ptr, req->buf, req->actual);\n'
    '\t\t}\n'
    '\t}\n'
)
s = once(s, old_copy, new_copy, 'apply gain')

# ---------------------------------------------------------------- 14) bind init
s = once(
    s,
    '\tuac2->p_prm.uac2 = uac2;\n'
    '\tuac2->c_prm.uac2 = uac2;\n',
    '\tuac2->p_prm.uac2 = uac2;\n'
    '\tuac2->c_prm.uac2 = uac2;\n'
    '\n'
    '\t/* WB: Feature Unit master volume + mute on both directions */\n'
    '\tout_fu_desc.bmaControls = cpu_to_le32((CONTROL_RDWR << FU_MUTE_CTRL) |\n'
    '\t\t\t\t\t      (CONTROL_RDWR << FU_VOL_CTRL));\n'
    '\tin_fu_desc.bmaControls = out_fu_desc.bmaControls;\n'
    '\n'
    '\tuac2->p_prm.wb_fu_present = true;\n'
    '\tuac2->p_prm.wb_mute = false;\n'
    '\tuac2->p_prm.wb_volume_min = WB_FU_VOL_MIN;\n'
    '\tuac2->p_prm.wb_volume_max = WB_FU_VOL_MAX;\n'
    '\tuac2->p_prm.wb_volume_res = WB_FU_VOL_RES;\n'
    '\tuac2->p_prm.wb_volume = 0;\n'
    '\tuac2->p_prm.wb_ssize = uac2_opts->p_ssize;\n'
    '\n'
    '\tuac2->c_prm.wb_fu_present = true;\n'
    '\tuac2->c_prm.wb_mute = false;\n'
    '\tuac2->c_prm.wb_volume_min = WB_FU_VOL_MIN;\n'
    '\tuac2->c_prm.wb_volume_max = WB_FU_VOL_MAX;\n'
    '\tuac2->c_prm.wb_volume_res = WB_FU_VOL_RES;\n'
    '\tuac2->c_prm.wb_volume = 0;\n'
    '\tuac2->c_prm.wb_ssize = uac2_opts->c_ssize;\n',
    'bind init',
)

save(P, s)

print('WB FU PATCH OK bytes=%d lines=%d' % (len(s), s.count('\n')))
print('checks: FU descs=%d, gain fn=%d, wb_fu_complete=%d'
      % (s.count('wb_fu_desc'), s.count('wb_apply_gain'), s.count('wb_fu_complete')))
print('braces balance =', s.count('{') - s.count('}'))
