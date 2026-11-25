#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
output=${1:-target/vpn/vpn-controller}
compiler=${AILANGC:-target/native/ailangc}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$(dirname "$output")"
cat native/files.ail native/sockets.ail native/netlink.ail native/rtnetlink.ail native/wireguard.ail \
    examples/vpn/control-protocol.ail examples/vpn/controller.ail > "$work/controller.ail"
"$compiler" "$work/controller.ail" -o "$output"
