#!/bin/sh
set -eu
if [ "$#" -ne 1 ]; then
    printf 'usage: %s <postgres|mysql>\n' "$0" >&2
    exit 2
fi
driver=$1
case "$driver" in
    postgres|mysql) ;;
    *) printf 'unsupported network driver: %s\n' "$driver" >&2; exit 2 ;;
esac
cd "$(dirname "$0")/../../.."
mkdir -p target
work=$(mktemp -d "$PWD/target/db-network.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
library="$work/libaila-$driver.so"
sh "packages/db-$driver/build-native.sh" "$library"
sh packages/db-native/contract/stage.sh "$driver" "$library" "$work" packages/db-native/contract/network.aila
native/aila build --release --manifest-path "$work/aila.toml" --target-dir "$work/build"
python3 -B packages/db-native/contract/network.py "$driver" "$work/build/release/db-contract"
