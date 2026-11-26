#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

# Build a test-only NSS stand-in. It waits and returns a local result code.
sh stdlib/native/build-ffi.sh examples/network-addresses/tests/slow-resolver.c "$work/slow.so" c

for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path examples/network-addresses/ailang.toml --target-dir "$work/build"
    "$work/build/$profile/network-addresses" > "$work/actual"
    grep -Eq '^glibc NSS [0-9]+\.[0-9]+' "$work/actual"
    grep -Fxq '127.0.0.1:8443' "$work/actual"
    grep -Fxq '[::1]:8443' "$work/actual"
    LD_PRELOAD="$work/slow.so" "$work/build/$profile/network-addresses" --stalled > "$work/deadline"
    grep -Fxq 'resolver deadline' "$work/deadline"
done
printf '%s\n' 'PASS network-addresses: localhost both families, bounded results and monotonic resolver timeout'
