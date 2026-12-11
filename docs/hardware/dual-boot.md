# Dual boot with Android

`scripts/install-openduo.sh --dual-boot` ([INSTALL.md](../INSTALL.md), "Dual
boot with Android") keeps Android beside OpenDuo and writes one boot image
into `boot_a` and `boot_b`: Android's own boot image with the WOA Project's
UEFI and OpenDuo's boot menu added (`scripts/duo2-dualboot-image`). After
the bootloader's unlocked warning the menu shows OpenDuo, Android and
Android recovery; Volume Up / Down move the highlight, Power starts the
highlighted entry, and with no key the default (OpenDuo) starts after a
3 second countdown. On a Surface Duo 2 with Microsoft's 2023.501.541 boot
image and the WOA UEFI 2611.01 every entry, the countdown, restarts from
both systems and Android's factory reset and first start work ("Tested on a
phone", below); several install paths and the ways back are not tested yet.

## How it works

**The image.** The patch is the WOA Project's
SurfaceDuoDualBootKernelImagePatcher (MIT), ported to Python: the kernel's
first instruction becomes a branch to 0x40, the header's reserved words get
the UEFI's stack base (0x9FC41000), its size (0x2BF000) and the kernel's
length, and the UEFI FD is appended to the kernel. The WOA code at 0x40
tests the hinge's hall sensor; OpenDuo puts a short head there instead
(0x40-0x57; 0x58-0x9F stays the WOA code that copies the UEFI to its stack
base and starts it). The menu follows the UEFI at the end of the kernel
field: its code, zeros up to a 16-byte boundary and a 16 KiB stack of
zeros. The bootloader copies the whole kernel field to the load address
(0xA0080000), so the menu runs from there; with Microsoft's 2023.501.541
kernel it starts at 0x2CD6A00 of the kernel field, past the kernel's
`image_size` (0x2C76000). The ramdisk, the command line and the OS version
are Android's, unchanged.

| `duo2-dualboot-image`, from 2023.501.541's `boot.img` and the 2611.01 FD | sha256 |
|---|---|
| the default (the boot menu, the settings tested) | `0abfef3c32f1e313da2096845750864297285a183cdb0d1cf77ce43180183378` |
| `--select hinge` (the WOA Project's own prebuilt image) | `4edb8816c803104ab6191926e4bc7686bc8cd21dc6ccbd7c4045349d4a6340ec` |
| `--select hinge --open-boots android` | `d91c635822e68872b2aa4224deba30139d30fcce74273796b45d68d1860ce08a` |

`--select hinge` is a developer check: that the port rebuilds the WOA
Project's image byte for byte. It does not choose on a Surface Duo 2 (the
hall bit reads "open" at every normal start). The tool refuses an FD other
than the pinned one unless `--any-fd` is given.

**The menu** is freestanding C (`scripts/dualboot-menu/menu.c`, built by
`build-menu` with clang 18 into one position-independent `.text`; its bytes
are kept in `duo2-dualboot-image`). It uses no floating-point or SIMD
register and writes no system register; it reads CNTVCT_EL0 and CNTFRQ_EL0
(19.2 MHz when CNTFRQ is 0 or outside 1-100 MHz). The MMU and the caches
stay off, as the bootloader leaves them. Its pictures are drawn at build
time (`make-art.py`, Pillow, Cantarell) into `art.h` as run-length codes.
The first frame is estimated at 0.1-0.22 s with the caches off; after it
only what changes is drawn again (the countdown's bar 20 times a second,
the two cards on a move).

**The keys** are read over SPMI from the PMIC arbiter (version 5) through
its observer channel: Volume Up as PM8350 GPIO 6, Volume Down and Power
from PMK8350's PON. Only read commands are sent, to those two peripherals.
Keys held when the menu appears do not count until they are released, and a
press shorter than one 10 ms sample does not count.

**The display** is the splash region the bootloader names in the device
tree (`/reserved-memory/splash_region`): the menu draws into the frame the
UEFI and the bootloader use, which the panel keeps showing (command mode
with auto refresh). The `--menu-fb-*` options are for another firmware's
framebuffer.

**Starting a system.** OpenDuo: the WOA code's path, the UEFI copied and
started. Android: x0-x3 and sp as the bootloader left them, then the
kernel's own first branch. Android recovery: Android's path with every
`androidboot.force_normal_boot=1` in `/chosen/bootargs` overwritten by
spaces in place; Android's recovery-as-boot `init` then starts the
recovery.

**Fallbacks.** Every wait has a time limit. No key: the default after the
countdown (1-60 s, `--menu-timeout`). A volume key stops the countdown;
then 60 s without Power start the default (not the highlighted entry),
every press starting the 60 s again, at most 10 minutes in all. When the
bootloader started recovery mode itself (no normal-start token), Android
starts at once, nothing drawn. Anything unexpected starts the default
without drawing: another arbiter version, a peripheral not found or not
set up as expected, a read that never finishes, a damaged device tree or
splash region, a frame that does not fit, a counter that does not move,
settings out of range, a device tree inside the menu's own bytes. A bus
fault on the arbiter would stop the CPU; no code can catch that.

## What the emulator tests check

`scripts/tests/test_dualboot_menu.py` runs the menu in unicorn against a
model of the SPMI arbiter with the three keys, a timer, a device tree and
the splash region, with every memory write and device access checked:
the countdown and each entry; Power at once; held keys; the 60 s wait;
recovery mode from the bootloader; each fallback above; Android's registers
and the UEFI's path; Microsoft's 2023.501.541 kernel and device tree; every
frame against `make-art.py`'s model pixel for pixel (also other pixel
formats, turns and frame sizes). `test_dualboot_hinge.py` runs the hinge
path, `test_dualboot_image.py` checks the patch and the byte-for-byte match
with the WOA Project's image, and `test_install_openduo.py` runs the
installer against a pretend phone. `OPENDUO_MENU_SHOTS=DIR` writes the
menu's frames as PNG files.

## Where the numbers come from

| What | Value | Evidence |
|---|---|---|
| Volume Up | PM8350 GPIO 6 (SID 1, PPID 0x18D), low = pressed | the DTS's `gpio-keys` (`gpios = <&pm8350_gpios 6 GPIO_ACTIVE_LOW>`); read this way on the phone |
| Volume Down | PMK8350 PON RESIN: PPID 0x013, register 0x10 bit 6 | `pm8941-pwrkey.c` (`PON_RT_STS` 0x10, `PON_GEN3_RESIN_N_SET` BIT(6)); `pmk8350.dtsi` (`pon@1300`, SID 0, `resin` on 0x13 bit 6); the DTS's `&pon_resin` is KEY_VOLUMEDOWN; read on the phone |
| Power | the same register, bit 7 (KPDPWR) | `pm8941-pwrkey.c` (`PON_GEN3_KPDPWR_N_SET` BIT(7)); `pmk8350.dtsi` (`pwrkey` on 0x13 bit 7); read on the phone |
| the PON is the one Linux drives | its subtype (register 0x05) is 0x09 (GEN3 HLOS), checked before use | `pm8941-pwrkey.c` (`PON_SUBTYPE`, `PON_SUBTYPE_GEN3_HLOS`) |
| the arbiter | v5, core 0x0C440000, cnfg 0x0C40A000, observer 0x0E600000 | `spmi-pmic-arb.c`; Linux's log on the phone (v5 0x50020000); the reads work on the phone |
| the timer | CNTVCT_EL0 / CNTFRQ_EL0 | the SM8350's timer is 19.2 MHz (`arch_timer` in Linux's log); CNTFRQ read 19.2 MHz on the phone |
| the splash region | `/reserved-memory/splash_region` `reg`, from the device tree the bootloader passes | Microsoft's vendor_boot device tree: `splash_region` (label `cont_splash_region`) `<0 0xe1000000 0 0x2300000>`, cells 2/2; the bootloader (LinuxLoader) reads the UEFI variable `DisplaySplashBufferInfo` and puts its address and size into that `reg` (exactly 16 bytes). OpenDuo's own DTS reserves the same region |
| the frame | 1344 x 1892, 5376 bytes a line, XRGB8888, not turned, at the region's start | the WOA UEFI's SimpleFbDxe (1344 x 1892, PixelBlueGreenRedReserved8BitPerColor, at 0xE1000000, the left panel); measured on the phone |
| recovery | blank `androidboot.force_normal_boot=1` in /chosen/bootargs, same length | the bootloader appends it for a normal start and leaves it out for recovery mode; the kernel extends its command line with the device tree's (CONFIG_CMDLINE_EXTEND); Android's `init` looks for the token in /proc/cmdline; seen on the phone |

## Tested on a phone

One Surface Duo 2, 2026-12-10 and 2026-12-11, Microsoft's 2023.501.541 boot
image, the WOA UEFI 2611.01, the menu image with the default settings
(sha256 `e606ff56...ece57`; today's differs from it only in the Android
entry's second line, "Normal start" in place of an Android version):

| What | Result |
|---|---|
| the install | the dual layout made with `--reinstall --dual-boot` on a phone that had OpenDuo alone (32 GiB `userdata` for Android) |
| the menu from RAM (`fastboot boot`) | the whole menu at once, the bar running down; the keys move the highlight, Power starts the entry |
| the menu written with `--update-boot` | the image in `boot_a` and `boot_b`; the menu at the next start |
| every entry | OpenDuo, Android, Android recovery (the normal-start token blanked: "No command") |
| no key | the 3 s countdown, then OpenDuo |
| Power at once | the highlighted entry at once |
| the long wait: Android highlighted, then no key | after 60 s the default, OpenDuo |
| restarts | from OpenDuo and from Android: the menu each time |
| a forced power-off (Power about 20 s), then Power | the menu |
| Android's factory reset from its recovery, then its first start | Android's setup; the IMEI shown; an eSIM profile kept and working; Settings > Storage "64 GB" in all, "32 GB" used: Android's rounding, the free space is the new 32 GiB `userdata` |
| keys at power-on | the bootloader reads its own keys at the Microsoft logo right after Power: Volume Up held from then starts Android's recovery without the menu, Volume Down its fastboot. A key first pressed during the unlocked warning or later does nothing there: the menu as usual |
| the display | the LEFT panel; the splash region 0xE1000000 + 0x2300000 from the device tree; 1344 x 1892, 5376 bytes a line, XRGB8888 (byte 0 blue), not turned; a full frame's fill 78 ms with the caches off; CNTFRQ 19.2 MHz |

Once, after a forced power-off, starting OpenDuo ended in a fastboot mode
other than the bootloader's (USB ID 045e:0c2f) instead of the UEFI; it has
not happened again.

Not tested: `--dual-boot` from stock Android, `--reinstall --dual-boot` on a
phone that already has both, `--menu-default android`, other
`--menu-timeout` values, `--android-size`, `--android-boot`, Android system
updates, charging while the phone is off, the ways back in
[RESTORE.md](../RESTORE.md).

## Testing a new boot image or phone

For another Android release, another FD or another phone. Each step writes
less than the next; stop at the first one that does not do what it says.
Do not hold a key at power-on unless a step says so. In a report, mask the
IMEI and every serial: their first and last two characters only.

1. **The image.** From the boot image Android starts from (the install's
   backup, `B/boot_<slot>.img`, or the stock `boot.img` from Microsoft's
   recovery image):

   ```sh
   scripts/duo2-dualboot-image --info ANDROID_BOOT.img     # "Android's own kernel (not a dual-boot image)"
   scripts/duo2-dualboot-image --boot ANDROID_BOOT.img --fd FD.zip --out /tmp/dualboot-menu.img
   ```

   An FD other than the pinned one needs `--any-fd`.
2. **From RAM, nothing written.** The phone in fastboot (Power for about
   20 seconds, let go, then only Volume Down), every key let go, then
   `fastboot -s SERIAL boot /tmp/dualboot-menu.img`. Expected: the menu
   (the open Duo, three cards, "Starting OpenDuo in 3 s"); no key ->
   OpenDuo's UEFI. Again with Volume Down, Power -> Android's boot
   animation (with an empty `userdata` Android may stop in its recovery);
   Volume Down twice, Power -> Android's recovery ("No command"). If no
   menu shows and OpenDuo starts after a few seconds, the menu did not find
   its frame or keys: stop here. If nothing comes for a minute: Power for
   about 20 seconds, note what happened, and stop.
3. **Written.** On a phone with OpenDuo beside Android,
   `scripts/install-openduo.sh --backup B --update-boot` (with `--dry-run`
   first; `--android-boot` when the image is not the backup's). Check the
   plan's image sha256 against step 1's. Other phones install first
   ([INSTALL.md](../INSTALL.md)): `--dual-boot` from Android, `--reinstall
   --dual-boot` from OpenDuo alone (that erases OpenDuo).
4. **Cold starts and restarts.** Power off, then Power: the warning, the
   menu, OpenDuo after the countdown. Power at once at the menu; Android;
   Android's recovery; Android highlighted and no key for 60 s (OpenDuo);
   restarts from both systems; a forced power-off (Power about 20 s), then
   Power. Android's first start after its factory reset ([INSTALL.md](../INSTALL.md),
   "Android's first start: a factory reset first"): `*#06#` shows the
   IMEI, mobile data, a call, WiFi.

## Why not the hinge or a key

The WOA Project's hinge test read the hall sensor "open" at every normal
start on the tested phone (it followed the hinge only under `fastboot
boot`), so it always started the same system. A test of Volume Up at the
kernel's entry worked from `fastboot boot`, but from a cold start the
bootloader takes the key itself: Volume Up held from power-on starts
Android's recovery. The menu reads its keys after the bootloader is done.
