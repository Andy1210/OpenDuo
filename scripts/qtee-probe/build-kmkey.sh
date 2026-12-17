#!/bin/sh
# Build kmkey.ko (kmkey/kmkey.c, a debug module: the fingerprint auth-token
# key from keymaster64) against a built kernel, in the duo2-build container:
# -> out/qtee-probe/kmkey.ko
#
#   [KREPO=<checkout>] [KSRC=src/linux] [KOUT=out/linux] scripts/qtee-probe/build-kmkey.sh
#
# KREPO is the checkout whose src/ and out/ hold the kernel tree and its build
# directory (default: this one); it is mounted at /work, where build-kernel.sh
# built them. The module must be built against the build directory of the
# kernel the phone runs (its release string is the module's vermagic).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
KREPO=${KREPO:-$repo}
KSRC=${KSRC:-src/linux}
KOUT=${KOUT:-out/linux}
work=$KREPO/out/qtee-kmkey
mkdir -p "$work" "$repo/out/qtee-probe"
cp "$here/kmkey/kmkey.c" "$work/"
printf 'obj-m := kmkey.o\n' >"$work/Kbuild"
docker run --rm -u "$(id -u):$(id -g)" -v "$KREPO":/work duo2-build \
    make -s -C "/work/$KSRC" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- \
    O="/work/$KOUT" M=/work/out/qtee-kmkey modules
cp "$work/kmkey.ko" "$repo/out/qtee-probe/kmkey.ko"
echo "$repo/out/qtee-probe/kmkey.ko ($(cat "$KREPO/$KOUT/include/config/kernel.release"))"
