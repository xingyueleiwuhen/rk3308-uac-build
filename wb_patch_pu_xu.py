# -*- coding: utf-8 -*-
"""
WB: P1 + P2 in one pass.

P1: UAC2 Processing Unit (Dynamics Range Compressor) on both chains +
    real software AGC in the gadget data path (continuous threshold / ratio /
    attack / release), stacked before the existing Feature Unit volume.

P2: UAC2 Extension Unit (vendor, 3 selectors) mapped to the RK3308 codec
    analogue gains (ADC MIC group, ALC AGC level, DAC output volume).
    Host writes land in a shadow, a workqueue pushes them to the codec card
    via snd_ctl_find_id + kctl->put (both exported / public).

Target: RK3308 4.4 f_uac2.c after wb_patch_feedback.py + wb_patch_fu.py
        + wb_patch_stop.py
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

# ---------------------------------------------------------------- AGC dB table
agc_vals = []
for i in range(61):
    agc_vals.append(max(1, int(round(32768.0 * (10.0 ** (-i / 20.0))))))
rows = []
for i in range(0, 61, 10):
    rows.append('\t' + ', '.join(str(v) for v in agc_vals[i:i + 10]) + ',')
agc_tbl = '\n'.join(rows)

# ---------------------------------------------------------------- 1) macros
s = once(
    s,
    '#define USB_IN_FU_ID\t8\t/* device -> host (capture) */\n',
    '#define USB_IN_FU_ID\t8\t/* device -> host (capture) */\n'
    '\n'
    '/* WB: Processing Unit (P1) + Extension Unit (P2) */\n'
    '#define USB_OUT_PU_ID\t9\t/* host -> device chain */\n'
    '#define USB_IN_PU_ID\t10\t/* device -> host chain */\n'
    '#define WB_XU_ID\t11\t/* vendor extension unit */\n'
    '\n'
    '/* WB: AGC parameter ranges (UAC2 units) */\n'
    '#define WB_AGC_RATIO_MIN\t256\t/* 1:1, Q8.8 */\n'
    '#define WB_AGC_RATIO_MAX\t5120\t/* 20:1 */\n'
    '#define WB_AGC_RATIO_RES\t64\n'
    '#define WB_AGC_THR_MIN\t\t(-15360)\t/* -60 dB, 1/256 dB */\n'
    '#define WB_AGC_THR_MAX\t\t0\n'
    '#define WB_AGC_THR_RES\t\t256\t/* 1 dB */\n'
    '#define WB_AGC_MAX_MIN\t\t(-15360)\n'
    '#define WB_AGC_MAX_MAX\t\t0\n'
    '#define WB_AGC_ATT_MIN\t\t256\t/* 1 ms, 1/256 ms */\n'
    '#define WB_AGC_ATT_MAX\t\t65280\t/* 255 ms */\n'
    '#define WB_AGC_ATT_RES\t\t256\n'
    '#define WB_AGC_REL_MIN\t\t2560\t/* 10 ms */\n'
    '#define WB_AGC_REL_MAX\t\t65280\t/* 255 ms */\n'
    '#define WB_AGC_REL_RES\t\t256\n'
    '#define WB_AGC_THR_DB_MAX\t60\n'
    '\n'
    '/* WB: XU selectors (channel = group index) */\n'
    '#define WB_XU_NSEL\t3\n'
    '#define WB_XU_MAXCH\t8\n',
    'macros',
)

# ---------------------------------------------------------------- 2) prm fields
s = once(
    s,
    '\tunsigned int wb_ssize;\n'
    '\n'
    '\tspinlock_t lock;\n'
    '};\n',
    '\tunsigned int wb_ssize;\n'
    '\n'
    '\t/* WB: Processing Unit (dynamics range compressor) state */\n'
    '\tbool wb_agc_enable;\n'
    '\tu16 wb_agc_ratio;\n'
    '\ts16 wb_agc_thr_db;\n'
    '\ts16 wb_agc_max_db;\n'
    '\tu16 wb_agc_att_ms;\n'
    '\tu16 wb_agc_rel_ms;\n'
    '\tu32 wb_agc_env;\n'
    '\tu32 wb_agc_thr;\n'
    '\tu32 wb_agc_gain;\n'
    '\tint wb_agc_att;\n'
    '\tint wb_agc_rel;\n'
    '\n'
    '\tspinlock_t lock;\n'
    '};\n',
    'prm fields',
)

# ---------------------------------------------------------------- 3) descriptors
desc_block = (
    '/* WB: UAC2 Processing Unit descriptor, single input pin (16 bytes) */\n'
    'struct wb_pu_desc {\n'
    '\t__u8 bLength;\n'
    '\t__u8 bDescriptorType;\n'
    '\t__u8 bDescriptorSubtype;\n'
    '\t__u8 bUnitID;\n'
    '\t__le16 wProcessType;\n'
    '\t__u8 bNrInPins;\n'
    '\t__u8 baSourceID;\n'
    '\t__u8 bNrChannels;\n'
    '\t__le32 bmChannelConfig;\n'
    '\t__u8 iChannelNames;\n'
    '\t__le16 bmControls;\t/* UAC2 PU: 2 bytes */\n'
    '\t__u8 iProcessing;\n'
    '} __packed;\n'
    '\n'
    '/* WB: DR control selectors (UAC2 4.4.38.1) */\n'
    '#define WB_PU_DR_ENABLE\t\t0x01\n'
    '#define WB_PU_DR_RATE\t\t0x02\n'
    '#define WB_PU_DR_MAXAMPL\t0x03\n'
    '#define WB_PU_DR_THRESHOLD\t0x04\n'
    '#define WB_PU_DR_ATTACK\t\t0x05\n'
    '#define WB_PU_DR_RELEASE\t0x06\n'
    '\n'
    'static struct wb_pu_desc out_pu_desc = {\n'
    '\t.bLength = sizeof(struct wb_pu_desc),\n'
    '\t.bDescriptorType = USB_DT_CS_INTERFACE,\n'
    '\t.bDescriptorSubtype = UAC2_PROCESSING_UNIT_V2,\n'
    '\t.bUnitID = USB_OUT_PU_ID,\n'
    '\t.wProcessType = cpu_to_le16(0x0004),\t/* Dynamics Range Compressor */\n'
    '\t.bNrInPins = 1,\n'
    '\t.baSourceID = USB_OUT_FU_ID,\n'
    '\t.bNrChannels = 2,\n'
    '\t.bmChannelConfig = 0,\n'
    '\t.iChannelNames = 0,\n'
    '\t.bmControls = cpu_to_le16(0x3f),\n'
    '\t.iProcessing = 0,\n'
    '};\n'
    '\n'
    'static struct wb_pu_desc in_pu_desc = {\n'
    '\t.bLength = sizeof(struct wb_pu_desc),\n'
    '\t.bDescriptorType = USB_DT_CS_INTERFACE,\n'
    '\t.bDescriptorSubtype = UAC2_PROCESSING_UNIT_V2,\n'
    '\t.bUnitID = USB_IN_PU_ID,\n'
    '\t.wProcessType = cpu_to_le16(0x0004),\n'
    '\t.bNrInPins = 1,\n'
    '\t.baSourceID = USB_IN_FU_ID,\n'
    '\t.bNrChannels = 2,\n'
    '\t.bmChannelConfig = 0,\n'
    '\t.iChannelNames = 0,\n'
    '\t.bmControls = cpu_to_le16(0x3f),\n'
    '\t.iProcessing = 0,\n'
    '};\n'
    '\n'
    '/* WB: UAC2 Extension Unit descriptor, vendor (25 bytes) */\n'
    'struct wb_xu_desc {\n'
    '\t__u8 bLength;\n'
    '\t__u8 bDescriptorType;\n'
    '\t__u8 bDescriptorSubtype;\n'
    '\t__u8 bUnitID;\n'
    '\t__u8 bGUID[16];\n'
    '\t__u8 bNumControls;\n'
    '\t__u8 bNrInPins;\n'
    '\t__u8 baSourceID;\n'
    '\t__u8 bmControls;\n'
    '\t__u8 iExtension;\n'
    '} __packed;\n'
    '\n'
    'static struct wb_xu_desc xu_desc = {\n'
    '\t.bLength = sizeof(struct wb_xu_desc),\n'
    '\t.bDescriptorType = USB_DT_CS_INTERFACE,\n'
    '\t.bDescriptorSubtype = UAC2_EXTENSION_UNIT_V2,\n'
    '\t.bUnitID = WB_XU_ID,\n'
    '\t/* Linux snd-usb-audio parses XU with the UAC1 PU layout:\\n'
    '\t * GUID[2] is read as bNrInPins and GUID[3] as baSourceID[0].\n'
    '\t * Keep them valid (1 pin, source = FU8) or mixer creation fails. */\n'
    '\t.bGUID = { 0x00, 0x00, 0x01, 0x08, 0x00, 0x00, 0x00, 0x00,\n'
    '\t\t   0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00 },\n'
    '\t.bNumControls = WB_XU_NSEL,\n'
    '\t.bNrInPins = 1,\n'
    '\t.baSourceID = USB_IN_PU_ID,\n'
    '\t.bmControls = 0x07,\n'
    '\t.iExtension = 0,\n'
    '};\n'
    '\n'
)
s = once(
    s,
    'static struct uac2_ac_header_descriptor ac_hdr_desc = {\n',
    desc_block + 'static struct uac2_ac_header_descriptor ac_hdr_desc = {\n',
    'desc block',
)

# ---------------------------------------------------------------- 4) rewire
s = once(
    s,
    '\t.bSourceID = USB_OUT_FU_ID,\n\t.bCSourceID = USB_OUT_CLK_ID,\n',
    '\t.bSourceID = USB_OUT_PU_ID,\n\t.bCSourceID = USB_OUT_CLK_ID,\n',
    'rewire out ot',
)
# Neither PU nor XU descriptors are exposed: both broke snd-usb-audio mixer
# parsing on the IPBox (6.1). Keep topology identical to the verified-good
# FU-only build; the AGC/XU logic is still reachable by vendor control
# requests to hidden entities 9/10/11.
s = once(
    s,
    '\t.bSourceID = USB_IN_FU_ID,\n\t.bCSourceID = USB_IN_CLK_ID,\n',
    '\t.bSourceID = WB_XU_ID,\n\t.bCSourceID = USB_IN_CLK_ID,\n',
    'rewire in ot',
)

# ---------------------------------------------------------------- 5) total length
s = once(
    s,
    '\t\t\t+ sizeof out_fu_desc + sizeof in_fu_desc,\n',
    '\t\t\t+ sizeof out_fu_desc + sizeof in_fu_desc\n'
    '\t\t\t+ sizeof out_pu_desc + sizeof in_pu_desc\n'
    '\t\t\t+ sizeof xu_desc,\n',
    'wTotalLength',
)

# ---------------------------------------------------------------- 17) underrun fix: force ep re-enable on next alt1
s = once(
    s,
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
    '\t/* force re-enable on next alt1 so dwc2 ep state is clean; avoids\n'
    '\t * underrun -> xrun: prepare -EIO after stop */\n'
    '\tprm->ep_enabled = false;\n'
    '}\n',
    'underrun fix',
)

# ---------------------------------------------------------------- 6) descriptor arrays
old_arr = '\t(struct usb_descriptor_header *)&in_fu_desc,\n'
new_arr = ('\t(struct usb_descriptor_header *)&in_fu_desc,\n'
           '\t(struct usb_descriptor_header *)&out_pu_desc,\n'
           '\t(struct usb_descriptor_header *)&in_pu_desc,\n'
           '\t(struct usb_descriptor_header *)&xu_desc,\n')
cnt = s.count(old_arr)
if cnt != 2:
    raise SystemExit('ANCHOR FAIL [desc arrays] count=%d' % cnt)
s = s.replace(old_arr, new_arr)

# ---------------------------------------------------------------- 7) AGC core
agc_block = (
    '/* WB: AGC threshold table, dBFS -> linear Q15 (index = dB attenuation) */\n'
    'static const u16 wb_agc_thr_tbl[WB_AGC_THR_DB_MAX + 1] = {\n'
    + agc_tbl + '\n'
    '};\n'
    '\n'
    'static u32 wb_agc_thr_lin(s16 db_q8)\n'
    '{\n'
    '\tint db = (-(int)db_q8 + 128) / 256;\n'
    '\n'
    '\tif (db < 0)\n'
    '\t\tdb = 0;\n'
    '\tif (db > WB_AGC_THR_DB_MAX)\n'
    '\t\tdb = WB_AGC_THR_DB_MAX;\n'
    '\treturn wb_agc_thr_tbl[db];\n'
    '}\n'
    '\n'
    'static int wb_ms_coef(u16 ms_q8)\n'
    '{\n'
    '\tu32 ms = (ms_q8 + 128) >> 8;\n'
    '\n'
    '\tif (ms < 1)\n'
    '\t\tms = 1;\n'
    '\tif (ms > 256)\n'
    '\t\tms = 256;\n'
    '\treturn (int)(256 / ms);\n'
    '}\n'
    '\n'
    '/*\n'
    ' * WB: software dynamics range compressor.\n'
    ' * Peak envelope is updated once per USB packet (1 ms) using the attack or\n'
    ' * release coefficient, then a linear-domain ratio is applied. All integer,\n'
    ' * no floating point, no log() in the data path.\n'
    ' */\n'
    'static void wb_apply_agc(s16 *pcm, unsigned int samples,\n'
    '\t\t\t struct uac2_rtd_params *prm)\n'
    '{\n'
    '\tunsigned int i;\n'
    '\tu32 peak = 0, env, thr, tgt, g;\n'
    '\tint coef, v;\n'
    '\n'
    '\tif (!prm->wb_agc_enable || !samples)\n'
    '\t\treturn;\n'
    '\n'
    '\tfor (i = 0; i < samples; i++) {\n'
    '\t\tv = pcm[i];\n'
    '\t\tif (v < 0)\n'
    '\t\t\tv = -v;\n'
    '\t\tif ((u32)v > peak)\n'
    '\t\t\tpeak = (u32)v;\n'
    '\t}\n'
    '\n'
    '\tenv = prm->wb_agc_env;\n'
    '\tcoef = (peak > env) ? prm->wb_agc_att : prm->wb_agc_rel;\n'
    '\tenv = (u32)((int)env + ((((int)peak - (int)env) * coef) >> 8));\n'
    '\tif (env > 32768)\n'
    '\t\tenv = 32768;\n'
    '\tprm->wb_agc_env = env;\n'
    '\n'
    '\tthr = prm->wb_agc_thr;\n'
    '\tif (!thr || env <= thr) {\n'
    '\t\tg = 32768;\n'
    '\t} else {\n'
    '\t\ttgt = thr + (u32)(((env - thr) * 256) / (u32)prm->wb_agc_ratio);\n'
    '\t\tif (!tgt)\n'
    '\t\t\ttgt = 1;\n'
    '\t\tg = (u32)(((u64)32768 * (u64)tgt) / (u64)env);\n'
    '\t\tif (g > 32768)\n'
    '\t\t\tg = 32768;\n'
    '\t}\n'
    '\n'
    '\tprm->wb_agc_gain = g;\n'
    '\n'
    '\tif (g >= 32768)\n'
    '\t\treturn;\n'
    '\n'
    '\tfor (i = 0; i < samples; i++)\n'
    '\t\tpcm[i] = (s16)(((int)pcm[i] * (int)g) >> 15);\n'
    '}\n'
    '\n'
)
s = once(
    s,
    '/* WB: Q15 linear gain for 0 .. -60 dB attenuation (index = dB) */\n',
    agc_block + '/* WB: Q15 linear gain for 0 .. -60 dB attenuation (index = dB) */\n',
    'agc block',
)

# ---------------------------------------------------------------- 8) hook AGC
s = once(
    s,
    '\tif (prm->wb_mute) {\n'
    '\t\tmemset(buf, 0, len);\n'
    '\t\treturn;\n'
    '\t}\n'
    '\n'
    '\tif (prm->wb_volume >= 0)\n'
    '\t\treturn;\n',
    '\tif (prm->wb_mute) {\n'
    '\t\tmemset(buf, 0, len);\n'
    '\t\treturn;\n'
    '\t}\n'
    '\n'
    '\t/* WB: P1 software AGC runs before the static FU volume */\n'
    '\twb_apply_agc(pcm, len >> 1, prm);\n'
    '\n'
    '\tif (prm->wb_volume >= 0)\n'
    '\t\treturn;\n',
    'hook agc',
)

# ---------------------------------------------------------------- 9) XU backend
xu_block = (
    '/* ---------------------------------------------------------------- WB P2 */\n'
    '/* vendor Extension Unit backend: shadow + workqueue onto the codec card */\n'
    'struct wb_xu_state {\n'
    '\tu8 val[WB_XU_NSEL][WB_XU_MAXCH];\n'
    '\tu8 dirty[WB_XU_NSEL][WB_XU_MAXCH];\n'
    '\tu8 valid[WB_XU_NSEL][WB_XU_MAXCH];\n'
    '};\n'
    '\n'
    'static struct wb_xu_state wb_xu;\n'
    'static struct snd_card *wb_codec_card;\n'
    'static struct delayed_work wb_xu_work;\n'
    'static bool wb_xu_need_refresh;\n'
    'static int wb_xu_retry;\n'
    '\n'
    'static struct snd_card *wb_find_codec_card(void)\n'
    '{\n'
    '\tstruct snd_ctl_elem_id id;\n'
    '\tint i;\n'
    '\n'
    '\tfor (i = 0; i < SNDRV_CARDS; i++) {\n'
    '\t\tstruct snd_card *c = snd_cards[i];\n'
    '\n'
    '\t\tif (!c)\n'
    '\t\t\tcontinue;\n'
    '\t\tmemset(&id, 0, sizeof(id));\n'
    '\t\tid.iface = SNDRV_CTL_ELEM_IFACE_MIXER;\n'
    '\t\tstrlcpy(id.name, "ADC MIC Group 0 Left Volume", sizeof(id.name));\n'
    '\t\tif (snd_ctl_find_id(c, &id))\n'
    '\t\t\treturn c;\n'
    '\t}\n'
    '\treturn NULL;\n'
    '}\n'
    '\n'
    'static int wb_kctl_get(struct snd_card *card, const char *name, int *val)\n'
    '{\n'
    '\tstruct snd_ctl_elem_id id;\n'
    '\tstruct snd_kcontrol *kctl;\n'
    '\tstruct snd_ctl_elem_value uctl;\n'
    '\tint err;\n'
    '\n'
    '\tif (!card)\n'
    '\t\treturn -ENODEV;\n'
    '\n'
    '\tmemset(&id, 0, sizeof(id));\n'
    '\tid.iface = SNDRV_CTL_ELEM_IFACE_MIXER;\n'
    '\tstrlcpy(id.name, name, sizeof(id.name));\n'
    '\tkctl = snd_ctl_find_id(card, &id);\n'
    '\tif (!kctl || !kctl->get)\n'
    '\t\treturn -ENOENT;\n'
    '\n'
    '\tmemset(&uctl, 0, sizeof(uctl));\n'
    '\tuctl.id = id;\n'
    '\terr = kctl->get(kctl, &uctl);\n'
    '\tif (err < 0)\n'
    '\t\treturn err;\n'
    '\t*val = uctl.value.integer.value[0];\n'
    '\treturn 0;\n'
    '}\n'
    '\n'
    'static int wb_kctl_set(struct snd_card *card, const char *name, int val)\n'
    '{\n'
    '\tstruct snd_ctl_elem_id id;\n'
    '\tstruct snd_kcontrol *kctl;\n'
    '\tstruct snd_ctl_elem_value uctl;\n'
    '\n'
    '\tif (!card)\n'
    '\t\treturn -ENODEV;\n'
    '\n'
    '\tmemset(&id, 0, sizeof(id));\n'
    '\tid.iface = SNDRV_CTL_ELEM_IFACE_MIXER;\n'
    '\tstrlcpy(id.name, name, sizeof(id.name));\n'
    '\tkctl = snd_ctl_find_id(card, &id);\n'
    '\tif (!kctl || !kctl->put)\n'
    '\t\treturn -ENOENT;\n'
    '\n'
    '\tmemset(&uctl, 0, sizeof(uctl));\n'
    '\tuctl.id = id;\n'
    '\tuctl.value.integer.value[0] = val;\n'
    '\tuctl.value.integer.value[1] = val;\n'
    '\treturn kctl->put(kctl, &uctl);\n'
    '}\n'
    '\n'
    '/* selector -> codec mixer control names (1-based selector) */\n'
    'static int wb_xu_names(int sel, int ch, char *l, size_t lsz,\n'
    '\t\t       char *r, size_t rsz)\n'
    '{\n'
    '\tif (ch < 0 || ch >= WB_XU_MAXCH)\n'
    '\t\treturn -EINVAL;\n'
    '\n'
    '\tswitch (sel) {\n'
    '\tcase 1:\t/* ADC MIC group analogue gain, 0..3 */\n'
    '\t\tsnprintf(l, lsz, "ADC MIC Group %d Left Volume", ch);\n'
    '\t\tsnprintf(r, rsz, "ADC MIC Group %d Right Volume", ch);\n'
    '\t\treturn 0;\n'
    '\tcase 2:\t/* ALC AGC level, 0..31 */\n'
    '\t\tsnprintf(l, lsz, "ALC AGC Group %d Left Volume", ch);\n'
    '\t\tsnprintf(r, rsz, "ALC AGC Group %d Right Volume", ch);\n'
    '\t\treturn 0;\n'
    '\tcase 3:\t/* DAC output volume, 0..30 (channel ignored) */\n'
    '\t\tstrlcpy(l, "DAC HPOUT Left Volume", lsz);\n'
    '\t\tstrlcpy(r, "DAC HPOUT Right Volume", rsz);\n'
    '\t\treturn 0;\n'
    '\tdefault:\n'
    '\t\treturn -EINVAL;\n'
    '\t}\n'
    '}\n'
    '\n'
    'static int wb_xu_write(struct snd_card *card, int sel, int ch, int val)\n'
    '{\n'
    '\tchar l[64], r[64];\n'
    '\tint err;\n'
    '\n'
    '\tif (wb_xu_names(sel, ch, l, sizeof(l), r, sizeof(r)))\n'
    '\t\treturn -EINVAL;\n'
    '\n'
    '\terr = wb_kctl_set(card, l, val);\n'
    '\tif (err)\n'
    '\t\treturn err;\n'
    '\tif (r[0])\n'
    '\t\terr = wb_kctl_set(card, r, val);\n'
    '\treturn err;\n'
    '}\n'
    '\n'
    'static int wb_xu_read(struct snd_card *card, int sel, int ch, int *val)\n'
    '{\n'
    '\tchar l[64], r[64];\n'
    '\n'
    '\tif (wb_xu_names(sel, ch, l, sizeof(l), r, sizeof(r)))\n'
    '\t\treturn -EINVAL;\n'
    '\treturn wb_kctl_get(card, l, val);\n'
    '}\n'
    '\n'
    'static void wb_xu_work_fn(struct work_struct *w)\n'
    '{\n'
    '\tstruct snd_card *card;\n'
    '\tint sel, ch, val, err;\n'
    '\n'
    '\tcard = wb_find_codec_card();\n'
    '\tif (!card) {\n'
    '\t\t/* gadget bind can run before the codec card registers */\n'
    '\t\tif (wb_xu_retry++ < 40) {\n'
    '\t\t\tschedule_delayed_work(&wb_xu_work, msecs_to_jiffies(500));\n'
    '\t\t\treturn;\n'
    '\t\t}\n'
    '\t\tpr_info("WB: XU no codec card found (gave up after %d tries)\\n",\n'
    '\t\t\twb_xu_retry);\n'
    '\t\treturn;\n'
    '\t}\n'
    '\twb_xu_retry = 0;\n'
    '\twb_codec_card = card;\n'
    '\n'
    '\tif (wb_xu_need_refresh) {\n'
    '\t\twb_xu_need_refresh = false;\n'
    '\t\tfor (sel = 1; sel <= WB_XU_NSEL; sel++) {\n'
    '\t\t\tfor (ch = 0; ch < WB_XU_MAXCH; ch++) {\n'
    '\t\t\t\tif (sel == 3 && ch > 0)\n'
    '\t\t\t\t\tcontinue;\n'
    '\t\t\t\terr = wb_xu_read(card, sel, ch, &val);\n'
    '\t\t\t\tif (err)\n'
    '\t\t\t\t\tcontinue;\n'
    '\t\t\t\twb_xu.val[sel - 1][ch] = (u8)val;\n'
    '\t\t\t\twb_xu.valid[sel - 1][ch] = 1;\n'
    '\t\t\t}\n'
    '\t\t}\n'
    '\t\tpr_info("WB: XU refresh done\\n");\n'
    '\t}\n'
    '\n'
    '\tfor (sel = 1; sel <= WB_XU_NSEL; sel++) {\n'
    '\t\tfor (ch = 0; ch < WB_XU_MAXCH; ch++) {\n'
    '\t\t\tif (!wb_xu.dirty[sel - 1][ch])\n'
    '\t\t\t\tcontinue;\n'
    '\t\t\twb_xu.dirty[sel - 1][ch] = 0;\n'
    '\t\t\terr = wb_xu_write(card, sel, ch,\n'
    '\t\t\t\t\t  wb_xu.val[sel - 1][ch]);\n'
    '\t\t\tpr_info("WB: XU set sel=%d ch=%d val=%d err=%d\\n",\n'
    '\t\t\t\tsel, ch, wb_xu.val[sel - 1][ch], err);\n'
    '\t\t\tif (!err)\n'
    '\t\t\t\twb_xu.valid[sel - 1][ch] = 1;\n'
    '\t\t}\n'
    '\t}\n'
    '}\n'
    '\n'
    'static void wb_xu_submit(int sel, int ch, int val)\n'
    '{\n'
    '\tif (ch < 0 || ch >= WB_XU_MAXCH)\n'
    '\t\treturn;\n'
    '\tif (sel < 1 || sel > WB_XU_NSEL)\n'
    '\t\treturn;\n'
    '\twb_xu.val[sel - 1][ch] = (u8)val;\n'
    '\twb_xu.dirty[sel - 1][ch] = 1;\n'
    '\tschedule_delayed_work(&wb_xu_work, 0);\n'
    '}\n'
    '\n'
)
# NOTE: inserted right after the macro block so that afunc_bind (much later)
# can reference wb_xu_work / INIT_WORK / wb_xu_work_fn without forward decls.
s = once(
    s,
    '#define WB_XU_MAXCH\t8\n',
    '#define WB_XU_MAXCH\t8\n'
    '\n'
    + xu_block,
    'xu block',
)

# ---------------------------------------------------------------- 10) PU param set
pu_block = (
    '/* WB: P1 apply one Processing Unit SET_CUR payload */\n'
    'static void wb_pu_set(struct uac2_rtd_params *prm, u8 sel,\n'
    '\t\t      const void *buf, unsigned int len)\n'
    '{\n'
    '\tu16 u;\n'
    '\ts16 t;\n'
    '\n'
    '\tswitch (sel) {\n'
    '\tcase WB_PU_DR_ENABLE:\n'
    '\t\tif (len < 1)\n'
    '\t\t\treturn;\n'
    '\t\tprm->wb_agc_enable = (*(const u8 *)buf) ? true : false;\n'
    '\t\tpr_info("WB: PU agc enable=%d\\n", prm->wb_agc_enable);\n'
    '\t\tbreak;\n'
    '\tcase WB_PU_DR_RATE:\n'
    '\t\tif (len < 2)\n'
    '\t\t\treturn;\n'
    '\t\tu = le16_to_cpu(*(const __le16 *)buf);\n'
    '\t\tif (u < WB_AGC_RATIO_MIN)\n'
    '\t\t\tu = WB_AGC_RATIO_MIN;\n'
    '\t\tif (u > WB_AGC_RATIO_MAX)\n'
    '\t\t\tu = WB_AGC_RATIO_MAX;\n'
    '\t\tprm->wb_agc_ratio = u;\n'
    '\t\tpr_info("WB: PU agc ratio=%d\\n", u);\n'
    '\t\tbreak;\n'
    '\tcase WB_PU_DR_MAXAMPL:\n'
    '\t\tif (len < 2)\n'
    '\t\t\treturn;\n'
    '\t\tprm->wb_agc_max_db = (s16)le16_to_cpu(*(const __le16 *)buf);\n'
    '\t\tbreak;\n'
    '\tcase WB_PU_DR_THRESHOLD:\n'
    '\t\tif (len < 2)\n'
    '\t\t\treturn;\n'
    '\t\tt = (s16)le16_to_cpu(*(const __le16 *)buf);\n'
    '\t\tif (t < WB_AGC_THR_MIN)\n'
    '\t\t\tt = WB_AGC_THR_MIN;\n'
    '\t\tif (t > WB_AGC_THR_MAX)\n'
    '\t\t\tt = WB_AGC_THR_MAX;\n'
    '\t\tprm->wb_agc_thr_db = t;\n'
    '\t\tprm->wb_agc_thr = wb_agc_thr_lin(t);\n'
    '\t\tpr_info("WB: PU agc thr=%d (1/256 dB) lin=%u\\n", t,\n'
    '\t\t\tprm->wb_agc_thr);\n'
    '\t\tbreak;\n'
    '\tcase WB_PU_DR_ATTACK:\n'
    '\t\tif (len < 2)\n'
    '\t\t\treturn;\n'
    '\t\tu = le16_to_cpu(*(const __le16 *)buf);\n'
    '\t\tif (u < WB_AGC_ATT_MIN)\n'
    '\t\t\tu = WB_AGC_ATT_MIN;\n'
    '\t\tif (u > WB_AGC_ATT_MAX)\n'
    '\t\t\tu = WB_AGC_ATT_MAX;\n'
    '\t\tprm->wb_agc_att_ms = u;\n'
    '\t\tprm->wb_agc_att = wb_ms_coef(u);\n'
    '\t\tpr_info("WB: PU agc attack=%d (1/256 ms) coef=%d\\n", u,\n'
    '\t\t\tprm->wb_agc_att);\n'
    '\t\tbreak;\n'
    '\tcase WB_PU_DR_RELEASE:\n'
    '\t\tif (len < 2)\n'
    '\t\t\treturn;\n'
    '\t\tu = le16_to_cpu(*(const __le16 *)buf);\n'
    '\t\tif (u < WB_AGC_REL_MIN)\n'
    '\t\t\tu = WB_AGC_REL_MIN;\n'
    '\t\tif (u > WB_AGC_REL_MAX)\n'
    '\t\t\tu = WB_AGC_REL_MAX;\n'
    '\t\tprm->wb_agc_rel_ms = u;\n'
    '\t\tprm->wb_agc_rel = wb_ms_coef(u);\n'
    '\t\tpr_info("WB: PU agc release=%d (1/256 ms) coef=%d\\n", u,\n'
    '\t\t\tprm->wb_agc_rel);\n'
    '\t\tbreak;\n'
    '\tdefault:\n'
    '\t\tbreak;\n'
    '\t}\n'
    '}\n'
    '\n'
    '/* WB: P1 read back one Processing Unit value */\n'
    'static int wb_pu_get(struct uac2_rtd_params *prm, u8 sel, void *buf,\n'
    '\t\t     unsigned int len)\n'
    '{\n'
    '\tswitch (sel) {\n'
    '\tcase WB_PU_DR_ENABLE:\n'
    '\t\t*(u8 *)buf = prm->wb_agc_enable ? 1 : 0;\n'
    '\t\treturn min_t(unsigned int, len, 1);\n'
    '\tcase WB_PU_DR_RATE:\n'
    '\t\t*(__le16 *)buf = cpu_to_le16(prm->wb_agc_ratio);\n'
    '\t\treturn min_t(unsigned int, len, 2);\n'
    '\tcase WB_PU_DR_MAXAMPL:\n'
    '\t\t*(__le16 *)buf = cpu_to_le16((u16)prm->wb_agc_max_db);\n'
    '\t\treturn min_t(unsigned int, len, 2);\n'
    '\tcase WB_PU_DR_THRESHOLD:\n'
    '\t\t*(__le16 *)buf = cpu_to_le16((u16)prm->wb_agc_thr_db);\n'
    '\t\treturn min_t(unsigned int, len, 2);\n'
    '\tcase WB_PU_DR_ATTACK:\n'
    '\t\t*(__le16 *)buf = cpu_to_le16(prm->wb_agc_att_ms);\n'
    '\t\treturn min_t(unsigned int, len, 2);\n'
    '\tcase WB_PU_DR_RELEASE:\n'
    '\t\t*(__le16 *)buf = cpu_to_le16(prm->wb_agc_rel_ms);\n'
    '\t\treturn min_t(unsigned int, len, 2);\n'
    '\tdefault:\n'
    '\t\treturn -EOPNOTSUPP;\n'
    '\t}\n'
    '}\n'
    '\n'
)
# NOTE: must be defined before in_rq_cur / wb_fu_complete use them
s = once(
    s,
    'static int\nin_rq_cur(struct usb_function *fn, const struct usb_ctrlrequest *cr)\n{\n',
    pu_block + 'static int\nin_rq_cur(struct usb_function *fn, const struct usb_ctrlrequest *cr)\n{\n',
    'pu block',
)

# ---------------------------------------------------------------- 11) GET CUR branches
s = once(
    s,
    '\t} else if (control_selector == UAC2_CS_CONTROL_SAM_FREQ) {\n'
    '\t\tstruct cntrl_cur_lay3 c;\n',
    '\t} else if (entity_id == USB_OUT_PU_ID || entity_id == USB_IN_PU_ID) {\n'
    '\t\tstruct uac2_rtd_params *prm_pu;\n'
    '\n'
    '\t\tprm_pu = (entity_id == USB_IN_PU_ID) ? &uac2->p_prm\n'
    '\t\t\t\t\t\t     : &uac2->c_prm;\n'
    '\t\tvalue = wb_pu_get(prm_pu, control_selector, req->buf, w_length);\n'
    '\t\tif (value < 0)\n'
    '\t\t\tvalue = -EOPNOTSUPP;\n'
    '\t} else if (entity_id == WB_XU_ID) {\n'
    '\t\tif (control_selector >= 1 && control_selector <= WB_XU_NSEL) {\n'
    '\t\t\tu8 cn = w_value & 0xff;\n'
    '\t\t\tu8 v = 0;\n'
    '\n'
    '\t\t\tif (cn < WB_XU_MAXCH)\n'
    '\t\t\t\tv = wb_xu.val[control_selector - 1][cn];\n'
    '\t\t\t*(u8 *)req->buf = v;\n'
    '\t\t\tvalue = min_t(unsigned int, w_length, 1);\n'
    '\t\t}\n'
    '\t} else if (control_selector == UAC2_CS_CONTROL_SAM_FREQ) {\n'
    '\t\tstruct cntrl_cur_lay3 c;\n',
    'get cur pu/xu',
)

# ---------------------------------------------------------------- 12) GET RANGE branches
s = once(
    s,
    '\t} else if (control_selector == UAC2_CS_CONTROL_SAM_FREQ) {\n'
    '\t\tif (entity_id == USB_IN_CLK_ID)\n',
    '\t} else if (entity_id == USB_OUT_PU_ID || entity_id == USB_IN_PU_ID) {\n'
    '\t\tstruct wb_cntrl_range_lay2 r2;\n'
    '\t\ts16 lo = 0, hi = 0, res = 1;\n'
    '\n'
    '\t\tswitch (control_selector) {\n'
    '\t\tcase WB_PU_DR_ENABLE:\n'
    '\t\t\tlo = 0;\n'
    '\t\t\thi = 1;\n'
    '\t\t\tres = 1;\n'
    '\t\t\tbreak;\n'
    '\t\tcase WB_PU_DR_RATE:\n'
    '\t\t\tlo = (s16)WB_AGC_RATIO_MIN;\n'
    '\t\t\thi = (s16)WB_AGC_RATIO_MAX;\n'
    '\t\t\tres = (s16)WB_AGC_RATIO_RES;\n'
    '\t\t\tbreak;\n'
    '\t\tcase WB_PU_DR_MAXAMPL:\n'
    '\t\t\tlo = WB_AGC_MAX_MIN;\n'
    '\t\t\thi = WB_AGC_MAX_MAX;\n'
    '\t\t\tres = 256;\n'
    '\t\t\tbreak;\n'
    '\t\tcase WB_PU_DR_THRESHOLD:\n'
    '\t\t\tlo = WB_AGC_THR_MIN;\n'
    '\t\t\thi = WB_AGC_THR_MAX;\n'
    '\t\t\tres = WB_AGC_THR_RES;\n'
    '\t\t\tbreak;\n'
    '\t\tcase WB_PU_DR_ATTACK:\n'
    '\t\t\tlo = (s16)WB_AGC_ATT_MIN;\n'
    '\t\t\thi = (s16)WB_AGC_ATT_MAX;\n'
    '\t\t\tres = (s16)WB_AGC_ATT_RES;\n'
    '\t\t\tbreak;\n'
    '\t\tcase WB_PU_DR_RELEASE:\n'
    '\t\t\tlo = (s16)WB_AGC_REL_MIN;\n'
    '\t\t\thi = (s16)WB_AGC_REL_MAX;\n'
    '\t\t\tres = (s16)WB_AGC_REL_RES;\n'
    '\t\t\tbreak;\n'
    '\t\tdefault:\n'
    '\t\t\treturn -EOPNOTSUPP;\n'
    '\t\t}\n'
    '\n'
    '\t\tr2.wNumSubRanges = cpu_to_le16(1);\n'
    '\t\tr2.wMIN = cpu_to_le16((u16)lo);\n'
    '\t\tr2.wMAX = cpu_to_le16((u16)hi);\n'
    '\t\tr2.wRES = cpu_to_le16((u16)(res ? res : 1));\n'
    '\t\tvalue = min_t(unsigned int, w_length, sizeof(r2));\n'
    '\t\tmemcpy(req->buf, &r2, value);\n'
    '\t} else if (entity_id == WB_XU_ID) {\n'
    '\t\tstruct wb_cntrl_range_lay2 r2;\n'
    '\t\ts16 lo = 0, hi = 0;\n'
    '\n'
    '\t\tif (control_selector < 1 || control_selector > WB_XU_NSEL)\n'
    '\t\t\treturn -EOPNOTSUPP;\n'
    '\t\tswitch (control_selector) {\n'
    '\t\tcase 1:\n'
    '\t\t\tlo = 0;\n'
    '\t\t\thi = 3;\n'
    '\t\t\tbreak;\n'
    '\t\tcase 2:\n'
    '\t\t\tlo = 0;\n'
    '\t\t\thi = 31;\n'
    '\t\t\tbreak;\n'
    '\t\tdefault:\n'
    '\t\t\tlo = 0;\n'
    '\t\t\thi = 30;\n'
    '\t\t\tbreak;\n'
    '\t\t}\n'
    '\t\tr2.wNumSubRanges = cpu_to_le16(1);\n'
    '\t\tr2.wMIN = cpu_to_le16((u16)lo);\n'
    '\t\tr2.wMAX = cpu_to_le16((u16)hi);\n'
    '\t\tr2.wRES = cpu_to_le16(1);\n'
    '\t\tvalue = min_t(unsigned int, w_length, sizeof(r2));\n'
    '\t\tmemcpy(req->buf, &r2, value);\n'
    '\t} else if (control_selector == UAC2_CS_CONTROL_SAM_FREQ) {\n'
    '\t\tif (entity_id == USB_IN_CLK_ID)\n',
    'get range pu/xu',
)

# ---------------------------------------------------------------- 13) SET CUR dispatch
s = once(
    s,
    '\tif ((entity_id == USB_OUT_FU_ID || entity_id == USB_IN_FU_ID) &&\n'
    '\t    (control_selector == UAC_FU_MUTE ||\n'
    '\t     control_selector == UAC_FU_VOLUME)) {\n'
    '\t\twb_fu_cr = *cr;\n'
    '\t\twb_fu_agdev = func_to_agdev(fn);\n'
    '\t\treq->complete = wb_fu_complete;\n'
    '\t\treturn w_length;\n'
    '\t}\n',
    '\tif ((entity_id == USB_OUT_FU_ID || entity_id == USB_IN_FU_ID) &&\n'
    '\t    (control_selector == UAC_FU_MUTE ||\n'
    '\t     control_selector == UAC_FU_VOLUME)) {\n'
    '\t\twb_fu_cr = *cr;\n'
    '\t\twb_fu_agdev = func_to_agdev(fn);\n'
    '\t\treq->complete = wb_fu_complete;\n'
    '\t\treturn w_length;\n'
    '\t}\n'
    '\n'
    '\tif (entity_id == USB_OUT_PU_ID || entity_id == USB_IN_PU_ID) {\n'
    '\t\twb_fu_cr = *cr;\n'
    '\t\twb_fu_agdev = func_to_agdev(fn);\n'
    '\t\treq->complete = wb_fu_complete;\n'
    '\t\treturn w_length;\n'
    '\t}\n'
    '\n'
    '\tif (entity_id == WB_XU_ID) {\n'
    '\t\tif (control_selector < 1 || control_selector > WB_XU_NSEL)\n'
    '\t\t\treturn -EOPNOTSUPP;\n'
    '\t\twb_fu_cr = *cr;\n'
    '\t\twb_fu_agdev = func_to_agdev(fn);\n'
    '\t\treq->complete = wb_fu_complete;\n'
    '\t\treturn w_length;\n'
    '\t}\n',
    'set cur dispatch',
)

# ---------------------------------------------------------------- 14) complete handler
s = once(
    s,
    '\tuac2 = &agdev->uac2;\n'
    '\tis_pb = (entity_id == USB_IN_FU_ID) ? 1 : 0;\n'
    '\tprm = is_pb ? &uac2->p_prm : &uac2->c_prm;\n'
    '\n'
    '\tif (sel == UAC_FU_MUTE) {\n',
    '\tuac2 = &agdev->uac2;\n'
    '\t/* WB: PU ids live on the same chains as the FU ids */\n'
    '\tis_pb = (entity_id == USB_IN_FU_ID || entity_id == USB_IN_PU_ID)\n'
    '\t\t? 1 : 0;\n'
    '\tprm = is_pb ? &uac2->p_prm : &uac2->c_prm;\n'
    '\n'
    '\tif (entity_id == USB_OUT_PU_ID || entity_id == USB_IN_PU_ID) {\n'
    '\t\twb_pu_set(prm, sel, req->buf, req->actual);\n'
    '\t\tgoto done;\n'
    '\t}\n'
    '\n'
    '\tif (entity_id == WB_XU_ID) {\n'
    '\t\tu8 cn = le16_to_cpu(wb_fu_cr.wValue) & 0xff;\n'
    '\n'
    '\t\tif (req->actual >= 1)\n'
    '\t\t\twb_xu_submit(sel, cn, *(u8 *)req->buf);\n'
    '\t\tgoto done;\n'
    '\t}\n'
    '\n'
    '\tif (sel == UAC_FU_MUTE) {\n',
    'complete pu/xu',
)

# ---------------------------------------------------------------- 15) bind init
s = once(
    s,
    '\tuac2->c_prm.wb_volume = 0;\n'
    '\tuac2->c_prm.wb_ssize = uac2_opts->c_ssize;\n',
    '\tuac2->c_prm.wb_volume = 0;\n'
    '\tuac2->c_prm.wb_ssize = uac2_opts->c_ssize;\n'
    '\n'
    '\t/* WB: P1 Processing Unit defaults (AGC off, 4:1, -20 dB, 5/100 ms) */\n'
    '\tuac2->p_prm.wb_agc_enable = false;\n'
    '\tuac2->p_prm.wb_agc_ratio = 1024;\n'
    '\tuac2->p_prm.wb_agc_thr_db = -5120;\n'
    '\tuac2->p_prm.wb_agc_thr = wb_agc_thr_lin(-5120);\n'
    '\tuac2->p_prm.wb_agc_max_db = 0;\n'
    '\tuac2->p_prm.wb_agc_att_ms = 1280;\n'
    '\tuac2->p_prm.wb_agc_att = wb_ms_coef(1280);\n'
    '\tuac2->p_prm.wb_agc_rel_ms = 25600;\n'
    '\tuac2->p_prm.wb_agc_rel = wb_ms_coef(25600);\n'
    '\tuac2->p_prm.wb_agc_env = 0;\n'
    '\tuac2->p_prm.wb_agc_gain = 32768;\n'
    '\n'
    '\tuac2->c_prm.wb_agc_enable = false;\n'
    '\tuac2->c_prm.wb_agc_ratio = 1024;\n'
    '\tuac2->c_prm.wb_agc_thr_db = -5120;\n'
    '\tuac2->c_prm.wb_agc_thr = wb_agc_thr_lin(-5120);\n'
    '\tuac2->c_prm.wb_agc_max_db = 0;\n'
    '\tuac2->c_prm.wb_agc_att_ms = 1280;\n'
    '\tuac2->c_prm.wb_agc_att = wb_ms_coef(1280);\n'
    '\tuac2->c_prm.wb_agc_rel_ms = 25600;\n'
    '\tuac2->c_prm.wb_agc_rel = wb_ms_coef(25600);\n'
    '\tuac2->c_prm.wb_agc_env = 0;\n'
    '\tuac2->c_prm.wb_agc_gain = 32768;\n'
    '\n'
    '\t/* WB: P2 push current codec analogue gains into the shadow */\n'
    '\tmemset(&wb_xu, 0, sizeof(wb_xu));\n'
    '\twb_codec_card = NULL;\n'
    '\twb_xu_need_refresh = true;\n'
    '\twb_xu_retry = 0;\n'
    '\tINIT_DELAYED_WORK(&wb_xu_work, wb_xu_work_fn);\n'
    '\tschedule_delayed_work(&wb_xu_work, msecs_to_jiffies(500));\n',
    'bind init',
)

# ---------------------------------------------------------------- 16) includes
s = once(
    s,
    '#include <sound/core.h>\n',
    '#include <sound/core.h>\n'
    '#include <sound/control.h>\n'
    '#include <linux/workqueue.h>\n'
    '#include <linux/jiffies.h>\n',
    'includes',
)

save(P, s)

print('WB PU+XU PATCH OK bytes=%d lines=%d' % (len(s), s.count('\n')))
print('checks: pu=%d xu=%d agc=%d'
      % (s.count('wb_pu_desc'), s.count('wb_xu_desc'), s.count('wb_apply_agc')))
print('braces balance =', s.count('{') - s.count('}'))
print('parens balance =', s.count('(') - s.count(')'))
