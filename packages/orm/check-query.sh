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
work=$(mktemp -d "$PWD/target/db-orm-query.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
library="$work/libaila-$driver.so"
case "$driver" in
    sqlite) sh stdlib/native/build-ffi.sh packages/db-sqlite/native/sqlite.c "$library" c ;;
    postgres|mysql) sh "packages/db-$driver/build-native.sh" "$library" ;;
    *) printf 'unknown SQL driver: %s\n' "$driver" >&2; exit 2 ;;
esac
sh packages/db-native/contract/stage.sh "$driver" "$library" "$work" packages/orm/fixtures/query-page.aila orm
for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/aila build ${flag:+"$flag"} --manifest-path "$work/aila.toml" --target-dir "$work/build"
    "$work/build/$profile/db-contract" "$@"
done
