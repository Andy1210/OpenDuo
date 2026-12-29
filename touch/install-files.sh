#!/bin/sh
# Put OUR part of the touch stack in place, as root: on the phone from its
# package (packaging/, docs/UPDATES.md) and from scripts/install-touch-runtime.sh
# (the build machine): one list for both. The image has the same files from
# rootfs/overlay (their source; scripts/lib/stage-components.sh copies them
# into files/).
#
#   install-files.sh          (run from the staged directory:
#                             scripts/lib/stage-components.sh touch)
#
#   duo2-touchd.service, the udev rule, the system-sleep hook (the digitizer
#   off across a suspend), duo2-touch-calibration, the libinput pen quirk,
#   duo2-pend + its unit (the pen's Bluetooth side), duo2-bt-conf + bluetoothd's
#   drop-in (LE privacy for the pen), the pen and touch tools
#   (/usr/local/lib/duo2-touch-tools); /etc/duo2/touch-calibration,
#   touch-mode and pen.conf only if the phone has none (they may hold this
#   unit's own refined numbers and choices), and pen.conf over an untouched
#   earlier version of itself.
#   duo2-touchd (built from touch/ with the NDK, touch/build-touchd.sh), when
#   staged: kept as /usr/local/lib/duo2-touch/duo2-touchd (with the liblog
#   shim, liblog-stderr.so, from the same build) and put into the runtime,
#   /opt/duo2-touch, when the phone has one; duo2-stock-import (stock/)
#   builds the runtime from these two and the phone's own stock images.
#
# The runtime itself (Microsoft's heat processor and the stock libraries it
# needs) is never installed here: it may not be redistributed, every owner
# builds it from their own phone (scripts/build-touch-runtime.sh, then
# scripts/install-touch-runtime.sh). Nothing is restarted here.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
cd "$here/files"
install -d /usr/local/lib/duo2-touch-tools
for f in ../tools/*.py ../tools/*.sh; do
    [ ! -e "$f" ] || install -m 0755 "$f" /usr/local/lib/duo2-touch-tools/
done
install -m 0644 etc/systemd/system/duo2-touchd.service /etc/systemd/system/
install -D -m 0644 usr/lib/udev/rules.d/90-duo2-touch.rules /usr/lib/udev/rules.d/90-duo2-touch.rules
# the hook does nothing until the daemon writes its state file
install -D -m 0755 usr/lib/systemd/system-sleep/duo2-touchd /usr/lib/systemd/system-sleep/duo2-touchd
install -m 0755 usr/local/sbin/duo2-touch-calibration /usr/local/sbin/
install -d /etc/duo2
# A pen.conf nobody has changed (still one of the earlier versions, byte for
# byte: the writing feel was off in them) gives way to today's; one with a
# choice of its owner's stays.
if [ -f /etc/duo2/pen.conf ]; then
    case $(sha256sum </etc/duo2/pen.conf) in
    836742f75c2a68a7b2309a22b125fd22eb62072bac7938548a7a6ea305ab231f* | d9347b683b2ec59d971eea646539ed9f238d5d8d159eed55376781781e860f3c* | 3edd9c9f3ac6c56a256b2e9a9d5c4448541ddc0ef6a7cfb3e32c35768ad375c6*)
        install -m 0644 etc/duo2/pen.conf /etc/duo2/pen.conf.new
        mv -f /etc/duo2/pen.conf.new /etc/duo2/pen.conf
        ;;
    esac
fi
for f in touch-calibration touch-mode pen.conf; do
    [ -e "/etc/duo2/$f" ] || install -m 0644 "etc/duo2/$f" /etc/duo2/
done
# read by libinput when duo-wc starts
install -D -m 0644 usr/share/libinput/90-duo2-pen.quirks /usr/share/libinput/90-duo2-pen.quirks
# the pen over Bluetooth (address resolution, AutoBond state, haptics): no runtime needed
install -m 0755 usr/local/sbin/duo2-pend /usr/local/sbin/
install -m 0644 etc/systemd/system/duo2-pend.service /etc/systemd/system/
# LE privacy for the pen: used from bluetoothd's next start (duo2-pend starts it again
# when it first sees a pen; never here: someone's headphones)
install -m 0755 usr/local/sbin/duo2-bt-conf /usr/local/sbin/
install -D -m 0644 etc/systemd/system/bluetooth.service.d/20-duo2-privacy.conf \
    /etc/systemd/system/bluetooth.service.d/20-duo2-privacy.conf
if [ -f ../duo2-touchd ]; then
    install -D -m 0755 ../duo2-touchd /usr/local/lib/duo2-touch/duo2-touchd
    # the liblog shim beside it: duo2-stock-import builds the runtime from both
    [ ! -f ../liblog-stderr.so ] || install -m 0644 ../liblog-stderr.so /usr/local/lib/duo2-touch/liblog-stderr.so
    if [ -d /opt/duo2-touch ] && ! cmp -s ../duo2-touchd /opt/duo2-touch/duo2-touchd; then
        install -m 0755 -o root -g root ../duo2-touchd /opt/duo2-touch/duo2-touchd.new
        mv -f /opt/duo2-touch/duo2-touchd.new /opt/duo2-touch/duo2-touchd
    fi
fi
