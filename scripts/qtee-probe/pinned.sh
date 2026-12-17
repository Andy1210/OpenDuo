#!/bin/sh
# Check that the libqcomtee checkout is quic-teec exactly as pinned: the
# commit build.sh names (TEEC_COMMIT), 0001-libqcomtee-minimal-CBOR.patch on
# top, nothing else changed. fingerprint/build.sh and
# fingerprint/libfprint/build-debs.sh build it into what OpenDuo ships (and
# name that commit in the packages' copyright). Prints the commit.
#
#   scripts/qtee-probe/pinned.sh [SRC]     (default out/qtee-probe-build/src)
set -eu
here=$(cd "$(dirname "$0")" && pwd)
src=${1:-$(cd "$here/../.." && pwd)/out/qtee-probe-build/src}
# shellcheck disable=SC2016 # the $ is sed's text
commit=$(sed -n 's/^TEEC_COMMIT=${TEEC_COMMIT:-\([0-9a-f]\{40\}\)}$/\1/p' "$here/build.sh")
want=$(git patch-id --stable <"$here/0001-libqcomtee-minimal-CBOR.patch" | cut -d' ' -f1)
have=$(git -C "$src" show HEAD 2>/dev/null | git patch-id --stable | cut -d' ' -f1)
if [ -z "$commit" ] || [ "$(git -C "$src" rev-parse -q --verify HEAD~1 2>/dev/null)" != "$commit" ] ||
    [ -z "$want" ] || [ "$have" != "$want" ] || [ -n "$(git -C "$src" status --porcelain)" ]; then
    echo "$src is not quic-teec ${commit:-?} with the patch: run scripts/qtee-probe/build.sh" >&2
    exit 1
fi
echo "$commit"
