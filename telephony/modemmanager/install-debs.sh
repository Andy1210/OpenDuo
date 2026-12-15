#!/usr/bin/env bash
# Put OpenDuo's ModemManager (telephony/modemmanager/build-debs.sh,
# out/modemmanager-debs/) on the running phone: apt installs, of the source's
# packages, the ones the phone already has (modemmanager, libmm-glib0,
# gir1.2-modemmanager-1.0: they share one version); then ModemManager restarts
# on the new binary (dpkg restarts no service on OpenDuo: the image keeps the
# Debian base image's /usr/sbin/policy-rc.d): duo2-wwan stopped, ModemManager
# restarted, duo2-wwan started again. Mobile data and IMS drop for some
# seconds; refused, before anything is installed, while a call is in progress.
#
#   telephony/modemmanager/install-debs.sh [--no-restart]
#
# The image gets the same packages from scripts/build-images.sh. The way back
# is Debian's version (apt install --allow-downgrades modemmanager=<version>
# and the same for the others).
set -euo pipefail
R=$(cd "$(dirname "$0")/../.." && pwd)
D=$R/out/modemmanager-debs
. "$R/scripts/lib/remote.sh"
[ -n "$(ls "$D"/modemmanager_*.deb 2>/dev/null)" ] ||
    { echo "no packages in $D: telephony/modemmanager/build-debs.sh first" >&2; exit 1; }

# shellcheck disable=SC2016 # expanded on the phone
no_call='if [ "$(mmcli -m any --voice-list-calls 2>/dev/null | grep -c Call/)" != 0 ]; then
    echo "a call is in progress: try again after it" >&2
    exit 1
fi'
[ "${1:-}" = --no-restart ] || duo2_ssh "$no_call"

tmp=$(duo2_stage modemmanager-debs)
duo2_ssh "rm -rf $tmp && mkdir -p $tmp"
# not the debug symbols
debs=()
for f in "$D"/*.deb; do
    case $f in *-dbgsym_*) ;; *) debs+=("$f") ;; esac
done
duo2_scp "${debs[@]}" "$DUO2_HOST:$tmp/"
duo2_ssh "set -eu
cd $tmp
want=''
for f in *.deb; do
    p=\${f%%_*}
    dpkg-query -W -f='\${Status}' \"\$p\" 2>/dev/null | grep -q 'install ok installed' && want=\"\$want ./\$f\"
done
echo \"== installing:\$want\"
sudo apt-get install -y --no-install-recommends \$want
dpkg-query -W modemmanager libmm-glib0 gir1.2-modemmanager-1.0 2>/dev/null
rm -rf $tmp"
[ "${1:-}" = --no-restart ] && exit 0
echo "== restarting ModemManager on the new binary"
# shellcheck disable=SC2016 # expanded on the phone
duo2_ssh "set -eu
$no_call" || { echo "ModemManager not restarted: run this again later, or reboot" >&2; exit 1; }
duo2_ssh 'set -eu
sudo systemctl stop duo2-wwan
sudo systemctl restart ModemManager
sudo systemctl start duo2-wwan
systemctl --no-pager --plain is-active ModemManager duo2-wwan'
