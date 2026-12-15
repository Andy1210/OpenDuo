#!/usr/bin/env bash
# Build OpenDuo's ModemManager into out/modemmanager-debs/:
#
#   modemmanager 1.24.0: trixie's own source (1.24.0-1+deb13u1) with
#     telephony/modemmanager/patches/ on top: version 1.24.0-1+deb13u1+duo2.N.
#     0001: the WDS clients of a connection are bound to the primary
#     subscription. Stock Android on the dual-boot phone leaves the modem's
#     default data subscription on the second one, and every data call of an
#     unbound client (mobile data, and the IMS and emergency bearers 81voltd
#     asks ModemManager for) ends with "cm acl-failure" (telephony/README.md "VoLTE").
#     Every binary package of the source is built (they depend on each
#     other's exact version); the phone gets the ones it has. Raise MM_REV's
#     duo2.N with every change of the patches: a published version keeps its
#     bytes (packaging/repo.sh), so a rebuild under the same one reaches no
#     phone.
#
#   telephony/modemmanager/build-debs.sh          # ~25 min (arm64 under qemu)
#   JOBS=n telephony/modemmanager/build-debs.sh   # default 8
#
# Built natively for arm64 in a trixie container under qemu-user
# (telephony/modemmanager/Dockerfile). The sources come from deb.debian.org
# and are checked against the hashes of the signed .dsc below.
set -euo pipefail
R=$(cd "$(dirname "$0")/../.." && pwd)
H=$R/telephony/modemmanager
OUT=$R/out/modemmanager-debs
W=$R/out/modemmanager-debs-build
JOBS=${JOBS:-8}
MM_REV=1.24.0-1+deb13u1+duo2.1
POOL=http://deb.debian.org/debian/pool/main

# file, sha256 (from the signed .dsc of modemmanager 1.24.0-1+deb13u1)
SOURCES="m/modemmanager/modemmanager_1.24.0.orig.tar.xz 63ded4c0f3936bb0db5ae35ef1dfd57c5d5b4dd8a5cdaa7fb2182255218c9168
m/modemmanager/modemmanager_1.24.0-1+deb13u1.debian.tar.xz 0362e74213576b3f830b344f139407843a6caf6b9ae892c5a085a340da6999f2"

mkdir -p "$W/src"
# a run that failed inside the container may have left root-owned files
if [ -n "$(find "$W/modemmanager" ! -user "$(id -u)" -print -quit 2>/dev/null)" ]; then
    docker run --rm --platform linux/arm64 -v "$W":/w duo2-modemmanager-debs rm -rf /w/modemmanager
fi
echo "== sources"
while read -r path sum; do
    f=$W/src/${path##*/}
    if ! echo "$sum  $f" | sha256sum -c --quiet >/dev/null 2>&1; then
        curl -sfL -o "$f" "$POOL/$path"
        echo "$sum  $f" | sha256sum -c --quiet || { echo "checksum mismatch: $f" >&2; exit 1; }
    fi
done <<<"$SOURCES"

echo "== modemmanager $MM_REV"
rm -rf "$W/modemmanager" && mkdir -p "$W/modemmanager"
tar -C "$W/modemmanager" -xJf "$W/src/modemmanager_1.24.0.orig.tar.xz"
MS=$W/modemmanager/modemmanager-1.24.0
tar -C "$MS" -xJf "$W/src/modemmanager_1.24.0-1+deb13u1.debian.tar.xz"
cp "$H"/patches/*.patch "$MS/debian/patches/"
(cd "$H/patches" && for f in *.patch; do echo "$f"; done) >>"$MS/debian/patches/series"
{
    printf 'modemmanager (%s) trixie; urgency=medium\n\n' "$MM_REV"
    printf '  * %s\n' \
        "Rebuild for OpenDuo (duo2-os) with telephony/modemmanager/patches:" \
        "  bind the WDS clients of a connection to the primary subscription."
    printf '\n -- duo2-os <duo2-os@localhost>  %s\n\n' "$(date -R)"
    cat "$MS/debian/changelog"
} >"$MS/debian/changelog.new"
mv "$MS/debian/changelog.new" "$MS/debian/changelog"

echo "== build image (telephony/modemmanager/Dockerfile)"
CTX=$W/ctx
rm -rf "$CTX" && mkdir -p "$CTX/modemmanager/debian"
cp "$H/Dockerfile" "$CTX/"
cp "$MS/debian/control" "$MS/debian/changelog" "$CTX/modemmanager/debian/"
docker build -q --platform linux/arm64 -t duo2-modemmanager-debs "$CTX" >/dev/null

echo "== build under qemu (log: $W/build.log)"
docker run --rm --platform linux/arm64 -u "$(id -u):$(id -g)" -e HOME=/tmp -v "$W":/w -e JOBS="$JOBS" \
    duo2-modemmanager-debs bash -c '
set -euo pipefail
export DEB_BUILD_OPTIONS="nocheck nodoc parallel=$JOBS"
cd /w/modemmanager/modemmanager-1.24.0
dpkg-buildpackage -b -uc -us -Pnocheck,nodoc
' >"$W/build.log" 2>&1 || { tail -40 "$W/build.log" >&2; echo "build failed, log: $W/build.log" >&2; exit 1; }

rm -rf "$OUT" && mkdir -p "$OUT"
cp "$W"/modemmanager/*.deb "$OUT/"
ls -1 "$OUT"
