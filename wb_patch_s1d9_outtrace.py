#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WB Stage1d s1d9: forensic trace of the cold-start isoc-OUT underflow.

Observed on s1d8: the first host playback after boot logs exactly one
  WB: outdone ep=ep4out epsize=0x7ff40 size_left=524096 loaded=192 last=0 len=192 done=4294443392
(clamped by s1d5 safety, no crash), then never again on later aplay opens.

This patch adds ZERO hot-path prints: it only records state in globals from
dwc2_hsotg_start_req() and prints:
  - 2 lines at each isoc-OUT first-token sync (OUTTKNEPDIS handler, once per
    stream start): DOEPCTL/DOEPTSIZ before and after start_next_request.
  - existing outdone anomaly line extended with: completion index after sync,
    last programmed epsize/len/ctl, DOEPCTL raw, jiffies delta, target_frame.

Usage: wb_patch_s1d9_outtrace.py <gadget.c>
Apply after s1d8.
"""
import sys

MARK = 'WB Stage1d s1d9 outtrace'
path = sys.argv[1]
s = open(path, encoding='utf-8', newline='').read().replace('\r\n', '\n')
if MARK in s:
    print('SKIP: already patched')
    sys.exit(0)


def must_replace(old, new, tag, count=1):
    global s
    n = s.count(old)
    if n != count:
        raise SystemExit('ERROR %s anchor count=%d (want %d)' % (tag, n, count))
    s = s.replace(old, new, 1)


# 1) globals + jiffies include
must_replace(
    '#include "hw.h"\n\n'
    '/* WB Stage1d: iso-in EPDISBLD guard: 0=legacy complete_in, 1=progress-based isoc-in EPDISBLD */\n',
    '#include "hw.h"\n#include <linux/jiffies.h>\n\n'
    '/* WB Stage1d: iso-in EPDISBLD guard: 0=legacy complete_in, 1=progress-based isoc-in EPDISBLD */\n',
    'include')

must_replace(
    'module_param(wb_iso_in_epdis_skip, int, 0644);\n',
    'module_param(wb_iso_in_epdis_skip, int, 0644);\n\n'
    '/* ' + MARK + ': silent recorders for isoc-OUT start/sync forensics */\n'
    'static u32 wb_out_last_wr_epsize;\n'
    'static u32 wb_out_last_wr_ctl;\n'
    'static unsigned int wb_out_last_len;\n'
    'static unsigned long wb_out_last_j;\n'
    'static int wb_out_sync_pending;\n'
    'static unsigned int wb_out_sync_compl;\n',
    'globals')

# 2) record programmed epsize/len/ctl in start_req (no print)
must_replace(
    '\tdev_dbg(hsotg->dev, "%s: DxEPCTL=0x%08x\\n", __func__, ctrl);\n'
    '\tdwc2_writel(ctrl, hsotg->regs + epctrl_reg);\n'
    '\n'
    '\t/*\n'
    '\t * set these, it seems that DMA support increments past the end\n',
    '\tdev_dbg(hsotg->dev, "%s: DxEPCTL=0x%08x\\n", __func__, ctrl);\n'
    '\tdwc2_writel(ctrl, hsotg->regs + epctrl_reg);\n'
    '\n'
    '\t/* ' + MARK + ': silent record of last isoc-OUT programming */\n'
    '\tif (!dir_in && hs_ep->isochronous) {\n'
    '\t\twb_out_last_wr_epsize = epsize;\n'
    '\t\twb_out_last_wr_ctl = ctrl;\n'
    '\t\twb_out_last_len = length;\n'
    '\t\twb_out_last_j = jiffies;\n'
    '\t}\n'
    '\n'
    '\t/*\n'
    '\t * set these, it seems that DMA support increments past the end\n',
    'start_req')

# 3) OUTTKNEPDIS sync trace (2 prints per stream start)
must_replace(
    '\tif (dir_in || !ep->isochronous)\n'
    '\t\treturn;\n'
    '\n'
    '\tdwc2_hsotg_complete_request(hsotg, ep, get_ep_head(ep), -ENODATA);\n',
    '\tif (dir_in || !ep->isochronous)\n'
    '\t\treturn;\n'
    '\n'
    '\t/* ' + MARK + ': sync entry state */\n'
    '\t{\n'
    '\t\tstruct dwc2_hsotg_req *wb_h = get_ep_head(ep);\n'
    '\t\tu32 wb_ctl = dwc2_readl(hsotg->regs + DOEPCTL(ep->index));\n'
    '\t\tu32 wb_tsiz = dwc2_readl(hsotg->regs + DOEPTSIZ(ep->index));\n'
    '\t\tprintk_ratelimited(KERN_ERR\n'
    '\t\t\t"WB: outtkndis ep=%s ctl=0x%x tsiz=0x%x tf=%u loaded=%u q=%d len=%u\\n",\n'
    '\t\t\tep->name, wb_ctl, wb_tsiz, ep->target_frame,\n'
    '\t\t\tep->size_loaded, wb_h ? 1 : 0,\n'
    '\t\t\twb_h ? wb_h->req.length : 0);\n'
    '\t\twb_out_sync_compl = 0;\n'
    '\t\twb_out_sync_pending = 32;\n'
    '\t}\n'
    '\n'
    '\tdwc2_hsotg_complete_request(hsotg, ep, get_ep_head(ep), -ENODATA);\n',
    'outtkndis-prek')


must_replace(
    '\tdwc2_gadget_start_next_request(ep);\n'
    '\tdoepmsk = dwc2_readl(hsotg->regs + DOEPMSK);\n',
    '\tdwc2_gadget_start_next_request(ep);\n'
    '\t/* ' + MARK + ': sync post-start state */\n'
    '\t{\n'
    '\t\tu32 wb_ctl = dwc2_readl(hsotg->regs + DOEPCTL(ep->index));\n'
    '\t\tu32 wb_tsiz = dwc2_readl(hsotg->regs + DOEPTSIZ(ep->index));\n'
    '\t\tprintk_ratelimited(KERN_ERR\n'
    '\t\t\t"WB: outtkndis2 ep=%s ctl=0x%x tsiz=0x%x tf=%u loaded=%u\\n",\n'
    '\t\t\tep->name, wb_ctl, wb_tsiz, ep->target_frame,\n'
    '\t\t\tep->size_loaded);\n'
    '\t}\n'
    '\tdoepmsk = dwc2_readl(hsotg->regs + DOEPMSK);\n',
    'outtkndis-post')

# 4) count completions after sync + extend anomaly print
must_replace(
    '\tunsigned size_left = DXEPTSIZ_XFERSIZE_GET(epsize);\n'
    '\tint result = 0;\n'
    '\n'
    '\tif (!hs_req) {\n',
    '\tunsigned size_left = DXEPTSIZ_XFERSIZE_GET(epsize);\n'
    '\tint result = 0;\n'
    '\n'
    '\tif (epnum && hs_ep->isochronous && wb_out_sync_pending > 0)\n'
    '\t\twb_out_sync_compl++;\n'
    '\n'
    '\tif (!hs_req) {\n',
    'outdone-count')

old_print = (
    '\t\tif (size_done > req->length) {\n'
    '\t\t\tprintk_ratelimited(KERN_ERR\n'
    '\t\t\t\t"WB: outdone ep=%s epsize=0x%x size_left=%u loaded=%u last=%u len=%u done=%u\\n",\n'
    '\t\t\t\ths_ep->name, epsize, size_left,\n'
    '\t\t\t\ths_ep->size_loaded, hs_ep->last_load,\n'
    '\t\t\t\treq->length, size_done);\n'
    '\t\t\tsize_done = req->length;\n'
    '\t\t}\n')
new_print = (
    '\t\tif (size_done > req->length) {\n'
    '\t\t\tprintk_ratelimited(KERN_ERR\n'
    '\t\t\t\t"WB: outdone ep=%s epsize=0x%x size_left=%u loaded=%u last=%u len=%u done=%u"\n'
    '\t\t\t\t" ctl=0x%x wr_epsize=0x%x wr_len=%u wr_ctl=0x%x dj=%lu sc=%u tf=%u\\n",\n'
    '\t\t\t\ths_ep->name, epsize, size_left,\n'
    '\t\t\t\ths_ep->size_loaded, hs_ep->last_load,\n'
    '\t\t\t\treq->length, size_done,\n'
    '\t\t\t\tdwc2_readl(hsotg->regs + DOEPCTL(epnum)),\n'
    '\t\t\t\twb_out_last_wr_epsize, wb_out_last_len,\n'
    '\t\t\t\twb_out_last_wr_ctl,\n'
    '\t\t\t\tjiffies - wb_out_last_j,\n'
    '\t\t\t\twb_out_sync_compl, hs_ep->target_frame);\n'
    '\t\t\tsize_done = req->length;\n'
    '\t\t}\n')
must_replace(old_print, new_print, 'outdone-print')

# decrement pending counter after the print block region? Keep counting only
# for the first 32 completions: do it at end of handle_outdone via anchor.
must_replace(
    '\tdwc2_hsotg_complete_request(hsotg, hs_ep, hs_req, result);\n'
    '}\n'
    '\n'
    '/**\n'
    ' * dwc2_hsotg_handle_rx - RX FIFO has data\n',
    '\tdwc2_hsotg_complete_request(hsotg, hs_ep, hs_req, result);\n'
    '\tif (epnum && hs_ep->isochronous && wb_out_sync_pending > 0)\n'
    '\t\twb_out_sync_pending--;\n'
    '}\n'
    '\n'
    '/**\n'
    ' * dwc2_hsotg_handle_rx - RX FIFO has data\n',
    'outdone-dec')

open(path, 'w', encoding='utf-8', newline='').write(s)
print('OK: s1d9 outtrace installed')
