#!/bin/sh
set -eu
if [ "$#" -lt 3 ]; then
    printf 'usage: %s <sqlite|postgres|mysql> <schema|sql|orm> <debug|release> <connection arguments...>\n' "$0" >&2
    exit 2
fi
driver=$1
action=$2
profile=$3
shift 3
case "$action" in
    schema|sql|orm) ;;
    *) printf 'unknown command: %s\n' "$action" >&2; exit 2 ;;
esac
case "$profile" in
    debug) flag= ;;
    release) flag=--release ;;
    *) printf 'unknown build profile: %s\n' "$profile" >&2; exit 2 ;;
esac
case "$driver" in
    sqlite) connections=1 ;;
    postgres|mysql) connections=6 ;;
    *) printf 'unknown SQL driver: %s\n' "$driver" >&2; exit 2 ;;
esac
if [ "$#" -ne "$connections" ]; then
    printf 'expected %s connection arguments for %s\n' "$connections" "$driver" >&2
    exit 2
fi
cd "$(dirname "$0")/../.."
mkdir -p target
work=$(mktemp -d "$PWD/target/db-demo.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
library="$work/libaila-$driver.so"
if [ "$driver" = sqlite ]; then
    sh stdlib/native/build-ffi.sh packages/db-sqlite/native/sqlite.c "$library" c
else
    sh "packages/db-$driver/build-native.sh" "$library"
fi
entry="examples/database/src/$action.aila"
dependency=
if [ "$action" = orm ]; then dependency=orm; fi
sh packages/db-native/contract/stage.sh "$driver" "$library" "$work" "$entry" "$dependency" "demo-$action"
cp examples/database/src/session.aila "$work/src/"
if [ "$action" = orm ]; then cp examples/database/src/entities.aila "$work/src/"; fi
native/aila build ${flag:+"$flag"} --manifest-path "$work/aila.toml" --target-dir "$work/build"
binary="$work/build/$profile/demo-$action"
if [ "$action" != schema ]; then
    "$binary" "$@"
    exit
fi
python3 -B examples/database/apply-schema.py "$driver" "$binary" "$@"
