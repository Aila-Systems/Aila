#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
root=$PWD
mkdir -p target
work=$(mktemp -d "$root/target/db-native-check.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/src" "$work/tests" "$work/native"
cp packages/db-native/fixtures/scopes.aila packages/db-native/fixtures/transport.aila packages/db-native/fixtures/wire.aila "$work/tests/"
cp packages/db-native/fixtures/transport.aila "$work/src/main.aila"
cp packages/db-native/fixtures/mock.c packages/db-native/fixtures/scopes.c "$work/native/"
cat > "$work/aila.toml" <<'TOML'
[package]
name = "db-native-transport-check"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes"]

[dependencies]
db = { path = "../../packages/db" }
db_native = { path = "../../packages/db-native" }

[ffi]
bridge = "toolchain"

[ffi.adapters]
mock = { source = "native/mock.c", library = "libaila-db-mock.so" }
scopes = { source = "native/scopes.c", library = "libaila-db-scopes.so" }
TOML

for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    "$root/native/aila" test ${flag:+"$flag"} --manifest-path "$work/aila.toml" --target-dir "$work/build"
done
