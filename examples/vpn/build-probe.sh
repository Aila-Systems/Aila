#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
output=${1:-target/vpn/vpn-probe}
compiler=${AILANGC:-target/native/ailangc}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$(dirname "$output")"
cat native/files.ail native/sockets.ail examples/vpn/control-protocol.ail examples/vpn/text.ail \
    examples/vpn/http.ail examples/vpn/probe.ail > "$work/probe.ail"
"$compiler" "$work/probe.ail" -o "$output"
