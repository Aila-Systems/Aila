#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path examples/ed25519/ailang.toml --target-dir "$work/build"
    "$work/build/$profile/ed25519" > "$work/actual"
    grep -Eq '^OpenSSL 3\.' "$work/actual"
    grep -Fxq Ed25519 "$work/actual"
    grep -Fxq 'RFC 8032 vectors and tamper checks passed' "$work/actual"
    cat "$work/actual"
done
