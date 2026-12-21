# shellcheck shell=bash
# The files kept in the development repository (scripts/lib/withheld.list):
# never exported, never in a package or an image. Sourced, with R = the
# repository's root.

withheld_paths() { # the list's paths, one a line
    sed -e 's/[[:space:]]*#.*$//' -e '/^[[:space:]]*$/d' "$R/scripts/lib/withheld.list"
}

drop_withheld() { # REL DEST: DEST is a copy of the repository's directory REL; its withheld files go
    local p
    withheld_paths | while IFS= read -r p; do
        case $p in "$1"/*) rm -rf "${2:?}/${p#"$1"/}" ;; esac
    done
}
