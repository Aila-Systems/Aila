#!/bin/sh
set -eu
if [ "$#" -ne 4 ]; then
    printf 'usage: %s <unix socket directory> <port> <dedicated test database> <user>\n' "$0" >&2
    exit 2
fi
cd "$(dirname "$0")/../.."
root=$PWD
mkdir -p target
work=$(mktemp -d "$root/target/db-postgres-check.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
library="$work/libaila-postgres.so"
sh packages/db-postgres/build-native.sh "$library"
PYTHONPATH="$root/packages/db-native/contract" python3 -B packages/db-postgres/fixtures/native.py "$library" "$@"
sh packages/db-native/contract/check.sh postgres "$library" "$@"
