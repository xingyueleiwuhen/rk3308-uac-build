#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WB Stage1d s1d12: lock-free in-kernel isoc trace ring for ep3in stalls.

Adds no behaviour change: only records compact fixed-size events from the
dwc2 isoc-IN path (ep3in idx=3) and from f_uac2 completion callbacks into a
static ring buffer (8.4 MB bss, not part of Image). /proc/wb_tr exports the
ring as binary; "f" freezes, "r" resets+resumes, "d" resumes.

Usage: wb_patch_s1d12_isotrace.py <gadget.c> <f_uac2.c>
Applied after s1d11.
"""
import sys

GD, FU = sys.argv[1], sys.argv[2]
MARK = 'WB Stage1d s1d12 isotrace'

# ============================ gadget.c ============================
g = open(GD, encoding='utf-8', newline='').read().replace('\r\n', '\n')
if MARK not in g:
    def grep_rep(old, new, tag, count=1):
        global g
        n = g.count(old)
        if n != count:
            raise SystemExit('ERROR gd %s count=%d (want %d): %r' % (tag, n, count, old[:90]))
        g = g.replace(old, new, 1)

    # 0) includes
    grep_rep(
        '#include "hw.h"\n#include <linux/jiffies.h>\n',
        '#include "hw.h"\n#include <linux/jiffies.h>\n'
        '#include <linux/fs.h>\n#include <linux/proc_fs.h>\n'
        '#include <linux/uaccess.h>\n#include <linux/timekeeping.h>\n',
        'includes')

    # 1) trace core + /proc/wb_tr
    TRACE_CORE = r'''
/* WB Stage1d s1d12 isotrace: lock-free ring trace for isoc-IN ep3in.
 * Event codes (ev):
 *  1 epint(ep3) ints,epctl,dieptsiz,frameno
 *  2 start_req enter len,actual,target_frame,epctl_before
 *  3 start_req armed len,epsize,target_frame,ctrl
 *  4 start_req readback epctl,dieptsiz,0,0
 *  5 complete_in enter dieptsiz,size_loaded,last_load,req_actual
 *  6 complete_in no-req
 *  7 complete_in continue
 *  8 complete_in retire epsize,size_done,req_len,req_actual
 *  9 epdisbld entry epctl,queue_empty,dieptsiz,flags|tf<<9
 * 10 epdisbld already-enabled
 * 11 epdisbld empty-queue mask
 * 12 epdisbld no-req rearm
 * 13 epdisbld moved->complete_in
 * 14 epdisbld nomove->rearm
 * 16 nak handler target_frame,frameno,was_initial,interval
 * 17 nak initial target_frame,has_req,0,0
 * 18 ep_queue first len,actual,target_frame,interval
 * 19 ep_queue post-elapsed target_frame,will_start,req_len,0
 * 20 start_next queue_empty,target_frame,has_active_req,head_len
 * 21 incompl_isoc_in sample epctl,target_frame,frameno,would_disable
 * 22 incompl_isoc_in disable issued epctl,target_frame,0,0
 * 23 ep_enable mps,interval,bInterval,epctrl
 * 24 ep_disable epctl_before,0,0,0
 * 30 irq gintsts,gintmsk,0,0
 * 31 start_req stalled epctl,0,0,0
 * 40 fback_complete status,actual,length,0
 * 41 fback value_le32,srate,0,0
 * 42 iso_complete P status,actual,length,hw_ptr
 * 43 iso_complete C status,actual,length,hw_ptr
 * 44 set_alt intf,alt,as_out_alt,as_in_alt
 * 45 iso_complete requeue ret,req_len,req_actual,0
 */
#define WBTR_N 131072
#define WBTR_OUT_N 131072
struct wbtr_rec {
	u64 ts;
	u32 ev, a, b, c, d;
};
static struct wbtr_rec wbtr_ring[WBTR_N];
static char wbtr_out[16 + 64 * 8 + WBTR_OUT_N * sizeof(struct wbtr_rec)];
static atomic_t wbtr_pos = ATOMIC_INIT(0);
static atomic_t wbtr_evcnt[64];
static volatile int wbtr_frozen;
static u32 wbtr_dump_len;

void wbtr(u32 ev, u32 a, u32 b, u32 c, u32 d)
{
	u32 p;
	struct wbtr_rec *r;

	if (wbtr_frozen)
		return;
	if (ev < 64)
		atomic_inc(&wbtr_evcnt[ev & 63]);
	p = (u32)atomic_inc_return(&wbtr_pos) - 1;
	r = &wbtr_ring[p & (WBTR_N - 1)];
	r->ts = ktime_get_ns();
	r->ev = ev;
	r->a = a;
	r->b = b;
	r->c = c;
	r->d = d;
}

static ssize_t wbtr_proc_read(struct file *f, char __user *ubuf,
			      size_t len, loff_t *off)
{
	u32 n, start, i, pos, v;
	char *p;
	int j;

	pos = (u32)atomic_read(&wbtr_pos);
	if (*off == 0 || wbtr_dump_len == 0) {
		n = pos > WBTR_N ? WBTR_N : pos;
		if (n > WBTR_OUT_N)
			n = WBTR_OUT_N;
		start = pos - n;
		p = wbtr_out;
		v = 0x57425452; /* "WBTR" */
		memcpy(p, &v, 4); p += 4;
		memcpy(p, &n, 4); p += 4;
		memcpy(p, &pos, 4); p += 4;
		v = wbtr_frozen ? 1 : 0;
		memcpy(p, &v, 4); p += 4;
		for (j = 0; j < 64; j++) {
			u64 c64 = (u32)atomic_read(&wbtr_evcnt[j]);
			memcpy(p, &c64, 8); p += 8;
		}
		for (i = 0; i < n; i++) {
			struct wbtr_rec r = wbtr_ring[(start + i) & (WBTR_N - 1)];
			memcpy(p, &r, sizeof(r)); p += sizeof(r);
		}
		wbtr_dump_len = (u32)(p - wbtr_out);
	}
	return simple_read_from_buffer(ubuf, len, off, wbtr_out,
				      wbtr_dump_len);
}

static ssize_t wbtr_proc_write(struct file *f, const char __user *ubuf,
			       size_t len, loff_t *off)
{
	char b[4];

	if (len > 3)
		len = 3;
	if (copy_from_user(b, ubuf, len))
		return -EFAULT;
	b[len] = 0;
	if (b[0] == 'f')
		wbtr_frozen = 1;
	else if (b[0] == 'r') {
		wbtr_frozen = 0;
		atomic_set(&wbtr_pos, 0);
		wbtr_dump_len = 0;
		memset(wbtr_evcnt, 0, sizeof(wbtr_evcnt));
	} else if (b[0] == 'd')
		wbtr_frozen = 0;
	else if (b[0] == 'c')
		wbtr_dump_len = 0;
	return len;
}

static const struct file_operations wbtr_proc_fops = {
	.read = wbtr_proc_read,
	.write = wbtr_proc_write,
};

static int __init wbtr_proc_init(void)
{
	proc_create("wb_tr", 0666, NULL, &wbtr_proc_fops);
	return 0;
}
late_initcall(wbtr_proc_init);
'''
    grep_rep('module_param(wb_iso_in_epdis_skip, int, 0644);\n',
             'module_param(wb_iso_in_epdis_skip, int, 0644);\n' + TRACE_CORE,
             'trace core')

    # 2) start_req enter + stalled
    grep_rep(
        '\tif (index && ctrl & DXEPCTL_STALL) {\n'
        '\t\tdev_warn(hsotg->dev, "%s: ep%d is stalled\\n", __func__, index);\n'
        '\t\treturn;\n'
        '\t}\n',
        '\tif (index && ctrl & DXEPCTL_STALL) {\n'
        '\t\tif (dir_in && index == 3)\n'
        '\t\t\twbtr(31, (u32)ctrl, 0, 0, 0);\n'
        '\t\tdev_warn(hsotg->dev, "%s: ep%d is stalled\\n", __func__, index);\n'
        '\t\treturn;\n'
        '\t}\n',
        'start_req stall')
    grep_rep(
        '\tlength = ureq->length - ureq->actual;\n'
        '\tdev_dbg(hsotg->dev, "ureq->length:%d ureq->actual:%d\\n",\n'
        '\t\tureq->length, ureq->actual);\n',
        '\tlength = ureq->length - ureq->actual;\n'
        '\tdev_dbg(hsotg->dev, "ureq->length:%d ureq->actual:%d\\n",\n'
        '\t\tureq->length, ureq->actual);\n'
        '\tif (dir_in && index == 3)\n'
        '\t\twbtr(2, ureq->length, ureq->actual,\n'
        '\t\t     hs_ep->target_frame, (u32)ctrl);\n',
        'start_req enter')
    grep_rep(
        '\tdev_dbg(hsotg->dev, "%s: DxEPCTL=0x%08x\\n", __func__, ctrl);\n'
        '\tdwc2_writel(ctrl, hsotg->regs + epctrl_reg);\n'
        '\n'
        '\t/* WB Stage1d s1d9 outtrace: silent record of last isoc-OUT programming */\n'
        '\tif (!dir_in && hs_ep->isochronous) {\n'
        '\t\twb_out_last_wr_epsize = epsize;\n'
        '\t\twb_out_last_wr_ctl = ctrl;\n'
        '\t\twb_out_last_len = length;\n'
        '\t\twb_out_last_j = jiffies;\n'
        '\t}\n',
        '\tdev_dbg(hsotg->dev, "%s: DxEPCTL=0x%08x\\n", __func__, ctrl);\n'
        '\tdwc2_writel(ctrl, hsotg->regs + epctrl_reg);\n'
        '\n'
        '\t/* WB Stage1d s1d9 outtrace: silent record of last isoc-OUT programming */\n'
        '\tif (!dir_in && hs_ep->isochronous) {\n'
        '\t\twb_out_last_wr_epsize = epsize;\n'
        '\t\twb_out_last_wr_ctl = ctrl;\n'
        '\t\twb_out_last_len = length;\n'
        '\t\twb_out_last_j = jiffies;\n'
        '\t}\n'
        '\tif (dir_in && index == 3) {\n'
        '\t\twbtr(3, length, epsize, hs_ep->target_frame, ctrl);\n'
        '\t\twbtr(4, dwc2_readl(hsotg->regs + epctrl_reg),\n'
        '\t\t     dwc2_readl(hsotg->regs + epsize_reg), length, 0);\n'
        '\t}\n',
        'start_req armed')

    # 3) complete_in
    grep_rep(
        '\tstruct dwc2_hsotg_req *hs_req = hs_ep->req;\n'
        '\tu32 epsize = dwc2_readl(hsotg->regs + DIEPTSIZ(hs_ep->index));\n'
        '\tint size_left, size_done;\n'
        '\n'
        '\tif (!hs_req) {\n'
        '\t\tdev_dbg(hsotg->dev, "XferCompl but no req\\n");\n'
        '\t\treturn;\n'
        '\t}\n',
        '\tstruct dwc2_hsotg_req *hs_req = hs_ep->req;\n'
        '\tu32 epsize = dwc2_readl(hsotg->regs + DIEPTSIZ(hs_ep->index));\n'
        '\tint size_left, size_done;\n'
        '\n'
        '\tif (hs_ep->dir_in && hs_ep->index == 3)\n'
        '\t\twbtr(5, epsize, hs_ep->size_loaded, hs_ep->last_load,\n'
        '\t\t     hs_req ? hs_req->req.actual : 0xffffffffu);\n'
        '\tif (!hs_req) {\n'
        '\t\tif (hs_ep->dir_in && hs_ep->index == 3)\n'
        '\t\t\twbtr(6, epsize, hs_ep->size_loaded, 0, 0);\n'
        '\t\tdev_dbg(hsotg->dev, "XferCompl but no req\\n");\n'
        '\t\treturn;\n'
        '\t}\n',
        'complete_in entry')
    grep_rep(
        '\tif (!size_left && hs_req->req.actual < hs_req->req.length) {\n'
        '\t\tdev_dbg(hsotg->dev, "%s trying more for req...\\n", __func__);\n',
        '\tif (!size_left && hs_req->req.actual < hs_req->req.length) {\n'
        '\t\tif (hs_ep->dir_in && hs_ep->index == 3)\n'
        '\t\t\twbtr(7, epsize, size_done, hs_req->req.length,\n'
        '\t\t\t     hs_req->req.actual);\n'
        '\t\tdev_dbg(hsotg->dev, "%s trying more for req...\\n", __func__);\n',
        'complete_in continue')
    grep_rep(
        '\tdwc2_hsotg_complete_request(hsotg, hs_ep, hs_req, 0);\n'
        '}\n'
        '\n'
        '/**\n'
        ' * dwc2_gadget_read_ep_interrupts - reads interrupts for given ep\n',
        '\tif (hs_ep->dir_in && hs_ep->index == 3)\n'
        '\t\twbtr(8, epsize, size_done, hs_req->req.length,\n'
        '\t\t     hs_req->req.actual);\n'
        '\tdwc2_hsotg_complete_request(hsotg, hs_ep, hs_req, 0);\n'
        '}\n'
        '\n'
        '/**\n'
        ' * dwc2_gadget_read_ep_interrupts - reads interrupts for given ep\n',
        'complete_in retire')

    # 4) ep_disabled
    grep_rep(
        '\tif (dir_in) {\n'
        '\t\tint epctl = dwc2_readl(hsotg->regs + epctl_reg);\n'
        '\n'
        '\t\tif (hs_ep->isochronous) {\n'
        '\t\t\tif (list_empty(&hs_ep->queue)) {\n',
        '\tif (dir_in) {\n'
        '\t\tint epctl = dwc2_readl(hsotg->regs + epctl_reg);\n'
        '\n'
        '\t\tif (hs_ep->isochronous) {\n'
        '\t\t\tif (idx == 3)\n'
        '\t\t\t\twbtr(9, (u32)epctl,\n'
        '\t\t\t\t     list_empty(&hs_ep->queue) ? 1 : 0,\n'
        '\t\t\t\t     dwc2_readl(hsotg->regs + DIEPTSIZ(idx)),\n'
        '\t\t\t\t     (hs_ep->interval & 0xff) |\n'
        '\t\t\t\t     (hs_ep->req ? 0x100 : 0) |\n'
        '\t\t\t\t     ((u32)hs_ep->target_frame << 9));\n'
        '\t\t\tif (list_empty(&hs_ep->queue)) {\n',
        'epd entry')
    grep_rep(
        '\t\t\t\tdwc2_hsotg_ctrl_epint(hsotg, hs_ep->index, 1, 0);\n'
        '\t\t\t\treturn;\n'
        '\t\t\t}\n'
        '\t\t\tif (wb_iso_in_epdis_skip) {\n',
        '\t\t\t\tif (idx == 3)\n'
        '\t\t\t\t\twbtr(11, (u32)epctl, 0, 0, 0);\n'
        '\t\t\t\tdwc2_hsotg_ctrl_epint(hsotg, hs_ep->index, 1, 0);\n'
        '\t\t\t\treturn;\n'
        '\t\t\t}\n'
        '\t\t\tif (wb_iso_in_epdis_skip) {\n',
        'epd empty')
    grep_rep(
        '\t\t\t\tif ((u32)epctl & DXEPCTL_EPENA) {\n'
        '\t\t\t\t\t/* XFERCOMPL already retired the request and\n'
        '\t\t\t\t\t * re-armed the next one in this same int.\n'
        '\t\t\t\t\t */\n'
        '\t\t\t\t\treturn;\n'
        '\t\t\t\t}\n',
        '\t\t\t\tif ((u32)epctl & DXEPCTL_EPENA) {\n'
        '\t\t\t\t\t/* XFERCOMPL already retired the request and\n'
        '\t\t\t\t\t * re-armed the next one in this same int.\n'
        '\t\t\t\t\t */\n'
        '\t\t\t\t\tif (idx == 3)\n'
        '\t\t\t\t\t\twbtr(10, wb_epsize, wb_xfersize,\n'
        '\t\t\t\t\t\t     hs_ep->size_loaded, hs_ep->target_frame);\n'
        '\t\t\t\t\treturn;\n'
        '\t\t\t\t}\n',
        'epd ena')
    grep_rep(
        '\t\t\t\tif (!hs_ep->req) {\n'
        '\t\t\t\t\tif (hs_ep->interval == 1)\n',
        '\t\t\t\tif (!hs_ep->req) {\n'
        '\t\t\t\t\tif (idx == 3)\n'
        '\t\t\t\t\t\twbtr(12, wb_epsize, hs_ep->target_frame, 0, 0);\n'
        '\t\t\t\t\tif (hs_ep->interval == 1)\n',
        'epd noreq')
    grep_rep(
        '\t\t\t\tif (wb_xfersize < hs_ep->size_loaded ||\n'
        '\t\t\t\t    !hs_ep->size_loaded) {\n'
        '\t\t\t\t\t/* data moved (or zero-length req): retire */\n',
        '\t\t\t\tif (wb_xfersize < hs_ep->size_loaded ||\n'
        '\t\t\t\t    !hs_ep->size_loaded) {\n'
        '\t\t\t\t\t/* data moved (or zero-length req): retire */\n'
        '\t\t\t\t\tif (idx == 3)\n'
        '\t\t\t\t\t\twbtr(13, wb_xfersize, hs_ep->size_loaded,\n'
        '\t\t\t\t\t\t     wb_epsize, hs_ep->target_frame);\n',
        'epd moved')
    grep_rep(
        '\t\t\t\t} else {\n'
        '\t\t\t\t\t/* nothing moved yet: re-arm same request */\n',
        '\t\t\t\t} else {\n'
        '\t\t\t\t\t/* nothing moved yet: re-arm same request */\n'
        '\t\t\t\t\tif (idx == 3)\n'
        '\t\t\t\t\t\twbtr(14, wb_xfersize, hs_ep->size_loaded,\n'
        '\t\t\t\t\t\t     wb_epsize, hs_ep->target_frame);\n',
        'epd nomove')

    # 5) nak handler
    grep_rep(
        '\tif (!dir_in || !hs_ep->isochronous)\n'
        '\t\treturn;\n'
        '\n'
        '\tif (hs_ep->target_frame == TARGET_FRAME_INITIAL) {\n',
        '\tif (!dir_in || !hs_ep->isochronous)\n'
        '\t\treturn;\n'
        '\n'
        '\tif (hs_ep->index == 3)\n'
        '\t\twbtr(16, hs_ep->target_frame, dwc2_hsotg_read_frameno(hsotg),\n'
        '\t\t     hs_ep->target_frame == TARGET_FRAME_INITIAL,\n'
        '\t\t     hs_ep->interval);\n'
        '\tif (hs_ep->target_frame == TARGET_FRAME_INITIAL) {\n'
        '\t\tif (hs_ep->index == 3)\n'
        '\t\t\twbtr(17, hs_ep->target_frame,\n'
        '\t\t\t     get_ep_head(hs_ep) ? 1 : 0, 0, 0);\n',
        'nak')

    # 6) ep_queue
    grep_rep(
        '\tfirst = list_empty(&hs_ep->queue);\n'
        '\tlist_add_tail(&hs_req->queue, &hs_ep->queue);\n',
        '\tfirst = list_empty(&hs_ep->queue);\n'
        '\tlist_add_tail(&hs_req->queue, &hs_ep->queue);\n'
        '\tif (first && hs_ep->isochronous && hs_ep->dir_in &&\n'
        '\t    hs_ep->index == 3)\n'
        '\t\twbtr(18, req->length, req->actual, hs_ep->target_frame,\n'
        '\t\t     hs_ep->interval);\n',
        'queue first')
    grep_rep(
        '\t\twhile (dwc2_gadget_target_frame_elapsed(hs_ep))\n'
        '\t\t\tdwc2_gadget_incr_frame_num(hs_ep);\n'
        '\n'
        '\t\tif (hs_ep->target_frame != TARGET_FRAME_INITIAL)\n'
        '\t\t\tdwc2_hsotg_start_req(hs, hs_ep, hs_req, false);\n',
        '\t\twhile (dwc2_gadget_target_frame_elapsed(hs_ep))\n'
        '\t\t\tdwc2_gadget_incr_frame_num(hs_ep);\n'
        '\n'
        '\t\tif (hs_ep->index == 3)\n'
        '\t\t\twbtr(19, hs_ep->target_frame,\n'
        '\t\t\t     hs_ep->target_frame != TARGET_FRAME_INITIAL ? 1 : 0,\n'
        '\t\t\t     req->length, 0);\n'
        '\t\tif (hs_ep->target_frame != TARGET_FRAME_INITIAL)\n'
        '\t\t\tdwc2_hsotg_start_req(hs, hs_ep, hs_req, false);\n',
        'queue post')

    # 7) start_next_request
    grep_rep(
        '\tstruct dwc2_hsotg_req *hs_req;\n'
        '\tu32 epmsk_reg = dir_in ? DIEPMSK : DOEPMSK;\n'
        '\n'
        '\tif (!list_empty(&hs_ep->queue)) {\n',
        '\tstruct dwc2_hsotg_req *hs_req;\n'
        '\tu32 epmsk_reg = dir_in ? DIEPMSK : DOEPMSK;\n'
        '\n'
        '\tif (hs_ep->isochronous && dir_in && hs_ep->index == 3) {\n'
        '\t\tstruct dwc2_hsotg_req *wb_h = get_ep_head(hs_ep);\n'
        '\t\twbtr(20, list_empty(&hs_ep->queue) ? 1 : 0,\n'
        '\t\t     hs_ep->target_frame, hs_ep->req ? 1 : 0,\n'
        '\t\t     wb_h ? wb_h->req.length : 0xffffffffu);\n'
        '\t}\n'
        '\tif (!list_empty(&hs_ep->queue)) {\n',
        'start_next')

    # 8) epint sample
    grep_rep(
        '\tints = dwc2_gadget_read_ep_interrupts(hsotg, idx, dir_in);\n'
        '\tctrl = dwc2_readl(hsotg->regs + epctl_reg);\n'
        '\n'
        '\t/* Clear endpoint interrupts */\n',
        '\tints = dwc2_gadget_read_ep_interrupts(hsotg, idx, dir_in);\n'
        '\tctrl = dwc2_readl(hsotg->regs + epctl_reg);\n'
        '\tif (dir_in && idx == 3 && hs_ep)\n'
        '\t\twbtr(1, ints, ctrl, dwc2_readl(hsotg->regs + epsiz_reg),\n'
        '\t\t     dwc2_hsotg_read_frameno(hsotg));\n'
        '\n'
        '\t/* Clear endpoint interrupts */\n',
        'epint')

    # 9) incomplete_isoc_in
    grep_rep(
        '\tfor (idx = 1; idx <= hsotg->num_of_eps; idx++) {\n'
        '\t\ths_ep = hsotg->eps_in[idx];\n'
        '\t\tepctrl = dwc2_readl(hsotg->regs + DIEPCTL(idx));\n'
        '\t\tif ((epctrl & DXEPCTL_EPENA) && hs_ep->isochronous &&\n'
        '\t\t    dwc2_gadget_target_frame_elapsed(hs_ep)) {\n'
        '\t\t\tepctrl |= DXEPCTL_SNAK;\n'
        '\t\t\tepctrl |= DXEPCTL_EPDIS;\n'
        '\t\t\tdwc2_writel(epctrl, hsotg->regs + DIEPCTL(idx));\n'
        '\t\t}\n'
        '\t}\n',
        '\tfor (idx = 1; idx <= hsotg->num_of_eps; idx++) {\n'
        '\t\ths_ep = hsotg->eps_in[idx];\n'
        '\t\tepctrl = dwc2_readl(hsotg->regs + DIEPCTL(idx));\n'
        '\t\tif (idx == 3 && hs_ep)\n'
        '\t\t\twbtr(21, epctrl, hs_ep->target_frame,\n'
        '\t\t\t     dwc2_hsotg_read_frameno(hsotg),\n'
        '\t\t\t     ((epctrl & DXEPCTL_EPENA) && hs_ep->isochronous &&\n'
        '\t\t\t      dwc2_gadget_target_frame_elapsed(hs_ep)) ? 1 : 0);\n'
        '\t\tif ((epctrl & DXEPCTL_EPENA) && hs_ep->isochronous &&\n'
        '\t\t    dwc2_gadget_target_frame_elapsed(hs_ep)) {\n'
        '\t\t\tif (idx == 3)\n'
        '\t\t\t\twbtr(22, epctrl, hs_ep->target_frame, 0, 0);\n'
        '\t\t\tepctrl |= DXEPCTL_SNAK;\n'
        '\t\t\tepctrl |= DXEPCTL_EPDIS;\n'
        '\t\t\tdwc2_writel(epctrl, hsotg->regs + DIEPCTL(idx));\n'
        '\t\t}\n'
        '\t}\n',
        'incompl in')

    # 10) IRQ notable interrupt
    grep_rep(
        '\tgintsts &= gintmsk;\n'
        '\n'
        '\tif (gintsts & GINTSTS_RESETDET) {\n',
        '\tgintsts &= gintmsk;\n'
        '\n'
        '\tif (gintsts & (GINTSTS_INCOMPL_SOIN | GINTSTS_INCOMPL_SOOUT |\n'
        '\t\t       GINTSTS_USBRST | GINTSTS_ENUMDONE |\n'
        '\t\t       GINTSTS_DISCONNINT | GINTSTS_WKUPINT |\n'
        '\t\t       GINTSTS_USBSUSP | GINTSTS_ERLYSUSP))\n'
        '\t\twbtr(30, gintsts, gintmsk, 0, 0);\n'
        '\n'
        '\tif (gintsts & GINTSTS_RESETDET) {\n',
        'irq')

    # 11) ep_enable
    grep_rep(
        '\tcase USB_ENDPOINT_XFER_ISOC:\n'
        '\t\tepctrl |= DXEPCTL_EPTYPE_ISO;\n'
        '\t\tepctrl |= DXEPCTL_SETEVENFR;\n'
        '\t\ths_ep->isochronous = 1;\n'
        '\t\ths_ep->interval = 1 << (desc->bInterval - 1);\n'
        '\t\ths_ep->target_frame = TARGET_FRAME_INITIAL;\n',
        '\tcase USB_ENDPOINT_XFER_ISOC:\n'
        '\t\tepctrl |= DXEPCTL_EPTYPE_ISO;\n'
        '\t\tepctrl |= DXEPCTL_SETEVENFR;\n'
        '\t\ths_ep->isochronous = 1;\n'
        '\t\ths_ep->interval = 1 << (desc->bInterval - 1);\n'
        '\t\ths_ep->target_frame = TARGET_FRAME_INITIAL;\n'
        '\t\tif (dir_in && index == 3)\n'
        '\t\t\twbtr(23, mps, hs_ep->interval, desc->bInterval,\n'
        '\t\t\t     epctrl);\n',
        'ep_enable')

    # 12) ep_disable
    grep_rep(
        '\tctrl = dwc2_readl(hsotg->regs + epctrl_reg);\n'
        '\tctrl &= ~DXEPCTL_EPENA;\n',
        '\tctrl = dwc2_readl(hsotg->regs + epctrl_reg);\n'
        '\tif (dir_in && index == 3)\n'
        '\t\twbtr(24, ctrl, 0, 0, 0);\n'
        '\tctrl &= ~DXEPCTL_EPENA;\n',
        'ep_disable')

    open(GD, 'w', encoding='utf-8', newline='').write(g)
    print('OK: gadget s1d12 isotrace installed')
else:
    print('SKIP: gadget already patched')

# ============================ f_uac2.c ============================
f = open(FU, encoding='utf-8', newline='').read().replace('\r\n', '\n')
if 'WB Stage1d s1d12 isotrace fu' not in f:
    def fu_rep(old, new, tag, count=1):
        global f
        n = f.count(old)
        if n != count:
            raise SystemExit('ERROR fu %s count=%d (want %d): %r' % (tag, n, count, old[:90]))
        f = f.replace(old, new, 1)

    fu_rep(
        'static void\nagdev_iso_fback_complete(struct usb_ep *ep, struct usb_request *req)\n{\n',
        '/* WB Stage1d s1d12 isotrace fu: trace hooks into gadget.c ring */\n'
        'extern void wbtr(u32 ev, u32 a, u32 b, u32 c, u32 d);\n\n'
        'static void\nagdev_iso_fback_complete(struct usb_ep *ep, struct usb_request *req)\n{\n',
        'decl')
    fu_rep(
        '\tstruct audio_dev *agdev = uac2_to_agdev(uac2);\n'
        '\tint status = req->status;\n'
        '\n'
        '\t/* i/f shutting down */\n',
        '\tstruct audio_dev *agdev = uac2_to_agdev(uac2);\n'
        '\tint status = req->status;\n'
        '\n'
        '\twbtr(40, status, req->actual, req->length, 0);\n'
        '\t/* i/f shutting down */\n',
        'fback entry')
    fu_rep(
        '\tuac2_set_fback_frequency(agdev->gadget->speed, agdev->out_ep,\n'
        '\t\t\t\t prm->srate, req->buf);\n',
        '\tuac2_set_fback_frequency(agdev->gadget->speed, agdev->out_ep,\n'
        '\t\t\t\t prm->srate, req->buf);\n'
        '\twbtr(41, *(__le32 *)req->buf, prm->srate, 0, 0);\n',
        'fback value')
    fu_rep(
        '\tstruct uac2_rtd_params *prm = ur->pp;\n'
        '\tstruct snd_uac2_chip *uac2 = prm->uac2;\n'
        '\n'
        '\t/* WB: isoc watch */\n'
        '\twb_iso_tick(prm, status, req);\n',
        '\tstruct uac2_rtd_params *prm = ur->pp;\n'
        '\tstruct snd_uac2_chip *uac2 = prm->uac2;\n'
        '\n'
        '\tif (prm == &uac2->p_prm)\n'
        '\t\twbtr(42, status, req->actual, req->length, prm->hw_ptr);\n'
        '\telse\n'
        '\t\twbtr(43, status, req->actual, req->length, prm->hw_ptr);\n'
        '\t/* WB: isoc watch */\n'
        '\twb_iso_tick(prm, status, req);\n',
        'iso_complete entry')
    fu_rep(
        'exit:\n'
        '\tif (usb_ep_queue(ep, req, GFP_ATOMIC))\n'
        '\t\tdev_err(&uac2->pdev.dev, "%d Error!\\n", __LINE__);\n'
        '\n'
        '\tif (update_alsa)\n',
        'exit:\n'
        '\t{\n'
        '\t\tint wb_q = usb_ep_queue(ep, req, GFP_ATOMIC);\n'
        '\t\tif (wb_q)\n'
        '\t\t\tdev_err(&uac2->pdev.dev, "%d Error!\\n", __LINE__);\n'
        '\t\tif (prm == &uac2->p_prm)\n'
        '\t\t\twbtr(45, (u32)wb_q, req->length, req->actual, 0);\n'
        '\t}\n'
        '\n'
        '\tif (update_alsa)\n',
        'iso_complete exit')
    fu_rep(
        '\tdev_dbg(dev, "WB: set_alt intf=%u alt=%u (ac=%u out=%u in=%u)\\n",\n'
        '\t\t intf, alt, agdev->ac_intf, agdev->as_out_intf,\n'
        '\t\t agdev->as_in_intf);\n',
        '\tdev_dbg(dev, "WB: set_alt intf=%u alt=%u (ac=%u out=%u in=%u)\\n",\n'
        '\t\t intf, alt, agdev->ac_intf, agdev->as_out_intf,\n'
        '\t\t agdev->as_in_intf);\n'
        '\twbtr(44, intf, alt, agdev->as_out_alt, agdev->as_in_alt);\n',
        'set_alt')

    open(FU, 'w', encoding='utf-8', newline='').write(f)
    print('OK: f_uac2 s1d12 isotrace installed')
else:
    print('SKIP: f_uac2 already patched')
