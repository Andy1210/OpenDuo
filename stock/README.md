# stock: the phone's own firmware, from its stock partitions

OpenDuo needs files that only Microsoft and Qualcomm may distribute. No
OpenDuo image, package or repository carries them. `duo2-stock-import` reads
them from the phone's own stock partitions, which stay on the phone when
OpenDuo is installed (only Android's `userdata` is replaced). It never
writes those partitions.

| What | From | Installed as |
|---|---|---|
| DSP, modem, WLAN, Bluetooth, GPU and video firmware, modem configuration | `modem_<slot>` (FAT), `bluetooth_<slot>` (FAT), `vendor` in `super` (`/firmware`) | `/usr/lib/firmware/{qcom,qca,ath11k}/...` ([scripts/collect-firmware.sh](../scripts/collect-firmware.sh)) |
| Camera register tables | `vendor` (`/lib64/camera/com.qti.sensormodule.*.bin`) | `/usr/lib/firmware/qcom/sm8350/microsoft/imx*.bin` |
| Touch runtime: Microsoft's heat processor, the stock linker and libraries | `vendor`, `system`, the VNDK apex in `system_ext` | `/opt/duo2-touch` (with `duo2-touchd` and its liblog shim from the touch package) |
| Sensor DSP configuration and THIS phone's sensor registry | `vendor` (`/etc/sensors`), `dsp_<slot>` (`/sdsp`), `persist` (`/sensors/registry`) | `/usr/share/qcom/sm8350/Microsoft/surfaceduo2` |
| Power profile | the vendor overlay in `vendor` (or `framework-res.apk` in `system`) | `/opt/duo2-power-profile/power_profile.xml` |
| The Surface pen's AutoBond key (16 bytes of the stock touch-pen HAL, `vendor.surface.touchpen@1.3-service`, which it hashes with the pen's id into the pen's Bluetooth address; only from the HAL build OpenDuo knows, by its sha256) | `vendor` (`/bin/hw/`) | `/var/lib/duo2-pen/autobond.key` (root's, 0600: duo2-pend pairs the pen with it, touch/README.md); optional |
| The fingerprint reader's trusted application (FPC's `fpcrel`: the `.mdt` and every `.bNN` it names, each of its size, or nothing) | `modem_<slot>` (`image/fpcrel.*`) | `/opt/duo2-fingerprint-ta/fpcrel.*` (fprintd's driver loads it: fingerprint/README.md; not the firmware tree, below); optional: a phone without it imports the rest |

The factory WiFi and Bluetooth addresses and the touch panels' alignment
come from `sfpd` at every boot already (`duo2-factory-addr`,
`duo2-touch-calibration`).

## When it runs

`duo2-stock-import.service` runs once, at the first boot of a new install,
after the root file system has grown to its partition and before the
compositor, touch and the sensors start. The import takes about a minute; then
the phone restarts once, and the drivers find their firmware. The marker
`/var/lib/duo2-stock/imported` (JSON: the slot, the stock release, the parts)
keeps it from running again; the log is `/var/log/duo2-stock-import.log`.

**The fingerprint TA on an upgrade** (2026-12-17): a phone imported before the
TA was part of the import has none, and an Android update moves the phone to
the other slot, whose TA may be another release. `duo2-stock-import
--fingerprint` takes only the TA, from the modem partition of the ACTIVE slot
(never the other one: its TA need not be the one the running TrustZone and
Android use; `--slot` names one by hand), read into a scratch copy first; the
files are written and synced in a new directory, which then takes the old
one's place. `/var/lib/duo2-stock/fingerprint` (JSON) records where the TA came
from: the slot, the sha256 of that modem partition and of each TA file, or
that the modem has none. The stock package's installer runs it with
`--if-changed` when the import's marker is there: it reads the active slot's
modem partition (no copy) and imports only when the slot, the modem or the
installed files differ from the record. A modem without a TA is therefore
copied once, not on every upgrade; without a TA the import logs why and the
update goes on (no reader, no Settings page). The whole import (first boot)
takes the TA only from the active slot too, and writes the same record.
Tested on the phone into a scratch root: the active slot's nine files, the
same as the installed ones. When the active slot's modem has no TA, the TA
installed from an earlier modem is removed: it is not the TrustZone's that
runs now. The TA has its own directory, `/opt/duo2-fingerprint-ta/`, not the
firmware tree: it is no kernel firmware, and the installer imports it during
an update, while the update's check afterwards (docs/UPDATES.md) takes any
change under `/usr/lib/firmware` as a fault; that check runs in the
`duo2-update` that started the update, so an older one must find nothing to
object to (before the release, until the second review on 2026-12-17, the TA
went to `/usr/lib/firmware/qcom/sm8350/microsoft/`, and the update bringing it
reported a failure). A test phone that had it there keeps those nine files,
unused, until they are removed by hand.

**The pen's AutoBond key on an upgrade** (2026-12-21): a phone imported
before the key was part of the import has none. `duo2-stock-import
--pen-key` takes only the key, from the active slot's vendor image (or
`--slot`): read in place with debugfs at the partition's offset in super
when it is one extent (as on the maintainer's phone), copied into a scratch
file first when it is several. The stock package's installer runs it with
`--if-missing` when the import's marker is there; without the key the pen is
paired by hand as before, and the update goes on. A vendor image whose HAL
is not the build OpenDuo knows is remembered by its sha256
(`/var/lib/duo2-stock/penkey-unknown-hal`): the next upgrades read it in place
to compare, and neither copy it nor warn again until an Android update
changes it (host-tested). The key is never logged
and not in the import's record. Tested on the phone: the key from vendor_b
in place, 16 bytes, 0600.

By hand, as root:

```sh
sudo duo2-stock-import --check     # read only: which slot, do the images match 2023.501.541
sudo duo2-stock-import             # import again (then restart the phone)
sudo duo2-stock-import --pen-key   # the pen's AutoBond key only
```

## How it finds the files

- **The slot.** The one Android last booted: the "active" bit (50) of
  `boot_a` / `boot_b` in the GPT. Installing OpenDuo writes the UEFI into the
  boot partitions but never their GPT entries, so the bit survives. If that
  slot does not give a usable set, the other one is tried (for everything but
  the fingerprint TA).
- **super** holds the dynamic partitions (Virtual A/B). Its LP metadata
  (one metadata slot per A/B slot; the checksums are checked) lists the
  extents of `vendor_<slot>`, `system_<slot>` and `system_ext_<slot>`; a
  partition may be spread over several extents (`system` is in six on the
  maintainer's phone), so each one is copied into a file under
  `/var/lib/duo2-stock/` (about 3.3 GB, deleted afterwards) and read with
  `debugfs`. The FAT partitions are read with `mcopy`.
- **The release.** Every image's sha256 is compared with Microsoft's
  2023.501.541 images, the release OpenDuo is tested with (on the
  maintainer's phone the active slot matched all six byte for byte). Another
  release is imported too, with a warning in the log and the marker.
- **The sensor registry** must belong to the vendor's `sns_reg_config`: the
  registry's own `sns_reg_version` must give the config's version. The copy
  of the config that Android keeps beside the registry is not read by the
  sensor DSP and is not always refreshed when Android rebuilds the registry,
  so an older copy is only noted in the log (issue #1).

## When it fails

The phone still starts, without touch, WiFi or sensors. The usual cause is an
Android update that was installed but never finished (Android was not started
after it before the bootloader was unlocked): `super` then does not hold the
whole update. Start Android once after an update before you install OpenDuo.
The manual way ([docs/INSTALL.md](../docs/INSTALL.md), "If the import
fails") runs the same tool on a computer, from Microsoft's recovery image:

```sh
python3 -I stock/duo2-stock-import --images DIR --persist persist.img --root OUT --touchd DIR
```

## Files

| Source | On the phone |
|---|---|
| `duo2-stock-import`, `duo2stock.py`, `README.md` | `/usr/local/lib/duo2-stock/`, a link in `/usr/local/sbin/` |
| `scripts/collect-firmware.sh`, `mdt2mbn.py`, `camx-sensor-tables.py`, `camx-module-dump.py`, `axml2xml.py` (staged from the repository's `scripts/`) | `/usr/local/lib/duo2-stock/scripts/` |
| `duo2-stock-import.service` | `/etc/systemd/system/` (enabled by the package `openduo-stock-surface-duo2`; not in an image built with the firmware) |

Tests: `cd stock && python3 -m unittest discover -s tests` (the GPT bits, the
LP metadata, the extent copy, the ELF reader, the firmware merge, the
fingerprint TA's pieces, the pen key: the ELF mapping, only the known HAL
build, the import from a synthetic super with an ext4 vendor in one and in
two extents). With
`DUO2_STOCK_IMAGES` (an unpacked OTA's `img/`), `DUO2_STOCK_PERSIST` and
`debugfs` + `mcopy` in `PATH`, the whole import also runs on real images.
