#!/bin/sh
set -eu
driver=$1
library=$(realpath -e -- "$2")
work=$(realpath -e -- "$3")
entry=$(realpath -e -- "$4")
package=${6:-db-contract}
orm_dependency=
if [ "${5:-}" = orm ]; then orm_dependency='orm = { path = "../../packages/orm" }'; fi
cd "$(dirname "$0")/../../.."
case "$driver" in
    sqlite) adapters='"std/ffi-bytes"' ;;
    postgres|mysql) adapters='"std/ffi-bytes", "std/bytes"' ;;
    *) printf 'unknown SQL driver: %s\n' "$driver" >&2; exit 2 ;;
esac
mkdir -p "$work/src" "$work/native"
cp "$library" "$work/native/libaila-db-contract.so"
cp "$entry" "$work/src/main.aila"
cp "packages/db-$driver/fixtures/contract-driver.aila" "$work/src/driver.aila"
cat > "$work/aila.toml" <<TOML
[package]
name = "$package"
version = "0.1.0"
mode = "safe"
trusted-adapters = [$adapters]

[dependencies]
db = { path = "../../packages/db" }
db_native = { path = "../../packages/db-native" }
db_$driver = { path = "../../packages/db-$driver" }
$orm_dependency

[ffi]
bridge = "toolchain"

[ffi.adapters]
database = "native/libaila-db-contract.so"
TOML
