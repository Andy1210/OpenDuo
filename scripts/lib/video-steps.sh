# shellcheck shell=bash
# The steps of duo2-encoder-test and duo2-decoder-test: each runs on the phone
# in a systemd unit of its own, with a time limit, and stops itself there at a
# call, a kernel error, 75 C on a CPU, a battery at 40.0 C or under 30 %. It
# starts only when the battery is under 36.0 C.
#
# Source it with ALL (the names of the steps), step_part (prints the phone's
# "case" branches for them) and limit (seconds for a step) defined, and EXTRA (more
# files that the steps need on the phone) if there are any; it gives quick_ssh, run_steps, run_all, boot_back.

HERE=$R/scripts
KOUT=${DUO2_KOUT:-out/linux}
REL=$(cat "$R/$KOUT/include/config/kernel.release")
: "${REL:?no kernel release in $KOUT}"
UNIT=duo2-enc-test

quick_ssh() { # one that gives up quickly: the phone may be asleep or gone
    # shellcheck disable=SC2086
    timeout 25 ssh -n -o BatchMode=yes -o ConnectTimeout=8 $DUO2_SSH_OPTS "$DUO2_HOST" "$@" 2>/dev/null
}

phone_part() {
    cat <<'EOF'
#!/bin/bash
# part.sh STEP RELEASE USER, as root on the phone
set -u
STEP=$1 REL=$2 GUI=$3 MARK="duo2-video-steps $1 $$"
cd /run/duo2-enc || exit 1
CLIPS=/var/tmp/duo2-video
DEV=/sys/bus/platform/devices/aa00000.video-codec
BAD='cut here|BUG:|Oops|Internal error|blocked for more|soft lockup|rcu.*stall|arm-smmu.*(fault|error)|qcom-iris.*(watchdog|sys error|session error|firmware:|error in|not released|failed|leaking|cannot run)|non-pixel.*(failed|leaking)'
FINE='failed to suspend|skip power collapse' # how a busy core says "not now"

say() { echo "[$STEP] $*"; }
end() {
    local p
    for p in $(jobs -p); do kill "$p" 2>/dev/null; done
    say "$*"
    exit 1
}
# The video nodes' numbers change from boot to boot (the camera has 17 of its own)
node() { # decoder|encoder
    local f
    f=$(grep -lx "qcom-iris-$1" /sys/class/video4linux/video*/name) || end "STOPPED: no iris $1 node"
    f=${f%/name}
    echo "/dev/${f##*/}"
}
closed() { [ "$(stat -c %U:%G:%a "$(node encoder)")" = root:video:660 ]; } # to others than the group
# Since the start of the step, also when the kernel's buffer has gone round
kbad() {
    dmesg | awk -v m="$MARK" 'index($0, m) { n = 0; next } { l[n++] = $0 }
        END { for (i = 0; i < n; i++) print l[i] }' | grep -E "$BAD" | grep -vE "$FINE"
}
hot() {
    local z m=0 t
    for z in /sys/class/thermal/thermal_zone*; do
        case $(cat "$z/type") in cpu*) t=$(cat "$z/temp" 2>/dev/null || echo 0); [ "$t" -gt "$m" ] && m=$t ;; esac
    done
    echo $((m / 1000))
}
guard() {
    local c
    [ "$(mmcli -m any --voice-list-calls 2>/dev/null | grep -c Call/)" = 0 ] || end "STOPPED: a call is up"
    [ -z "$(kbad)" ] || { kbad | head; end "STOPPED: kernel error"; }
    [ "$(cat /sys/class/power_supply/qcom-battmgr-bat/capacity)" -ge 30 ] || end "STOPPED: battery under 30 %"
    [ "$(cat /sys/class/power_supply/qcom-battmgr-bat/temp)" -lt 400 ] || end "STOPPED: the battery is at 40 C"
    c=$(hot)
    [ "$c" -lt 75 ] || end "STOPPED: a CPU is at $c C"
}
# watch PID...: wait for them, guarding; fails when one failed
watch() {
    local p rc=0
    for p in "$@"; do
        while kill -0 "$p" 2>/dev/null; do guard; sleep 1; done
        wait "$p" || rc=1
    done
    sleep 1; guard
    return $rc
}
size() { ffprobe -v error -select_streams v -show_entries stream=codec_name,width,height -of csv=p=0 "$1"; }
frames() { ffprobe -v error -count_frames -select_streams v -show_entries stream=nb_read_frames -of csv=p=0 "$1" 2>&1 | head -1 | tr -d ,; }
# enc W H FRAMES [ENV]: encode as fast as it goes, decode in software, count
enc() {
    local n
    env ${4:-PLAIN=1} timeout -k 5 60 ./encoder-test "$1" "$2" "$3" 0 a.bin & watch $! || end "FAILED: encoder-test $*"
    n=$(frames a.bin)
    say "decoded: $n frames, $(size a.bin)"
    [ "$n" = "$3" ] || end "FAILED: $n of $3 frames decoded"
}
nap() { # suspend for about 20 s, woken by the RTC; fails if the phone did not sleep
    local s
    s=$(cat /sys/power/suspend_stats/success)
    rtcwake -m no -d rtc1 -s 20 > /dev/null || return 1
    busctl call org.freedesktop.login1 /org/freedesktop/login1 org.freedesktop.login1.Manager Suspend b false
    for _ in $(seq 60); do
        [ "$(cat /sys/power/suspend_stats/success)" -gt "$s" ] && { sleep 5; return 0; }
        sleep 1
    done
    rtcwake -m disable -d rtc1 > /dev/null
    return 1
}
midsleep() { # a suspend in the middle of an encode
    timeout -k 5 150 ./encoder-test 1920 1080 900 33 1.bin & p=$!
    sleep 5
    nap || say "note: no suspend during the encode (a busy core may refuse it)"
    watch $p || end "FAILED: the encode did not survive the suspend"
    [ "$(frames 1.bin)" = 900 ] || end "FAILED: frames lost over the suspend"
    enc 1920 1080 300
}

for t in mmcli fuser ffprobe awk; do
    command -v $t > /dev/null || end "STOPPED: no $t on the phone"
done
[ "$(hot)" -gt 0 ] || end "STOPPED: no CPU temperature"
echo "<6>$MARK" > /dev/kmsg
[ "$(uname -r)" = "$REL" ] || end "STOPPED: this is kernel $(uname -r), not $REL"
[ -d $DEV/of_node/non-pixel ] || end "STOPPED: no non-pixel node, the encoder would reset the phone"
closed || end "STOPPED: the encoder's node is open to others"
[ -z "$(fuser "$(node decoder)" "$(node encoder)" 2>/dev/null)" ] || end "STOPPED: the video core is in use"
guard
[ "$(cat /sys/class/power_supply/qcom-battmgr-bat/temp)" -lt 360 ] || end "STOPPED: the battery is not under 36 C"
# The heat of the step before is not this one's: a step that decodes in software came to 75 C with it
for _ in $(seq 60); do [ "$(hot)" -ge 48 ] || break; sleep 2; done
case $STEP in
EOF
    step_part
    cat <<'EOF'
decoder) # what duo2-video-test check says, with the limits of this script
    bash ./check.sh $CLIPS "$GUI" > check.log 2>&1 & watch $! || { cat check.log; end "FAILED: duo2-video-test check"; }
    cat check.log
    [ "$(grep -c 'frames, equal' check.log)" = 5 ] && ! grep -q DIFFERENT check.log || end "FAILED: wrong pictures" ;;
*) end "unknown step" ;;
esac
sleep 4
[ "$(cat $DEV/power/runtime_status)" = suspended ] || end "FAILED: the video core is not at rest"
guard
say PASSED
EOF
}

cool() { # wait until the battery is under 36 C
    local t
    for _ in $(seq 60); do
        t=$(quick_ssh cat /sys/class/power_supply/qcom-battmgr-bat/temp) || t=
        [ -z "$t" ] || [ "$t" -ge 360 ] || return 0
        sleep 20
    done
    echo "STOPPED: the battery is still at ${t:-?} (tenths of a degree) after 20 minutes" >&2
    return 1
}

boot_id() { quick_ssh cat /proc/sys/kernel/random/boot_id; }

run_steps() { # STEP...
    local s f B W S stop N keep
    # shellcheck disable=SC2086
    [ $# -gt 0 ] || set -- $ALL
    for s in "$@"; do
        case " $ALL " in *" $s "*) ;; *) echo "unknown step $s" >&2; exit 2 ;; esac
    done
    [ "$(duo2_ssh uname -r)" = "$REL" ] || { echo "the phone does not run $REL: '$0 try' first" >&2; exit 1; }
    B=$(boot_id)
    W=$(mktemp -d)
    # shellcheck disable=SC2064 # now: W is gone when the shell ends
    trap "rm -rf '${W:?}'" EXIT
    # The image of telephony/81voltd/build.sh; static: nothing to install
    for f in encoder-test encoder-stress decoder-stress; do
        docker run --rm -u "$(id -u):$(id -g)" -v "$HERE/lib":/s:ro -v "$W":/o duo2-81voltd-cross:trixie \
            aarch64-linux-gnu-gcc -O2 -static -o "/o/$f" "/s/$f.c"
    done
    "$HERE/duo2-video-test" print-check > "$W/check.sh"
    phone_part > "$W/part.sh"
    # shellcheck disable=SC2086
    [ -z "${EXTRA:-}" ] || cp $EXTRA "$W/"
    S=$(duo2_stage encoder-test)
    : "${S:?}"
    duo2_ssh "mkdir -p $S"
    duo2_scp "$W"/* "$DUO2_HOST:$S/"
    duo2_ssh "sudo install -d -m 700 /run/duo2-enc && sudo install -m 700 $S/* /run/duo2-enc/ && rm -r $S"
    for s in "$@"; do
        cool || exit 1
        echo "== $s ($(date +%T))"
        keep="systemd-inhibit --what=sleep:idle --who=duo2-video-steps --why=test"
        case $s in *suspend | midsleep) keep= ;; esac
        duo2_ssh "sudo systemctl reset-failed $UNIT 2>/dev/null; sudo systemd-run --quiet --unit=$UNIT \
            -p RuntimeMaxSec=$(limit "$s") -p TimeoutStopSec=10 -p StandardOutput=truncate:/run/duo2-enc/log \
            -p StandardError=inherit $keep bash /run/duo2-enc/part.sh $s $REL $DUO2_USER"
        stop=$(($(date +%s) + $(limit "$s") + 60))
        while [ "$(date +%s)" -lt $stop ]; do
            sleep 5
            case $(quick_ssh systemctl is-active $UNIT || true) in inactive | failed) break ;; esac
        done
        quick_ssh sudo cat /run/duo2-enc/log | tee "$W/log" || true
        N=$(boot_id) || N=
        for _ in $(seq 12); do
            [ -z "$N" ] || break
            sleep 20
            N=$(boot_id) || N=
        done
        if [ "$N" != "$B" ]; then
            [ -n "$N" ] || { echo "the phone does not answer" >&2; exit 3; }
            echo "RESET in step $s: the phone runs $(quick_ssh uname -r) now; scripts/duo2-pon-log says why" >&2
            exit 3
        fi
        if ! grep -q "^\[$s\] PASSED" "$W/log"; then
            duo2_ssh "sudo dmesg | grep -iE 'iris|smmu|scm|cut here' | tail -30" || true
            echo "FAILED in step $s; stopped there" >&2
            exit 1
        fi
    done
    duo2_ssh "sudo rm -r /run/duo2-enc"
    echo "RESULT: all steps passed: $*"
}

run_all() { # NAME STEP...: boot the test kernel, the steps, back, whatever happens
    local name=$1 rc=0 log
    shift
    [ "$(duo2_ssh 'command -v mmcli > /dev/null && sudo mmcli -m any --voice-list-calls 2>/dev/null | grep -c Call/' || true)" = 0 ] ||
        { echo "a call is up, or the phone does not answer" >&2; exit 1; }
    duo2_ssh 'cd /var/tmp/duo2-video && ls vp9-1080p30.webm h264-1080p30.mp4 hevc-1080p30.mp4 h264-2160p30.mp4 hevc-2160p30.mp4' \
        > /dev/null 2>&1 || "$HERE/duo2-video-test" clips
    "$HERE/duo2-try" || { "$0" back || true; echo "$name: the test kernel did not come up" >&2; exit 1; }
    trap '"$0" back; exit 130' INT TERM
    "$0" run "$@" || rc=$?
    log=$R/out/$name-dmesg-$(date +%Y%m%d-%H%M%S).txt
    quick_ssh "uname -r; sudo dmesg | grep -iE 'iris|video-codec|smmu|scm|cut here|BUG:'" > "$log" || true
    echo "the kernel's messages: $log ($(grep -c . "$log") lines)"
    "$0" back
    if [ $rc = 0 ]; then echo "$name: PASSED"; else echo "$name: FAILED ($rc)"; fi
    exit $rc
}

boot_back() { # to the known-good kernel; the test kernel goes
    local NOW KEPT
    if [ "$(duo2_ssh uname -r)" = "$REL" ]; then
        OLD_BOOT_ID=$(boot_id)
        export OLD_BOOT_ID
        duo2_reboot
        duo2_wait_up 360
    fi
    NOW=$(duo2_ssh uname -r)
    [ "$NOW" != "$REL" ] || { echo "still on $REL" >&2; exit 1; }
    # Never the modules of a kernel that a boot entry still needs: duo2.conf's
    # (its Image names the release) or a packaged one's
    KEPT=$(duo2_ssh "sudo sh -c 'grep -a -m1 -o \"Linux version [^ ]*\" /boot/efi/duo2/Image; ls /boot/efi/openduo'") ||
        { echo "cannot read which kernels the phone keeps: nothing removed" >&2; exit 1; }
    if printf '%s\n' "$KEPT" | sed 's/^Linux version //' | grep -qxF "$REL"; then
        echo "$REL is one of the phone's own kernels: its modules stay" >&2
        exit 1
    fi
    # The administrator cannot list the ESP: the pattern is root's to expand
    duo2_esp_ssh "sudo sh -c 'rm -f /boot/efi/loader/entries/duo2-test*.conf; rm -rf /boot/efi/duo2/test'; sudo rm -rf '/lib/modules/${REL:?}'; sync"
    echo "back on $NOW, failed units: $(duo2_ssh 'systemctl --failed --no-legend | wc -l')"
    "$HERE/duo2-health"
}
