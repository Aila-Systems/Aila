#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
output=${1:-target/http/http-probe}
native/ailang build --manifest-path examples/http/ailang.toml
artifact=examples/http/target/debug/http-probe
mkdir -p "$(dirname "$output")"
if [ ! "$artifact" -ef "$output" ]; then install -m 0755 -- "$artifact" "$output"; fi
