#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
output=${1:-target/vpn/vpn-admin}
compiler=${AILANGC:-target/native/ailangc}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$(dirname "$output")"
cat native/files.ail native/sockets.ail native/system.ail examples/vpn/control-protocol.ail \
    examples/vpn/text.ail examples/vpn/config.ail examples/vpn/audit.ail examples/vpn/http.ail \
    examples/vpn/json.ail examples/vpn/auth.ail examples/vpn/admin.ail > "$work/admin.ail"
"$compiler" "$work/admin.ail" -o "$output"
