#!/bin/sh
# Put the telephony files in place, as root, on the phone (install.sh runs it
# there) or in the image (rootfs/install-components.sh runs it under qemu):
# one list for both. The packages come first (install.sh, rootfs/Dockerfile).
#
#   install-files.sh USER   (run from this directory; USER = the GUI user)
set -eu
U=$1
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"

# The modem's low-power hook (before ModemManager), the SIM slots, the modem
# switch + mobile data daemon.
install -m 0755 duo2-modem-lpm duo2-sim duo2-wwan duo2-sms-storage /usr/local/sbin/
install -m 0644 systemd/duo2-modem-lpm.service systemd/duo2-wwan.service /etc/systemd/system/
install -D -m 0644 systemd/ModemManager-duo2.conf /etc/systemd/system/ModemManager.service.d/duo2.conf
install -D -m 0644 30-wwan.network /etc/systemd/network/30-wwan.network
install -d /etc/duo2
install -m 0644 wwan.conf /etc/duo2/wwan.conf.dist
[ -e /etc/duo2/wwan.conf ] || install -m 0644 wwan.conf /etc/duo2/wwan.conf
systemctl enable ModemManager.service duo2-modem-lpm.service duo2-wwan.service

# VoLTE (README "VoLTE"): 81voltd, the IMS Data service the
# modem's IMS client asks for its PDNs (ims, and sos for an emergency call
# over LTE), built from source by 81voltd/build.sh into out/81voltd
# (install.sh and the image bring it as 81voltd-bin/). Enabled: it has to be
# there when the modem starts, and every boot is a fresh modem start (started
# later on a running modem, the IMS client does not ask until the modem
# restarts: duo2-volte restart). duo2-volte (status, that restart) and
# duo2-imsa (the IMS registration) beside it.
install -m 0755 duo2-volte duo2-imsa /usr/local/sbin/
install -m 0644 systemd/81voltd.service /etc/systemd/system/
if [ -x 81voltd-bin/sbin/81voltd ]; then
    # enabled when it first arrives (the image, a first install, the update
    # that brings it); later runs keep what the phone's owner chose
    # (systemctl disable 81voltd: no VoLTE, calls over 2G fallback)
    # (before the binary: a first run cut short in between still enables it)
    [ -e /usr/local/sbin/81voltd ] || systemctl enable 81voltd.service
    # only a changed binary is replaced: a running 81voltd left on a replaced
    # one is what asks for the restart below
    cmp -s 81voltd-bin/sbin/81voltd /usr/local/sbin/81voltd ||
        install -m 0755 81voltd-bin/sbin/81voltd /usr/local/sbin/81voltd
    install -D -m 0644 -t /usr/local/share/doc/81voltd 81voltd-bin/share/doc/81voltd/*
    install -D -m 0644 -t /usr/local/share/man/man1 81voltd-bin/share/man/man1/81voltd.1
fi

# On a running phone (an update, install.sh) VoLTE and a new ModemManager
# take effect at the modem's next start, and no package may restart
# ModemManager in a running session (maint/policy-rc.d): ask for a restart (Settings > Updates) while an
# enabled 81voltd has not run since boot, or while it or ModemManager runs a
# binary an update has replaced. A disabled or crashing 81voltd asks for
# nothing.
not_started() {
    systemctl is-enabled --quiet "$1" 2>/dev/null || return 1
    [ "$(systemctl show -p ExecMainStartTimestampMonotonic --value "$1" 2>/dev/null)" = 0 ]
}
replaced() {
    pid=$(systemctl show -p MainPID --value "$1" 2>/dev/null) || return 1
    [ -n "$pid" ] && [ "$pid" != 0 ] || return 1
    case $(readlink "/proc/$pid/exe" 2>/dev/null) in
    *" (deleted)") return 0 ;;
    esac
    return 1
}
if [ -d /run/systemd/system ]; then
    if { [ -x /usr/local/sbin/81voltd ] && not_started 81voltd.service; } ||
        replaced 81voltd.service || replaced ModemManager.service; then
        touch /run/reboot-required
        echo openduo-telephony-surface-duo2 >>/run/reboot-required.pkgs
    fi
fi

# The GUI user's apps may use the modem (no logind session: polkit's "active"
# defaults never apply).
install -d -m 0755 /etc/polkit-1/rules.d
sed "s/@USER@/$U/" 50-duo2-modemmanager.rules >/etc/polkit-1/rules.d/50-duo2-modemmanager.rules
chmod 0644 /etc/polkit-1/rules.d/50-duo2-modemmanager.rules

# Calls and Chatty in the background once duo-wc's session is up.
install -d /usr/local/lib/duo2-telephony
install -m 0755 session-start /usr/local/lib/duo2-telephony/session-start

# Call audio: the voice path, call volume and mute (a user service, with the
# user's PipeWire; linger starts it at boot).
install -m 0755 duo2-callaudio /usr/local/lib/duo2-telephony/duo2-callaudio
install -m 0644 callaudio.conf /etc/duo2/callaudio.conf.dist
[ -e /etc/duo2/callaudio.conf ] || install -m 0644 callaudio.conf /etc/duo2/callaudio.conf
install -m 0644 systemd/user/duo2-callaudio.service /etc/systemd/user/
# the q6voice bring-up switches of 2026-11-08 are gone with the debug kernel
rm -f /etc/modprobe.d/duo2-q6voice.conf
install -D -m 0644 dbus/org.mobian_project.CallAudio.service \
    /usr/local/share/dbus-1/services/org.mobian_project.CallAudio.service
systemctl --global enable duo2-callaudio.service >/dev/null 2>&1 ||
    { install -d /etc/systemd/user/default.target.wants &&
      ln -sf /etc/systemd/user/duo2-callaudio.service /etc/systemd/user/default.target.wants/; }
install -m 0644 systemd/user/duo-telephony-session.path systemd/user/duo-telephony-session.service \
    systemd/user/duo-calls-daemon.service systemd/user/duo-chatty-daemon.service /etc/systemd/user/
systemctl --global enable duo-telephony-session.path >/dev/null 2>&1 ||
    { install -d /etc/systemd/user/default.target.wants &&
      ln -sf /etc/systemd/user/duo-telephony-session.path /etc/systemd/user/default.target.wants/; }

# The speakers and the earpiece start with an app's short latency too (from
# WirePlumber's next start, at the latest the next boot).
install -D -m 0644 51-duo2-speaker.conf /etc/wireplumber/wireplumber.conf.d/51-duo2-speaker.conf

# The eSIM (duo2-esim over lpac, built from source by lpac/build.sh into
# out/lpac; install.sh and the image bring it as lpac-bin/). The helper asks
# the user in the shell before any change; any app may read the profiles.
install -m 0755 duo2-esim /usr/local/sbin/duo2-esim
install -m 0644 tests/fake_lpac.py /usr/local/lib/duo2-telephony/fake_lpac.py
if [ -x lpac-bin/bin/lpac ]; then
    install -m 0755 lpac-bin/bin/lpac /usr/local/bin/lpac
    install -d /usr/local/share/doc/lpac
    cp -a lpac-bin/share/doc/lpac/. /usr/local/share/doc/lpac/
fi
rule=$(mktemp)
echo "$U ALL=(root) NOPASSWD: /usr/local/sbin/duo2-esim" >"$rule"
if visudo -cqf "$rule"; then
    install -m 0440 "$rule" /etc/sudoers.d/duo2-esim
fi
rm -f "$rule"

# XTRA assistance data for the GNSS engine (docs/hardware/location.md): the
# helper and its twice-daily timer, NOT enabled (the owner decides: the
# download goes to the server the modem names).
install -m 0755 duo2-gnss-assist /usr/local/sbin/duo2-gnss-assist
install -m 0644 systemd/duo2-gnss-assist.service systemd/duo2-gnss-assist.timer /etc/systemd/system/
