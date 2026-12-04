#!/bin/sh
set -eu
if [ "$#" -lt 2 ]; then
    printf 'usage: %s <driver> <compiled adapter> [application arguments...]\n' "$0" >&2
    exit 2
fi
driver=$1
case "$driver" in
    sqlite|postgres) adapters='"std/ffi-bytes"' ;;
    mysql) adapters='"std/ffi-bytes", "std/bytes"' ;;
    *) printf 'unknown SQL driver: %s\n' "$driver" >&2; exit 2 ;;
esac
library=$(realpath -e -- "$2")
shift 2
cd "$(dirname "$0")/../../.."
root=$PWD
mkdir -p target
work=$(mktemp -d "$root/target/db-contract.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/src" "$work/native"
cp "$library" "$work/native/libaila-db-contract.so"
cp packages/db-native/contract/main.aila "$work/src/main.aila"
cp "packages/db-$driver/fixtures/contract-driver.aila" "$work/src/driver.aila"
cat > "$work/aila.toml" <<TOML
[package]
name = "db-contract"
version = "0.1.0"
mode = "safe"
trusted-adapters = [$adapters]

[dependencies]
db = { path = "../../packages/db" }
db_native = { path = "../../packages/db-native" }
db_$driver = { path = "../../packages/db-$driver" }

[ffi]
bridge = "toolchain"

[ffi.adapters]
database = "native/libaila-db-contract.so"
TOML

for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    "$root/native/aila" build ${flag:+"$flag"} --manifest-path "$work/aila.toml" --target-dir "$work/build"
    "$work/build/$profile/db-contract" "$@"
done
