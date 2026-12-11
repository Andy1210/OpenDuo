#!/usr/bin/env bash
# Install OpenDuo on a Surface Duo 2 from a computer (docs/INSTALL.md).
#
#   scripts/install-openduo.sh --backup DIR [--images DIR] [options]
#
# What it does, in order (it stops at the first thing that is not as expected):
#   1. checks the computer: adb, fastboot, the release images and their
#      SHA256SUMS; fetches the WOA Project's files (the UEFI, the headless
#      recovery, parted) from their pinned URLs and checks their sha256;
#   2. finds the Surface Duo 2 (in Android with USB debugging, in fastboot,
#      or in the WOA recovery) and checks that its bootloader is unlocked;
#   3. starts the WOA headless recovery FROM RAM (fastboot boot: it writes
#      nothing by itself);
#   4. BACKUP, read only: every partition table and every partition except
#      userdata and super (persist, the modem's modemst1/modemst2/fsg/fsc,
#      sfpd, boot_a/boot_b, ...) into DIR, each one checked against the
#      phone's sha256. They hold the phone's identifiers and calibration:
#      keep DIR safe, never upload it anywhere;
#   5. after you type "yes": replaces userdata (on sda) by esp (1 GiB) and
#      linux (the rest), writes the ESP and root images there, writes the
#      UEFI into boot_a and boot_b, checking each write against its sha256;
#   6. restarts the phone. Its first start grows the root, imports the
#      firmware from the phone's own stock partitions, and restarts once more.
#
# With --dual-boot Android stays: userdata becomes esp + linux + a smaller
# userdata for Android at the end (new and empty: Android sets it up with a
# factory reset from its recovery), and boot_a / boot_b get a dual-boot image
# instead of the UEFI alone: Android's own boot image (the backup of the slot
# Android starts from) with the WOA UEFI and OpenDuo's boot menu added
# (duo2-dualboot-image, next to this script). At every start, after the
# bootloader's unlocked warning, the menu offers OpenDuo, Android and Android
# recovery: Volume Up / Down choose, Power starts; with no key OpenDuo starts
# after 3 s (docs/INSTALL.md, "Dual boot with Android"; what was tested on a
# phone: docs/hardware/dual-boot.md).
#
# --update-boot, on a phone that has both already: steps 1-4 as above (no
# release images are needed), then ONLY boot_a and boot_b get a dual-boot
# image made again (other menu settings, a newer duo2-dualboot-image, or
# Android's boot image after an Android system update, --android-boot); esp,
# linux and Android's userdata are not touched. About 60 MB to send.
#
# It never writes modemst1, modemst2, fsg, fsc, persist or any other stock
# partition, never runs `fastboot flash` (it wedges this bootloader), and
# never unlocks the bootloader (that is your step, docs/INSTALL.md).
#
# It numbers the steps ([4/6]), says how long each one usually takes and how
# long it took, and shows how far the big copies are (percent, speed, time
# left). On Linux, when adb or fastboot say "no permissions", it stops and
# names the fix: udev-rules.sh (next to this script), run once with sudo.
#
# Options:
#   --backup DIR      where the backups go (needed; created; an earlier backup
#                     there is checked and kept, a run can be resumed)
#   --images DIR      the release files (openduo-*-surface-duo2-{rootfs,esp}.img
#                     or .img.xz and SHA256SUMS; default: next to this script,
#                     else out/release)
#   --woa DIR         where the WOA files are kept (default ~/.cache/openduo/woa);
#                     put them there yourself when there is no network
#   --serial SERIAL   the phone's serial (default: the one Surface Duo 2 found)
#   --dry-run         print every command, run none (except `adb devices` and
#                     `fastboot devices`, to show which phone it would pick)
#   --yes             do not ask (the typed "yes" included)
#   --reinstall       the phone has OpenDuo already (esp and linux exist):
#                     write the images into them again
#   --dual-boot       keep Android beside OpenDuo (above). With --reinstall on
#                     a phone with OpenDuo alone: linux is made again, smaller
#                     (OpenDuo is erased), Android's userdata follows it; on a
#                     phone with both: the images go into esp and linux again
#                     and Android's userdata is kept
#   --android-size SIZE  Android's userdata, 32G by default (G or M; at least
#                     8G, and OpenDuo's linux keeps at least 16G)
#   --menu-default openduo|android  what the boot menu starts when no key is
#                     pressed (default openduo)
#   --menu-timeout S  the boot menu's countdown, 1-60 s (default 3)
#   --android-boot FILE  build the dual-boot image from this boot image
#                     instead of the backup of Android's active slot (needed
#                     after an Android system update)
#   --update-boot     write a new dual-boot image into boot_a and boot_b only,
#                     on a phone with OpenDuo beside Android (above); with
#                     --menu-default, --menu-timeout, --android-boot,
#                     --dry-run, --yes
#
# Environment: ADB, FASTBOOT (the tools; default adb and fastboot from PATH).
# It always names the phone (-s SERIAL) and never restarts the adb server, so
# other phones on the same computer are left alone.
set -euo pipefail

ADB=${ADB:-adb}
FASTBOOT=${FASTBOOT:-fastboot}
HERE=$(cd "$(dirname "$0")" && pwd)

# The WOA Project's files: pinned, never redistributed by OpenDuo.
UEFI_URL=https://github.com/WOA-Project/SurfaceDuo-Releases/releases/download/2611.01/Surface.Duo.2.UEFI-v2611.01.Secure.Boot.Disabled.Fast.Boot.zip
UEFI_ZIP=Surface.Duo.2.UEFI-v2611.01.Secure.Boot.Disabled.Fast.Boot.zip
UEFI_ZIP_SHA=bd2f8bf24369ee3b48d46a4edca247081151712adfcc5f2b2e4d03bd6aabe14f
UEFI_IN_ZIP="Surface Duo 2 UEFI (Secure Boot Disabled) (Fast Boot)/uefi_nosb.img"
UEFI_SHA=2be81b91abc40691b8829f6b870c6b1d8a668c6b23a4ff1fe22e7c9afe93e353
GUIDES=https://raw.githubusercontent.com/WOA-Project/SurfaceDuo-Guides/e51bfe0cb6caedc74ad7f33da89809bffc07b7de/Files
HEADLESS_SHA=d38809648d423b9700e1f2db7d810a9f406b2d0c08f47b9e9461617a5c317bef
PARTED_SHA=14fcc974bb9c87d26174a9bbe15659cf07d3a63eb5f950aaf1158257244f7b43
# --dual-boot: the same UEFI release as the FD (firmware image) that is
# appended to Android's kernel (duo2-dualboot-image)
FD_URL=https://github.com/WOA-Project/SurfaceDuo-Releases/releases/download/2611.01/Surface.Duo.2.UEFI-v2611.01.Secure.Boot.Disabled.FD.for.making.your.own.Dual.Boot.Image.zip
FD_ZIP=Surface.Duo.2.UEFI-v2611.01.Secure.Boot.Disabled.FD.for.making.your.own.Dual.Boot.Image.zip
FD_ZIP_SHA=8d4da2a412a0bf295e8f16f20ee9494d40bc8e3093caa78bfe77242093cf385b
FD_IN_ZIP="Surface Duo 2 UEFI (Secure Boot Disabled) (FD for making your own Dual Boot Image)/UefiPlatZetaNoSb.bin"
FD_SHA=0cd862a76631355970eff28e87f0cd480764634ac6fa908c74ec1496431df3ef

# What the phone must have before anything is written, and what is never backed up.
DUO2_PARTS="persist sfpd modemst1 modemst2 fsg fsc super boot_a boot_b modem_a dsp_a vendor_boot_a"
CRITICAL="persist modemst1 modemst2 fsg fsc sfpd devinfo misc boot_a boot_b"
NO_BACKUP="userdata super esp linux"
ESP_BYTES=$((1 << 30))
# --dual-boot. Android below 8 GiB fills up with its own apps and updates.
# OpenDuo's linux needs the root image (about 5 GiB) and, at the first start,
# about 4.4 GiB free for the firmware import (it copies 3.3 GB out of super),
# then room for Android apps (Waydroid), updates and files: 16 GiB at least.
ANDROID_MIN=$((8 << 30))
LINUX_MIN=$((16 << 30))
# The new userdata's first 4 MiB are cleared, so nothing left there from
# before looks like a file system to Android (it then treats it as empty).
ZERO_BYTES=$((4 << 20))
ZERO_SHA=bb9f8df61474d25e71fa00722318cd387396ca1736605e1248821cc0de3d3af8

BACKUP='' IMAGES='' WOA=${XDG_CACHE_HOME:-$HOME/.cache}/openduo/woa SERIAL='' DRY=0 YES=0 REINSTALL=0
DUAL=0 ANDROID_SIZE='' ANDROID_BOOT='' UPDATE=0 UPDATE_SAME=0 MENU_DEFAULT='' MENU_TIMEOUT=
ANDROID_EMPTY=0 # dual-reinstall: Android's userdata never set up by Android (its start zeros)
while [ $# -gt 0 ]; do
    case $1 in
    --backup) BACKUP=${2:?}; shift 2 ;;
    --images) IMAGES=${2:?}; shift 2 ;;
    --woa) WOA=${2:?}; shift 2 ;;
    --serial) SERIAL=${2:?}; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    --yes) YES=1; shift ;;
    --reinstall) REINSTALL=1; shift ;;
    --dual-boot) DUAL=1; shift ;;
    --android-size) ANDROID_SIZE=${2:?}; shift 2 ;;
    --menu-default) MENU_DEFAULT=${2:?}; shift 2 ;;
    --menu-timeout) MENU_TIMEOUT=${2:?}; shift 2 ;;
    --update-boot) UPDATE=1; shift ;;
    --android-boot) ANDROID_BOOT=${2:?}; shift 2 ;;
    -h | --help) sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 0 ;;
    *) echo "install-openduo: unknown option $1 (--help)" >&2; exit 2 ;;
    esac
done

# SIZE: 32G, 32GiB, 40960M, 40960MiB, or 32 (GiB) -> bytes
size_bytes() {
    [[ $1 =~ ^([0-9]{1,7})(G|GiB|M|MiB)?$ ]] || return 1
    local n=$((10#${BASH_REMATCH[1]}))
    case ${BASH_REMATCH[2]:-G} in
    G | GiB) printf '%s\n' $((n << 30)) ;;
    *) printf '%s\n' $((n << 20)) ;;
    esac
}
if [ "$UPDATE" = 1 ]; then
    if [ "$REINSTALL" = 1 ] || [ -n "$ANDROID_SIZE" ]; then
        echo "install-openduo: --update-boot writes boot_a and boot_b only: not with --reinstall or --android-size" >&2
        exit 2
    fi
    DUAL=1
fi
if [ "$DUAL" != 1 ] && [ -n "$ANDROID_SIZE$ANDROID_BOOT$MENU_DEFAULT$MENU_TIMEOUT" ]; then
    echo "install-openduo: --android-size, --menu-default, --menu-timeout and --android-boot go with --dual-boot (or --update-boot)" >&2
    exit 2
fi
case ${MENU_DEFAULT:=openduo} in
openduo | android) ;;
*) echo "install-openduo: --menu-default is openduo or android" >&2; exit 2 ;;
esac
if ! [[ ${MENU_TIMEOUT:=3} =~ ^[0-9]{1,2}$ ]] || [ $((10#$MENU_TIMEOUT)) -lt 1 ] || [ $((10#$MENU_TIMEOUT)) -gt 60 ]; then
    echo "install-openduo: --menu-timeout is 1 to 60 (seconds)" >&2
    exit 2
fi
MENU_TIMEOUT=$((10#$MENU_TIMEOUT))
MENU_ARGS=(--menu-default "$MENU_DEFAULT" --menu-timeout "$MENU_TIMEOUT") # duo2-dualboot-image's
ANDROID_SIZE_SET=0
[ -z "$ANDROID_SIZE" ] || ANDROID_SIZE_SET=1
ANDROID_BYTES=$(size_bytes "${ANDROID_SIZE:-32G}") ||
    { echo "install-openduo: --android-size $ANDROID_SIZE: a size like 32G or 40960M" >&2; exit 2; }
if [ "$ANDROID_BYTES" -lt "$ANDROID_MIN" ]; then
    echo "install-openduo: --android-size $ANDROID_SIZE: Android needs at least 8G" >&2
    exit 2
fi

# --- output ------------------------------------------------------------------

# The serial is an identifier: shown as its first and last two characters.
masked() {
    local s=$1
    if [ ${#s} -gt 4 ] && [ "$s" != SERIAL ]; then printf '%s…%s' "${s:0:2}" "${s: -2}"; else printf '%s' "$s"; fi
}
mask() { if [ -n "$SERIAL" ]; then sed "s|$SERIAL|$(masked "$SERIAL")|g"; else cat; fi; }
say() { printf '%s\n' "$*" | mask; }
die() { printf 'install-openduo: %s\n' "$*" | mask >&2; exit 1; }

# A duration: 48 s, 2 min 05 s, 1 h 02 min.
dur() {
    local s=$1
    if [ "$s" -lt 60 ]; then
        printf '%d s' "$s"
    elif [ "$s" -lt 3600 ]; then
        printf '%d min %02d s' $((s / 60)) $((s % 60))
    else
        printf '%d h %02d min' $((s / 3600)) $((s % 3600 / 60))
    fi
}
# A size: 5.3 GiB, 812 MiB, 96 KiB.
human() {
    local b=$1
    if [ "$b" -ge $((1 << 30)) ]; then
        printf '%d.%d GiB' $((b >> 30)) $(((b * 10 >> 30) % 10))
    elif [ "$b" -ge $((1 << 20)) ]; then
        printf '%d MiB' $((b >> 20))
    else
        printf '%d KiB' $((b >> 10))
    fi
}

STEPS=6 STEP_N=0 STEP_T0=''
step_end() { # how long the step that ends now took
    if [ -n "$STEP_T0" ]; then
        say "   (step $STEP_N took $(dur $((SECONDS - STEP_T0))))"
        STEP_T0=''
    fi
}
step() { # step N TITLE [USUALLY]: a new step, and how long it usually takes
    step_end
    STEP_N=$1 STEP_T0=$SECONDS
    printf '\n[%s/%s] %s\n' "$1" "$STEPS" "$2" | mask
    if [ -n "${3:-}" ]; then say "   (usually $3)"; fi
}

# A long copy runs in the background while watch_copy shows how far it is.
# Copies smaller than BIG run in the foreground, as quick as they are.
BIG=$((32 << 20))
PROGRESS_EVERY=${OPENDUO_PROGRESS_EVERY:-30}
COPY_PID='' COPY_SECS=0
copied() { # copied PID FROM: the bytes so far; FROM is file:PATH (the file
    # the copy writes) or fd:N (how far the process has read its fd N)
    local n=
    case $2 in
    file:*) n=$(stat -c %s "${2#file:}" 2>/dev/null || true) ;;
    fd:*) n=$(sed -n 's/^pos:[[:space:]]*//p' "/proc/$1/fdinfo/${2#fd:}" 2>/dev/null || true) ;;
    esac
    case $n in '' | *[!0-9]*) n=0 ;; esac
    printf '%s\n' "$n"
}
watch_copy() { # watch_copy PID TOTAL FROM: wait for the copy; its exit status
    local pid=$1 total=$2 from=$3 t0=$SECONDS last=$SECONDS n best=0 el rate line rc=0 tty=0 shown=0
    COPY_PID=$pid
    if [ -t 1 ]; then tty=1; fi
    while kill -0 "$pid" 2>/dev/null; do
        sleep 1
        el=$((SECONDS - t0))
        [ "$el" -gt 0 ] || continue
        # never backwards (a reader closes its fd before it exits)
        n=$(copied "$pid" "$from")
        if [ "$n" -lt "$best" ]; then n=$best; fi
        best=$n
        rate=$((n / el))
        line="   $(human "$n") of $(human "$total")"
        if [ "$total" -gt 0 ]; then line+=" ($((n * 100 / total)) %)"; fi
        line+=", $((rate / 1000000)) MB/s"
        if [ "$rate" -gt 0 ] && [ "$total" -gt "$n" ]; then
            line+=", about $(dur $(((total - n) / rate + 1))) left"
        fi
        if [ "$tty" = 1 ]; then
            printf '\r\033[K%s' "$line"
            shown=1
        elif [ $((SECONDS - last)) -ge "$PROGRESS_EVERY" ]; then
            printf '%s\n' "$line"
            last=$SECONDS
        fi
    done
    wait "$pid" || rc=$?
    COPY_PID='' COPY_SECS=$((SECONDS - t0))
    if [ "$shown" = 1 ]; then printf '\r\033[K'; fi
    return "$rc"
}
# Ctrl-C: a copy in the background ignores it (it is not the terminal's
# foreground job), so it is stopped here.
stop_copy() {
    if [ -n "$COPY_PID" ]; then
        kill "$COPY_PID" 2>/dev/null || true
        COPY_PID=''
    fi
}
trap 'stop_copy; printf "\ninstall-openduo: stopped\n" >&2; exit 130' INT TERM
took() { # "(5.3 GiB in 48 s, 110 MB/s)" after a long copy, nothing after a short one
    if [ "$COPY_SECS" -ge 2 ]; then
        printf ' (%s in %s, %d MB/s)' "$(human "$1")" "$(dur "$COPY_SECS")" $(($1 / COPY_SECS / 1000000))
    fi
}
show() { # the command as it runs (or would run); adbs/fbs spelled out
    local out=+ a
    case $1 in
    adbs) shift; set -- "$ADB" -s "$SERIAL" "$@" ;;
    fbs) shift; set -- "$FASTBOOT" -s "$SERIAL" "$@" ;;
    esac
    for a in "$@"; do
        case $a in
        *[[:space:]\|\<\>\;\&\$]* | '') out+=" '$a'" ;;
        *) out+=" $a" ;;
        esac
    done
    printf '%s\n' "$out" | mask
}
# run CMD...: a command that changes something or takes long; printed, and
# not run with --dry-run.
run() { show "$@"; [ "$DRY" = 1 ] || "$@"; }
adbs() { "$ADB" -s "$SERIAL" "$@"; }
fbs() { "$FASTBOOT" -s "$SERIAL" "$@"; }
# rsh CMD: a command line on the phone (the recovery's root shell), its output
# without the carriage returns an old adbd adds.
rsh() { adbs shell "$1" | tr -d '\r'; }
ask() { # ask "question": a plain yes/no
    [ "$YES" = 1 ] && return 0
    local a
    read -r -p "$1 [y/N] " a
    case $a in y | Y | yes) return 0 ;; *) return 1 ;; esac
}
confirm_typed() { # the one question before the destructive steps
    [ "$YES" = 1 ] && return 0
    local a
    read -r -p "Type yes to go on: " a
    [ "$a" = yes ] || die "stopped: nothing was written"
}

# --- the computer ---------------------------------------------------------------

need_tool() { command -v "$1" >/dev/null 2>&1 || die "no $1 ($2)"; }

sha() { sha256sum "$1" | cut -c1-64; }

fetch() { # fetch URL FILE SHA: download unless a checked copy is there
    local url=$1 file=$2 want=$3
    if [ -f "$file" ] && [ "$(sha "$file")" = "$want" ]; then
        return 0
    fi
    [ "$DRY" = 1 ] && { show curl -fL -o "$file" "$url"; return 0; }
    mkdir -p "$(dirname "$file")"
    say "   downloading $(basename "$file")"
    if ! curl -fL --retry 3 -o "$file.part" "$url"; then
        rm -f "$file.part"
        die "could not download $url: put the file there yourself ($file, sha256 $want)"
    fi
    [ "$(sha "$file.part")" = "$want" ] || { rm -f "$file.part"; die "$(basename "$file"): wrong sha256 (want $want)"; }
    mv "$file.part" "$file"
}

release_images() { # the rootfs and ESP images: ROOTFS, ROOTFS_SHA, ESPIMG, ESP_SHA
    if [ -z "$IMAGES" ]; then
        if ls "$HERE"/openduo-*-surface-duo2-rootfs.img* >/dev/null 2>&1; then
            IMAGES=$HERE
        else
            IMAGES=$(cd "$HERE/.." && pwd)/out/release
        fi
    fi
    [ -f "$IMAGES/SHA256SUMS" ] || die "no $IMAGES/SHA256SUMS (--images DIR: the release files)"
    shopt -s nullglob
    for what in rootfs esp; do
        local files=("$IMAGES"/openduo-*-surface-duo2-"$what".img "$IMAGES"/openduo-*-surface-duo2-"$what".img.xz)
        [ ${#files[@]} -gt 0 ] || die "no openduo-*-surface-duo2-$what.img(.xz) in $IMAGES"
        local names name xz=
        names=$(for f in "${files[@]}"; do basename "${f%.xz}"; done | sort -u)
        [ "$(printf '%s\n' "$names" | wc -l)" = 1 ] || die "more than one release in $IMAGES: keep one"
        name=$names
        [ ! -f "$IMAGES/$name.xz" ] || xz=$name.xz
        local want
        want=$(awk -v f="$name" '$2 == f || $2 == "*" f {print $1}' "$IMAGES/SHA256SUMS")
        [ -n "$want" ] || die "$name is not in $IMAGES/SHA256SUMS"
        local file=$IMAGES/$name
        if [ ! -f "$file" ] || [ "$(sha "$file")" != "$want" ]; then
            local wantxz
            wantxz=$(awk -v f="$name.xz" '$2 == f || $2 == "*" f {print $1}' "$IMAGES/SHA256SUMS")
            [ -n "$xz" ] && [ -n "$wantxz" ] || die "$name: missing or damaged, and no .xz to unpack it from"
            say "   checking $name.xz"
            [ "$(sha "$IMAGES/$name.xz")" = "$wantxz" ] || die "$name.xz: wrong sha256 (download it again)"
            need_tool xz xz-utils
            file=${XDG_CACHE_HOME:-$HOME/.cache}/openduo/images/$name
            if [ ! -f "$file" ] || [ "$(sha "$file")" != "$want" ]; then
                mkdir -p "$(dirname "$file")"
                if [ "$DRY" = 1 ]; then
                    show xz -dc "$IMAGES/$name.xz" ">" "$file"
                else
                    say "   unpacking $name ($(du -hL "$IMAGES/$name.xz" | cut -f1) packed)"
                    local total
                    total=$(xz --robot --list "$IMAGES/$name.xz" | awk -F'\t' '$1 == "file" {print $5}')
                    xz -dc "$IMAGES/$name.xz" >"$file.part" &
                    watch_copy $! "${total:-0}" "file:$file.part" || { rm -f "$file.part"; die "$name.xz: could not unpack it"; }
                    [ "$(sha "$file.part")" = "$want" ] || { rm -f "$file.part"; die "$name: wrong sha256 after unpacking"; }
                    mv "$file.part" "$file"
                fi
            fi
        fi
        if [ "$what" = rootfs ]; then ROOTFS=$file ROOTFS_SHA=$want; else ESPIMG=$file ESP_SHA=$want; fi
        say "   $name: ok"
    done
    if [ "$DRY" != 1 ]; then
        [ "$(stat -L -c %s "$ESPIMG")" -le "$ESP_BYTES" ] || die "the ESP image is larger than its 1 GiB partition"
    fi
}

prepare_host() {
    step 1 "This computer: the tools, the release files, the WOA files" \
        "seconds; the first time a minute or two: downloads, unpacking"
    need_tool "$ADB" "Android platform-tools: adb; or ADB=/path/to/adb"
    need_tool "$FASTBOOT" "Android platform-tools: fastboot; or FASTBOOT=/path/to/fastboot"
    need_tool sha256sum coreutils
    need_tool curl curl
    need_tool python3 python3
    say "   adb: $("$ADB" version | head -n 1), fastboot: $("$FASTBOOT" --version 2>&1 | head -n 1)"

    if [ "$UPDATE" = 1 ]; then
        say "   release images: not needed (--update-boot writes boot_a and boot_b only)"
    else
        release_images
    fi

    [ "$DRY" = 1 ] || mkdir -p "$WOA"
    fetch "$GUIDES/surfaceduo2-headless.img" "$WOA/surfaceduo2-headless.img" "$HEADLESS_SHA"
    fetch "$GUIDES/parted" "$WOA/parted" "$PARTED_SHA"
    if [ "$UPDATE" = 1 ]; then
        say "   WOA headless recovery, parted: ok ($WOA)"
    else
        fetch "$UEFI_URL" "$WOA/$UEFI_ZIP" "$UEFI_ZIP_SHA"
        UEFI=$WOA/uefi_nosb.img
        if [ "$DRY" != 1 ] && { [ ! -f "$UEFI" ] || [ "$(sha "$UEFI")" != "$UEFI_SHA" ]; }; then
            python3 -I -c 'import sys, zipfile; open(sys.argv[3], "wb").write(zipfile.ZipFile(sys.argv[1]).read(sys.argv[2]))' \
                "$WOA/$UEFI_ZIP" "$UEFI_IN_ZIP" "$UEFI"
            [ "$(sha "$UEFI")" = "$UEFI_SHA" ] || die "uefi_nosb.img: wrong sha256"
        fi
        say "   WOA UEFI 2611.01, headless recovery, parted: ok ($WOA)"
    fi
    if [ "$DUAL" = 1 ]; then
        DBI=$HERE/duo2-dualboot-image
        [ -f "$DBI" ] || die "no $DBI (it comes with the release, next to this script)"
        fetch "$FD_URL" "$WOA/$FD_ZIP" "$FD_ZIP_SHA"
        FD=$WOA/UefiPlatZetaNoSb.bin
        if [ "$DRY" != 1 ] && { [ ! -f "$FD" ] || [ "$(sha "$FD")" != "$FD_SHA" ]; }; then
            python3 -I -c 'import sys, zipfile; open(sys.argv[3], "wb").write(zipfile.ZipFile(sys.argv[1]).read(sys.argv[2]))' \
                "$WOA/$FD_ZIP" "$FD_IN_ZIP" "$FD"
            [ "$(sha "$FD")" = "$FD_SHA" ] || die "UefiPlatZetaNoSb.bin: wrong sha256"
        fi
        if [ -n "$ANDROID_BOOT" ] && [ "$DRY" != 1 ]; then
            [ -f "$ANDROID_BOOT" ] || die "--android-boot $ANDROID_BOOT: no such file"
            ANDROID_BOOT=$(cd "$(dirname "$ANDROID_BOOT")" && pwd)/$(basename "$ANDROID_BOOT")
        fi
        say "   dual boot: the WOA UEFI 2611.01 FD (UefiPlatZetaNoSb.bin): ok"
    fi

    [ -n "$BACKUP" ] || die "--backup DIR is needed (where the phone's partitions are saved)"
    if [ "$DRY" = 1 ]; then
        show mkdir -p "$BACKUP"
    else
        mkdir -p "$BACKUP"
        chmod 700 "$BACKUP"
        BACKUP=$(cd "$BACKUP" && pwd)
    fi
    say "   backups: $BACKUP"
}

# --- the phone ------------------------------------------------------------------

# A Surface Duo 2 in Android says so in `adb devices -l`; in fastboot,
# `getvar product` names it. Nothing else is ever asked of another device.
is_duo2_adb_line() { printf '%s\n' "$1" | grep -Eq '(device|model|product):(duo2|Surface_Duo_2|surfaceduo2)'; }
is_duo2_product() { printf '%s\n' "$1" | grep -Eiq '^(duo2|surfaceduo2|zeta)'; }
# On Linux the USB id says it too: 045e:0c2f is the Surface Duo's fastboot.
usb_id() {
    local d
    for d in /sys/bus/usb/devices/*; do
        [ -f "$d/serial" ] && [ "$(cat "$d/serial" 2>/dev/null)" = "$1" ] || continue
        printf '%s:%s\n' "$(cat "$d/idVendor")" "$(cat "$d/idProduct")"
        return 0
    done
    return 1
}
is_duo2_fastboot() { # is_duo2_fastboot SERIAL PRODUCT
    is_duo2_product "$2" || [ "$(usb_id "$1" 2>/dev/null)" = 045e:0c2f ]
}

# "no permissions": adb or fastboot lists a device that this user may not open
# (on Linux: no udev rule for its USB vendor). fastboot then shows the hint
# where the serial would be; adb shows the serial.
noperm_adb() { "$ADB" devices | tr -d '\r' | awk '/no permissions/ {print $1}'; }
noperm_fastboot() { "$FASTBOOT" devices | tr -d '\r' | grep -c 'no permissions' || true; }
# What the lists said before the phone changes its mode: a device without
# permission that is new afterwards is the phone (wait_for).
NP_ADB='' NP_FB=0
noperm_mark() { NP_ADB=$(noperm_adb) NP_FB=$(noperm_fastboot); }
usb_advice() { # the fix, in short lines (a long pasted line breaks in some terminals)
    local helper=$HERE/udev-rules.sh
    printf '%s lists the phone, but this computer may not use it:\n' "$1"
    printf '"no permissions", no udev rule for it yet. Once, as root:\n\n'
    if [ -f "$helper" ]; then
        printf '    sudo sh %s\n\n' "$helper"
    else
        printf '    the two rules in docs/INSTALL.md, "USB permissions on Linux"\n\n'
    fi
    printf 'Then unplug the phone, plug it in again, and run this again: it\n'
    printf 'goes on where it stopped. Still "no permissions"? The adb server\n'
    printf 'started before the rules: unplug and plug in once more, or run\n'
    printf '"adb kill-server" (it stops adb for every phone on this computer).\n'
}
die_usb() { # die_usb TOOL
    { printf 'install-openduo: stopped.\n'; usb_advice "$1"; } | mask >&2
    exit 1
}

adb_state() { # adb_state SERIAL: device, recovery, unauthorized... or nothing
    "$ADB" devices | tr -d '\r' | awk -v s="$1" '$1 == s {print $2}'
}
fastboot_has() { "$FASTBOOT" devices | tr -d '\r' | awk '{print $1}' | grep -qx "$1"; }
fastboot_product() { "$FASTBOOT" -s "$1" getvar product 2>&1 | tr -d '\r' | sed -n 's/^product: *//p' | head -n 1; }

find_phone() {
    step 2 "The phone" "a few seconds"
    local found=() s line p noperm=''
    if [ -n "$SERIAL" ]; then
        found=("$SERIAL")
    else
        while IFS= read -r line; do
            s=${line%%[[:space:]]*}
            [ -n "$s" ] && [ "$s" != List ] || continue
            case $line in *"no permissions"*) noperm=adb; continue ;; esac
            # in Android the phone names itself; in a recovery (the WOA one,
            # from an earlier run) its partitions are checked before anything
            # else is done (check_recovery)
            if is_duo2_adb_line "$line" || [ "$(printf '%s\n' "$line" | awk '{print $2}')" = recovery ]; then
                found+=("$s")
            fi
        done < <("$ADB" devices -l | tr -d '\r')
        while IFS= read -r line; do
            case $line in *"no permissions"*) noperm=fastboot; continue ;; esac
            s=${line%%[[:space:]]*}
            [ -n "$s" ] || continue
            if [ "$DRY" = 1 ]; then
                show "$FASTBOOT" -s "$s" getvar product
                continue
            fi
            p=$(fastboot_product "$s")
            if is_duo2_fastboot "$s" "$p"; then
                found+=("$s")
            else
                say "   (a device in fastboot that says product \"$p\": not a Surface Duo 2, left alone)"
            fi
        done < <("$FASTBOOT" devices | tr -d '\r')
    fi
    if [ ${#found[@]} -eq 0 ] && [ -n "$noperm" ]; then
        [ "$DRY" = 1 ] || die_usb "$noperm"
        usb_advice "$noperm" | sed 's/^/   /'
    fi
    if [ ${#found[@]} -eq 0 ]; then
        [ "$DRY" = 1 ] && { SERIAL=SERIAL; say "   no Surface Duo 2 connected (the commands below show SERIAL)"; return 0; }
        die "no Surface Duo 2 found. Connect it in Android with USB debugging on (and accept this computer), or in fastboot (docs/INSTALL.md), then run this again."
    fi
    [ ${#found[@]} -eq 1 ] || die "more than one Surface Duo 2: name one with --serial"
    SERIAL=${found[0]}
    say "   Surface Duo 2, serial $(masked "$SERIAL")"
}

wait_for() { # wait_for fastboot|recovery|device SECONDS
    local want=$1 n=$2
    [ "$DRY" = 1 ] && { say "   (waits until the phone is in $want)"; return 0; }
    say "   waiting for the phone in $want (up to ${n}s)"
    local others np seen=0
    while [ "$n" -gt 0 ]; do
        case $want in
        fastboot) fastboot_has "$SERIAL" && return 0 ;;
        *) [ "$(adb_state "$SERIAL")" = "$want" ] && return 0 ;;
        esac
        # A device that came up without permission while waiting is the
        # phone in its new mode, without a udev rule for it (a moment is
        # given: udev applies a rule just after the device appears).
        if [ "$want" = fastboot ]; then
            if [ "$(noperm_fastboot)" -gt "$NP_FB" ]; then seen=$((seen + 2)); else seen=0; fi
        else
            np=$(noperm_adb)
            if printf '%s\n' "$np" | grep -qxF -e "$SERIAL" ||
                [ -n "$(printf '%s\n' "$np" | grep -vxF -e "$NP_ADB" || true)" ]; then
                seen=$((seen + 2))
            else
                seen=0
            fi
        fi
        if [ "$seen" -ge 8 ]; then
            if [ "$want" = fastboot ]; then die_usb fastboot; else die_usb adb; fi
        fi
        # A recovery may report another serial than fastboot did: the one
        # device in recovery right after `fastboot boot` is this phone (its
        # partitions are checked next).
        if [ "$want" = recovery ] && [ "$n" -lt "$(($2 - 30))" ]; then
            others=$("$ADB" devices | tr -d '\r' | awk '$2 == "recovery" {print $1}')
            if [ -n "$others" ] && [ "$(printf '%s\n' "$others" | wc -l)" = 1 ]; then
                say "   the recovery reports the serial $(masked "$others"): that is the phone"
                SERIAL=$others
                return 0
            fi
        fi
        sleep 2
        n=$((n - 2))
    done
    return 1
}

to_recovery() {
    step 3 "The WOA headless recovery, from RAM (writes nothing)" "about a minute"
    local st
    st=$(adb_state "$SERIAL")
    if [ "$st" = recovery ]; then
        say "   in the WOA recovery already"
        return 0
    fi
    if [ "$st" = device ]; then
        say "   in Android: restarting into fastboot"
        noperm_mark
        run adbs reboot bootloader
        wait_for fastboot 90 || die "the phone did not come up in fastboot: go there with the buttons (docs/INSTALL.md) and run this again"
    elif [ "$st" = unauthorized ]; then
        die "accept this computer on the phone (USB debugging), then run this again"
    elif [ "$DRY" != 1 ] && ! fastboot_has "$SERIAL"; then
        die "the phone is neither in Android, fastboot nor the WOA recovery"
    fi
    if [ "$DRY" != 1 ]; then
        local p u
        p=$(fastboot_product "$SERIAL")
        is_duo2_fastboot "$SERIAL" "$p" || die "fastboot says product \"$p\" (USB id $(usb_id "$SERIAL" || echo unknown)): not a Surface Duo 2"
        u=$(fbs getvar unlocked 2>&1 | tr -d '\r' | sed -n 's/^unlocked: *//p' | head -n 1)
        [ "$u" = yes ] || die "the bootloader is locked (unlocked: ${u:-?}). Unlock it first (docs/INSTALL.md, step 2: it erases the phone), then run this again."
        say "   fastboot: product $p, bootloader unlocked"
    else
        show "$FASTBOOT" -s "$SERIAL" getvar unlocked
    fi
    noperm_mark
    run fbs boot "$WOA/surfaceduo2-headless.img"
    wait_for recovery 120 || die "the recovery did not show up in adb; press Power for 20 s, go to fastboot with the buttons and run this again"
}

check_recovery() {
    if [ "$DRY" = 1 ]; then
        show "$ADB" -s "$SERIAL" shell "ls /dev/block/by-name/"
        show "$ADB" -s "$SERIAL" push "$WOA/parted" /tmp/parted
        return 0
    fi
    local names p
    names=$(rsh 'ls /dev/block/by-name/')
    for p in $DUO2_PARTS; do
        printf '%s\n' "$names" | grep -qx "$p" || die "the phone has no $p partition: not a Surface Duo 2's layout, stopped"
    done
    run adbs push "$WOA/parted" /tmp/parted >/dev/null
    run adbs shell chmod 755 /tmp/parted
    BYNAME=$names
}

# --- 4. backup -------------------------------------------------------------------

backup() {
    step 4 "Backup of the phone's own partitions (read only) into $BACKUP" \
        "2-3 minutes the first time, about 2.3 GB; seconds when it resumes"
    if [ "$DRY" = 1 ]; then
        show "$ADB" -s "$SERIAL" shell "/tmp/parted -s /dev/block/sdX unit B print" ">" "$BACKUP/parted-sdX.now.txt"
        show "$ADB" -s "$SERIAL" exec-out "dd if=/dev/block/by-name/PART bs=4194304" ">" "$BACKUP/PART.img"
        show "$ADB" -s "$SERIAL" shell "sha256sum /dev/block/by-name/PART"
        say "   (every partition except: $NO_BACKUP)"
        return 0
    fi
    local d p s skip
    cat >"$BACKUP/README.txt" <<'EOF'
The partitions of ONE Surface Duo 2, saved by scripts/install-openduo.sh before
OpenDuo was installed. They hold this phone's identifiers (IMEI and the modem's
calibration: modemst1, modemst2, fsg, fsc), its sensor calibration (persist), the
touch panels' alignment and factory addresses (sfpd) and its stock boot images.
Keep this directory in at least two places, never share or upload it.
Back to Android: docs/RESTORE.md.
EOF
    # Today's tables go into *.now.* files, read by the steps that follow; the
    # first run's (the phone before OpenDuo) are kept under the plain names.
    for d in $(rsh 'ls /dev/block/' | grep -E '^sd[a-z]$'); do
        rsh "/tmp/parted -s /dev/block/$d unit B print" >"$BACKUP/parted-$d.now.txt"
        rsh "/tmp/parted -m -s /dev/block/$d unit s print" >"$BACKUP/parted-$d.now.m.txt"
        keep_first "parted-$d.now.txt" "parted-$d.txt"
        keep_first "parted-$d.now.m.txt" "parted-$d.m.txt"
    done
    # sda's GPT as it is (protective MBR, header, entries): only sda changes
    adbs exec-out "dd if=/dev/block/sda bs=4096 count=6 2>/dev/null" >"$BACKUP/gpt-sda-head.now.bin"
    keep_first gpt-sda-head.now.bin gpt-sda-head.bin
    say "   partition tables: today's in $(cd "$BACKUP" && echo parted-sd?.now.txt) gpt-sda-head.now.bin; the first run's in parted-sd?.txt gpt-sda-head.bin"
    touch "$BACKUP/SHA256SUMS"
    for p in $BYNAME; do
        # The WOA recovery also lists the whole disks (sda, sdb, ...) by name.
        case "$p" in sd[a-z] | mmcblk*) continue ;; esac
        skip=
        for s in $NO_BACKUP; do [ "$p" = "$s" ] && skip=1; done
        [ -z "$skip" ] || continue
        backup_one "$p"
    done
    for p in $CRITICAL; do
        grep -q "  $p.img\$" "$BACKUP/SHA256SUMS" || die "no checked backup of $p: stopped before anything is written"
    done
    say "   $(grep -c . "$BACKUP/SHA256SUMS") partitions saved and checked. Copy $BACKUP somewhere else too, now."
}

keep_first() { # keep_first TODAY FIRST: the first run's copy, made once (in BACKUP)
    [ ! -s "$BACKUP/$1" ] || [ -s "$BACKUP/$2" ] || cp "$BACKUP/$1" "$BACKUP/$2"
}

backup_one() {
    local p=$1 phone host try size
    # Nothing a restore needs is bigger than the modem (400 MiB); a bigger one
    # would be a disk or a data partition, not a stock image to keep.
    size=$(rsh "blockdev --getsize64 /dev/block/by-name/$p" | tr -dc 0-9)
    if [ -n "$size" ] && [ "$size" -gt $((1024 * 1024 * 1024)) ]; then
        say "   skip $p ($((size / 1048576)) MiB: not a partition a restore needs)"
        return 0
    fi
    phone=$(rsh "sha256sum /dev/block/by-name/$p" | cut -c1-64)
    [ ${#phone} = 64 ] || die "could not read $p's sha256 on the phone"
    if [ -f "$BACKUP/$p.img" ] && grep -q "^$phone  $p.img\$" "$BACKUP/SHA256SUMS"; then
        say "   ok   $p (saved before)"
        return 0
    fi
    # An earlier, checked backup is never replaced: it is the phone as it was
    # before OpenDuo (boot_a/boot_b hold the UEFI now, the modem's files move on).
    if [ -f "$BACKUP/$p.img" ] && grep -q "  $p.img\$" "$BACKUP/SHA256SUMS" &&
        [ "$(sha "$BACKUP/$p.img")" = "$(grep "  $p.img\$" "$BACKUP/SHA256SUMS" | cut -c1-64)" ]; then
        say "   ok   $p (the earlier backup is kept; the phone's copy has changed since)"
        return 0
    fi
    for try in 1 2; do
        COPY_SECS=0
        if [ -n "$size" ] && [ "$size" -ge "$BIG" ]; then
            say "   copying $p ($(human "$size"))"
            "$ADB" -s "$SERIAL" exec-out "dd if=/dev/block/by-name/$p bs=4194304 2>/dev/null" \
                >"$BACKUP/$p.img.part" &
            watch_copy $! "$size" "file:$BACKUP/$p.img.part" || true
        else
            adbs exec-out "dd if=/dev/block/by-name/$p bs=4194304 2>/dev/null" >"$BACKUP/$p.img.part" || true
        fi
        host=$(sha "$BACKUP/$p.img.part")
        if [ "$host" = "$phone" ]; then
            mv "$BACKUP/$p.img.part" "$BACKUP/$p.img"
            grep -v "  $p.img\$" "$BACKUP/SHA256SUMS" >"$BACKUP/SHA256SUMS.new" || true
            printf '%s  %s\n' "$phone" "$p.img" >>"$BACKUP/SHA256SUMS.new"
            mv "$BACKUP/SHA256SUMS.new" "$BACKUP/SHA256SUMS"
            say "   ok   $p$(took "${size:-0}")"
            return 0
        fi
        say "   $p: the copy differs from the phone (try $try)"
    done
    rm -f "$BACKUP/$p.img.part"
    die "$p could not be saved: stopped before anything is written"
}

# --- 5. partitions and images ----------------------------------------------------------

table() { rsh '/tmp/parted -m -s /dev/block/sda unit s print'; }
field() { # field NAME COLUMN: from the machine-readable table in $TABLE
    printf '%s\n' "$TABLE" | awk -F: -v n="$1" -v c="$2" '$6 == n {sub(/s$/, "", $c); print $c}'
}

# --dual-boot, before the plan: the slot Android starts from (the "active" bit
# of boot_a / boot_b in the GPT of the disk that holds them), and the
# dual-boot image made on this computer from that slot's boot image (the
# backup) and the WOA UEFI. Read only on the phone.
dual_image() {
    HYBRID=$BACKUP/openduo-dualboot.img
    if [ "$DRY" = 1 ]; then
        show grep -l ':boot_a:' "$BACKUP/parted-sdX.now.m.txt"
        show "$ADB" -s "$SERIAL" exec-out "dd if=/dev/block/sdX bs=4096 count=6" ">" "$BACKUP/gpt-sdX-head.now.bin"
        show python3 -I "$DBI" --active-slot "$BACKUP/gpt-sdX-head.now.bin"
        if [ -z "$ANDROID_BOOT" ]; then
            show "$ADB" -s "$SERIAL" exec-out "dd if=/dev/block/by-name/boot_a bs=4096 count=17" ">" HEAD
            show python3 -I "$DBI" --kind HEAD
            show "$ADB" -s "$SERIAL" shell "sha256sum /dev/block/by-name/boot_a"
            say "   (and boot_b. It stops here when Android on the phone is not the backup's: a slot with"
            say "    Android's own boot image other than the backup's, or a dual-boot image made from another boot image)"
        fi
        show python3 -I "$DBI" --boot "${ANDROID_BOOT:-$BACKUP/boot_SLOT.img}" --fd "$FD" \
            "${MENU_ARGS[@]}" --out "$HYBRID"
        SLOT=SLOT HYBRID_SHA=SHA256
        return 0
    fi
    local files disk head out src s size
    files=$(grep -l ':boot_a:' "$BACKUP"/parted-sd?.now.m.txt 2>/dev/null || true)
    [ -n "$files" ] && [ "$(printf '%s\n' "$files" | wc -l)" = 1 ] ||
        die "the partition tables read today ($BACKUP/parted-sd?.now.m.txt) do not show one disk with boot_a: stopped"
    grep -q ':boot_b:' "$files" || die "boot_a and boot_b are not on one disk: not a layout this script knows, stopped"
    disk=$(sed -n '2s/:.*//p' "$files")
    case $disk in /dev/block/sd[a-z]) ;; *) die "boot_a's disk is \"$disk\": not a layout this script knows, stopped" ;; esac
    head=$BACKUP/gpt-${disk##*/}-head.now.bin
    adbs exec-out "dd if=$disk bs=4096 count=6 2>/dev/null" >"$head"
    keep_first "${head##*/}" "gpt-${disk##*/}-head.bin"
    out=$(python3 -I "$DBI" --active-slot "$head" 2>&1) ||
        die "which slot Android starts from: $(printf '%s' "$out" | tail -n 1)"
    SLOT=$(printf '%s\n' "$out" | tail -n 1)
    case $SLOT in a | b) ;; *) die "which slot Android starts from: \"$SLOT\"" ;; esac
    printf '%s\n' "$out" | sed '$d; s/^/   /' | mask
    src=${ANDROID_BOOT:-$BACKUP/boot_$SLOT.img}
    [ -n "$ANDROID_BOOT" ] || android_updated "$src"
    say "   Android starts from slot $SLOT: the dual-boot image is made from $src"
    if [ -z "$ANDROID_BOOT" ] && ! cmp -s "$BACKUP/boot_a.img" "$BACKUP/boot_b.img"; then
        # After an Android update the other slot keeps the release before it.
        # Both slots get this slot's kernel; should the bootloader ever fall
        # back to the other slot, that kernel meets the other slot's older
        # vendor_boot and system (docs/INSTALL.md, "Dual boot with Android").
        say "   note: boot_a and boot_b held different boot images (the other slot has another Android release); both get the one made from slot $SLOT"
    fi
    if ! out=$(python3 -I "$DBI" --boot "$src" --fd "$FD" "${MENU_ARGS[@]}" --out "$HYBRID" 2>&1); then
        printf '%s\n' "$out" | sed 's/^/   /' | mask >&2
        die "no dual-boot image from $src (above). If that is not Android's own boot image, name Android's with --android-boot FILE (docs/INSTALL.md, \"Dual boot with Android\"). Nothing was written."
    fi
    printf '%s\n' "$out" | sed 's/^/   /' | mask
    HYBRID_SHA=$(sha "$HYBRID")
    for s in a b; do
        size=$(rsh "blockdev --getsize64 /dev/block/by-name/boot_$s" | tr -dc 0-9)
        [ -n "$size" ] && [ "$(stat -c %s "$HYBRID")" -le "$size" ] ||
            die "the dual-boot image ($(human "$(stat -c %s "$HYBRID")")) does not fit into boot_$s (${size:-?} bytes): stopped"
    done
}

# boot_head SLOT FILE: the start of boot_SLOT (the header and the kernel's
# first 64 KiB) into FILE. A read cut short stops the run: it must never
# pass for a slot without Android.
boot_head() {
    adbs exec-out "dd if=/dev/block/by-name/boot_$1 bs=4096 count=17 2>/dev/null" >"$2" || true
    [ "$(stat -c %s "$2")" = 69632 ] ||
        { rm -f "$2"; die "could not read the start of boot_$1: stopped before anything is written"; }
}

# head_kind FILE: KIND = android, dualboot, uefi or other for a slot's start
# (duo2-dualboot-image --kind: anything with Android's magic that is neither
# patched nor the UEFI alone counts as Android's, whatever its header version).
head_kind() {
    KIND=$(python3 -I "$DBI" --kind "$1" 2>&1) || die "what a boot slot holds: $KIND"
}

# --dual-boot without --android-boot: Android on the phone must be the one in
# the backup, else a dual-boot image made from the backup (SRC) would start a
# newer Android with an older kernel. Stops before writing when
# - a slot holds Android's own boot image that is not the backup's copy of
#   that slot: an Android system update wrote it;
# - a slot holds a dual-boot image made from an Android boot image with
#   another ramdisk size or OS version than SRC's (a dual-boot image keeps
#   both from the boot image it was made from): after --update-boot
#   --android-boot NEW, a run from the backup would put the older kernel back.
# Android's own boot image is not compared with SRC: after an Android update
# the other slot keeps the release before it, and the backup has that too.
android_updated() {
    local src=$1 s head phone saved
    head=$(mktemp)
    for s in a b; do
        boot_head "$s" "$head"
        head_kind "$head"
        case $KIND in
        android)
            phone=$(rsh "sha256sum /dev/block/by-name/boot_$s" | cut -c1-64)
            [ ${#phone} = 64 ] || { rm -f "$head"; die "could not read boot_$s's sha256 on the phone: stopped before anything is written"; }
            saved=$(grep "  boot_$s.img\$" "$BACKUP/SHA256SUMS" | cut -c1-64)
            [ "$phone" != "$saved" ] || continue
            rm -f "$head"
            die "boot_$s holds Android's own boot image, but not the one in the backup ($BACKUP/boot_$s.img): Android was updated since the backup was made, and a dual-boot image made from the backup would start the newer Android with the older kernel. Read boot_$s from the phone and name it with --android-boot FILE (docs/INSTALL.md, \"Android system updates\"). Nothing was written."
            ;;
        dualboot)
            # a header version 3's bytes 12-19: the ramdisk's size, the OS version
            cmp -s -i 12 -n 8 "$head" "$src" && continue
            rm -f "$head"
            die "boot_$s holds a dual-boot image made from another Android boot image than $src (another OS version or ramdisk): Android on the phone is not the one in the backup, and a dual-boot image made from the backup would start it with an older kernel. Name the boot image Android now runs with, --android-boot FILE (docs/INSTALL.md, \"Android system updates\"). Nothing was written."
            ;;
        esac
    done
    rm -f "$head"
}

# --dual-boot: Android's userdata at the end, from a 1 MiB boundary, at least
# ANDROID_BYTES; linux from LSTART up to it. Needs LSTART, END, LSS.
dual_layout() {
    local align=$(((1 << 20) / LSS))
    USTART=$(((END + 1 - ANDROID_BYTES / LSS) / align * align))
    LEND=$((USTART - 1))
    LINUX_BYTES=$(((LEND - LSTART + 1) * LSS))
    ANDROID_HAS=$(((END - USTART + 1) * LSS))
    if [ "$LINUX_BYTES" -lt "$LINUX_MIN" ]; then
        die "with $(human "$ANDROID_BYTES") for Android, OpenDuo's linux would have $(human "$((LINUX_BYTES > 0 ? LINUX_BYTES : 0))"); it needs at least $(human "$LINUX_MIN"): a smaller --android-size"
    fi
    [ $((LEND - LSTART + 1)) -ge $(($(stat -L -c %s "$ROOTFS") / LSS + 1)) ] || die "linux would be too small for the root image"
}

# The menu's default entry, as the menu names it.
menu_name() { if [ "$MENU_DEFAULT" = android ]; then printf Android; else printf OpenDuo; fi; }

# How the dual-boot image chooses, in the plan.
choice_text() {
    say "   - at every start, after the bootloader's unlocked warning: OpenDuo's boot menu (OpenDuo,"
    say "     Android, Android recovery). Volume Up / Down choose, Power starts the one chosen; with"
    say "     no key $(menu_name) starts after $MENU_TIMEOUT s (a volume key stops the countdown)"
}

# The order write_all writes the slots in, for the plan: the one Android does
# not start from first.
slot_order() {
    case $SLOT in
    a) printf 'boot_b, then boot_a (the one Android starts from)' ;;
    b) printf 'boot_a, then boot_b (the one Android starts from)' ;;
    *) printf 'boot_a and boot_b, the slot Android does not start from first, then the other' ;;
    esac
}

# --update-boot: what boot_a and boot_b hold now: the image to write (its
# length's first bytes have its sha256), Android's own boot image, or
# another image. UPDATE_SAME=1 when both hold the image to write.
boot_now() {
    local s size phone head name
    size=$(stat -c %s "$HYBRID")
    head=$(mktemp)
    UPDATE_SAME=1
    for s in a b; do
        phone=$(rsh "head -c $size /dev/block/by-name/boot_$s | sha256sum" | cut -c1-64)
        if [ "$phone" = "$HYBRID_SHA" ]; then
            say "   boot_$s now: the dual-boot image to write, already"
            continue
        fi
        UPDATE_SAME=0
        boot_head "$s" "$head"
        head_kind "$head"
        if [ "$KIND" = android ]; then
            name="Android's own boot image"
        else
            name="another image (a dual-boot image with other settings or from an older duo2-dualboot-image, or the UEFI alone)"
        fi
        say "   boot_$s now: $name"
    done
    rm -f "$head"
}

plan_update() {
    step 5 "boot_a and boot_b: the dual-boot image" "a minute or two: the image sent twice and checked"
    dual_image
    if [ "$DRY" = 1 ]; then
        show "$ADB" -s "$SERIAL" shell "/tmp/parted -m -s /dev/block/sda unit s print"
        say "   (esp, linux and userdata must be there: OpenDuo beside Android)"
        show "$ADB" -s "$SERIAL" shell "head -c SIZE /dev/block/by-name/boot_a | sha256sum"
        MODE=update UPDATE_SAME=0
        return 0
    fi
    TABLE=$(table)
    local espn linuxn un
    espn=$(field esp 1) linuxn=$(field linux 1) un=$(field userdata 1)
    if [ -z "$espn$linuxn" ]; then
        die "this phone has no OpenDuo (no esp and linux on sda): --update-boot is for a phone with OpenDuo beside Android; install with --dual-boot (docs/INSTALL.md). Nothing was written."
    elif [ -z "$espn" ] || [ -z "$linuxn" ]; then
        die "sda has one of esp and linux: not a layout this script knows, stopped. Nothing was written."
    elif [ -z "$un" ]; then
        die "this phone has OpenDuo alone (esp and linux, no userdata for Android): a dual-boot image would start no Android. For dual boot: --reinstall --dual-boot (docs/INSTALL.md). Nothing was written."
    fi
    say "   esp (sda$espn), linux (sda$linuxn) and Android's userdata (sda$un): not touched"
    boot_now
    MODE=update
}

plan() {
    if [ "$UPDATE" = 1 ]; then
        plan_update
        return 0
    fi
    step 5 "Partitions on sda, then the images" "about 2 minutes: 5 GiB to write and check"
    [ "$DUAL" != 1 ] || dual_image
    if [ "$DRY" = 1 ]; then
        show "$ADB" -s "$SERIAL" shell "/tmp/parted -m -s /dev/block/sda unit s print"
        if [ "$DUAL" = 1 ]; then
            say "   (userdata N, START..END: esp START..START+1GiB-1, linux up to Android's userdata,"
            say "    userdata for Android the last $(human "$ANDROID_BYTES") from a 1 MiB boundary, USTART..END)"
        else
            say "   (userdata N, START..END: esp START..START+1GiB-1, linux the rest)"
        fi
        ESPN=N LINUXN=N+1 UN=N+2 MODE=dry
        return 0
    fi
    TABLE=$(table)
    LSS=$(printf '%s\n' "$TABLE" | awk -F: 'NR == 2 {print $4}')
    [ "$LSS" = 4096 ] || [ "$LSS" = 512 ] || die "sda: unexpected sector size ${LSS:-?}"
    local espn linuxn un want
    espn=$(field esp 1) linuxn=$(field linux 1) un=$(field userdata 1)
    if [ -n "$espn" ] && [ -n "$linuxn" ] && [ -n "$un" ]; then
        # OpenDuo beside Android already
        [ "$REINSTALL" = 1 ] || die "esp, linux and userdata are there already (OpenDuo beside Android): run again with --reinstall --dual-boot to write OpenDuo's images over esp and linux (Android's data is kept)"
        [ "$DUAL" = 1 ] || die "this phone has OpenDuo beside Android (esp, linux and userdata): --reinstall alone would leave Android unable to start. Run with --reinstall --dual-boot (Android's data is kept), or remove Android first (docs/RESTORE.md, \"Back to OpenDuo only\")"
        ESPN=$espn LINUXN=$linuxn UN=$un MODE=dual-reinstall
        LSTART=$(field linux 2) USTART=$(field userdata 2) END=$(field userdata 3)
        [ "$USTART" -gt "$(field linux 3)" ] || die "userdata is not after linux: not a layout this script knows, stopped"
        ANDROID_HAS=$(((END - USTART + 1) * LSS))
        if [ "$ANDROID_SIZE_SET" = 1 ]; then
            want=$(((END + 1 - ANDROID_BYTES / LSS) / ((1 << 20) / LSS) * ((1 << 20) / LSS)))
            [ "$want" = "$USTART" ] || die "Android's userdata has $(human "$ANDROID_HAS"); another --android-size would erase Android's data. Leave --android-size out to keep it as it is."
        fi
        # After a stop half way through a --dual-boot run (the advice is this
        # command) Android's userdata is the new one: its start still the
        # zeros the install wrote, never formatted by Android (read only).
        [ "$(rsh "head -c $ZERO_BYTES /dev/block/sda$UN | sha256sum" | cut -c1-64)" != "$ZERO_SHA" ] ||
            ANDROID_EMPTY=1
        say "   esp (sda$ESPN) and linux (sda$LINUXN) exist: the images go there again"
        if [ "$ANDROID_EMPTY" = 1 ]; then
            say "   userdata (sda$UN, $(human "$ANDROID_HAS"), Android's) is kept as it is: still empty, its first $(human "$ZERO_BYTES") zeros (Android has not set it up yet)"
        else
            say "   userdata (sda$UN, $(human "$ANDROID_HAS"), Android's data) is kept as it is"
        fi
    elif [ -n "$espn" ] && [ -n "$linuxn" ]; then
        [ "$REINSTALL" = 1 ] || die "esp and linux are there already (OpenDuo is installed): run again with --reinstall to write the images over them"
        ESPN=$espn LINUXN=$linuxn
        if [ "$DUAL" = 1 ]; then
            LSTART=$(field linux 2) END=$(field linux 3)
            dual_layout
            MODE=dual-convert
            say "   now: esp is sda$ESPN, linux is sda$LINUXN, sectors $LSTART-$END ($LSS-byte sectors)"
            say "   new: esp      as it is (the ESP image is written again)"
            say "        linux    sectors $LSTART-$LEND ($(human "$LINUX_BYTES"), ext4, OpenDuo's root, written anew)"
            say "        userdata sectors $USTART-$END ($(human "$ANDROID_HAS"), Android's data, new and empty)"
        else
            MODE=reinstall
            say "   esp (sda$ESPN) and linux (sda$LINUXN) exist: the images go there again"
        fi
    elif [ -n "$un" ]; then
        [ -z "$espn$linuxn" ] || die "sda has userdata and one of esp/linux: not a layout this script knows, stopped"
        UN=$un START=$(field userdata 2) END=$(field userdata 3)
        ESPEND=$((START + ESP_BYTES / LSS - 1))
        LSTART=$((ESPEND + 1))
        if [ "$DUAL" = 1 ]; then
            dual_layout
            MODE=dual-new
            say "   now: userdata is sda$UN, sectors $START-$END ($LSS-byte sectors)"
            say "   new: esp      sectors $START-$ESPEND (1 GiB, FAT32, the ESP flag)"
            say "        linux    sectors $LSTART-$LEND ($(human "$LINUX_BYTES"), ext4, OpenDuo's root)"
            say "        userdata sectors $USTART-$END ($(human "$ANDROID_HAS"), Android's data, new and empty)"
        else
            local need=$(($(stat -L -c %s "$ROOTFS") / LSS + 1))
            [ $((END - LSTART + 1)) -ge "$need" ] || die "userdata is too small for the root image"
            MODE=partition
            say "   now: userdata is sda$UN, sectors $START-$END ($LSS-byte sectors)"
            say "   new: esp   sectors $START-$ESPEND (1 GiB, FAT32, the ESP flag)"
            say "        linux sectors $LSTART-$END (ext4, OpenDuo's root)"
        fi
    else
        die "sda has no userdata (and no esp + linux): not a layout this script knows, stopped"
    fi
}

partition() {
    case $MODE in partition | dual-new | dual-convert | dry) ;; *) return 0 ;; esac
    if [ "$DRY" = 1 ]; then
        show "$ADB" -s "$SERIAL" shell "/tmp/parted -s -a none /dev/block/sda rm N"
        show "$ADB" -s "$SERIAL" shell "/tmp/parted -s -a none /dev/block/sda mkpart esp fat32 STARTs ESPENDs"
        if [ "$DUAL" = 1 ]; then
            show "$ADB" -s "$SERIAL" shell "/tmp/parted -s -a none /dev/block/sda mkpart linux ext4 LSTARTs LENDs"
            show "$ADB" -s "$SERIAL" shell "/tmp/parted -s -a none /dev/block/sda mkpart userdata USTARTs ENDs"
        else
            show "$ADB" -s "$SERIAL" shell "/tmp/parted -s -a none /dev/block/sda mkpart linux ext4 LSTARTs ENDs"
        fi
        show "$ADB" -s "$SERIAL" shell "/tmp/parted -s /dev/block/sda set ESPN esp on"
        [ "$DUAL" != 1 ] || clear_userdata
        return 0
    fi
    local P="/tmp/parted -s -a none /dev/block/sda" lend=$END
    case $MODE in
    partition)
        run adbs shell "$P rm $UN"
        run adbs shell "$P mkpart esp fat32 ${START}s ${ESPEND}s"
        run adbs shell "$P mkpart linux ext4 ${LSTART}s ${END}s"
        ;;
    dual-new)
        lend=$LEND
        run adbs shell "$P rm $UN"
        run adbs shell "$P mkpart esp fat32 ${START}s ${ESPEND}s"
        run adbs shell "$P mkpart linux ext4 ${LSTART}s ${LEND}s"
        run adbs shell "$P mkpart userdata ${USTART}s ${END}s"
        ;;
    dual-convert)
        lend=$LEND
        run adbs shell "$P rm $LINUXN"
        run adbs shell "$P mkpart linux ext4 ${LSTART}s ${LEND}s"
        run adbs shell "$P mkpart userdata ${USTART}s ${END}s"
        ;;
    esac
    TABLE=$(table)
    ESPN=$(field esp 1) LINUXN=$(field linux 1) UN=$(field userdata 1)
    [ -n "$ESPN" ] && [ -n "$LINUXN" ] || die "parted did not make esp and linux: see 'adb shell /tmp/parted /dev/block/sda print' and docs/INSTALL.md"
    if [ "$DUAL" = 1 ]; then
        [ -n "$UN" ] || die "parted did not make userdata: see 'adb shell /tmp/parted /dev/block/sda print' and docs/INSTALL.md"
    fi
    if [ "$MODE" != dual-convert ]; then
        run adbs shell "/tmp/parted -s /dev/block/sda set $ESPN esp on"
        TABLE=$(table)
        [ "$(field esp 2)" = "$START" ] && [ "$(field esp 3)" = "$ESPEND" ] ||
            die "the new partitions are not where they should be: nothing written to them yet; see docs/INSTALL.md"
    fi
    [ "$(field linux 2)" = "$LSTART" ] && [ "$(field linux 3)" = "$lend" ] ||
        die "the new partitions are not where they should be: nothing written to them yet; see docs/INSTALL.md"
    if [ "$DUAL" = 1 ]; then
        [ "$(field userdata 2)" = "$USTART" ] && [ "$(field userdata 3)" = "$END" ] ||
            die "the new partitions are not where they should be: nothing written to them yet; see docs/INSTALL.md"
    fi
    printf '%s\n' "$TABLE" | grep -q "^$ESPN:.*:esp:.*esp" || die "esp has no ESP flag"
    if [ "$DUAL" = 1 ]; then
        say "   esp is sda$ESPN, linux is sda$LINUXN, userdata (Android) is sda$UN"
        clear_userdata
    else
        say "   esp is sda$ESPN, linux is sda$LINUXN"
    fi
}

# The start of Android's new userdata: cleared and read back.
clear_userdata() {
    local dev=/dev/block/sda$UN phone
    if [ "$DRY" = 1 ]; then
        show "$ADB" -s "$SERIAL" shell "dd if=/dev/zero of=/dev/block/sdaUN bs=4194304 count=1 2>/dev/null; sync"
        show "$ADB" -s "$SERIAL" shell "head -c $ZERO_BYTES /dev/block/sdaUN | sha256sum"
        return 0
    fi
    wait_node "sda$UN"
    run adbs shell "dd if=/dev/zero of=$dev bs=4194304 count=1 2>/dev/null; sync"
    phone=$(rsh "head -c $ZERO_BYTES $dev | sha256sum" | cut -c1-64)
    [ "$phone" = "$ZERO_SHA" ] || die "the start of Android's userdata ($dev) did not read back as zeros"
    say "   ok   the start of Android's userdata cleared ($(human "$ZERO_BYTES"))"
}

wait_node() { # the recovery's device node for a new partition
    local n=15
    while [ $n -gt 0 ]; do
        rsh "[ -b /dev/block/$1 ] && echo yes" | grep -q yes && return 0
        sleep 1
        n=$((n - 1))
    done
    die "/dev/block/$1 did not appear"
}

write_checked() { # write_checked DEVICE IMAGE SHA256 NAME
    local dev=$1 img=$2 want=$3 name=$4 size phone again
    size=$(stat -L -c %s "$img" 2>/dev/null || echo SIZE)
    if [ "$DRY" = 1 ]; then
        show "$ADB" -s "$SERIAL" exec-in "dd of=$dev bs=4194304" "<" "$img"
        show "$ADB" -s "$SERIAL" shell "head -c $size $dev | sha256sum"
        return 0
    fi
    say "   writing $name ($(du -hL "$img" | cut -f1)) to $dev"
    local try
    for try in 1 2; do
        if [ $((size % 4194304)) -ne 0 ] && [ "$size" -le $((256 * 1048576)) ]; then
            # adb exec-in can close before dd writes its last, short block:
            # a small image goes through a copy on the phone instead.
            show "$ADB" -s "$SERIAL" push "$img" /tmp/openduo-write.img
            adbs push "$img" /tmp/openduo-write.img >/dev/null
            rsh "dd if=/tmp/openduo-write.img of=$dev bs=4194304 2>/dev/null; rm -f /tmp/openduo-write.img" >/dev/null
        elif [ "$size" -ge "$BIG" ]; then
            show "$ADB" -s "$SERIAL" exec-in "dd of=$dev bs=4194304" "<" "$img"
            "$ADB" -s "$SERIAL" exec-in "dd of=$dev bs=4194304 2>/dev/null" <"$img" &
            watch_copy $! "$size" fd:0 || true
            say "   written$(took "$size"); the phone reads it back to check it"
        else
            show "$ADB" -s "$SERIAL" exec-in "dd of=$dev bs=4194304" "<" "$img"
            adbs exec-in "dd of=$dev bs=4194304 2>/dev/null" <"$img" || true
        fi
        rsh sync >/dev/null
        phone=$(rsh "head -c $size $dev | sha256sum" | cut -c1-64)
        if [ "$phone" = "$want" ]; then
            say "   ok   $name"
            return 0
        fi
        say "   $name: the check differs, writing it again"
    done
    case $MODE in
    partition) again="run this again with --reinstall (esp and linux are made already)" ;;
    dual-new) again="run this again with --reinstall --dual-boot (esp, linux and Android's userdata are made already)" ;;
    *) again="run the same command again" ;;
    esac
    die "$name: what the phone holds now differs from the image (sha256). The phone is still in the recovery: $again"
}

write_all() {
    if [ "$UPDATE" = 1 ]; then
        [ "$UPDATE_SAME" != 1 ] || return 0
    else
        if [ "$DRY" != 1 ]; then
            wait_node "sda$ESPN"
            wait_node "sda$LINUXN"
        fi
        write_checked "/dev/block/sda$ESPN" "$ESPIMG" "$ESP_SHA" "the ESP image"
        write_checked "/dev/block/sda$LINUXN" "$ROOTFS" "$ROOTFS_SHA" "the root image"
    fi
    # Last: from here on the phone starts the UEFI (or, dual boot, the UEFI
    # or Android, as the dual-boot image chooses), then OpenDuo. Dual boot:
    # the slot Android does not start from first, so a stop half way leaves
    # the slot the bootloader starts as it was. The dry run does not know the
    # slot: OTHER is the one Android does not start from.
    local s order="a b"
    if [ "$DUAL" = 1 ] && [ "$DRY" = 1 ]; then
        order="OTHER SLOT"
    elif [ "${SLOT:-}" = a ]; then
        order="b a"
    fi
    for s in $order; do
        if [ "$DUAL" = 1 ]; then
            write_checked "/dev/block/by-name/boot_$s" "$HYBRID" "$HYBRID_SHA" "the dual-boot image into boot_$s"
        else
            write_checked "/dev/block/by-name/boot_$s" "$UEFI" "$UEFI_SHA" "the UEFI into boot_$s"
        fi
    done
}

# --- main -------------------------------------------------------------------------

prepare_host
find_phone
to_recovery
check_recovery
backup
plan
say ""
say "   Next, on the phone:"
case $MODE in
partition) say "   - userdata (Android's data, empty after the unlock) is replaced by esp + linux" ;;
reinstall) say "   - esp and linux are overwritten (OpenDuo and everything stored in it is erased)" ;;
dual-new) say "   - userdata (Android's data, empty after the unlock) is replaced by esp + linux + a new, empty userdata for Android ($(human "$ANDROID_HAS")); its first 4 MiB are cleared" ;;
dual-convert) say "   - linux is made again, smaller, and a new, empty userdata for Android ($(human "$ANDROID_HAS")) follows it: OpenDuo and everything stored in it is erased; the first 4 MiB of userdata are cleared" ;;
dual-reinstall)
    if [ "$ANDROID_EMPTY" = 1 ]; then
        say "   - esp and linux are overwritten (OpenDuo and everything stored in it is erased); Android's userdata is kept, still empty"
    else
        say "   - esp and linux are overwritten (OpenDuo and everything stored in it is erased); Android's userdata and its data are kept"
    fi
    ;;
dry) [ "$DUAL" != 1 ] || say "   - (--dual-boot) esp, linux and Android's userdata as above (with --reinstall on a phone with OpenDuo: OpenDuo and everything stored in it is erased)" ;;
esac
[ "$UPDATE" = 1 ] || say "   - the ESP and root images are written there"
if [ "$UPDATE" = 1 ]; then
    if [ "$UPDATE_SAME" = 1 ]; then
        say "   - nothing: boot_a and boot_b hold this dual-boot image already (sha256 $HYBRID_SHA)"
    else
        say "   - the dual-boot image ($HYBRID: Android's slot $SLOT boot image with the WOA UEFI added, sha256 $HYBRID_SHA) is written into $(slot_order) (Android's own are saved in $BACKUP)"
    fi
    choice_text
    say "   Nothing else is written: esp, linux and Android's userdata stay as they are."
elif [ "$DUAL" = 1 ]; then
    say "   - the dual-boot image ($HYBRID: Android's slot $SLOT boot image with the WOA UEFI added, sha256 $HYBRID_SHA) replaces Android's boot images in $(slot_order) (saved in $BACKUP)"
    choice_text
    if [ "$MODE" = dual-reinstall ] && [ "$ANDROID_EMPTY" != 1 ]; then
        say "   Nothing else is written. Android keeps its data and starts as before."
    elif [ "$MODE" = dual-reinstall ]; then
        say "   Nothing else is written. Android's userdata is still empty: Android needs a factory reset from its recovery before its first start (docs/INSTALL.md, \"Dual boot with Android\")."
    else
        say "   Nothing else is written. Android's userdata starts empty: Android needs a factory reset from its recovery before its first start (docs/INSTALL.md, \"Dual boot with Android\")."
    fi
else
    say "   - the UEFI replaces Android's boot images in boot_a and boot_b (saved in $BACKUP)"
    say "   Nothing else is written. Afterwards Android cannot start until it is restored (docs/RESTORE.md)."
fi
[ "$DRY" = 1 ] || [ "$UPDATE_SAME" = 1 ] || confirm_typed
STEP_T0=$SECONDS # the step's time from here, not the time spent reading the plan
partition
write_all
step 6 "Restart" "seconds"
run adbs reboot
step_end
say ""
say "Done on this computer in $(dur "$SECONDS")."
if [ "$UPDATE" = 1 ]; then
    say ""
    say "The phone restarts. After the bootloader's warning OpenDuo's boot menu shows:"
    say "leave the keys alone and $(menu_name) starts after $MENU_TIMEOUT s; Volume Up / Down choose,"
    say "Power starts the one chosen (docs/INSTALL.md, \"Dual boot with Android\")."
    exit 0
fi
cat <<'EOF'

The phone now starts on its own (times measured on a Surface Duo 2):
  - the UEFI's picture, then OpenDuo's splash: about 25 s;
  - the first start grows the root file system and imports the phone's own
    firmware ("Setting up with your own firmware", then "Done, restarting"
    on the splash): about 20 s;
  - it restarts by itself once; the home screen comes up about 20 s later.
Touch does not work before that restart: wait for the home screen.

Then set up WiFi and a lock screen PIN in Settings. If the restart does not
come, or touch does not work after it: docs/INSTALL.md, "If something goes
wrong".
EOF
if [ "$DUAL" = 1 ]; then
    say ""
    say "Dual boot: after the bootloader's warning OpenDuo's boot menu shows (OpenDuo,"
    say "Android, Android recovery). Volume Up / Down choose, Power starts the one chosen;"
    say "with no key $(menu_name) starts after $MENU_TIMEOUT s."
    if [ "$MENU_DEFAULT" = openduo ]; then
        say "Leave the keys alone until the home screen is up (OpenDuo also restarts once by"
        say "itself). Do not hold Volume Up while the Microsoft logo shows: the bootloader"
        say "then starts Android's recovery, and the menu does not show."
    else
        say "OpenDuo's first start comes only when you choose it: at the menu, Volume Up,"
        say "then Power; again at its own restart."
        say "Do not hold Volume Up while the Microsoft logo shows: the bootloader then starts"
        say "Android's recovery, and the menu does not show."
    fi
    if [ "$MODE" != dual-reinstall ] || [ "$ANDROID_EMPTY" = 1 ]; then
        say "Android's data is empty: before Android's first start, do the factory reset"
        say "from Android's recovery (docs/INSTALL.md, \"Dual boot with Android\")."
    fi
fi
say "Keep the backup ($BACKUP) in at least two places."
