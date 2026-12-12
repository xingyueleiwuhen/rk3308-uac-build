/*
 * as9067.c - compatible driver for A1semi AS9067D touch-key + LED controller
 *
 * Reverse-engineered from the vendor's built-in "dhd-as9067" driver in the
 * original RK3308 boot.img (capstone, kernel code 0x2ef000-0x2f1000).
 * See knowledge base section 8.5/8.6/8.7 for the full evidence.
 *
 *   - i2c2, 7-bit addr 0x11, regmap reg_bits=8 / val_bits=8
 *   - probe: regmap_write(0x33,1) wake -> regmap_read(0x25) version 9-12
 *   - key:  workqueue polls 0x26 -> input_report_key on "m1-touch-key"
 *   - LED:  8x led_classdev "m1_led1..8", read-modify-write on 0x31
 *           bit mask 0xfe/0xfd/0xfb/0xf7/0xef/0xdf/0xbf/0x7f (bit0-7,
 *           active low: clear bit = on)
 *   - sysfs "/sys/as9067/as9067_dbg": "w <reg> <val>" / "r <reg>"
 *     (vendor S11led: echo w 31 2 = solid green, w 32 2 = breathing green)
 *
 * NOTE: the chip is an A1semi AS9067D 8051-core capacitive-touch MCU
 * (TSSOP28, 4MHz crystal). "ATS9607" only appears as a driver log string.
 */

#include <linux/module.h>
#include <linux/kernel.h>
#include <linux/i2c.h>
#include <linux/regmap.h>
#include <linux/slab.h>
#include <linux/delay.h>
#include <linux/jiffies.h>
#include <linux/kobject.h>
#include <linux/sysfs.h>
#include <linux/of_device.h>
#include <linux/regulator/consumer.h>
#include <linux/input.h>
#include <linux/leds.h>
#include <linux/workqueue.h>
#include <linux/mutex.h>

/* Physical I2C registers (verified by firmware RE) */
#define AS9067_REG_VERSION	0x25	/* R: firmware version, probe expects 9-12 (or 0) */
#define AS9067_REG_KEY		0x26	/* R: touch-key event code */
#define AS9067_REG_LED		0x31	/* R/W: LED state bitmap, active low */
#define AS9067_REG_LED_MODE	0x32	/* W: LED mode (breathing etc.) */
#define AS9067_REG_POWER	0x33	/* R/W: power/wake status */
#define AS9067_REG_LED_RST	0x34	/* W: LED reset clear */

#define AS9067_VER_MIN		9
#define AS9067_VER_MAX		12
#define AS9067_NUM_LEDS		8
#define AS9067_POLL_MS		20	/* touch-key poll period */

/* 0x26 event code -> input keycode (firmware RE, section 8.5; semantics unconfirmed) */
static const struct {
	u8 event;
	u16 keycode;
} as9067_key_map[] = {
	{ 0x81, 0x74 },
	{ 0x82, 0xa9 },
	{ 0x84, 0xcf },
	{ 0x88, 0x71 },
	{ 0x90, 0x73 },
	{ 0xa0, 0x72 },
	{ 0xc0, 0xa7 },
};

struct as9067_led {
	struct led_classdev cdev;
	struct as9067 *ts;
	int index;			/* 0..7 -> bit index in REG_LED */
};

struct as9067 {
	struct i2c_client *client;
	struct regmap *regmap;
	struct kobject *kobj;
	struct regulator *vdd;
	struct input_dev *input;
	struct delayed_work work;
	struct mutex lock;		/* protects REG_LED read-modify-write */
	struct as9067_led leds[AS9067_NUM_LEDS];
	int last_key;			/* 0 = no key currently pressed */
	unsigned int led_cache;		/* cached REG_LED value */
};

static struct as9067 *as9067_dev;

/* ---------- sysfs dbg (S11led compat) ---------- */

static ssize_t as9067_dbg_show(struct kobject *kobj,
			      struct kobj_attribute *attr, char *buf)
{
	struct as9067 *ts = as9067_dev;
	int ret;
	unsigned int val, key, pwr;

	if (!ts || !ts->regmap)
		return scnprintf(buf, PAGE_SIZE, "as9067 is NULL\n");

	ret = regmap_read(ts->regmap, AS9067_REG_VERSION, &val);
	if (ret)
		return scnprintf(buf, PAGE_SIZE, "read 0x%02x failed %d\n",
				 AS9067_REG_VERSION, ret);

	regmap_read(ts->regmap, AS9067_REG_POWER, &pwr);
	regmap_read(ts->regmap, AS9067_REG_KEY, &key);

	return scnprintf(buf, PAGE_SIZE,
		"version=0x%02x (%d) power=0x%02x key=0x%02x\n",
		val, val, pwr, key);
}

static ssize_t as9067_dbg_store(struct kobject *kobj,
			       struct kobj_attribute *attr,
			       const char *buf, size_t count)
{
	struct as9067 *ts = as9067_dev;
	char cmd;
	unsigned int reg, val = 0;
	int n, ret;

	if (!ts || !ts->regmap) {
		pr_err("as9067: ts->regmap is NULL\n");
		return -ENODEV;
	}

	n = sscanf(buf, "%c %x %x", &cmd, &reg, &val);
	if (n < 2) {
		dev_err(&ts->client->dev, "cmd parse error: %s", buf);
		return -EINVAL;
	}
	if (reg > 0xff || val > 0xff) {
		dev_err(&ts->client->dev, "reg/val out of range\n");
		return -EINVAL;
	}

	if (cmd == 'w' || cmd == 'W') {
		if (n < 3) {
			dev_err(&ts->client->dev, "cmd : write error\n");
			return -EINVAL;
		}
		/* keep LED cache in sync when S11led writes REG_LED directly */
		mutex_lock(&ts->lock);
		ret = regmap_write(ts->regmap, reg, val);
		if (!ret && reg == AS9067_REG_LED)
			ts->led_cache = val;
		mutex_unlock(&ts->lock);
		if (ret) {
			dev_err(&ts->client->dev,
				"register write to 0x%02X failed (error %d), val=%d\n",
				reg, ret, val);
			return ret;
		}
		dev_info(&ts->client->dev, "w 0x%02x <- 0x%02x\n", reg, val);
	} else if (cmd == 'r' || cmd == 'R') {
		ret = regmap_read(ts->regmap, reg, &val);
		if (ret) {
			dev_err(&ts->client->dev, "cmd : read error %d\n", ret);
			return ret;
		}
		dev_info(&ts->client->dev, "r 0x%02x = 0x%02x\n", reg, val);
	} else {
		dev_err(&ts->client->dev, "unknown cmd %c\n", cmd);
		return -EINVAL;
	}

	return count;
}

static struct kobj_attribute as9067_dbg_attr =
	__ATTR(as9067_dbg, 0644, as9067_dbg_show, as9067_dbg_store);

/* ---------- LED classdev ---------- */

static void as9067_led_set(struct led_classdev *led_cdev,
			   enum led_brightness brightness)
{
	struct as9067_led *led = container_of(led_cdev, struct as9067_led, cdev);
	struct as9067 *ts = led->ts;
	unsigned int val;
	int ret;

	mutex_lock(&ts->lock);
	ret = regmap_read(ts->regmap, AS9067_REG_LED, &val);
	if (ret) {
		dev_err(&ts->client->dev, "led read failed %d\n", ret);
		mutex_unlock(&ts->lock);
		return;
	}
	/* active low: clear bit to turn on, set bit to turn off */
	if (brightness)
		val &= ~(1u << led->index);
	else
		val |= (1u << led->index);
	ret = regmap_write(ts->regmap, AS9067_REG_LED, val);
	if (ret)
		dev_err(&ts->client->dev, "led write failed %d\n", ret);
	else
		ts->led_cache = val;
	mutex_unlock(&ts->lock);
}

static int as9067_leds_init(struct as9067 *ts)
{
	int i, ret = 0;

	for (i = 0; i < AS9067_NUM_LEDS; i++) {
		struct as9067_led *led = &ts->leds[i];

		led->ts = ts;
		led->index = i;
		led->cdev.name = kasprintf(GFP_KERNEL, "m1_led%d", i + 1);
		if (!led->cdev.name) {
			ret = -ENOMEM;
			goto err_unwind;
		}
		led->cdev.brightness_set = as9067_led_set;
		led->cdev.max_brightness = 1;	/* firmware only has on/off bitmap */
		ret = led_classdev_register(&ts->client->dev, &led->cdev);
		if (ret) {
			dev_err(&ts->client->dev,
				"led m1_led%d register failed %d\n", i + 1, ret);
			kfree(led->cdev.name);
			led->cdev.name = NULL;
			goto err_unwind;
		}
	}
	return 0;

err_unwind:
	while (--i >= 0) {
		struct as9067_led *led = &ts->leds[i];
		if (led->cdev.name) {
			led_classdev_unregister(&led->cdev);
			kfree(led->cdev.name);
			led->cdev.name = NULL;
		}
	}
	return ret;
}

static void as9067_leds_exit(struct as9067 *ts)
{
	int i;

	for (i = 0; i < AS9067_NUM_LEDS; i++) {
		struct as9067_led *led = &ts->leds[i];
		if (led->cdev.name) {
			led_classdev_unregister(&led->cdev);
			kfree(led->cdev.name);
			led->cdev.name = NULL;
		}
	}
}

/* ---------- touch-key input + polling work ---------- */

static int as9067_input_init(struct as9067 *ts)
{
	struct input_dev *input;
	int i, ret;

	input = input_allocate_device();
	if (!input)
		return -ENOMEM;

	input->name = "m1-touch-key";
	input->phys = "as9067/input0";
	input->dev.parent = &ts->client->dev;
	input->id.bustype = BUS_I2C;
	input->id.vendor = 0x0001;
	input->id.product = 0x9067;
	input->id.version = 0x0001;

	for (i = 0; i < ARRAY_SIZE(as9067_key_map); i++)
		input_set_capability(input, EV_KEY, as9067_key_map[i].keycode);

	ret = input_register_device(input);
	if (ret) {
		dev_err(&ts->client->dev, "input register failed %d\n", ret);
		input_free_device(input);
		return ret;
	}
	ts->input = input;
	return 0;
}

static void as9067_work(struct work_struct *work)
{
	struct as9067 *ts = container_of(to_delayed_work(work),
					 struct as9067, work);
	unsigned int status, event;
	int ret, i, key = 0;

	/* firmware retry logic: status must be 1 or 2, else wake twice */
	ret = regmap_read(ts->regmap, AS9067_REG_POWER, &status);
	if (!ret && (status & 0xff) != 1 && (status & 0xff) != 2) {
		regmap_write(ts->regmap, AS9067_REG_POWER, 1);
		regmap_write(ts->regmap, AS9067_REG_POWER, 1);
		dev_warn(&ts->client->dev, "work enable as9067 again.\n");
	}

	ret = regmap_read(ts->regmap, AS9067_REG_KEY, &event);
	if (!ret) {
		event &= 0xff;
		for (i = 0; i < ARRAY_SIZE(as9067_key_map); i++) {
			if (as9067_key_map[i].event == event) {
				key = as9067_key_map[i].keycode;
				break;
			}
		}
		/* release previous key before pressing new one (matches
		 * firmware's "(0,0) then (1,key)" branch on 0x82/0x84) */
		if (key != ts->last_key) {
			if (ts->last_key)
				input_report_key(ts->input, ts->last_key, 0);
			if (key)
				input_report_key(ts->input, key, 1);
			input_sync(ts->input);
			ts->last_key = key;
		}
	}

	schedule_delayed_work(&ts->work, msecs_to_jiffies(AS9067_POLL_MS));
}

/* ---------- probe / remove ---------- */

static const struct regmap_config as9067_regmap_config = {
	.reg_bits = 8,
	.val_bits = 8,
	.max_register = 0xff,
	.cache_type = REGCACHE_NONE,
};

static int as9067_probe(struct i2c_client *client,
			const struct i2c_device_id *id)
{
	struct as9067 *ts;
	unsigned int ver = 0;
	int ret;

	ts = devm_kzalloc(&client->dev, sizeof(*ts), GFP_KERNEL);
	if (!ts)
		return -ENOMEM;

	ts->client = client;
	mutex_init(&ts->lock);
	ts->regmap = devm_regmap_init_i2c(client, &as9067_regmap_config);
	if (IS_ERR(ts->regmap)) {
		ret = PTR_ERR(ts->regmap);
		dev_err(&client->dev, "regmap init failed %d\n", ret);
		return ret;
	}
	i2c_set_clientdata(client, ts);

	/*
	 * Extra safety (vendor driver does NOT do this): on our PMIC-enabled
	 * kernel the regulator core may switch off LDO4 because the vendor dtb
	 * gives it no always-on flag and no DT consumer. Claim it so the rail
	 * stays up while this driver is bound.
	 */
	ts->vdd = regulator_get(NULL, "ldo4");
	if (IS_ERR(ts->vdd)) {
		dev_warn(&client->dev, "claim ldo4 failed (%ld), continuing\n",
			 PTR_ERR(ts->vdd));
		ts->vdd = NULL;
	} else {
		ret = regulator_enable(ts->vdd);
		if (ret)
			dev_warn(&client->dev, "enable ldo4 failed %d\n", ret);
		else
			dev_info(&client->dev, "ldo4 enabled\n");
		usleep_range(2000, 3000);
	}

	/* wake the chip up, same as vendor probe (no delay before version read) */
	ret = regmap_write(ts->regmap, AS9067_REG_POWER, 1);
	if (ret) {
		dev_err(&client->dev,
			"as9067 wirite power state error (%d), chip may be unpowered\n",
			ret);
		/* keep going: dbg node remains useful for manual retry */
	}

	ret = regmap_read(ts->regmap, AS9067_REG_VERSION, &ver);
	if (ret) {
		dev_err(&client->dev, "as9067 version read error %d\n", ret);
	} else if (ver != 0 && ((ver - AS9067_VER_MIN) & 0xff) >
				(AS9067_VER_MAX - AS9067_VER_MIN)) {
		dev_warn(&client->dev,
			 "as9067 version not match,current is %d\n", ver);
	} else {
		dev_info(&client->dev,
			 "as9067 version is match,current is %d\n", ver);
	}

	/* expose sysfs dbg first so S11led can drive the LED ring */
	ts->kobj = kobject_create_and_add("as9067", NULL);
	if (!ts->kobj) {
		dev_err(&client->dev, "create as9067 sysfs error\n");
		return -ENOMEM;
	}
	ret = sysfs_create_file(ts->kobj, &as9067_dbg_attr.attr);
	if (ret) {
		dev_err(&client->dev, "create as9067_dbg failed %d\n", ret);
		kobject_put(ts->kobj);
		ts->kobj = NULL;
		return ret;
	}

	/* input device for capacitive touch keys */
	ret = as9067_input_init(ts);
	if (ret)
		dev_warn(&client->dev, "touch-key input init failed %d\n", ret);

	/* 8x LED classdev m1_led1..8 */
	ret = as9067_leds_init(ts);
	if (ret)
		dev_warn(&client->dev, "LED classdev init failed %d\n", ret);

	/* polling work for keys + wake retry */
	INIT_DELAYED_WORK(&ts->work, as9067_work);
	schedule_delayed_work(&ts->work, msecs_to_jiffies(AS9067_POLL_MS));

	as9067_dev = ts;
	dev_info(&client->dev,
		 "as9067 (AS9067D) ready: /sys/as9067/as9067_dbg, m1-touch-key, m1_led1..8\n");
	return 0;
}

static int as9067_remove(struct i2c_client *client)
{
	struct as9067 *ts = i2c_get_clientdata(client);

	cancel_delayed_work_sync(&ts->work);
	as9067_leds_exit(ts);
	if (ts->input) {
		input_unregister_device(ts->input);
		ts->input = NULL;
	}
	if (ts->kobj) {
		sysfs_remove_file(ts->kobj, &as9067_dbg_attr.attr);
		kobject_put(ts->kobj);
		ts->kobj = NULL;
	}
	as9067_dev = NULL;
	if (ts->vdd) {
		regulator_disable(ts->vdd);
		regulator_put(ts->vdd);
		ts->vdd = NULL;
	}
	return 0;
}

static const struct of_device_id as9067_of_match[] = {
	{ .compatible = "dhd-as9067" },
	{ }
};
MODULE_DEVICE_TABLE(of, as9067_of_match);

static const struct i2c_device_id as9067_id[] = {
	{ "as9067", 0 },
	{ }
};
MODULE_DEVICE_TABLE(i2c, as9067_id);

static struct i2c_driver as9067_driver = {
	.driver = {
		.name = "as9067",
		.owner = THIS_MODULE,
		.of_match_table = as9067_of_match,
	},
	.probe = as9067_probe,
	.remove = as9067_remove,
	.id_table = as9067_id,
};

module_i2c_driver(as9067_driver);

MODULE_DESCRIPTION("A1semi AS9067D touch-key/LED controller driver");
MODULE_LICENSE("GPL v2");
