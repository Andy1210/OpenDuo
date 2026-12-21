#!/usr/bin/env bash
# Build OpenDuo's Debian packages (docs/UPDATES.md): every component of
# packaging/packages.toml, openduo-release, openduo-archive-keyring, the
# kernel (when a kernel build is there) and the metapackages, into
# out/packages/debs/ (OPENDUO_PACKAGES_DIR below). Reproducible: the version
# and every file's time come from the commit (SOURCE_DATE_EPOCH), the
# archives from the builder container (packaging/Dockerfile).
#
#   packaging/build-packages.sh [--no-kernel] [--only PKG...]
#
# The built parts are taken only when they were built from this tree's sources
# (scripts/lib/built-from.sh; scripts/lib/stage-components.sh says which and how
# to build them). A release (OPENDUO_RELEASE=1, scripts/build-release.sh) takes
# every package and the kernel: no --no-kernel or --only, no ALLOW_STALE, and a
# kernel build at KOUT whose release names its tree's commit (KSRC's HEAD,
# not -dirty). Outside a release a missing or mismatched kernel is a warning.
# From the environment or local.env:
#   OPENDUO_APT_URL     the repository's URL, for the keyring package's sources
#                       (without it the keyring package is not built)
#   OPENDUO_KEYRING     the public key for it (default packaging/keyring/; the
#                       package test passes its throwaway one)
#   OPENDUO_MAINTAINER  the packages' Maintainer field
#   KOUT, KSRC          the kernel build and its tree (default out/linux, src/linux),
#                       relative to KROOT (default this checkout; a worktree
#                       names its main checkout: packaging/stage-kernel.sh)
#   OPENDUO_PACKAGES_DIR  where the packages and their staging go (default
#                       out/packages; the package test passes its own directory,
#                       so a test build never takes the place of a real one)
#   ALLOW_DIRTY=1       build from uncommitted changes (the version says .dirty)
#   ALLOW_STALE=1       a test build: built parts that do not match their sources
#                       are taken with a warning (never in a release)
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
# OPENDUO_RELEASE=1 (scripts/build-release.sh): only the environment counts
# (local.env may point the keyring at a test repository on the LAN).
if [ "${OPENDUO_RELEASE:-}" != 1 ] && [ -f "$R/local.env" ]; then
    # shellcheck source=/dev/null
    . "$R/local.env"
fi
O=${OPENDUO_PACKAGES_DIR:-$R/out/packages}
mkdir -p "$O"
O=$(cd "$O" && pwd)
KOUT=${KOUT:-out/linux}
KSRC=${KSRC:-src/linux}
KROOT=${KROOT:-$R}
kernel=1
only=()
while [ $# -gt 0 ]; do
    case $1 in
    --no-kernel) kernel=; shift ;;
    --only) shift; while [ $# -gt 0 ] && [ "${1#--}" = "$1" ]; do only+=("$1"); shift; done ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
    esac
done

release=
if [ "${OPENDUO_RELEASE:-}" = 1 ]; then
    release=1
    [ -n "$kernel" ] || { echo "a release build takes the kernel (no --no-kernel)" >&2; exit 2; }
    [ ${#only[@]} -eq 0 ] || { echo "a release build takes every package (no --only)" >&2; exit 2; }
    [ "${ALLOW_STALE:-}" != 1 ] || { echo "a release build takes no stale built part (ALLOW_STALE)" >&2; exit 2; }
fi
fail_or_warn() { # a release fails, a test build goes on without it
    if [ -n "$release" ]; then
        echo "build-packages: $*" >&2
        exit 1
    fi
    echo "build-packages: WARNING: $*" >&2
}

# The kernel first (a release fails before anything is built): its build, and
# that the build is its tree's commit.
krel=""
if [ -n "$kernel" ] && [ ${#only[@]} -eq 0 ]; then
    if [ -f "$KROOT/$KOUT/include/config/kernel.release" ]; then
        krel=$(cat "$KROOT/$KOUT/include/config/kernel.release")
        khash=$("$R/packaging/pkgtool" kernel-hash "$krel")
        ktip=$(git -C "$KROOT/$KSRC" rev-parse --short=9 HEAD 2>/dev/null || echo none)
        echo "== kernel build $krel; its tree $KSRC at $ktip"
        case $krel in
        *-dirty) fail_or_warn "the kernel $krel was built from uncommitted changes" ;;
        esac
        if [ "$(git -C "$KROOT/$KSRC" rev-parse -q --verify "$khash^{commit}" 2>/dev/null || true)" != \
            "$(git -C "$KROOT/$KSRC" rev-parse -q --verify HEAD 2>/dev/null || echo none)" ]; then
            fail_or_warn "the kernel build ($krel) is not its tree's HEAD ($KSRC at $ktip): rebuild it or set KSRC"
        fi
    else
        fail_or_warn "no kernel build at $KROOT/$KOUT (KOUT, KROOT): no kernel package"
    fi
fi

g="git -C $R"
hash=$($g rev-parse --short=7 HEAD)
epoch=$($g log -1 --format=%ct HEAD)
dirty=
if [ -n "$($g status --porcelain --untracked-files=no)" ]; then
    [ "${ALLOW_DIRTY:-}" = 1 ] || { echo "uncommitted changes: commit first (or ALLOW_DIRTY=1)" >&2; exit 1; }
    dirty=1
fi
P=$R/packaging/pkgtool
version=$("$P" version "$R/VERSION" "$epoch" "$hash" ${dirty:+dirty})
echo "== OpenDuo $version"

image=openduo-pkg:trixie
docker image inspect "$image" >/dev/null 2>&1 || docker build -q -t "$image" "$R/packaging" >/dev/null
run() { # the builder, the repository at /work, the packages' directory at /out
    docker run --rm -u "$(id -u):$(id -g)" -e SOURCE_DATE_EPOCH="$epoch" -e PYTHONDONTWRITEBYTECODE=1 \
        -e OPENDUO_MAINTAINER="${OPENDUO_MAINTAINER:-}" -e OPENDUO_HOMEPAGE="${OPENDUO_HOMEPAGE:-}" \
        -v "$R":/work:ro -v "$O":/out -w /work/packaging "$image" "$@"
}
rm -rf "$O/stage" "$O/debs" "$O/.work"
mkdir -p "$O/stage" "$O/debs"

echo "== stage"
comps=$("$P" components ${only[@]:+"${only[@]}"})
# shellcheck disable=SC2086 # the list is split on purpose
"$R/scripts/lib/stage-components.sh" "$O/stage" $comps
SOURCE_DATE_EPOCH=$epoch "$R/scripts/lib/release-stamp.sh" "$R" > "$O/stage/duo2-release"

echo "== components"
B=(python3 -I /work/packaging/pkgtool build)
run "${B[@]}" components --stage /out/stage --out /out/debs --work /out/.work --version "$version" \
    --epoch "$epoch" ${only[@]:+--only "${only[@]}"}
if [ ${#only[@]} -eq 0 ]; then
    run "${B[@]}" release --stamp /out/stage/duo2-release --changelog /work/CHANGELOG.md \
        --os-release /work/rootfs/install-os-release.sh --out /out/debs --work /out/.work \
        --version "$version" --epoch "$epoch"
    if [ -n "${OPENDUO_APT_URL:-}" ]; then
        key=${OPENDUO_KEYRING:-$R/packaging/keyring/openduo-archive-keyring.asc}
        cp "$key" "$O/stage/openduo-archive-keyring.asc"
        run "${B[@]}" keyring --key /out/stage/openduo-archive-keyring.asc --url "$OPENDUO_APT_URL" \
            --out /out/debs --work /out/.work --version "$version" --epoch "$epoch"
    else
        echo "no OPENDUO_APT_URL: openduo-archive-keyring not built" >&2
    fi
fi

kver=""
if [ -n "$krel" ]; then
    kepoch=$(git -C "$KROOT/$KSRC" log -1 --format=%ct "$khash" 2>/dev/null || echo "$epoch")
    kver=$("$P" kernel-version "$krel" "$kepoch")
    echo "== kernel $krel ($kver)"
    KROOT=$KROOT KSRC=$KSRC "$R/packaging/stage-kernel.sh" "$KOUT" "$O/stage/kernel"
    run "${B[@]}" kernel --release "$krel" --kversion "$kver" --version "$version" --modules /out/stage/kernel/lib/modules \
        --boot /out/stage/kernel/boot --config /out/stage/kernel/config --out /out/debs --work /out/.work \
        --epoch "$kepoch"
fi
if [ ${#only[@]} -eq 0 ]; then
    run "${B[@]}" meta --out /out/debs --work /out/.work --version "$version" --epoch "$epoch" \
        ${krel:+--release "$krel" --kversion "$kver"}
fi
rm -rf "$O/.work"
ls -la "$O/debs"
