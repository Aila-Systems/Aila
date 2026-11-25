#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
output=${1:-target/http/http-probe}
compiler=${AILANGC:-target/native/ailangc}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$(dirname "$output")"
cat native/files.ail native/sockets.ail examples/http/http.ail examples/http/probe.ail > "$work/probe.ail"
"$compiler" "$work/probe.ail" -o "$output"
