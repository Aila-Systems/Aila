#!/bin/sh
set -eu
if [ "$#" -lt 1 ]; then
    printf 'usage: %s <sqlite|postgres|mysql> [driver arguments...]\n' "$0" >&2
    exit 2
fi
driver=$1
shift
cd "$(dirname "$0")/../.."
mkdir -p target
work=$(mktemp -d "$PWD/target/db-orm-driver.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
library="$work/libaila-$driver.so"
case "$driver" in
    sqlite) sh stdlib/native/build-ffi.sh packages/db-sqlite/native/sqlite.c "$library" c ;;
    postgres|mysql) sh "packages/db-$driver/build-native.sh" "$library" ;;
    *) printf 'unknown SQL driver: %s\n' "$driver" >&2; exit 2 ;;
esac
mkdir -p "$work/fixtures" "$work/src"
cp packages/orm/fixtures/customer.aila "$work/fixtures/"
printf '%s\n' 'export { EntityMapper, EntitySchema, MappingError } from "orm";' > "$work/src/lib.aila"

for fixture in query-page managers fetch; do
    sh packages/db-native/contract/stage.sh "$driver" "$library" "$work" "packages/orm/fixtures/$fixture.aila" orm
    for profile in debug release; do
        flag=
        if [ "$profile" = release ]; then flag=--release; fi
        native/aila build ${flag:+"$flag"} --manifest-path "$work/aila.toml" --target-dir "$work/build-$fixture"
        binary="$work/build-$fixture/$profile/db-contract"
        if [ "$driver" = sqlite ] && [ "$fixture" = managers ]; then
            "$binary" "$work/managers-$profile.sqlite"
        else
            "$binary" "$@"
        fi
    done
done
