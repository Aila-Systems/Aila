#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
output=${1:-target/tunnel/ail-tunnel}
native/ailang build --manifest-path examples/tunnel/ailang.toml
artifact=examples/tunnel/target/debug/ail-tunnel
mkdir -p "$(dirname "$output")"
if [ ! "$artifact" -ef "$output" ]; then install -m 0755 -- "$artifact" "$output"; fi
