#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
repository=$(CDPATH= cd -- "$root/.." && pwd)
reference=${AILA_REFERENCE_ROOT:-"$repository"}
profile=${1:-debug}
case "$profile" in
    debug|release) ;;
    *) printf '%s\n' 'usage: sh bootstrap/build.sh [debug|release]' >&2; exit 2 ;;
esac
if [ "$#" -gt 1 ]; then
    printf '%s\n' 'usage: sh bootstrap/build.sh [debug|release]' >&2
    exit 2
fi

destination=$repository/target/ailac-rewrite/$profile
mkdir -p "$destination"
work=$(mktemp -d "$destination/.build.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
trap 'exit 1' HUP INT TERM

compiler=${AILA_BOOTSTRAP:-}
if [ -z "$compiler" ]; then
    (cd -- "$reference" && sha256sum --check bootstrap/seed/SHA256SUMS) >&2
    install -m 0755 "$reference/bootstrap/seed/ailac-linux-x86_64" "$work/seed"
    ln -s "$(CDPATH= cd -- "$reference/stdlib" && pwd)" "$work/stdlib"
    compiler=$work/seed
fi
if [ ! -x "$compiler" ]; then
    printf 'Bootstrap compiler is not executable: %s\n' "$compiler" >&2
    exit 2
fi

set -- --package --manifest-path "$root/aila.toml" -o "$work/ailac"
if [ "$profile" = release ]; then set -- "$@" --release; fi
"$compiler" "$@"
if [ ! -e "$destination/stdlib" ] && [ ! -L "$destination/stdlib" ]; then
    ln -s "$repository/stdlib" "$destination/stdlib"
fi
mv -f -- "$work/ailac" "$destination/ailac"
printf '%s\n' "$destination/ailac"
