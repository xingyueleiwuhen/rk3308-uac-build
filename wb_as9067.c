/*
 * as9067.c - minimal compatible driver for ATS9607 touch-key + LED controller
 *
 * Reverse-engineered from the vendor's built-in "dhd-as9067" driver:
 *   - i2c addr 0x11, 8-bit register / 8-bit value regmap
 *   - probe: regmap_write(0x33, 1) to wake the chip, then read version @0x25
 *   - sysfs "as9067_dbg": "w <reg> <val>" / "r <reg>" hex passthrough
 *     (vendor scripts use: echo w 31 2 > /sys/as9067/as9067_dbg)
 *
 * Purpose: restore /sys/as9067/as9067_dbg so /etc/init.d/S11led works again.
 */
#include <linux/module.h>
#include <linux/kernel.h>
#include <linux/i2c.h>
#include <linux/regmap.h>
#include <linux/slab.h>
#include <linux/delay.h>
#include <linux/kobject.h>
#include <linux/sysfs.h>
#include <linux/of_device.h>
#include <linux/regulator/consumer.h>

#define AS9067_REG_POWER	0x33
#define AS9067_REG_VERSION	0x25
#define AS9067_VER_MIN		9
#define AS9067_VER_MAX		12

struct as9067 {
	struct i2c_client *client;
	struct regmap *regmap;
	struct kobject *kobj;
	struct regulator *vdd;
};

static struct as9067 *as9067_dev;

static ssize_t as9067_dbg_show(struct kobject *kobj,
			      struct kobj_attribute *attr, char *buf)
{
	struct as9067 *ts = as9067_dev;
	int ret;
	unsigned int val;

	if (!ts || !ts->regmap)
		return scnprintf(buf, PAGE_SIZE, "as9067 is NULL\n");

	ret = regmap_read(ts->regmap, AS9067_REG_VERSION, &val);
	if (ret)
		return scnprintf(buf, PAGE_SIZE, "read 0x%02x failed %d\n",
				 AS9067_REG_VERSION, ret);

	return scnprintf(buf, PAGE_SIZE, "version=0x%02x (%d)\n", val, val);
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
		ret = regmap_write(ts->regmap, reg, val);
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
	ts->regmap = devm_regmap_init_i2c(client, &as9067_regmap_config);
	if (IS_ERR(ts->regmap)) {
		ret = PTR_ERR(ts->regmap);
		dev_err(&client->dev, "regmap init failed %d\n", ret);
		return ret;
	}
	i2c_set_clientdata(client, ts);

	/*
	 * The board powers the chip from the PMIC LDO4 rail. The vendor dtb
	 * only gives LDO_REG4 a name + voltage range (no regulator-always-on,
	 * no DT consumer), so as soon as the rk8xx regulator driver exists the
	 * regulator core switches it off in regulator_disable_unused() and the
	 * chip loses VDD -> i2c 0x11 stops ACKing. Claim the rail by name here
	 * so it stays enabled while our driver is bound.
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

	/* wake the chip up, same as vendor probe */
	ret = regmap_write(ts->regmap, AS9067_REG_POWER, 1);
	if (ret) {
		dev_err(&client->dev,
			"as9067 wirite power state error (%d), chip may be unpowered\n",
			ret);
		/* keep going: dbg node is still useful for manual retry */
	}

	usleep_range(1000, 2000);

	ret = regmap_read(ts->regmap, AS9067_REG_VERSION, &ver);
	if (ret)
		dev_err(&client->dev, "as9067 version read error %d\n", ret);
	else if (ver < AS9067_VER_MIN || ver > AS9067_VER_MAX)
		dev_warn(&client->dev,
			 "as9067 version not match,current is %d\n", ver);
	else
		dev_info(&client->dev,
			 "as9067 version is match,current is %d\n", ver);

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

	as9067_dev = ts;
	dev_info(&client->dev, "as9067 (ATS9607) ready, dbg at /sys/as9067/as9067_dbg\n");
	return 0;
}

static int as9067_remove(struct i2c_client *client)
{
	struct as9067 *ts = i2c_get_clientdata(client);

	if (ts && ts->kobj) {
		sysfs_remove_file(ts->kobj, &as9067_dbg_attr.attr);
		kobject_put(ts->kobj);
		ts->kobj = NULL;
	}
	as9067_dev = NULL;
	if (ts && ts->vdd) {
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

MODULE_DESCRIPTION("Minimal ATS9607 (as9067) touch-key/LED controller driver");
MODULE_LICENSE("GPL v2");
