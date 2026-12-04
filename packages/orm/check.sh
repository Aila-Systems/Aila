#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
mkdir -p target
work=$(mktemp -d "$PWD/target/db-orm-check.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT

library="$work/libaila-sqlite.so"
sh stdlib/native/build-ffi.sh packages/db-sqlite/native/sqlite.c "$library" c
sh packages/db-native/contract/stage.sh sqlite "$library" "$work" packages/orm/fixtures/sqlite-mapping.aila orm
mkdir "$work/fixtures"
cp packages/orm/fixtures/customer.aila "$work/fixtures/"
printf '%s\n' 'export { EntityMapper, EntitySchema, MappingError } from "orm";' > "$work/src/lib.aila"

for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/aila test ${flag:+"$flag"} --manifest-path packages/orm/aila.toml
    native/aila build ${flag:+"$flag"} --manifest-path "$work/aila.toml" --target-dir "$work/build"
    "$work/build/$profile/db-contract"
done
