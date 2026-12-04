#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
root=$PWD
mkdir -p target
work=$(mktemp -d "$root/target/db-sqlite-check.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/src" "$work/tests" "$work/native"
cp packages/db-sqlite/fixtures/session.aila "$work/src/main.aila"
cp packages/db-sqlite/fixtures/session.aila "$work/tests/"
library="$work/native/libaila-sqlite.so"
sh stdlib/native/build-ffi.sh packages/db-sqlite/native/sqlite.c "$library" c
PYTHONPATH="$root/packages/db-native/contract" python3 -B packages/db-sqlite/fixtures/native.py "$library" "$work/check.sqlite"
cat > "$work/aila.toml" <<'TOML'
[package]
name = "db-sqlite-check"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes"]

[dependencies]
db = { path = "../../packages/db" }
db_native = { path = "../../packages/db-native" }
db_sqlite = { path = "../../packages/db-sqlite" }

[ffi]
bridge = "toolchain"

[ffi.adapters]
sqlite = "native/libaila-sqlite.so"
TOML

for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    "$root/native/aila" test ${flag:+"$flag"} --manifest-path "$work/aila.toml" --target-dir "$work/build"
done

sh packages/db-native/contract/check.sh sqlite "$library"
