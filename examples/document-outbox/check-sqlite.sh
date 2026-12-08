#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
root=$PWD
mkdir -p target
work=$(mktemp -d "$root/target/document-outbox.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/src" "$work/native"
cp examples/document-outbox/sqlite/*.aila "$work/src/"
sh stdlib/native/build-ffi.sh packages/db-sqlite/native/sqlite.c "$work/native/libaila-sqlite.so" c
cat > "$work/aila.toml" <<'TOML'
[package]
name = "durable-outbox"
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
    set --
    if [ "$profile" = release ]; then set -- --release; fi
    "$root/native/aila" build --manifest-path "$work/aila.toml" --target-dir "$work/build" "$@"
    python3 -B examples/document-outbox/check-sqlite.py "$work/build/$profile/durable-outbox"
done
