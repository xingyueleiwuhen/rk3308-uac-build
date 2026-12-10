import sys
p = sys.argv[1]
s = open(p, encoding='utf-8').read()

# 根因: agdev_set_alt 在主机 set_alt 时就把 rbuf queue 到 ISO IN 端点,
# 此时 ALSA playback 尚未 START, rbuf 是未初始化/残留内存 -> 第一个 ISO 包随机满幅爆音.
# 修复: 在 set_alt 的 usb_ep_queue for 循环前清零 playback(as_in_intf) 的 rbuf.
# 锚点: 用 for 循环 + 循环体内唯一行 "req->buf = prm->rbuf + i * prm->max_psize" 联合定位,
#       前置所有补丁(feedback/fu/stop/puxu/iso-reset)均不改这段, 保证唯一.

# 定位 req->buf 那一行, 再往回找最近的 "for (i = 0; i < USB_XFERS; i++) {"
buf_marker = 'req->buf = prm->rbuf + i * prm->max_psize;'
idx = s.find(buf_marker)
if idx < 0:
    raise SystemExit('ANCHOR FAIL: req->buf marker not found')
for_marker = '\tfor (i = 0; i < USB_XFERS; i++) {'
fpos = s.rfind(for_marker, 0, idx)
if fpos < 0:
    raise SystemExit('ANCHOR FAIL: for-loop before req->buf not found')
# 确认这个 for 循环在 set_alt 内 (agdev_set_alt 之前无其它同名循环干扰: 用 rfind 已取最近的)
insert = ('\t/* WorkBuddy popfix2: clear ISO IN buffer before first queue.\n'
          '\t * At set_alt time ALSA has not STARTed yet; rbuf holds stale\n'
          '\t * data and the first ISO IN packet carries a random full-scale\n'
          '\t * pop. Zero playback rbuf so the first packets are silence.\n'
          '\t */\n'
          '\tif (intf == agdev->as_in_intf)\n'
          '\t\tmemset(prm->rbuf, 0, prm->max_psize * USB_XFERS);\n\n')
s = s[:fpos] + insert + s[fpos:]
# 幂等保护
assert s.count('WorkBuddy popfix2') == 1, 'duplicate insert'
open(p, 'w', encoding='utf-8', newline='').write(s)
print('popfix2 applied at offset', fpos)
