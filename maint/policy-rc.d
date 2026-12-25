#!/bin/sh
# openduo-policy-rc.d
#
# Which services a Debian package's own scripts may restart while the phone is
# running (they ask through invoke-rc.d and deb-systemd-invoke). Everything may,
# except the services below: restarting them in the middle of a session would
# take the screen, a call, mobile data, a headset, the sensors or running
# Android apps with it (or flush the firewall's rules). Their new version runs from the next restart, which
# Settings > Updates then asks for.
#
# Installed by openduo-maint (docs/UPDATES.md). An update replaces this file as
# long as the "openduo-policy-rc.d" line above is in it: to keep rules of your
# own, remove that line.
#
# Called as: policy-rc.d [--quiet] UNIT "ACTION..." [RUNLEVEL]; 101 = do not.
run=${DUO2_RUNDIR:-/run} # the tests' stand-in for /run

while :; do
    case ${1:-} in
    --*) shift ;;
    *) break ;;
    esac
done
unit=${1:-}

# No running systemd (an image being built, a chroot, a container): nothing
# is started or restarted.
[ -d "$run/systemd/system" ] || exit 101

case ${unit%.service} in
dbus | systemd-logind | seatd | \
    ModemManager | rmtfs | qrtr-ns | tqftpserv | \
    wpa_supplicant | wpa_supplicant@* | bluetooth | \
    hexagonrpcd | hexagonrpcd-suspend | hexagonrpcd-resume | iio-sensor-proxy | \
    nftables | waydroid-container) ;;
*) exit 0 ;;
esac

for action in ${2:-}; do
    case $action in
    restart | try-restart | force-reload | reload-or-restart | try-reload-or-restart)
        # held back while it runs: the old code stays until the phone restarts
        if systemctl is-active --quiet "$unit" 2>/dev/null; then
            : >>"$run/reboot-required" 2>/dev/null || true
            echo "${DPKG_MAINTSCRIPT_PACKAGE:-$unit}" >>"$run/reboot-required.pkgs" 2>/dev/null || true
        fi
        exit 101
        ;;
    esac
done
exit 0
