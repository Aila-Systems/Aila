#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
seed=${1:-target/native/ailangc}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

cp "$seed" "$work/ailangc"
cat native/files.ail native/sockets.ail native/netlink.ail tests/native/netlink.ail > "$work/netlink.ail"
bwrap --unshare-all --die-with-parent --clearenv --bind "$work" / --chdir / \
    /ailangc /netlink.ail -o /netlink

unshare --user --map-root-user --net sh -c '
    set -eu
    index=1
    while [ "$index" -le 12 ]; do
        ip link add "probe$index" type veth peer name "peer$index"
        index=$((index + 1))
    done
    exec bwrap --unshare-pid --unshare-ipc --die-with-parent --clearenv --bind "$1" / --chdir / /netlink
' sh "$work" > "$work/actual"
printf 'netlink ok\n' > "$work/expected"
cmp "$work/actual" "$work/expected"
printf '%s\n' 'Native Netlink family lookup, kernel errors and multipart dump verified.'
