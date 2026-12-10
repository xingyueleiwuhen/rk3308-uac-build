import sys

p = sys.argv[1]
s = open(p, encoding='utf-8').read()


def once(old, new, tag):
    n = s.count(old)
    if n != 1:
        raise SystemExit('ANCHOR FAIL [%s] count=%d' % (tag, n))
    return s.replace(old, new, 1)


# 1) iso_complete: ALSA 未激活时请求仍会被重新 queue。
#    此时 req->buf 可能保留上一条被强杀流残留的满幅采样，必须强制静音。
old = ("\t/* Do nothing if ALSA isn't active */\n"
       "\tif (!substream)\n"
       "\t\tgoto exit;\n")
new = ("\t/* WB popfix3: ISO requests keep being re-queued while ALSA is\n"
       "\t * inactive. Their buffers may hold stale full-scale samples from\n"
       "\t * a previous stream killed without TRIGGER_STOP; force silence so\n"
       "\t * no stale sample reaches the host. Length is clamped to the\n"
       "\t * allocated rbuf size and NULL is checked before memset.\n"
       "\t */\n"
       "\tif (!substream) {\n"
       "\t\tif (req->buf && req->length && prm->max_psize)\n"
       "\t\t\tmemset(req->buf, 0,\n"
       "\t\t\t       min_t(unsigned, req->length, prm->max_psize));\n"
       "\t\tgoto exit;\n"
       "\t}\n")
s = once(old, new, 'iso-complete-inactive')

# 2) set_alt: 在首个 ISO IN 请求 queue 之前清零 playback rbuf。
#    锚点用 for + 循环体内唯一行，stop-fix 不改这段。
old = ("\tfor (i = 0; i < USB_XFERS; i++) {\n"
       "\t\tif (!prm->ureq[i].req) {\n")
new = ("\t/* WB popfix3: zero ISO IN rbuf before the first queue.\n"
       "\t * At set_alt time ALSA has not STARTed; the first ISO packet\n"
       "\t * would otherwise carry stale/full-scale samples (observed as\n"
       "\t * peak=28006 at t=0.001s). Guarded by NULL/size checks and logged\n"
       "\t * so dmesg can prove the fix executed.\n"
       "\t */\n"
       "\tif (intf == agdev->as_in_intf && prm->rbuf && prm->max_psize) {\n"
       "\t\tmemset(prm->rbuf, 0, prm->max_psize * USB_XFERS);\n"
       "\t\tdev_info(dev, \"WB: popfix3 clear ISO IN rbuf (%d x %d)\\n\",\n"
       "\t\t\t prm->max_psize, USB_XFERS);\n"
       "\t}\n\n"
       "\tfor (i = 0; i < USB_XFERS; i++) {\n"
       "\t\tif (!prm->ureq[i].req) {\n")
s = once(old, new, 'set-alt-clear')

assert s.count('WB popfix3') == 2, 'duplicate/missing marker'
assert s.count('{') - s.count('}') == 0, 'brace imbalance'

open(p, 'w', encoding='utf-8', newline='').write(s)
print('popfix3 applied:', p)
