#!/bin/sh
# The host tests of our hexagonrpcd patches (patches/hexagonrpc): the tests
# the patches add to hexagonrpc's own tests/, built here with the address and
# undefined-behaviour sanitizers. scripts/build-sensors.sh runs the same tests
# without them, on arm64. Needs a C compiler and git; the source is fetched
# once into out/ (or give a clone: HEXAGONRPC_SRC=DIR).
#   sensors/tests/run.sh
set -eu
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
rev=$(sed -n 's/^ARG HEXAGONRPC_REV=//p' "$here/../Dockerfile")
src=${HEXAGONRPC_SRC:-$root/out/hexagonrpc-src}
if ! git -C "$src" rev-parse -q --verify "$rev^{commit}" >/dev/null 2>&1; then
    [ -z "${HEXAGONRPC_SRC:-}" ] || { echo "$src has no $rev" >&2; exit 1; }
    rm -rf "$src"
    git clone -q https://github.com/linux-msm/hexagonrpc.git "$src"
fi
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git clone -q --shared --no-checkout "$src" "$tmp/src"
cd "$tmp/src"
git -c advice.detachedHead=false checkout -q "$rev"
git -c user.name=duo2 -c user.email=duo2@localhost am -q "$here"/../patches/hexagonrpc/*.patch

d=hexagonrpcd
# shellcheck disable=SC2086 # CFLAGS: several options
${CC:-cc} ${CFLAGS:--O1 -g} -fsanitize=address,undefined -fno-sanitize-recover=undefined \
    -Wall -Wextra -Wno-unused-parameter -Werror -Iinclude \
    -o "$tmp/test_apps_std_rw" tests/test_apps_std_rw.c \
    $d/apps_std.c $d/apps_std_rw.c $d/hexagonfs.c $d/hexagonfs_mapped.c \
    $d/hexagonfs_plat_subtype_name.c $d/hexagonfs_virt_dir.c $d/interfaces.c \
    $d/iobuffer.c $d/rpcd_builder.c libhexagonrpc/*.c
# The daemon's log is long (refusals are the point); shown when a test fails.
# The served tree is never freed (upstream: "TODO"), so no leak check.
if ! ASAN_OPTIONS=detect_leaks=0 TMPDIR="$tmp" "$tmp/test_apps_std_rw" 2>"$tmp/log"; then
    grep -v '^Could not\|^Tried to open' "$tmp/log" | tail -n 60 >&2
    exit 1
fi
