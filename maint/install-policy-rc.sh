#!/bin/sh
# Put OpenDuo's policy-rc.d (./policy-rc.d) in place, over nothing but:
# no file at all, an earlier OpenDuo one, or the untouched file of Debian's
# Docker image (images up to 0.1.0-dev kept it: it forbade every start and
# restart). An administrator's own file, or a link, stays.
#
#   install-policy-rc.sh [TARGET]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
target=${1:-/usr/sbin/policy-rc.d}
# the file as debian:trixie ships it, by content
docker=21a8dca0d6a52cbac52cb7a86178d973616ffb42ea08747e6ff311659ab095e1

if [ -L "$target" ]; then
    ours=
elif [ ! -e "$target" ]; then
    ours=yes
elif grep -qx '# openduo-policy-rc.d' "$target" ||
    [ "$(sha256sum <"$target" | cut -d ' ' -f 1)" = "$docker" ]; then
    ours=yes
else
    ours=
fi
if [ -z "$ours" ]; then
    echo "install-policy-rc: $target is not OpenDuo's: left as it is" >&2
    exit 0
fi
install -m 0755 "$here/policy-rc.d" "$target.new"
mv -f "$target.new" "$target"
