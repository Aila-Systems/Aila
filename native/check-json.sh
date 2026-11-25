#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
seed=${1:-target/native/ailangc}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cp "$seed" "$work/ailangc"
cp -R stdlib "$work/stdlib"
cp tests/native/json.ail "$work/check.ail"

isolated() {
    bwrap --unshare-all --die-with-parent --clearenv --bind "$work" / --chdir / "$@"
}
isolated /ailangc /check.ail -o /check
timeout 10 bwrap --unshare-all --die-with-parent --clearenv --bind "$work" / --chdir / /check > "$work/actual"
printf 'json and text ok\n' > "$work/expected"
cmp "$work/actual" "$work/expected"
printf '%s\n' 'JSON parsing, encoding, UTF-8, numeric boundaries, clocks and random bytes verified.'
