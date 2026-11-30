#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
case $#:${1:-} in
    0:|1:--require-live) ;;
    *) printf '%s\n' 'usage: sh native/check-all.sh [--require-live]' >&2; exit 2 ;;
esac

sh bootstrap/install-native.sh target/native/ailac bootstrap/seed/ailac-linux-x86_64
export AILAC="$PWD/target/native/ailac" AILABUILD="$PWD/target/native/aila-build"
native/aila fmt --check --workspace
native/aila build --workspace
native/aila build --workspace --release
native/aila test --workspace
native/aila test --workspace --release
sh native/check-format.sh
python3 native/check-asm.py
python3 native/check-core-instructions.py
python3 native/check-compiler-layout.py
python3 native/check-robustness-baseline.py
python3 native/check-robustness-matrix.py
sh native/check.sh "$AILAC"
sh native/check-netlink.sh "$AILAC"
sh native/check-ffi.sh
sh native/check-properties.sh "$AILAC"
sh native/check-examples.sh "$@"
