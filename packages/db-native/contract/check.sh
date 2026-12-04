#!/bin/sh
set -eu
if [ "$#" -lt 2 ]; then
    printf 'usage: %s <driver> <compiled adapter> [application arguments...]\n' "$0" >&2
    exit 2
fi
driver=$1
library=$(realpath -e -- "$2")
shift 2
cd "$(dirname "$0")/../../.."
root=$PWD
mkdir -p target
work=$(mktemp -d "$root/target/db-contract.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
sh packages/db-native/contract/stage.sh "$driver" "$library" "$work" packages/db-native/contract/main.aila

for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    "$root/native/aila" build ${flag:+"$flag"} --manifest-path "$work/aila.toml" --target-dir "$work/build"
    "$work/build/$profile/db-contract" "$@"
done
