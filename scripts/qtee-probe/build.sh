#!/bin/sh
# Build fpprobe (the QTEE / fingerprint TA probe) for the phone, static
# aarch64: -> out/qtee-probe/fpprobe.
#
#   scripts/qtee-probe/build.sh
#
# libqcomtee comes from github.com/quic/quic-teec (BSD-3-Clause) at a fixed
# commit, with 0001-libqcomtee-minimal-CBOR.patch (no QCBOR or libcbor for
# the cross build). The compiler is the 81voltd cross image (Debian trixie,
# crossbuild-essential-arm64; telephony/81voltd/Dockerfile).
# Nothing vendor's is built in: the TA is read at run time (fpprobe.c).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
TEEC_URL=${TEEC_URL:-https://github.com/quic/quic-teec}
TEEC_COMMIT=${TEEC_COMMIT:-736419e25a2036aac3292a10a93e394a90750ca3}
work=$repo/out/qtee-probe-build
out=$repo/out/qtee-probe
image=duo2-81voltd-cross:trixie
mkdir -p "$work" "$out"
if [ ! -d "$work/quic-teec/.git" ]; then
    rm -rf "$work/quic-teec"
    git clone -q "$TEEC_URL" "$work/quic-teec"
fi
git -C "$work/quic-teec" cat-file -e "$TEEC_COMMIT^{commit}" 2>/dev/null ||
    git -C "$work/quic-teec" fetch -q origin
rm -rf "$work/src"
git -C "$work/quic-teec" worktree prune
git -C "$work/quic-teec" worktree add -q --detach "$work/src" "$TEEC_COMMIT"
git -C "$work/src" -c user.name=duo2-os -c user.email=duo2-os@localhost am -q \
    "$here"/0001-libqcomtee-minimal-CBOR.patch
cp "$here/fpprobe.c" "$work/fpprobe.c"
docker image inspect "$image" >/dev/null 2>&1 ||
    docker build -q -t "$image" "$repo/telephony/81voltd" >/dev/null
docker run --rm --user "$(id -u):$(id -g)" -v "$work:/w" -w /w "$image" sh -euc '
L=src/libqcomtee
aarch64-linux-gnu-gcc -O2 -Wall -Wextra -Werror -static -pthread -I$L/include -I$L/src \
    -o fpprobe fpprobe.c $L/src/qcomtee_object.c $L/src/objects/credentials_obj.c \
    $L/src/objects/mem_obj.c
aarch64-linux-gnu-strip fpprobe
'
cp "$work/fpprobe" "$out/fpprobe"
echo "$out/fpprobe"
