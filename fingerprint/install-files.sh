#!/bin/sh
# Put OpenDuo's fingerprint pieces in place, as root (the
# openduo-fingerprint-surface-duo2 package runs it; the image too):
#
#   install-files.sh USER
#
#   /usr/local/sbin/duo2-fingerprintd   the engine's command line (diagnostics:
#                                       info, list, db-check; README.md)
#   /etc/polkit-1/rules.d/50-duo2-fprintd.rules
#                                       USER verifies their own fingerprints
#                                       without a password and may not enrol
#                                       or remove one (root does that after
#                                       the PIN: duo-lock-helper)
#
# The reader itself is fprintd (Debian's) with OpenDuo's libfprint (its
# fpc_duo2 driver and fprintd.service's drop-in come with libfprint-2-2); the
# TA is the phone's own, imported read-only from its modem partition by
# duo2-stock-import (openduo-stock-surface-duo2). Nothing here touches the
# template database in /var/lib/duo2-fingerprint.
set -eu
U=$1
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
case $U in
    '' | *[!a-z0-9_-]*)
        echo "fingerprint: not a user name: $U" >&2
        exit 2
        ;;
esac
install -D -m 0755 duo2-fingerprintd /usr/local/sbin/duo2-fingerprintd
rule=$(mktemp)
sed "s/@USER@/$U/g" 50-duo2-fprintd.rules >"$rule"
install -D -m 0644 "$rule" /etc/polkit-1/rules.d/50-duo2-fprintd.rules
rm -f "$rule"
# The bring-up's hand installation pinned OpenDuo's libfprint by its version
# (fingerprint/README.md, history): the archive's own pin replaces it.
rm -f /etc/apt/preferences.d/duo2-fingerprint-test
