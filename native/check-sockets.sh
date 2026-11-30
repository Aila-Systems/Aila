#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
seed=${1:-target/native/ailac}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

cp "$seed" "$work/ailac"
cp -R stdlib "$work/stdlib"
cp tests/native/sockets.aila "$work/sockets.aila"
bwrap --unshare-all --die-with-parent --clearenv --bind "$work" / --chdir / \
    /ailac /sockets.aila -o /sockets

unshare --user --map-root-user --net sh -c '
    set -eu
    ip link set lo up
    exec bwrap --unshare-pid --unshare-ipc --die-with-parent --clearenv --bind "$1" / --chdir / /sockets
' sh "$work" > "$work/actual"
printf 'sockets ok\n' > "$work/expected"
cmp "$work/actual" "$work/expected"
printf '%s\n' 'Native TCP, UDP, Unix sockets and monotonic poll verified.'
