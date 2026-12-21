#!/bin/sh
# Put duo2-stock-import in place, as root, in the image (rootfs/install-components.sh
# under qemu) or on the phone (the openduo-stock-surface-duo2 package runs it).
#
#   install-files.sh
#
# The tool reads the phone's own stock partitions at the first boot
# (duo2-stock-import.service) and writes what it finds there; it ships no
# vendor file. scripts/ holds the host recipes it shares with the
# repository's build scripts (collect-firmware.sh, mdt2mbn.py, the camera
# table and power profile decoders).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
L=/usr/local/lib/duo2-stock
rm -rf "$L.new"
install -d "$L.new/scripts"
install -m 0644 duo2stock.py README.md "$L.new/"
install -m 0755 duo2-stock-import "$L.new/"
install -m 0755 scripts/collect-firmware.sh "$L.new/scripts/"
install -m 0644 scripts/mdt2mbn.py scripts/camx-sensor-tables.py scripts/camx-module-dump.py \
    scripts/axml2xml.py "$L.new/scripts/"
rm -rf "$L.old"
[ -d "$L" ] && mv "$L" "$L.old"
mv "$L.new" "$L"
rm -rf "$L.old"
ln -sf "$L/duo2-stock-import" /usr/local/sbin/duo2-stock-import
install -m 0644 duo2-stock-import.service /etc/systemd/system/duo2-stock-import.service
# The fingerprint reader's TA: a phone imported before it was part of the
# import gets it now, and a phone whose active slot or modem changed (an
# Android update) the new one, always from the ACTIVE slot's modem partition
# (read only). --if-changed reads that partition and copies nothing when the
# installed TA is its own, or when it is known to have none. No TA, no
# reader: the import says why in its log and the upgrade goes on. Not in an
# image's build: there is no marker there.
if [ -f /var/lib/duo2-stock/imported ] && [ -b /dev/disk/by-partlabel/modem_a ]; then
    /usr/local/sbin/duo2-stock-import --fingerprint --if-changed >>/var/log/duo2-stock-import.log 2>&1 ||
        echo "duo2-stock-import: no fingerprint TA (see /var/log/duo2-stock-import.log)" >&2
fi
# The Surface pen's AutoBond key (duo2-pend pairs the pen with it): a phone
# imported before it was part of the import gets it now, read in place from
# the active slot's vendor image (root's, 0600). Without it the pen is
# paired by hand as before. Not in an image's build: no marker there.
if [ -f /var/lib/duo2-stock/imported ] && [ -b /dev/disk/by-partlabel/super ]; then
    /usr/local/sbin/duo2-stock-import --pen-key --if-missing >>/var/log/duo2-stock-import.log 2>&1 ||
        echo "duo2-stock-import: no pen key (see /var/log/duo2-stock-import.log)" >&2
fi
