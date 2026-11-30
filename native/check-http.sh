#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
seed=${1:-target/native/ailac}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cp "$seed" "$work/ailac"
cp -R stdlib "$work/stdlib"
"$work/ailac" tests/native/http-contexts.aila -o "$work/http-contexts"
timeout 10 unshare --user --map-root-user --net sh -c '
    set -eu
    ip link set lo up
    exec "$1"
' sh "$work/http-contexts" > "$work/actual"
printf 'http contexts ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"
printf '%s\n' 'Two HTTP server workspaces verified over TCP in separate Aila threads.'
