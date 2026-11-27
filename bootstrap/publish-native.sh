#!/bin/sh
set -eu

destination=$1
work=$2
candidate=$3
directory=$(dirname -- "$destination")
name=$(basename -- "$destination")
versions=$directory/.ailang-versions
current=$directory/.ailang-current

complete_bundle() {
    [ -f "$1/ailangc" ] && [ -x "$1/ailangc" ] &&
        [ -f "$1/ailang-build" ] && [ -x "$1/ailang-build" ] &&
        [ -f "$1/ailang-fmt" ] && [ -x "$1/ailang-fmt" ] &&
        [ -f "$1/stdlib/ailang.toml" ]
}

bundle_hash() {
    tar --format=gnu --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
        -cf "$work/bundle.tar" -C "$1" . || return
    digest=$(sha256sum "$work/bundle.tar") || return
    printf '%s\n' "${digest%% *}"
}

store_bundle() {
    bundle=$1
    version=$(bundle_hash "$bundle") || return
    path=$versions/$version
    if [ -e "$path" ] || [ -L "$path" ]; then
        if [ -L "$path" ] || ! complete_bundle "$path" || [ "$(bundle_hash "$path")" != "$version" ]; then
            printf 'Installed bundle has unexpected contents: %s\n' "$path" >&2
            return 1
        fi
    else
        mv -T -- "$bundle" "$path" || return
    fi
    printf '.ailang-versions/%s\n' "$version"
}

point_current() {
    ln -s -- "$1" "$work/current-link"
    mv -fT -- "$work/current-link" "$current"
}

ensure_alias() {
    alias_path=$directory/$1
    alias_target=.ailang-current/$2
    if [ -L "$alias_path" ] && [ "$(readlink -- "$alias_path")" = "$alias_target" ]; then return; fi
    ln -s -- "$alias_target" "$work/public-link"
    mv -fT -- "$work/public-link" "$alias_path"
}

case "$name" in
    ailang-build|ailang-fmt|stdlib|.ailang-*)
        printf 'Invalid compiler installation name: %s\n' "$name" >&2
        exit 2 ;;
esac
if ! complete_bundle "$candidate"; then
    printf 'Installation candidate is incomplete: %s\n' "$candidate" >&2
    exit 2
fi

(
    flock -x 9
    for public in "$destination" "$directory/ailang-build" "$directory/ailang-fmt" "$directory/stdlib"; do
        if [ -d "$public" ] && [ ! -L "$public" ]; then
            printf 'Installation path is an existing directory: %s\n' "$public" >&2
            exit 2
        fi
    done
    mkdir -p -- "$versions"
    next=$(store_bundle "$candidate")

    if [ -L "$current" ]; then
        if ! complete_bundle "$current"; then
            printf 'Current toolchain is incomplete: %s\n' "$current" >&2
            exit 2
        fi
    elif [ -e "$current" ]; then
        printf 'Toolchain pointer is not a symbolic link: %s\n' "$current" >&2
        exit 2
    elif [ -x "$destination" ] && [ -x "$directory/ailang-build" ] &&
         [ -x "$directory/ailang-fmt" ] && [ -f "$directory/stdlib/ailang.toml" ]; then
        # Readers of the old individual paths keep the same bytes while the
        # public names are converted to aliases of a complete legacy bundle.
        legacy=$work/legacy
        mkdir -- "$legacy"
        cp -pL -- "$destination" "$legacy/ailangc"
        cp -pL -- "$directory/ailang-build" "$directory/ailang-fmt" "$legacy/"
        cp -a -- "$(realpath -e -- "$directory/stdlib")" "$legacy/stdlib"
        previous=$(store_bundle "$legacy")
        point_current "$previous"
    else
        point_current "$next"
    fi

    ensure_alias "$name" ailangc
    ensure_alias ailang-build ailang-build
    ensure_alias ailang-fmt ailang-fmt
    ensure_alias stdlib stdlib
    if [ "$(readlink -- "$current")" != "$next" ]; then point_current "$next"; fi
    sha256sum -- "$current/ailangc"
) 9>"$directory/.ailang-install.lock"
