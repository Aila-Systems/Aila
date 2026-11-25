#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
output=${1:-target/http/http-probe}
compiler=${AILANGC:-target/native/ailangc}
mkdir -p "$(dirname "$output")"
"$compiler" --manifest-path examples/http/ailang.toml -o "$output"
