#!/usr/bin/env bash
# Build OpenDuo's libfprint into out/libfprint-debs/:
#
#   libfprint 1.94.9: trixie's own source (1:1.94.9-1) with ONE quilt patch,
#     duo2-fpc_duo2-driver.patch, made here: libfprint's match-on-sensor
#     driver for the Surface Duo 2's fingerprint reader
#     (fingerprint/libfprint/fpc_duo2.c) with the engine it drives
#     (fingerprint/fpc_tee.{c,h}, gatekeeper.{c,h}: the very files the
#     duo2-fingerprintd CLI is built from, copied in at build time, not a
#     second copy in git) and libqcomtee (github.com/quic/quic-teec,
#     BSD-3-Clause, the commit and patch scripts/qtee-probe/build.sh fetches),
#     plus fingerprint/libfprint/meson.diff (the driver in the build).
#     Version 1:1.94.9-1+duo2.N. libfprint-2-2 also carries
#     fingerprint/libfprint/fprintd-duo2.conf as fprintd.service's drop-in
#     (the driver's device, /dev/fpc1020 and /dev/tee0, the state directory).
#     Raise LFP_REV's duo2.N with every change of the driver or the engine: a
#     published version keeps its bytes (packaging/repo.sh). libfprint-2-2
#     Provides libfprint-2-2-fpc-duo2 (= N): what openduo-fingerprint
#     depends on, which no Debian libfprint has. Its debian/copyright gets
#     the driver's, the engine's and libqcomtee's notices.
#
#   fingerprint/libfprint/build-debs.sh          # ~15 min (arm64 under qemu)
#   JOBS=n fingerprint/libfprint/build-debs.sh   # default 8
#   PREPARE_ONLY=1 fingerprint/libfprint/build-debs.sh   # the patched source only
#
# fprintd stays Debian's (1.94.5). Built natively for arm64 in a trixie
# container under qemu-user (fingerprint/libfprint/Dockerfile), as
# telephony/modemmanager/build-debs.sh. The sources come from deb.debian.org
# and are checked against the hashes of the signed .dsc below. Only the
# architecture-dependent packages are built (no -doc).
set -euo pipefail
R=$(cd "$(dirname "$0")/../.." && pwd)
H=$R/fingerprint/libfprint
OUT=$R/out/libfprint-debs
W=$R/out/libfprint-debs-build
Q=$R/out/qtee-probe-build/src
JOBS=${JOBS:-8}
LFP_REV=1:1.94.9-1+duo2.7
FPC_ABI=${LFP_REV##*+duo2.} # libfprint-2-2-fpc-duo2's version
POOL=http://deb.debian.org/debian/pool/main
PATCH=duo2-fpc_duo2-driver.patch

# file, sha256 (from the signed .dsc of libfprint 1:1.94.9-1)
SOURCES="libf/libfprint/libfprint_1.94.9.orig.tar.xz 0af811e8b70e8e27d711d0b50d4e628c4092332a1a7e25927ab1b1726b0b515f
libf/libfprint/libfprint_1.94.9-1.debian.tar.xz 7844cc72add6be4c32e3a359cd63c73ec6ea6fa5de1856c6c1c2dbf0c7930bab"

mkdir -p "$W/src"
# a run that failed inside the container may have left root-owned files
if [ -n "$(find "$W/libfprint" ! -user "$(id -u)" -print -quit 2>/dev/null)" ]; then
    docker run --rm --platform linux/arm64 -v "$W":/w duo2-libfprint-debs rm -rf /w/libfprint
fi
echo "== sources"
while read -r path sum; do
    f=$W/src/${path##*/}
    if ! echo "$sum  $f" | sha256sum -c --quiet >/dev/null 2>&1; then
        curl -sfL -o "$f" "$POOL/$path"
        echo "$sum  $f" | sha256sum -c --quiet || { echo "checksum mismatch: $f" >&2; exit 1; }
    fi
done <<<"$SOURCES"
[ -d "$Q/libqcomtee" ] || "$R/scripts/qtee-probe/build.sh" >/dev/null
# libqcomtee exactly as pinned (the commit and patch of scripts/qtee-probe).
TEEC_COMMIT=$("$R/scripts/qtee-probe/pinned.sh" "$Q")

echo "== libfprint $LFP_REV"
rm -rf "$W/libfprint" && mkdir -p "$W/libfprint"
tar -C "$W/libfprint" -xJf "$W/src/libfprint_1.94.9.orig.tar.xz"
LS=$W/libfprint/libfprint-1.94.9
tar -C "$LS" -xJf "$W/src/libfprint_1.94.9-1.debian.tar.xz"

echo "== $PATCH"
G=$W/gen
rm -rf "$G" && mkdir -p "$G/a/libfprint" "$G/b/libfprint/drivers/fpc_duo2"
cp "$LS/meson.build" "$G/a/"
cp "$LS/libfprint/meson.build" "$G/a/libfprint/"
cp -r "$G/a/." "$G/b/"
patch -s -d "$G/b" -p1 <"$H/meson.diff"
mkdir -p "$LS/debian/patches"
D=$G/b/libfprint/drivers/fpc_duo2
cp "$H/fpc_duo2.c" "$R/fingerprint/fpc_tee.c" "$R/fingerprint/fpc_tee.h" \
    "$R/fingerprint/gatekeeper.c" "$R/fingerprint/gatekeeper.h" "$D/"
mkdir -p "$D/libqcomtee/include" "$D/libqcomtee/src/objects" "$D/libqcomtee/src/linux"
cp "$Q/LICENSE.txt" "$D/libqcomtee/"
cp "$Q"/libqcomtee/include/*.h "$D/libqcomtee/include/"
cp "$Q/libqcomtee/src/qcomtee_object.c" "$Q/libqcomtee/src/qcomtee_object_private.h" \
    "$D/libqcomtee/src/"
cp "$Q/libqcomtee/src/linux/tee.h" "$D/libqcomtee/src/linux/"
cp "$Q/libqcomtee/src/objects/credentials_obj.c" "$Q/libqcomtee/src/objects/mem_obj.c" \
    "$D/libqcomtee/src/objects/"
{
    printf '%s\n' \
        "Description: fpc_duo2, the Surface Duo 2's fingerprint reader (match on sensor)" \
        " The FPC1020-family sensor's SPI bus belongs to TrustZone: capture, matching" \
        " and the encrypted template database are FPC's trusted application in QTEE," \
        " which the driver reaches through OpenDuo's fpc_tee engine and libqcomtee" \
        " (github.com/quic/quic-teec ${TEEC_COMMIT:0:12} with OpenDuo's" \
        " scripts/qtee-probe/0001-libqcomtee-minimal-CBOR.patch, BSD-3-Clause)." \
        " The device appears when FP_DUO2_FPC names the directory of the TA, which" \
        " the phone's own modem partition provides (nothing vendor's is in here)." \
        "Author: duo2-os <duo2-os@localhost>" \
        "Forwarded: not-needed" \
        "Last-Update: $(date +%Y-%m-%d)" \
        "---"
    (cd "$G" && diff -urN a b || true) | sed -e '/^diff -urN/d' -e 's/^\(---\|+++\) \([ab]\/[^\t]*\)\t.*/\1 \2/'
} >"$LS/debian/patches/$PATCH"
echo "$PATCH" >>"$LS/debian/patches/series"
# The guard against Debian's own libfprint: only this build provides it.
python3 - "$LS/debian/control" "$FPC_ABI" <<'PY'
import sys
path, abi = sys.argv[1], sys.argv[2]
text = open(path).read()
stanza = "Package: libfprint-2-2\nArchitecture: any\n"
assert text.count(stanza) == 1, "libfprint-2-2's stanza moved"
text = text.replace(stanza, stanza + "Provides: libfprint-2-2-fpc-duo2 (= %s)\n" % abi)
open(path, "w").write(text)
PY
# The notices of what the patch adds (BSD-3-Clause asks for its notice with
# the binaries); the library as a whole is then GPL-3.0-or-later.
{
    printf '%s\n' "" \
        "OpenDuo's additions (debian/patches/$PATCH):" "" \
        "libfprint/drivers/fpc_duo2/fpc_duo2.c, fpc_tee.c, fpc_tee.h, gatekeeper.c," \
        "gatekeeper.h: the Surface Duo 2's fingerprint driver and its engine." \
        "Copyright: the OpenDuo authors (duo2-os)" \
        "License: GPL-3.0-or-later (/usr/share/common-licenses/GPL-3)." \
        " This program is free software: you can redistribute it and/or modify it" \
        " under the terms of the GNU General Public License as published by the" \
        " Free Software Foundation, either version 3 of the License, or (at your" \
        " option) any later version." "" \
        "Built with them, libfprint-2.so is distributed as a whole under the" \
        "GNU General Public License, version 3 or later (libfprint's LGPL-2.1+" \
        "allows it)." "" \
        "libfprint/drivers/fpc_duo2/libqcomtee/: libqcomtee of quic-teec" \
        "(https://github.com/quic/quic-teec, commit $TEEC_COMMIT, with OpenDuo's" \
        "scripts/qtee-probe/0001-libqcomtee-minimal-CBOR.patch)." \
        "License: BSD-3-Clause:" ""
    sed 's/^/ /; s/^ $/ ./' "$Q/LICENSE.txt"
} >>"$LS/debian/copyright"
mkdir -p "$LS/debian/duo2"
cp "$H/fprintd-duo2.conf" "$LS/debian/duo2/"
cat >>"$LS/debian/rules" <<'EOF'

# OpenDuo: fprintd's drop-in for the fpc_duo2 driver.
execute_after_dh_install:
	install -D -m 644 debian/duo2/fprintd-duo2.conf \
		debian/libfprint-2-2/usr/lib/systemd/system/fprintd.service.d/50-duo2-fpc.conf
EOF
{
    printf 'libfprint (%s) trixie; urgency=medium\n\n' "$LFP_REV"
    printf '  * %s\n' \
        "Rebuild for OpenDuo (duo2-os) with debian/patches/$PATCH:" \
        "  the fpc_duo2 driver for the Surface Duo 2's fingerprint reader, and" \
        "  fprintd.service's drop-in for it."
    printf '\n -- duo2-os <duo2-os@localhost>  %s\n\n' "$(date -R)"
    cat "$LS/debian/changelog"
} >"$LS/debian/changelog.new"
mv "$LS/debian/changelog.new" "$LS/debian/changelog"

if [ -n "${PREPARE_ONLY:-}" ]; then
    echo "prepared: $LS"
    exit 0
fi

echo "== build image (fingerprint/libfprint/Dockerfile)"
CTX=$W/ctx
rm -rf "$CTX" && mkdir -p "$CTX/libfprint/debian"
cp "$H/Dockerfile" "$CTX/"
cp "$LS/debian/control" "$LS/debian/changelog" "$CTX/libfprint/debian/"
docker build -q --platform linux/arm64 -t duo2-libfprint-debs "$CTX" >/dev/null

echo "== build under qemu (log: $W/build.log)"
docker run --rm --platform linux/arm64 -u "$(id -u):$(id -g)" -e HOME=/tmp -v "$W":/w -e JOBS="$JOBS" \
    duo2-libfprint-debs bash -c '
set -euo pipefail
export DEB_BUILD_OPTIONS="nocheck nodoc parallel=$JOBS"
cd /w/libfprint/libfprint-1.94.9
dpkg-buildpackage -B -uc -us -Pnocheck,nodoc
' >"$W/build.log" 2>&1 || { tail -40 "$W/build.log" >&2; echo "build failed, log: $W/build.log" >&2; exit 1; }

rm -rf "$OUT" && mkdir -p "$OUT"
cp "$W"/libfprint/*.deb "$OUT/"
ls -1 "$OUT"
