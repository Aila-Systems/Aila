#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path examples/kv-store/ailang.toml --target-dir "$work/build"
    [ "$("$work/build/$profile/kv-store")" = 17 ]
done
printf '%s\n' 'PASS kv-store: shared version, conflicting writes, deletion and ordered snapshot'
