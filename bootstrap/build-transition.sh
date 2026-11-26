#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
out=$(realpath -m "${1:?usage: sh bootstrap/build-transition.sh OUTPUT [LEGACY_SEED] [RECIPE]}")
recipe=${3:-bootstrap/transition}
sha256sum --check "$recipe/SHA256SUMS"
mkdir -p "$(dirname "$out")"
work=$(mktemp -d "$(dirname "$out")/.ailang-transition.XXXXXX")
trap 'rm -rf -- "$work"' EXIT
if [ -n "${2:-}" ]; then
    seed=$(realpath "$2")
else
    seed=$work/legacy-seed
    gzip -dc "$recipe/legacy-seed.gz" > "$seed"
    chmod 0755 "$seed"
fi
legacy=$(cat "$recipe/SEED_SHA256")
actual=$(sha256sum "$seed" | cut -d ' ' -f 1)
if [ "$actual" != "$legacy" ]; then
    printf '%s\n' 'The transition sources require the recorded legacy seed.' >&2
    exit 1
fi
mkdir "$work/sources"
tar -xzf "$recipe/sources.tar.gz" -C "$work/sources"
(cd "$work/sources" && sh bootstrap/build.sh "$work/build" "$seed")
expected=$(cat "$recipe/COMPILER_SHA256")
actual=$(sha256sum "$work/build/stage3/ailangc" | cut -d ' ' -f 1)
if [ "$actual" != "$expected" ]; then
    printf '%s\n' 'The rebuilt transition compiler differs from its recorded SHA-256.' >&2
    exit 1
fi
mv -fT -- "$work/build/stage3/ailangc" "$out"
sha256sum "$out"
