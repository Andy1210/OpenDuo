#!/usr/bin/env bash
# Build OpenDuo's xdg-desktop-portal-wlr into out/xdpw-debs/: trixie's own source
# (0.7.1-2) with shell/duo-screencast/xdpw/patches/ on top, version 0.7.1-2+duo2.N.
# Recordings of the screen with GStreamer stood still at their first picture in about
# every second start (docs/hardware/video.md). Raise REV's duo2.N with every change of
# the patches: a published version keeps its bytes (packaging/repo.sh).
#
#   shell/duo-screencast/xdpw/build-debs.sh          # some minutes
#   JOBS=n shell/duo-screencast/xdpw/build-debs.sh   # default 4
#
# Cross-built in a trixie container. The sources come from deb.debian.org and are checked against the hashes of the
# signed .dsc below.
set -euo pipefail
R=$(cd "$(dirname "$0")/../../.." && pwd)
H=$R/shell/duo-screencast/xdpw
OUT=$R/out/xdpw-debs
W=$R/out/xdpw-debs-build
JOBS=${JOBS:-4}
REV=0.7.1-2+duo2.2
POOL=http://deb.debian.org/debian/pool/main/x/xdg-desktop-portal-wlr

SOURCES="xdg-desktop-portal-wlr_0.7.1.orig.tar.xz 209a73a6973f749425596bd242e9d4064177562975ef4d535697eb6788fa252c
xdg-desktop-portal-wlr_0.7.1-2.debian.tar.xz dd26a9083ac2dc6f071e38218536966a47c62f5532323979b4d934200f517dec"

mkdir -p "$W/src"
while read -r name sum; do
    f=$W/src/$name
    if ! echo "$sum  $f" | sha256sum -c --quiet >/dev/null 2>&1; then
        curl -sfL -o "$f" "$POOL/$name"
        echo "$sum  $f" | sha256sum -c --quiet || { echo "checksum mismatch: $f" >&2; exit 1; }
    fi
done <<<"$SOURCES"

rm -rf "$W/xdpw" && mkdir -p "$W/xdpw/s"
S=$W/xdpw/s
tar -C "$S" --strip-components=1 -xJf "$W/src/xdg-desktop-portal-wlr_0.7.1.orig.tar.xz"
tar -C "$S" -xJf "$W/src/xdg-desktop-portal-wlr_0.7.1-2.debian.tar.xz"
mkdir -p "$S/debian/patches"
cp "$H"/patches/*.patch "$S/debian/patches/"
(cd "$H/patches" && for f in *.patch; do echo "$f"; done) >>"$S/debian/patches/series"
{
    printf 'xdg-desktop-portal-wlr (%s) trixie; urgency=medium\n\n' "$REV"
    printf '  * %s\n' "Rebuild for OpenDuo (duo2-os) with shell/duo-screencast/xdpw/patches:" \
        "  an unfinished buffer is kept while the stream is paused; no busy loop when" \
        "  the client holds every buffer."
    printf '\n -- duo2-os <duo2-os@localhost>  %s\n\n' "$(date -R)"
    cat "$S/debian/changelog"
} >"$S/debian/changelog.new"
mv "$S/debian/changelog.new" "$S/debian/changelog"

CTX=$W/ctx
rm -rf "$CTX" && mkdir -p "$CTX/xdpw/debian"
cp "$H/Dockerfile" "$CTX/"
cp "$S/debian/control" "$S/debian/changelog" "$CTX/xdpw/debian/"
docker build -q -t duo2-xdpw-debs "$CTX" >/dev/null

echo "== cross-build (log: $W/build.log)"
docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -v "$W":/w -e JOBS="$JOBS" \
    duo2-xdpw-debs bash -c '
set -euo pipefail
export DEB_BUILD_OPTIONS="nocheck nodoc parallel=$JOBS"
cd /w/xdpw/s
dpkg-source --before-build .
dpkg-buildpackage -a arm64 -b -uc -us -Pcross,nocheck,nodoc
' >"$W/build.log" 2>&1 || { tail -40 "$W/build.log" >&2; echo "build failed, log: $W/build.log" >&2; exit 1; }

rm -rf "$OUT" && mkdir -p "$OUT"
cp "$W"/xdpw/*.deb "$OUT/"
ls -1 "$OUT"
