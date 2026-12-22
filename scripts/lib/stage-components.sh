#!/usr/bin/env bash
# Stage OpenDuo's own components the way they are installed: one directory per
# component, holding exactly what that component's install-files.sh reads.
#
#   scripts/lib/stage-components.sh OUTDIR [COMPONENT...]
#
# Two users, one list (keep it so): scripts/build-images.sh stages every
# image component into the image's build context (rootfs/install-components.sh
# runs their install-files.sh under qemu), and packaging/build-packages.sh
# stages each package's component into the package (its postinst runs the same
# install-files.sh on the phone: docs/UPDATES.md).
#
# The built parts are taken only when their record (scripts/lib/built-from.sh,
# written by each build script) says they were built from this tree's sources:
# duo-wc (compositor/duo-wc/build-aarch64.sh), the free half of the sensor
# stack (scripts/build-sensors.sh), lpac (telephony/lpac/build.sh), 81voltd
# (telephony/81voltd/build.sh), Nibfair (apps/nibfair/build-aarch64.sh),
# duo2-touchd (touch/build-touchd.sh), duo2-fingerprintd (fingerprint/build.sh).
# A missing, stale or unrecorded part is an error. ALLOW_STALE=1 (a test build
# only, never with OPENDUO_RELEASE=1) takes it with a warning, and stages the
# touch component without duo2-touchd when there is none.
#
# The files scripts/lib/withheld.list names (never exported) are never staged.
#
# Image components (no argument: all of these): duo-wc duo-shell duo-apps
# duo-settings duo-screencast battery power telephony plymouth android maint
# hotspot firewall homecrypt devmode sensors stock fingerprint. Package-only components
# (named explicitly): touch nibfair.
set -euo pipefail
R=$(cd "$(dirname "$0")/../.." && pwd)
O=$R/out
OUT=${1:?usage: stage-components.sh OUTDIR [COMPONENT...]}
mkdir -p "$OUT"
OUT=$(cd "$OUT" && pwd)
shift
IMAGE_COMPONENTS="duo-wc duo-shell duo-apps duo-settings duo-screencast battery power telephony plymouth
android maint hotspot firewall homecrypt devmode sensors stock fingerprint"
# shellcheck disable=SC2086  # the list is split into words on purpose
[ $# -gt 0 ] || set -- $IMAGE_COMPONENTS
mkdir -p "$OUT"

# shellcheck source=scripts/lib/withheld.sh
. "$R/scripts/lib/withheld.sh"
stale_ok=
if [ "${ALLOW_STALE:-}" = 1 ]; then
    [ "${OPENDUO_RELEASE:-}" != 1 ] || { echo "stage-components: ALLOW_STALE=1 in a release build" >&2; exit 2; }
    stale_ok=1
fi

built() { # PART: a built part this tree's sources made (scripts/lib/built-from.sh)
    "$R/scripts/lib/built-from.sh" check "$1" && return 0
    [ -n "$stale_ok" ] || exit 1
    echo "stage-components: ALLOW_STALE=1: $1 taken all the same (a test build)" >&2
}

# A component's directory, copied whole (its tests, caches and withheld files
# left out).
tree() { # source destination
    mkdir -p "$2"
    tar -C "$1" --exclude=tests --exclude=__pycache__ --exclude='*.pyc' --exclude=out --exclude=target \
        --exclude=.ruff_cache --exclude=.pytest_cache --exclude=.mypy_cache \
        -cf - . | tar -C "$2" -xf -
    drop_withheld "${1#"$R"/}" "$2"
}

for c in "$@"; do
    d=$OUT/$c
    rm -rf "$d"
    case $c in
    duo-wc)
        W=$R/compositor/duo-wc
        built duo-wc
        mkdir -p "$d"
        cp -a "$W/out/duo-wc" "$W"/dist/* "$W/tools/touch.py" "$W/tools/key.py" "$W/tools/toplevels.py" \
            "$W/install-files.sh" "$d/"
        ;;
    duo-shell)
        S=$R/shell/duo-shell
        mkdir -p "$d/duoshell"
        cp -a "$S/duo-shell" "$S/duo-shell-helper" "$S/duo-lock" "$S/duo-lock-helper" "$S/duo-wallpaper-bing" \
            "$S/duo-clipboard-bridge" "$S/90_duo2-os.gschema.override" "$S/systemd" \
            "$S/portals.conf" "$S/org.duo2os.Shell.conf" "$S/lock/gen-protocols.py" "$S/install-files.sh" "$d/"
        cp -a "$S"/duoshell/*.py "$S"/duoshell/*.css "$d/duoshell/"
        cp -a "$S/icons" "$d/"
        ;;
    duo-apps | duo-settings | duo-screencast)
        tree "$R/shell/$c" "$d"
        [ "$c" != duo-settings ] || cp -a "$R/compositor/duo-wc/tools/touch-calib.py" "$d/"
        ;;
    battery | power | android | maint | hotspot | firewall | homecrypt)
        tree "$R/$c" "$d"
        ;;
    telephony)
        built lpac
        built 81voltd
        tree "$R/telephony" "$d"
        # duo2-esim's fake lpac is installed (tests/ is left out above)
        mkdir -p "$d/tests"
        cp -a "$R/telephony/tests/fake_lpac.py" "$d/tests/"
        cp -a "$O/lpac" "$d/lpac-bin"
        cp -a "$O/81voltd" "$d/81voltd-bin"
        ;;
    plymouth)
        tree "$R/rootfs/plymouth" "$d"
        ;;
    devmode)
        tree "$R/devmode" "$d"
        cp -a "$R/scripts/check-personal-data" "$d/check_personal_data.py"
        cp -a "$R/telephony/debug/imsd-logger" "$d/imsd-logger"
        ;;
    sensors)
        built sensors
        mkdir -p "$d/bin"
        cp -a "$R"/sensors/duo-posed/{duo-posed,duo2-ssc,duo2_ssc.py,posepolicy.py} "$R"/sensors/dist/* "$d/"
        cp -a "$R"/sensors/duo-brightness/{duo-brightness,brightnesspolicy.py} "$d/"
        cp -a "$R/sensors/install-files.sh" "$d/"
        cp -a "$O/duo2-sensors-bin/." "$d/bin/"
        ;;
    touch)
        # Our part of the touch stack: the daemon (built from touch/ with the
        # NDK), the pen and touch tools, and the image's touch files (the
        # overlay is their source). The runtime it runs in (/opt/duo2-touch:
        # Microsoft's heat processor and the stock libraries) is never staged.
        V=$R/rootfs/overlay
        mkdir -p "$d/tools" "$d/files"
        cp -a "$R/touch/install-files.sh" "$d/"
        for f in "$R"/touch/tools/*.py "$R"/touch/tools/*.sh; do
            [ ! -e "$f" ] || cp -a "$f" "$d/tools/"
        done
        drop_withheld touch/tools "$d/tools"
        (cd "$V" && cp -a --parents etc/systemd/system/duo2-touchd.service usr/lib/udev/rules.d/90-duo2-touch.rules \
            usr/lib/systemd/system-sleep/duo2-touchd usr/local/sbin/duo2-touch-calibration \
            etc/duo2/touch-calibration etc/duo2/touch-mode etc/duo2/pen.conf \
            usr/share/libinput/90-duo2-pen.quirks usr/local/sbin/duo2-pend etc/systemd/system/duo2-pend.service \
            usr/local/sbin/duo2-bt-conf etc/systemd/system/bluetooth.service.d/20-duo2-privacy.conf \
            "$d/files/")
        # The daemon and the liblog shim the runtime loads beside it (one
        # build): without them the phone would keep an older daemon.
        if [ -n "$stale_ok" ] && [ ! -x "$O/touchd/duo2-touchd" ]; then
            echo "stage-components: ALLOW_STALE=1: touch staged without duo2-touchd (a test build)" >&2
        else
            built touchd
            cp -a "$O/touchd/duo2-touchd" "$O/touchd/liblog-stderr.so" "$d/"
        fi
        ;;
    stock)
        # duo2-stock-import and the host recipes it runs on the phone
        tree "$R/stock" "$d"
        mkdir -p "$d/scripts"
        cp -a "$R/scripts/collect-firmware.sh" "$R/scripts/mdt2mbn.py" "$R/scripts/camx-sensor-tables.py" \
            "$R/scripts/camx-module-dump.py" "$R/scripts/axml2xml.py" "$d/scripts/"
        ;;
    fingerprint)
        # The engine's command line and the polkit rule; the reader's driver
        # is in OpenDuo's libfprint (fingerprint/libfprint/build-debs.sh).
        # copyright.libqcomtee: the notice of the library linked into it.
        built fingerprint
        mkdir -p "$d"
        cp -a "$O/fingerprint/duo2-fingerprintd" "$O/fingerprint/copyright.libqcomtee" \
            "$R/fingerprint/50-duo2-fprintd.rules" "$R/fingerprint/install-files.sh" "$d/"
        ;;
    nibfair)
        built nibfair
        mkdir -p "$d"
        cp -a "$R/apps/nibfair/out/nibfair" "$R/apps/nibfair/org.duo2os.Nibfair.desktop" \
            "$R/apps/nibfair/org.duo2os.Nibfair.svg" "$R/apps/nibfair/install-files.sh" "$d/"
        ;;
    *)
        echo "stage-components: unknown component $c" >&2
        exit 2
        ;;
    esac
done
# Git keeps only the executable bit: the files' other mode bits come from the
# checkout's umask (0002 here: group-writable root files in /etc). What is
# installed takes the repository's modes, not the build host's.
chmod -R go-w "$OUT"
