#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WB patch: add the minimal ATS9607 (as9067) i2c driver to the kernel tree.

Why: the official Rockchip kernel has no as9067 driver, so the touch-key /
LED controller on i2c2 (0x11) is never woken up. That kills both the LED
ring (/sys/as9067/as9067_dbg missing -> /etc/init.d/S11led can't run) and
the m1-touch-key input device.

This script:
  1. copies wb_as9067.c -> <kernel>/drivers/misc/as9067.c
  2. adds "config AS9067" to drivers/misc/Kconfig
  3. adds obj-$(CONFIG_AS9067) += as9067.o to drivers/misc/Makefile
  4. appends CONFIG_AS9067=y to the given defconfig

Usage:
  python wb_add_as9067.py <kernel_root> <defconfig_path> [src_c]
"""
import os
import shutil
import sys

KCONFIG_ENTRY = """
config AS9067
	tristate "A1semi AS9067D touch-key/LED controller"
	depends on I2C
	select REGMAP_I2C
	help
	  Compatible driver for the A1semi AS9067D touch-key and LED
	  controller used on the RK3308 M1 board (compatible "dhd-as9067").
	  Exposes /sys/as9067/as9067_dbg, m1-touch-key input and m1_led1..8.
"""

# kernel options required by the full as9067 driver (input + LED class)
REQUIRED_CONFIGS = [
	"CONFIG_INPUT=y",
	"CONFIG_LEDS_CLASS=y",
	"CONFIG_REGMAP_I2C=y",
]

def ensure_configs(defconfig_path):
	text = read(defconfig_path)
	added = []
	for line in REQUIRED_CONFIGS:
		key = line.split('=')[0]
		if key + '=' not in text:
			if not text.endswith('\n'):
				text += '\n'
			text += line + '\n'
			added.append(line)
	write(defconfig_path, text)
	return added

MAKEFILE_LINE = "obj-$(CONFIG_AS9067)\t+= as9067.o\n"


def read(p):
    with open(p, 'r', encoding='utf-8', errors='replace') as f:
        return f.read()


def write(p, s):
    with open(p, 'w', encoding='utf-8', newline='\n') as f:
        f.write(s)


def main():
    if len(sys.argv) < 3:
        print('usage: %s <kernel_root> <defconfig_path> [src_c]' % sys.argv[0])
        return 2
    root = sys.argv[1]
    defconfig = sys.argv[2]
    src = sys.argv[3] if len(sys.argv) > 3 else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), 'wb_as9067.c')

    dst = os.path.join(root, 'drivers', 'misc', 'as9067.c')
    if not os.path.isdir(os.path.dirname(dst)):
        print('ERROR: %s not found, wrong kernel root?' % os.path.dirname(dst))
        return 1
    if not os.path.isfile(src):
        print('ERROR: source %s not found' % src)
        return 1
    shutil.copyfile(src, dst)
    print('copied -> %s (%d bytes)' % (dst, os.path.getsize(dst)))

    kconfig = os.path.join(root, 'drivers', 'misc', 'Kconfig')
    text = read(kconfig)
    if 'config AS9067' not in text:
        idx = text.rfind('endmenu')
        if idx < 0:
            print('ERROR: endmenu not found in %s' % kconfig)
            return 1
        text = text[:idx] + KCONFIG_ENTRY.strip('\n') + '\n\n' + text[idx:]
        write(kconfig, text)
        print('Kconfig: added config AS9067')
    else:
        print('Kconfig: already present')

    mk = os.path.join(root, 'drivers', 'misc', 'Makefile')
    text = read(mk)
    if 'as9067.o' not in text:
        if not text.endswith('\n'):
            text += '\n'
        text += MAKEFILE_LINE
        write(mk, text)
        print('Makefile: added as9067.o')
    else:
        print('Makefile: already present')

    added = ensure_configs(defconfig)
    for line in added:
        print('defconfig: added %s' % line)

    text = read(defconfig)
    if 'CONFIG_AS9067=y' not in text:
        if not text.endswith('\n'):
            text += '\n'
        text += 'CONFIG_AS9067=y\n'
        write(defconfig, text)
        print('defconfig: CONFIG_AS9067=y')
    else:
        print('defconfig: CONFIG_AS9067 already present')

    print('done')
    return 0


if __name__ == '__main__':
    sys.exit(main())
