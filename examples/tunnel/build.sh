#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
output=${1:-target/tunnel/ail-tunnel}
compiler=${AILANGC:-target/native/ailangc}
mkdir -p "$(dirname "$output")"
"$compiler" --manifest-path examples/tunnel/ailang.toml -o "$output"
