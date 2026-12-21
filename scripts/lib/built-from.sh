#!/usr/bin/env bash
# What a built part was built from (docs/UPDATES.md "Built parts"). Each build
# script records it beside its output; scripts/lib/stage-components.sh refuses
# a part whose record does not match this tree, so a package never carries a
# binary of another commit, another branch or an unfinished build.
#
#   built-from.sh sources PART          the record of PART's sources as they are
#                                       now (a build script takes it before it builds)
#   built-from.sh write PART RECORD     after the build: RECORD and the outputs' sha256
#                                       into PART's record file
#   built-from.sh check PART            0 when the outputs are the ones recorded and
#                                       were built from the sources this tree has;
#                                       with OPENDUO_RELEASE=1 also from committed ones
#   built-from.sh parts                 every part
#
# A record: the sha256 of the part's sources (every file git tracks, or would
# track, under its paths, as it is in the working tree), the commit and whether
# those sources had uncommitted changes, then the sha256 of the outputs (a
# binary copied over the build later no longer matches). The sources are
# compared by content, so a commit that does not touch them needs no rebuild,
# and a part built in a worktree of the same sources is as good.
set -euo pipefail
R=$(cd "$(dirname "$0")/../.." && pwd)

part() { # PART -> RECORD (file), OUTPUTS, SOURCES (pathspecs), BUILD (how to build it)
    case $1 in
    touchd)
        RECORD=out/touchd/duo2-touchd.built-from
        OUTPUTS=(out/touchd/duo2-touchd out/touchd/liblog-stderr.so)
        SOURCES=(':(glob)touch/*.cpp' ':(glob)touch/*.h' touch/liblog-stderr.c touch/build-touchd.sh)
        BUILD=touch/build-touchd.sh
        ;;
    fingerprint)
        RECORD=out/fingerprint/duo2-fingerprintd.built-from
        OUTPUTS=(out/fingerprint/duo2-fingerprintd out/fingerprint/copyright.libqcomtee)
        SOURCES=(':(glob)fingerprint/*.c' ':(glob)fingerprint/*.h' fingerprint/build.sh scripts/qtee-probe)
        BUILD=fingerprint/build.sh
        ;;
    duo-wc)
        RECORD=compositor/duo-wc/out/duo-wc.built-from
        OUTPUTS=(compositor/duo-wc/out/duo-wc)
        SOURCES=(compositor/duo-wc ':(exclude)compositor/duo-wc/out' ':(exclude)compositor/duo-wc/target')
        BUILD=compositor/duo-wc/build-aarch64.sh
        ;;
    nibfair)
        RECORD=apps/nibfair/out/nibfair.built-from
        OUTPUTS=(apps/nibfair/out/nibfair)
        SOURCES=(apps/nibfair ':(exclude)apps/nibfair/out' ':(exclude)apps/nibfair/target')
        BUILD=apps/nibfair/build-aarch64.sh
        ;;
    sensors)
        # beside the tree, not in it: the tree is staged whole
        RECORD=out/duo2-sensors-bin.built-from
        OUTPUTS=(out/duo2-sensors-bin)
        SOURCES=(sensors/Dockerfile sensors/patches scripts/build-sensors.sh)
        BUILD=scripts/build-sensors.sh
        ;;
    lpac)
        RECORD=out/lpac.built-from
        OUTPUTS=(out/lpac)
        SOURCES=(telephony/lpac)
        BUILD=telephony/lpac/build.sh
        ;;
    81voltd)
        RECORD=out/81voltd.built-from
        OUTPUTS=(out/81voltd)
        SOURCES=(telephony/81voltd)
        BUILD=telephony/81voltd/build.sh
        ;;
    *)
        echo "built-from: unknown part $1" >&2
        exit 2
        ;;
    esac
}

sha() { sha256sum | cut -d' ' -f1; }

sources_hash() { # the sha256 of the part's sources as the working tree has them
    git -C "$R" ls-files -z -c -o --exclude-standard --deduplicate -- "${SOURCES[@]}" | sort -z |
        while IFS= read -r -d '' f; do
            if [ -f "$R/$f" ]; then
                printf '%s %s\n' "$(sha <"$R/$f")" "$f"
            else
                printf 'deleted %s\n' "$f"
            fi
        done | sha
}

outputs_hash() { # the sha256 of the outputs (files, or every file of a tree)
    local o f
    for o in "${OUTPUTS[@]}"; do
        if [ -d "$R/$o" ]; then
            (cd "$R/$o" && find . \( -type f -o -type l \) -print0 | sort -z) |
                while IFS= read -r -d '' f; do
                    if [ -L "$R/$o/$f" ]; then
                        printf 'link %s %s\n' "$(readlink "$R/$o/$f")" "$o/${f#./}"
                    else
                        printf '%s %s\n' "$(sha <"$R/$o/$f")" "$o/${f#./}"
                    fi
                done
        else
            printf '%s %s\n' "$(sha <"$R/$o")" "$o"
        fi
    done | sha
}

field() { sed -n "s/^$1 //p" "$2" | head -n 1; }

cmd=${1:-}
case $cmd in
parts)
    echo touchd fingerprint duo-wc nibfair sensors lpac 81voltd
    ;;
sources)
    part "${2:?usage: built-from.sh sources PART}"
    dirty=no
    [ -z "$(git -C "$R" status --porcelain -- "${SOURCES[@]}")" ] || dirty=yes
    printf 'part %s\nsources %s\ncommit %s\ndirty %s\n' "$2" "$(sources_hash)" \
        "$(git -C "$R" rev-parse HEAD)" "$dirty"
    ;;
write)
    part "${2:?usage: built-from.sh write PART RECORD}"
    rec=${3:?usage: built-from.sh write PART RECORD}
    case $rec in "part $2"$'\n'*) ;; *) echo "built-from: not a record of $2" >&2; exit 2 ;; esac
    for o in "${OUTPUTS[@]}"; do
        [ -e "$R/$o" ] || { echo "built-from: no $o to record" >&2; exit 1; }
    done
    printf '%s\noutputs %s\n' "$rec" "$(outputs_hash)" >"$R/$RECORD.new"
    mv "$R/$RECORD.new" "$R/$RECORD"
    ;;
check)
    part "${2:?usage: built-from.sh check PART}"
    for o in "${OUTPUTS[@]}"; do
        [ -e "$R/$o" ] || { echo "built-from: no $o (build it: $BUILD)" >&2; exit 1; }
    done
    [ -f "$R/$RECORD" ] ||
        { echo "built-from: $2: no record of what it was built from (build it again: $BUILD)" >&2; exit 1; }
    if [ "$(field outputs "$R/$RECORD")" != "$(outputs_hash)" ]; then
        echo "built-from: $2: the output is not the build its record names (changed or copied over" \
            "since; build it again: $BUILD)" >&2
        exit 1
    fi
    if [ "$(field sources "$R/$RECORD")" != "$(sources_hash)" ]; then
        echo "built-from: $2: built from other sources than this tree's (commit" \
            "$(field commit "$R/$RECORD" | cut -c1-9); build it again: $BUILD)" >&2
        exit 1
    fi
    if [ "${OPENDUO_RELEASE:-}" = 1 ] && [ "$(field dirty "$R/$RECORD")" != no ]; then
        echo "built-from: $2: built from uncommitted sources (a release: build it again from" \
            "the commit: $BUILD)" >&2
        exit 1
    fi
    ;;
*)
    sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//' >&2
    exit 2
    ;;
esac
