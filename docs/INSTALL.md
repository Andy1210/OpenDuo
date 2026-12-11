# Installing OpenDuo on a Surface Duo 2

This guide takes a Surface Duo 2 from stock Android to OpenDuo with one
script on a computer, `scripts/install-openduo.sh`. Read it to the end, and
read [RESTORE.md](RESTORE.md) as well, before you start.

> **Warning.**
> - Unlocking the bootloader (step 2) **erases everything on the phone**.
> - The install **replaces Android's user data partition**. Android can be
>   put back ([RESTORE.md](RESTORE.md)) with the backup the script makes.
>   Or keep Android beside OpenDuo: "Dual boot with Android" below.
> - Some partitions hold data that exists **only on your phone** (IMEI and
>   modem calibration, sensor calibration, the touch panels' alignment, the
>   factory WiFi and Bluetooth addresses). The script saves them before it
>   writes anything and never writes them; keep that backup in two places.
> - OpenDuo is a development preview. The whole way described here was tried
>   once, on the maintainer's phone (November 2026): from stock Android, the
>   script on a Linux computer (x86-64, Google's platform-tools: adb 1.0.41,
>   fastboot 37), the first start with the firmware import, and back to
>   Android ([RESTORE.md](RESTORE.md)). Other computers and other Android
>   releases are untested. If anything looks different from what is
>   described here, stop and ask (open an issue) before you go on.

The Surface Duo 2 only. The original Surface Duo (SM8150) is a different
phone and is not supported.

## What you need

**The phone**

- A Surface Duo 2 on stock Android, updated to Microsoft's last release,
  **2023.501.541** (Settings > System > System updates). Other releases
  should work but are untested.
- **Android started at least once after its last update.** An update is
  finished only at the next start of Android, and OpenDuo reads its firmware
  from the partitions that update wrote.
- Charged above 60 %, and a USB-C data cable.

**A computer**: Linux on x86_64 (developed on Ubuntu 24.04), with:

- `adb` and `fastboot`: Google's platform-tools
  (developer.android.com/tools/releases/platform-tools) or the `adb` and
  `fastboot` packages of your distribution;
- `curl`, `python3`, `xz` and `sha256sum` (most systems have them);
- about 10 GB of free disk space;
- on Linux, USB access to the phone for your user (below, "USB permissions
  on Linux": one helper script, run once with `sudo`).

**OpenDuo's release files**, from the repository's Releases page, in one
directory:

```
openduo-VERSION-surface-duo2-rootfs.img.xz   the root file system
openduo-VERSION-surface-duo2-esp.img.xz      the boot partition (systemd-boot, the kernel)
SHA256SUMS
install-openduo.sh                           (or scripts/install-openduo.sh in a clone)
udev-rules.sh                                USB access on Linux (or scripts/udev-rules.sh)
duo2-dualboot-image                          the installer's helper for --dual-boot
```

Check them before you use them: `sha256sum -c --ignore-missing SHA256SUMS`
in that directory.

You can also build them yourself (`scripts/build-release.sh`,
[CONTRIBUTING.md](../CONTRIBUTING.md)).

No Microsoft or Qualcomm file is in them, and you do not download one: at its
first start OpenDuo reads the firmware, the touch library and the sensor
calibration from your phone's own stock partitions, which stay on the phone
([stock/README.md](../stock/README.md)). The script downloads the
[WOA Project](https://github.com/WOA-Project)'s UEFI (release 2611.01, which
boots OpenDuo) and its recovery tools from pinned addresses and checks them
by sha256; OpenDuo does not redistribute them.

## Two things to know first

**Fastboot with the buttons.** Hold **Power for about 20 seconds**, until the
phone vibrates; let go; then hold **only Volume Down**. The phone shows the
bootloader and `fastboot devices` lists it. Never press both volume keys
together while it starts: that enters the Qualcomm emergency download mode
(USB id `05c6:9008`); if it happens, hold Power and Volume Down for about 30
seconds.

**No `fastboot flash`.** After any `fastboot flash` the Surface Duo 2's
bootloader stops answering until you force it back into fastboot with the
buttons. The script never uses it: it writes from the WOA recovery, which it
starts from RAM with `fastboot boot` (that writes nothing).

## USB permissions on Linux

On Linux, adb and fastboot may only open a USB device that a udev rule gives
your user. The phone shows up as two USB vendors during the install:

| Mode | USB vendor | Seen as |
|---|---|---|
| the bootloader (fastboot) | `045e` (Microsoft) | `fastboot getvar product`: `surfaceduo2` |
| the WOA recovery the script starts | `18d1` (Google) | `adb devices -l`: product `twrp_I006D`, the same serial as in fastboot |

Without a rule, `adb devices` or `fastboot devices` says **"no
permissions"**, and the script stops and names this fix. Run the helper
from the release once:

```sh
sudo sh udev-rules.sh
```

It writes `/etc/udev/rules.d/51-surface-duo.rules`, reloads udev and
re-applies the rules to the USB devices (`sudo sh udev-rules.sh --remove`
takes them away again). The two lines it writes, if you prefer to do it by
hand (`GROUP="plugdev"` only where that group exists):

```
SUBSYSTEM=="usb", ATTR{idVendor}=="045e", MODE="0660", GROUP="plugdev", TAG+="uaccess"
SUBSYSTEM=="usb", ATTR{idVendor}=="18d1", MODE="0660", GROUP="plugdev", TAG+="uaccess"
```

followed by `sudo udevadm control --reload` and `sudo udevadm trigger`.

Then **unplug the phone and plug it in again**. An adb server that was
already running may keep seeing the phone without permission: unplug and plug
in once more, or run `adb kill-server` when no other phone is in use (it
stops adb for every device on this computer). With other phones that must
stay connected, a second adb server on another port leaves the first alone:
a two-line wrapper (`#!/bin/sh` and `exec adb -P 5038 "$@"`) given to the
script as `ADB=/path/to/wrapper`.

## 1. Save your data (stock Android)

Turn on Developer options (Settings > About, tap "Build number" seven times)
and, in Developer options, **USB debugging**. Connect the phone and accept
the computer's key on the phone. Then, in a clone of the repository:

```sh
adb devices -l                       # the phone: model:Surface_Duo_2
ADB_SERIAL=<serial> scripts/backup-userdata.sh /path/to/backup/dir
```

`scripts/backup-userdata.sh` only reads from the phone: the shared storage
(photos, downloads, documents...), the contacts, SMS and call log as text,
and the list of installed apps, checked by file counts and sizes
(`VERIFY.txt`). App data Android keeps private cannot be copied without
root: use the apps' own backups for those.

## 2. Unlock the bootloader (erases the phone)

1. In Developer options, turn on **OEM unlocking**.
2. Unlock:

   ```sh
   adb reboot bootloader
   fastboot devices                  # the phone is listed
   fastboot flashing unlock          # confirm on the phone (volume keys, then Power)
   fastboot getvar unlocked          # "unlocked: yes"
   ```

The phone erases itself and starts Android as new. Go through Android's setup
only as far as Developer options and USB debugging again, or leave the phone
in fastboot: the script starts from either.

## 3. Run the installer

First look, change nothing: `--dry-run` runs only `adb devices` and
`fastboot devices` and prints every command it would run.

```sh
scripts/install-openduo.sh --backup ~/duo2-backup --images /path/to/release --dry-run
```

Then install:

```sh
scripts/install-openduo.sh --backup ~/duo2-backup --images /path/to/release
```

To keep Android beside OpenDuo, add `--dual-boot`: "Dual boot with Android"
below.

`--backup` is where your phone's partitions are saved (it is created; pick a
directory you keep). With the phone in Android (USB debugging on) or in
fastboot, the script:

1. checks this computer, the release files and the WOA files (it downloads
   these once, into `~/.cache/openduo/woa`);
2. finds the Surface Duo 2 and checks that its bootloader is unlocked; it
   addresses only that phone, so other phones on the same computer are left
   alone;
3. starts the WOA recovery from RAM;
4. **backs up**, read only, every partition table and every partition except
   `userdata` and `super` (about 4 GB, a few minutes), each copy checked
   against the phone's own sha256: `persist`, `modemst1`, `modemst2`, `fsg`,
   `fsc`, `sfpd`, `boot_a`, `boot_b` and the rest;
5. shows its plan and asks you to **type `yes`**. Then it replaces
   `userdata` on the first storage unit by `esp` (1 GiB, FAT32) and `linux`
   (the rest), writes the two images there and the UEFI into `boot_a` and
   `boot_b`, and reads each one back;
6. restarts the phone.

It numbers these steps as it goes (`[4/6]`), says how long each one usually
takes and how long it took, and shows how far the big copies are (percent,
speed, time left). Measured on the maintainer's computer and phone:
**about 4 minutes in all**, most of it the backup (about 2.3 GB) and writing
the 5 GiB root image; the first run takes a little longer (the downloads,
unpacking the images). Ctrl-C stops it at any point; before the typed `yes`
nothing has been written.

**Copy the backup directory to a second place** (not the phone, not only this
computer). It holds your phone's identifiers: never share or upload it.

If the script stops, it says why, and nothing after that point has
happened. Running it again resumes: saved partitions are checked and kept,
and an earlier backup is never replaced. On a phone that has OpenDuo already,
`--reinstall` writes the images into the existing `esp` and `linux` (which
erases OpenDuo and everything stored in it).

Other options: `--serial SERIAL` when the script cannot tell which phone,
`--woa DIR` for the WOA files (without a network, put them there yourself:
the script names each file and its sha256), `ADB=` and `FASTBOOT=` for other
tools, `--dual-boot` to keep Android ("Dual boot with Android" below).
`--help` lists everything.

## 4. The first start

Measured on the maintainer's phone:

1. The panels keep the UEFI's picture for a while, then the OpenDuo splash
   shows: **about 25 s** after the restart.
2. The first start grows the root file system to its partition, and
   `duo2-stock-import` copies the firmware, the touch runtime, the sensor
   configuration and calibration, the camera tables and the power profile
   from the phone's own stock partitions (it only reads them). The splash
   says "Setting up with your own firmware", then "Done, restarting":
   **about 20 s**.
3. **The phone restarts by itself once**, and the home screen comes up
   **about 20 s** later, with touch, WiFi, Bluetooth, the modem and the
   sensors working.

**Touch does not work before that restart.** Whatever shows before it, wait
for the home screen. Do not force a restart while the splash shows "Setting
up": an interrupted import starts again at the next start.

**The clock.** Linux cannot read a date from this phone's clock chip until
it has once been set from the network, so the first start begins at the date
the image was built. The phone sets its clock from the network (NTP) a few
seconds after WiFi connects, and keeps it from then on. An update check in
those first seconds can fail (the repository's files look "not valid yet");
it is simply tried again (Settings > Updates, or the next daily check).

Then, in Settings:

- **WiFi** (Settings > WiFi).
- **A lock screen PIN** (Settings > Lock screen). Until you set one, the
  lock screen is a swipe. The user is `duo`: no password, no administrator
  rights; nothing logs in over the network, and SSH is off (developer mode,
  below).
- **The time zone** (Settings > Language and region).

Updates come from Settings > Updates (OpenDuo's signed repository and
Debian's): [UPDATES.md](UPDATES.md). Android apps (optional, about 1.4 GB
over WiFi) need the administrator once: with developer mode on and SSH set
up (below), `sudo waydroid init -s GAPPS` (with Google Play) or
`-s VANILLA` (without); then open any Android app from the app grid
([android/](../android/)).

## 5. Developer mode

Settings > Developer is for people who help develop OpenDuo
([devmode/README.md](../devmode/README.md)): SSH (keys only, as the
administrator `duo2admin`, on WiFi and USB only; the firewall keeps every
other network out), the USB network, the keys that may log in, the developer
tools, and the bug report. All of it is off on a new install.

## Dual boot with Android

> Partly tested on a Surface Duo 2: a phone with OpenDuo alone converted
> with `--reinstall --dual-boot`, the boot menu from RAM and written with
> `--update-boot`, every entry of the menu, the countdown, Power at once, the
> 60 second wait, restarts from both systems, a forced power-off, Android's
> factory reset and first start (the IMEI, an eSIM profile), and the
> bootloader's own keys at the Microsoft logo. Not tested yet: the install
> from stock Android, `--reinstall --dual-boot` on a phone that already has
> both, `--menu-default android`, other `--menu-timeout` values,
> `--android-size`, `--android-boot`, Android system updates, charging while
> the phone is off, and the ways back in [RESTORE.md](RESTORE.md). The
> details: [hardware/dual-boot.md](hardware/dual-boot.md).

With `--dual-boot`, Android stays on the phone beside OpenDuo, and a **boot
menu** chooses which one starts, at every start and every restart. It shows
after the bootloader's unlocked warning:

| At the menu | What starts |
|---|---|
| no key | OpenDuo, after a 3 second countdown |
| Volume Up / Down | moves the highlight (OpenDuo, Android, Android recovery) and stops the countdown |
| Power | the highlighted one, at once |
| a volume key, then nothing for 60 s | OpenDuo |

OpenDuo is what starts unless you ask for Android. That goes for Android's
own restarts too (its power menu, after a factory reset): choose Android at
the menu then as well.

Leave the keys alone while pressing Power: the bootloader reads them right
after Power, while the Microsoft logo shows, and acts on them itself
(seen on a Surface Duo 2). Volume Up held from then makes it start
Android's recovery, without the menu; Volume Down held from then takes it
to its fastboot, the way in when something is wrong. A key first pressed
during the unlocked warning does nothing, and a key that is already held
when the menu appears does not count until it has been let go.

`--menu-default android` makes Android the one that starts without a key;
`--menu-timeout 5` another countdown (1 to 60 seconds). Neither is tested on
a phone yet.

**Why a menu.** The WOA Project's hinge test does not tell open from closed
at a normal start on the phone tested, and a key held from power-on is taken
by the bootloader ([hardware/dual-boot.md](hardware/dual-boot.md), "Why not
the hinge or a key").

**How it works.** The bootloader starts the kernel it finds in `boot_a` or
`boot_b`. Instead of the UEFI alone, the installer writes there a dual-boot
image: Android's own boot image (from the backup, of the slot Android starts
from) whose kernel has the WOA Project's UEFI and OpenDuo's boot menu
appended and a few instructions in front. Before Android's kernel starts,
the menu draws itself into the screen memory the bootloader leaves (its
splash region), and reads the keys through the SoC's SPMI arbiter, the way
Linux reads them: Volume Up on GPIO 6 of the PM8350, Volume Down and Power
on the PMK8350's power-on block. OpenDuo starts the UEFI (then systemd-boot
and OpenDuo, as after a normal install); Android goes on into Android's
kernel; Android recovery does the same with the bootloader's "normal start"
word in the kernel's command line blanked, so Android starts its recovery.
When the bootloader has started recovery mode itself, the menu goes straight
on into Android's recovery. Anything the menu does not expect (another
arbiter, no answer in time, no screen memory where it should be) starts the
default (OpenDuo) without drawing. The image is made on your computer by
`duo2-dualboot-image` (next to the installer) from your phone's boot image
and the UEFI's firmware image (FD), a pinned download from the WOA Project
checked by sha256; nothing of Microsoft's or the WOA Project's comes with
OpenDuo. Appending the UEFI is the WOA Project's method
(SurfaceDuoDualBootKernelImagePatcher, MIT), ported to Python; the menu is
OpenDuo's (`scripts/dualboot-menu/`, in the repository; its text is
Cantarell, under the SIL Open Font License 1.1).

### Installing

```sh
scripts/install-openduo.sh --backup ~/duo2-backup --images /path/to/release --dual-boot --dry-run
scripts/install-openduo.sh --backup ~/duo2-backup --images /path/to/release --dual-boot
```

The steps are the ones of "3. Run the installer". What is different:

- `userdata` on `sda` becomes `esp` (1 GiB), `linux`, and a new `userdata`
  for Android at the end: **32 GiB**, or another size with
  `--android-size 48G` (at least 8G; `linux` keeps at least 16 GiB). Its
  first 4 MiB are cleared: Android finds it empty.
- The plan before the typed `yes` names the slot Android starts from (the
  "active" mark of `boot_a` / `boot_b`), the dual-boot image and its sha256,
  and how it chooses. The image is kept in the backup directory as
  `openduo-dualboot.img`; it goes into both `boot_a` and `boot_b` (the slot
  Android does not start from first), last, and is read back.
- Leave the keys alone while the phone restarts at the end: the menu starts
  OpenDuo after its countdown, for its first start and its own restart
  (with `--menu-default android`, choose OpenDuo at the menu both times).

Android's boot image comes from the backup. A backup made **after** OpenDuo
was installed (a new `--backup` directory) has the UEFI in `boot_a.img` and
`boot_b.img`, not Android: the script stops and asks for
`--android-boot FILE`. That file is the stock `boot.img` of the Android
release on the phone (2023.501.541 if it was up to date), from Microsoft's
recovery image: `python3 -I scripts/payload-extract.py payload.bin img boot`
writes `img/boot.img` ([RESTORE.md](RESTORE.md), step 4).

If the plan says that `boot_a` and `boot_b` held different boot images, the
other slot has an older Android release (Android updates the slot it does
not run from). Both slots get the image made from the slot Android starts
from; should the bootloader ever fall back to the other slot, Android may
not start there.

### Only a new dual-boot image: `--update-boot`

On a phone that has both already, `--update-boot` writes a dual-boot image
made again into `boot_a` and `boot_b`, and nothing else: `esp`, `linux` and
Android's `userdata` are not touched, no release images are needed, and
about 60 MB goes to the phone instead of 5 GB. For other menu settings, a
newer `duo2-dualboot-image`, or Android's boot image after an Android system
update (below):

```sh
scripts/install-openduo.sh --backup ~/duo2-backup --update-boot --dry-run
scripts/install-openduo.sh --backup ~/duo2-backup --update-boot
```

with the backup directory of the install (its `boot_a.img` / `boot_b.img`
are Android's; else `--android-boot FILE`). Steps 1 to 4 are the install's:
the WOA recovery from RAM, the backup checked (nothing is copied again that
was saved before). The plan then says what `boot_a` and `boot_b` hold now
(the image to write, Android's own boot image, or another image) and stops
there when they hold the new image already. Without `--android-boot` it
also stops, before writing, when Android on the phone is not the one in the
backup: a slot holds Android's own boot image that is not the backup's, or a
dual-boot image made from another Android boot image than the backup's
("Android system updates", below). After the typed `yes`, the
image goes into both slots and is read back, and the phone restarts: the
menu, then OpenDuo. It refuses a phone without OpenDuo beside Android
(`esp`, `linux` and `userdata` on `sda`). `--menu-default` and
`--menu-timeout` work here as with `--dual-boot`.

### Android's first start: a factory reset first

Android's new `userdata` is empty, and Android does not start on it until
its recovery has formatted it. The bootloader's own way into recovery mode
reaches Android's recovery without the menu.

1. Go to fastboot with the buttons: hold Power for about 20 seconds until the
   phone vibrates, let go, then hold only Volume Down.
2. Start Android's recovery:
   - with the computer: `fastboot reboot recovery`;
   - or on the phone: select **Recovery mode** with the volume keys, confirm
     with Power.

   (Or at the boot menu: Volume Down twice, Power.)
3. If the phone shows **"No command"** (a robot lying down): hold Power and
   press Volume Up once; the recovery's menu appears.
4. Choose **Wipe data/factory reset** and confirm.
5. Choose **Reboot system now**, and at the boot menu press Volume Down
   (Android), then Power. Android's first start takes several minutes; it
   then asks to be set up.

If OpenDuo starts instead, the countdown ran out: restart and choose Android
at the menu (Volume Down, then Power); the reset need not be repeated.

Android's storage settings then show 64 GB in all and about 32 GB used on
the default 32 GiB `userdata`: Android rounds its total (data and system)
up to a power of two and counts the difference as "System". The free space
is what its own partition holds. An eSIM's profiles are kept in the eSIM
chip, which neither the install nor the factory reset touches; if the
profile is off after the reset, turn it on in Android's SIM settings
(Network & internet, SIMs).

### Every day

- **OpenDuo:** press Power, nothing else; the menu starts it after 3 s (or
  press Power at the menu). OpenDuo's own restarts (the first start's, after
  an update) come back to OpenDuo.
- **Android:** press Power; at the menu, Volume Down, then Power.
- **Android's recovery:** at the menu, Volume Down twice, then Power.
- **Android's restarts** (its power menu) go through the menu too: choose
  Android, or OpenDuo starts.
- **From one to the other:** restart (or turn off and start again) and
  choose at the menu.

### What the two share, and what they do not

- **Your data:** separate. Android's data lives in its own `userdata`,
  encrypted by Android: OpenDuo cannot read it, and Android does not see
  OpenDuo's partitions. Move files between them over the network or through
  a computer. OpenDuo's Android apps (Waydroid) are a third, separate Android.
- **The modem's files** (`modemst1`, `modemst2`, `fsg`, `fsc`: its
  configuration and calibration): only Android writes them. OpenDuo's rmtfs
  serves them read only; what the modem changes under OpenDuo stays in
  memory until OpenDuo stops. So the two never disagree about them.
- **The rest of the stock partitions** (`super`, `vendor_boot`, `dtbo`,
  `modem`, `dsp`, `persist`, ...) are Android's, as before. OpenDuo reads its
  firmware from them at its first start and never writes them.
- **The bootloader stays unlocked.** Android shows its unlock warning at
  every start, and Google's Play Integrity sees an unlocked phone: banking
  and similar apps may refuse to run in Android as well. Never lock the
  bootloader with dual boot: a locked bootloader refuses the changed boot
  image ([RESTORE.md](RESTORE.md), step 8).
- **Android system updates** (not tested on a phone). 2023.501.541 is
  Microsoft's last release; none is expected. One would write a stock boot
  image into the other slot and switch to it: from then on the phone starts
  Android only (OpenDuo's partitions untouched). The dual-boot image must
  then be made from the NEW boot image: the backup's is older, and its
  kernel would start the newer Android. `--update-boot` (and `--dual-boot`)
  without `--android-boot` stop before writing when a slot holds Android's
  own boot image other than the backup's, and name the slot. With the phone
  still in the WOA recovery after that stop, read the slot named (here
  `boot_b`) and write the image made from it:

  ```sh
  adb exec-out "dd if=/dev/block/by-name/boot_b bs=4194304 2>/dev/null" > ~/boot_b-android.img
  scripts/install-openduo.sh --backup ~/duo2-backup --update-boot --android-boot ~/boot_b-android.img
  ```

  Keep that file: a later `--update-boot` needs `--android-boot` with it
  again, since the backup keeps the older boot image. Without it, the run
  stops before writing: the slots then hold dual-boot images made from
  another Android boot image than the backup's (the installer compares the
  OS version and the ramdisk's size in their headers).

### On a phone with OpenDuo already

There is no way without erasing OpenDuo: its root file system cannot shrink
in place (its ext4 has `stable_inodes`, which the encryption needs). Copy
your files off first ([RESTORE.md](RESTORE.md), step 1), then:

```sh
scripts/install-openduo.sh --backup ~/duo2-backup --images /path/to/release --reinstall --dual-boot
```

with the backup directory of the first install: its `boot_a.img` and
`boot_b.img` are Android's, saved before OpenDuo replaced them (otherwise
`--android-boot FILE`, above). The plan says that OpenDuo is erased; `linux`
is made again, smaller, and Android's new `userdata` follows it. Then
Android's first start as above.

On a phone with both, `--reinstall --dual-boot` is meant to write OpenDuo's
images again and keep Android with its data; that is not tested on a phone
yet. Another `--android-size` is refused there (it would erase Android's
data), and so is `--reinstall` without `--dual-boot` (Android could not
start any more). When Android's `userdata` there was never set up by Android
(an earlier run stopped half way), the plan says so and asks for Android's
factory reset as after an install.

Back to one of the two: [RESTORE.md](RESTORE.md), "With dual boot".

## If something goes wrong

- **The script stopped.** Its last line names the step and what to do.
  Before the typed `yes` nothing was written to the phone, and a boot from
  RAM ends with a long press on Power.
- **"no permissions"** (Linux): the udev rules are missing, or the adb
  server has not seen them yet: "USB permissions on Linux" above. Run the
  script again afterwards: it goes on where it stopped (a phone left in the
  WOA recovery stays there across the replug).
- **No home screen after the first start, or touch does not work.** The
  import probably failed (its log: `/var/log/duo2-stock-import.log`). The
  usual cause is an Android update that was never finished: put Android back
  ([RESTORE.md](RESTORE.md)), start it once, and install again. Open an issue
  with what you saw.
- **OpenDuo does not start at all.** The systemd-boot menu (one second at
  every start) has a second entry, a rescue shell over USB (a serial console
  and the USB network). A kernel from an update that fails is replaced by the
  previous one by itself ([UPDATES.md](UPDATES.md)).
- **Back to Android:** [RESTORE.md](RESTORE.md).
- Open an issue with what you did, what you saw, the script's output (it
  shows serial numbers masked) and, if you can reach the phone, the bug
  report (Settings > Developer > Collect a bug report).

## By hand (what the script does)

For a computer the script does not run on, or to see each step: the
commands are the script's own, `-s SERIAL` left out. Check every number
against your phone's output before you type it.

```sh
W=~/.cache/openduo/woa B=~/duo2-backup
fastboot boot $W/surfaceduo2-headless.img                  # in fastboot; then:
adb push $W/parted /tmp/parted && adb shell chmod 755 /tmp/parted

# the backup: the partition tables, then every partition but userdata and super
# (the recovery lists the whole disks, sda..., by name too: not those)
# (write these only once; later, today's go to parted-$d.now.txt,
# parted-$d.now.m.txt and gpt-sda-head.now.bin)
for d in sda sdb sdc sdd sde sdf sdg; do
    adb shell "/tmp/parted -s /dev/block/$d unit B print" > $B/parted-$d.txt
    adb shell "/tmp/parted -m -s /dev/block/$d unit s print" > $B/parted-$d.m.txt
done
adb exec-out "dd if=/dev/block/sda bs=4096 count=6 2>/dev/null" > $B/gpt-sda-head.bin
for p in $(adb shell ls /dev/block/by-name/ | tr -d '\r'); do
    case $p in userdata|super|esp|linux|sd[a-z]|mmcblk*) continue ;; esac
    adb exec-out "dd if=/dev/block/by-name/$p bs=4194304 2>/dev/null" > $B/$p.img
    [ "$(adb shell "sha256sum /dev/block/by-name/$p" | cut -c1-64)" = "$(sha256sum $B/$p.img | cut -c1-64)" ] &&
        echo "ok $p" || echo "DIFFERENT $p"
done

# the partitions: N, START and END from userdata's line in
#   adb shell /tmp/parted -m -s /dev/block/sda unit s print
# (4096-byte sectors: 1 GiB is 262144 of them)
P="/tmp/parted -s -a none /dev/block/sda"
adb shell "$P rm N"
adb shell "$P mkpart esp fat32 STARTs $((START + 262143))s"
adb shell "$P mkpart linux ext4 $((START + 262144))s ENDs"
adb shell "/tmp/parted -m -s /dev/block/sda unit s print"   # esp's number E, linux's L
adb shell "/tmp/parted -s /dev/block/sda set E esp on"

# the images (xz -dk unpacks them), each read back afterwards: compare
# every sha256 with sha256sum of the file on the computer
adb exec-in "dd of=/dev/block/sdaE bs=4194304" < openduo-VERSION-surface-duo2-esp.img
adb exec-in "dd of=/dev/block/sdaL bs=4194304" < openduo-VERSION-surface-duo2-rootfs.img
adb shell "head -c $(stat -c %s openduo-VERSION-surface-duo2-esp.img) /dev/block/sdaE | sha256sum"
adb shell "head -c $(stat -c %s openduo-VERSION-surface-duo2-rootfs.img) /dev/block/sdaL | sha256sum"
# the UEFI (15 MB, not a whole number of 4 MiB blocks: exec-in can lose the
# last, short block) through a copy on the phone
adb push $W/uefi_nosb.img /tmp/uefi.img
for s in a b; do
    adb shell "dd if=/tmp/uefi.img of=/dev/block/by-name/boot_$s bs=4194304 && sync"
    adb shell "head -c $(stat -c %s $W/uefi_nosb.img) /dev/block/by-name/boot_$s | sha256sum"
done
adb reboot
```

`uefi_nosb.img` is in the UEFI zip. On a Mac or under Windows the same
commands work with the platform-tools there (`shasum -a 256` instead of
`sha256sum` on a Mac); not tested.

With `--dual-boot`, by hand: `linux` ends where Android's `userdata` begins,
and the dual-boot image takes the UEFI's place (the same `adb push` and
loop, with the image instead of `uefi_nosb.img`):

```sh
# USTART: (END + 1 - 32 GiB / 4096) rounded down to a multiple of 256 (1 MiB)
adb shell "$P mkpart linux ext4 $((START + 262144))s $((USTART - 1))s"   # instead of the line above
adb shell "$P mkpart userdata ${USTART}s ENDs"
adb shell "dd if=/dev/zero of=/dev/block/sdaU bs=4194304 count=1; sync"  # U: userdata's number now
# the slot Android starts from, and the image (D: the disk with boot_a and boot_b,
# in the parted-sd?.m.txt that lists them)
adb exec-out "dd if=/dev/block/D bs=4096 count=6 2>/dev/null" > $B/gpt-D-head.bin
scripts/duo2-dualboot-image --active-slot $B/gpt-D-head.bin              # prints a or b
scripts/duo2-dualboot-image --boot $B/boot_SLOT.img --fd $W/UefiPlatZetaNoSb.bin --out $B/openduo-dualboot.img
# (the boot menu, by default; --menu-default android, --menu-timeout S: the same as the installer's)
```

`UefiPlatZetaNoSb.bin` is in the FD zip
(`Surface.Duo.2.UEFI-v2611.01.Secure.Boot.Disabled.FD.for.making.your.own.Dual.Boot.Image.zip`
from the WOA Project's 2611.01 release; `--fd` also takes the zip itself).

## If the firmware import fails for good

`duo2-stock-import` needs the stock partitions as Android left them. When
they are damaged or incomplete, put Android back with Microsoft's recovery
image ([RESTORE.md](RESTORE.md), step 5: the sideload rewrites every stock
partition), start Android once, and install again.

For developers, the older way still works: an image that carries the
firmware, built on the computer from Microsoft's recovery image
(`scripts/payload-extract.py`, `scripts/collect-firmware.sh`,
`scripts/build-images.sh`; such an image is personal and must never be
shared). The same import also runs on the computer, from the unpacked
recovery image and the saved `persist`:

```sh
python3 -I stock/duo2-stock-import --images firmware/ota-2023.501.541/img \
    --persist ~/duo2-backup/persist.img --root /tmp/stock-out --touchd out/touchd
```
