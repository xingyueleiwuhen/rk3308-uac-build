import sys
p = sys.argv[1]
s = open(p, encoding='utf-8').read()

# 根因: agdev_set_alt 在主机 set_alt 时就把 rbuf queue 到 ISO IN 端点,
# 此时 ALSA playback 尚未 START, rbuf 是未初始化/残留内存 -> 第一个 ISO 包随机满幅爆音.
# 修复: 在 queue 之前, 对 playback (p_prm, as_in_intf) 的 rbuf 清零.
old = '''	prm->ep_enabled = true;
	usb_ep_enable(ep);

	for (i = 0; i < USB_XFERS; i++) {'''

new = '''	prm->ep_enabled = true;
	usb_ep_enable(ep);

	/* WorkBuddy popfix: clear ISO IN buffer before first queue.
	 * At set_alt time ALSA has not STARTed yet, so rbuf still holds
	 * uninitialized/stale data. Queueing it produces a random full-scale
	 * pop in the first ISO packet (observed at t=0.001s on host capture).
	 * Zero it here so the first packets are silence.
	 */
	if (intf == agdev->as_in_intf)
		memset(prm->rbuf, 0, prm->max_psize * USB_XFERS);

	for (i = 0; i < USB_XFERS; i++) {'''

assert s.count(old) == 1, 'anchor count=%d' % s.count(old)
s = s.replace(old, new, 1)
open(p, 'w', encoding='utf-8', newline='').write(s)
print('popfix2 applied:', p)
