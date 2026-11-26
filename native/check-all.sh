#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
case $#:${1:-} in
    0:|1:--require-live) ;;
    *) printf '%s\n' 'usage: sh native/check-all.sh [--require-live]' >&2; exit 2 ;;
esac

sh bootstrap/install-native.sh target/native/ailangc bootstrap/seed/ailangc-linux-x86_64
export AILANGC="$PWD/target/native/ailangc" AILANGBUILD="$PWD/target/native/ailang-build"
native/ailang fmt --check --workspace
native/ailang build --workspace
native/ailang build --workspace --release
native/ailang test --workspace
native/ailang test --workspace --release
sh native/check-format.sh
sh native/check.sh "$AILANGC"
sh native/check-netlink.sh "$AILANGC"
sh native/check-ffi.sh
sh native/check-properties.sh "$AILANGC"
sh native/check-examples.sh "$@"
