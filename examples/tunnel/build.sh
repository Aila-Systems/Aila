#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
output=${1:-target/tunnel/ail-tunnel}
compiler=${AILANGC:-target/native/ailangc}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$(dirname "$output")"
cat native/files.ail native/sockets.ail native/tun.ail examples/tunnel/protocol.ail \
    examples/tunnel/tunnel.ail > "$work/tunnel.ail"
"$compiler" "$work/tunnel.ail" -o "$output"
