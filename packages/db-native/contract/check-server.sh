#!/bin/sh
set -eu
if [ "$#" -ne 7 ]; then
    printf 'usage: %s <postgres|mysql> <host> <port> <database> <user> <password file> <CA file>\n' "$0" >&2
    exit 2
fi
driver=$1
shift
cd "$(dirname "$0")/../../.."
case "$driver" in
    postgres)
        mkdir -p target
        work=$(mktemp -d "$PWD/target/db-postgres-ci.XXXXXXXX")
        trap 'rm -rf -- "$work"' EXIT
        library="$work/libaila-postgres.so"
        sh packages/db-postgres/build-native.sh "$library"
        sh packages/db-native/contract/check.sh postgres "$library" "$@"
        ;;
    mysql)
        sh packages/db-mysql/check.sh "$@"
        ;;
    *) printf 'unknown server driver: %s\n' "$driver" >&2; exit 2 ;;
esac
sh packages/orm/check-driver.sh "$driver" "$@"
