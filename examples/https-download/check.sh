#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path examples/https-download/ailang.toml --target-dir "$work/build"
    python3 examples/https-download/check.py "$work/build/$profile/https-download" "$work/$profile"
done
