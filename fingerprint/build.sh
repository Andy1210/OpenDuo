#!/bin/sh
# Build duo2-fingerprintd (static aarch64) -> out/fingerprint/duo2-fingerprintd
#
#   fingerprint/build.sh
#
# libqcomtee comes from github.com/quic/quic-teec (BSD-3-Clause) at the commit
# and with the patch scripts/qtee-probe/build.sh uses (it fetches them into
# out/qtee-probe-build; scripts/qtee-probe/pinned.sh refuses anything else).
# Its notice goes to out/fingerprint/copyright.libqcomtee (the package's
# copyright). The compiler is the 81voltd cross image (Debian
# trixie, crossbuild-essential-arm64). Nothing vendor's is built in: the TA is
# read from the phone at run time.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
work=$repo/out/qtee-probe-build
out=$repo/out/fingerprint
image=duo2-81voltd-cross:trixie
[ -d "$work/src/libqcomtee" ] || "$repo/scripts/qtee-probe/build.sh" >/dev/null
commit=$("$repo/scripts/qtee-probe/pinned.sh" "$work/src")
rec=$("$repo/scripts/lib/built-from.sh" sources fingerprint)
mkdir -p "$out"
# libqcomtee's notice for the package's copyright (BSD-3-Clause: binaries
# carry it): DEP-5 stanzas, appended by packaging (copyright_extra) after its
# "Files: *" (the component's files, GPL-3.0-or-later). The one file of the
# package that holds libqcomtee is the CLI, which links it statically.
{
    printf 'Files: duo2-fingerprintd\nCopyright: The OpenDuo authors\n %s\n' \
        "$(sed -n '1s/^Copyright (c) //p' "$work/src/LICENSE.txt")"
    printf 'License: GPL-3.0-or-later and BSD-3-Clause\n'
    printf 'Comment: OpenDuo'"'"'s CLI (/usr/local/sbin/duo2-fingerprintd) with libqcomtee of\n'
    printf ' quic-teec (https://github.com/quic/quic-teec, commit %s,\n' "$commit"
    printf ' with OpenDuo'"'"'s scripts/qtee-probe/0001-libqcomtee-minimal-CBOR.patch) linked in.\n\n'
    printf 'License: GPL-3.0-or-later\n On Debian systems the full text is in /usr/share/common-licenses/GPL-3.\n\n'
    printf 'License: BSD-3-Clause\n'
    sed 's/^/ /; s/^ $/ ./' "$work/src/LICENSE.txt"
} >"$out/copyright.libqcomtee"
cp "$here/duo2-fingerprintd.c" "$here/fpc_tee.c" "$here/fpc_tee.h" "$here/gatekeeper.c" \
    "$here/gatekeeper.h" "$work/"
docker run --rm --user "$(id -u):$(id -g)" -v "$work:/w" -w /w "$image" sh -euc '
L=src/libqcomtee
aarch64-linux-gnu-gcc -O2 -Wall -Wextra -Werror -static -pthread -I. -I$L/include -I$L/src \
    -o duo2-fingerprintd duo2-fingerprintd.c fpc_tee.c gatekeeper.c \
    $L/src/qcomtee_object.c \
    $L/src/objects/credentials_obj.c $L/src/objects/mem_obj.c
aarch64-linux-gnu-strip duo2-fingerprintd
'
cp "$work/duo2-fingerprintd" "$out/duo2-fingerprintd"
"$repo/scripts/lib/built-from.sh" write fingerprint "$rec"
echo "$out/duo2-fingerprintd"
