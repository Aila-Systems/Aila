#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path examples/schema-evolution/ailang.toml --target-dir "$work/build"
    python3 examples/schema-evolution/check.py "$work/build/$profile/schema-evolution"
done
