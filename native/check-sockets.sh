#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
seed=${1:-target/native/ailangc}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

cp "$seed" "$work/ailangc"
cat native/files.ail native/sockets.ail tests/native/sockets.ail > "$work/sockets.ail"
bwrap --unshare-all --die-with-parent --clearenv --bind "$work" / --chdir / \
    /ailangc /sockets.ail -o /sockets

unshare --user --map-root-user --net sh -c '
    set -eu
    ip link set lo up
    exec bwrap --unshare-pid --unshare-ipc --die-with-parent --clearenv --bind "$1" / --chdir / /sockets
' sh "$work" > "$work/actual"
printf 'sockets ok\n' > "$work/expected"
cmp "$work/actual" "$work/expected"
printf '%s\n' 'Native TCP, UDP, Unix sockets and monotonic poll verified.'
