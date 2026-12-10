import sys
p = sys.argv[1]
s = open(p, encoding='utf-8').read()

old = '''	/* Reset */
	prm->hw_ptr = 0;

	switch (cmd) {
	case SNDRV_PCM_TRIGGER_START:
	case SNDRV_PCM_TRIGGER_RESUME:
		prm->ss = substream;
		break;'''

new = '''	/* Reset */
	prm->hw_ptr = 0;

	/* WorkBuddy: clear playback buffer on START too.
	 * The first ISO IN packet can be sent before ALSA delivers data;
	 * without this, stale buffer contents (from a prior killed stream)
	 * leak to the host as a full-scale click/pop at stream start.
	 */
	if (substream->stream == SNDRV_PCM_STREAM_PLAYBACK &&
	    (cmd == SNDRV_PCM_TRIGGER_START ||
	     cmd == SNDRV_PCM_TRIGGER_RESUME))
		memset(prm->rbuf, 0, prm->max_psize * USB_XFERS);

	switch (cmd) {
	case SNDRV_PCM_TRIGGER_START:
	case SNDRV_PCM_TRIGGER_RESUME:
		prm->ss = substream;
		break;'''

assert s.count(old) == 1, 'anchor count=%d' % s.count(old)
s = s.replace(old, new, 1)
open(p, 'w', encoding='utf-8', newline='').write(s)
print('pop-fix applied:', p)
