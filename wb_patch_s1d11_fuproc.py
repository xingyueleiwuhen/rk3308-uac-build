#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WB Stage1d s1d11: /proc/wb_fu bridge for host UAC2 Feature Units.

Exposes the two host-visible Feature Units so user space (wb_audio_hub) can
implement the single unified volume/mute state machine with bidirectional sync:
  fu7 = USB_OUT_FU_ID  (host playback -> device ear),  c_prm
  fu8 = USB_IN_FU_ID   (device mouth -> host capture), p_prm
Read:  "fu7_vol=<dB> fu7_mute=<0|1> fu8_vol=<dB> fu8_mute=<0|1>\n"
Write: "v7 <dB> m7 <0|1> v8 <dB> m8 <0|1>"  (dB clamped to [-60, 0])
Kernel audio gain application stays unchanged (wb_apply_gain); user space
mirrors V/PLAY_MUTE/MIC_MUTE into these units and adopts host changes.
Also silences the s1d9 outtkndis trace prints (keep anomaly log only).

Usage: wb_patch_s1d11_fuproc.py <f_uac2.c> <gadget.c>
Applied after s1d10.
"""
import sys
FU, GD = sys.argv[1], sys.argv[2]
MARK = 'WB Stage1d s1d11 fuproc'

# ---------------- f_uac2.c ----------------
s = open(FU, encoding='utf-8', newline='').read().replace('\r\n', '\n')
if MARK not in s:
    def rep(old, new, tag, count=1):
        global s
        n = s.count(old)
        if n != count:
            raise SystemExit('ERROR fu %s count=%d' % (tag, n))
        s = s.replace(old, new, 1)

    rep('#include <linux/platform_device.h>\n',
        '#include <linux/platform_device.h>\n#include <linux/fs.h>\n#include <linux/proc_fs.h>\n#include <linux/uaccess.h>\n',
        'includes')

    rep('static inline\nstruct audio_dev *func_to_agdev(struct usb_function *f)\n',
        'static struct audio_dev *wb_proc_dev;\n\n'
        'static ssize_t wb_fu_proc_read(struct file *f, char __user *ubuf,\n'
        '                               size_t len, loff_t *off)\n'
        '{\n'
        '\tstruct audio_dev *agdev = wb_proc_dev;\n'
        '\tstruct uac2_rtd_params *p7, *p8;\n'
        '\tchar buf[128];\n'
        '\tint v7 = -60, m7 = 0, v8 = -60, m8 = 0, n;\n'
        '\n'
        '\tif (!agdev) return 0;\n'
        '\tp7 = &agdev->uac2.c_prm;\n'
        '\tp8 = &agdev->uac2.p_prm;\n'
        '\tv7 = (p7->wb_volume >= 0) ? (p7->wb_volume + 128) / 256\n'
        '\t\t: (p7->wb_volume - 128) / 256;\n'
        '\tv8 = (p8->wb_volume >= 0) ? (p8->wb_volume + 128) / 256\n'
        '\t\t: (p8->wb_volume - 128) / 256;\n'
        '\tm7 = p7->wb_mute ? 1 : 0;\n'
        '\tm8 = p8->wb_mute ? 1 : 0;\n'
        '\tn = snprintf(buf, sizeof(buf),\n'
        '\t\t"fu7_vol=%d fu7_mute=%d fu8_vol=%d fu8_mute=%d\\n",\n'
        '\t\tv7, m7, v8, m8);\n'
        '\treturn simple_read_from_buffer(ubuf, len, off, buf, n);\n'
        '}\n'
        '\n'
        'static ssize_t wb_fu_proc_write(struct file *f, const char __user *ubuf,\n'
        '                                size_t len, loff_t *off)\n'
        '{\n'
        '\tstruct audio_dev *agdev = wb_proc_dev;\n'
        '\tchar buf[160], *p;\n'
        '\tint v7 = -999, m7 = -1, v8 = -999, m8 = -1;\n'
        '\n'
        '\tif (len >= sizeof(buf)) return -EINVAL;\n'
        '\tif (copy_from_user(buf, ubuf, len)) return -EFAULT;\n'
        '\tbuf[len] = 0;\n'
        '\tp = buf;\n'
        '\twhile (*p) {\n'
        '\t\tchar key[8];\n'
        '\t\tint val, n = 0;\n'
        '\t\tif (sscanf(p, "%7s %d%n", key, &val, &n) != 2) break;\n'
        '\t\tif (!strcmp(key, "v7")) v7 = val;\n'
        '\t\telse if (!strcmp(key, "m7")) m7 = val;\n'
        '\t\telse if (!strcmp(key, "v8")) v8 = val;\n'
        '\t\telse if (!strcmp(key, "m8")) m8 = val;\n'
        '\t\tp += n;\n'
        '\t\twhile (*p == \' \' || *p == \'\\n\' || *p == \'\\t\') p++;\n'
        '\t}\n'
        '\tif (!agdev) return len;\n'
        '\tif (v7 < -60) v7 = -60;\n'
        '\tif (v7 > 0) v7 = 0;\n'
        '\tif (v8 < -60) v8 = -60;\n'
        '\tif (v8 > 0) v8 = 0;\n'
        '\tif (v7 != -999) agdev->uac2.c_prm.wb_volume = v7 * 256;\n'
        '\tif (m7 == 0 || m7 == 1) agdev->uac2.c_prm.wb_mute = m7 ? true : false;\n'
        '\tif (v8 != -999) agdev->uac2.p_prm.wb_volume = v8 * 256;\n'
        '\tif (m8 == 0 || m8 == 1) agdev->uac2.p_prm.wb_mute = m8 ? true : false;\n'
        '\treturn len;\n'
        '}\n'
        '\n'
        'static const struct file_operations wb_fu_proc_fops = {\n'
        '\t.read = wb_fu_proc_read,\n'
        '\t.write = wb_fu_proc_write,\n'
        '};\n'
        '\n'
        'static int __init wb_fu_proc_init(void)\n'
        '{\n'
        '\tproc_create("wb_fu", 0666, NULL, &wb_fu_proc_fops);\n'
        '\treturn 0;\n'
        '}\n'
        'late_initcall(wb_fu_proc_init);\n'
        '\n'
        'static inline\nstruct audio_dev *func_to_agdev(struct usb_function *f)\n',
        'proc code')

    rep('\tstruct f_uac2_opts *uac2_opts;\n',
        '\tstruct f_uac2_opts *uac2_opts;\n\t/* WB s1d11: expose FU state bridge */\n\twb_proc_dev = agdev;\n',
        'bind set')

    rep('\talsa_uac2_exit(agdev);\n',
        '\talsa_uac2_exit(agdev);\n\tif (wb_proc_dev == agdev) wb_proc_dev = NULL;\n',
        'unbind clear')

    open(FU, 'w', encoding='utf-8', newline='').write(s)
    print('OK: f_uac2 fuproc installed')
else:
    print('SKIP: fuproc already patched')

# ---------------- gadget.c: silence s1d9 outtkndis prints ----------------
g = open(GD, encoding='utf-8', newline='').read().replace('\r\n', '\n')
if 's1d11 quiet outtkndis' not in g:
    def grep_rep(old, new, tag, count=1):
        global g
        n = g.count(old)
        if n != count:
            raise SystemExit('ERROR gd %s count=%d' % (tag, n))
        g = g.replace(old, new, 1)
    grep_rep('\t\tprintk_ratelimited(KERN_ERR\n'
             '\t\t\t"WB: outtkndis ep=%s ctl=0x%x tsiz=0x%x tf=%u loaded=%u q=%d len=%u\\n",',
             '\t\tif (0) /* s1d11 quiet outtkndis */ printk_ratelimited(KERN_ERR\n'
             '\t\t\t"WB: outtkndis ep=%s ctl=0x%x tsiz=0x%x tf=%u loaded=%u q=%d len=%u\\n",',
             'print1')
    grep_rep('\t\tprintk_ratelimited(KERN_ERR\n'
             '\t\t\t"WB: outtkndis2 ep=%s ctl=0x%x tsiz=0x%x tf=%u loaded=%u\\n",',
             '\t\tif (0) /* s1d11 quiet outtkndis */ printk_ratelimited(KERN_ERR\n'
             '\t\t\t"WB: outtkndis2 ep=%s ctl=0x%x tsiz=0x%x tf=%u loaded=%u\\n",',
             'print2')
    open(GD, 'w', encoding='utf-8', newline='').write(g)
    print('OK: gadget outtkndis quieted')
else:
    print('SKIP: gadget already quieted')
