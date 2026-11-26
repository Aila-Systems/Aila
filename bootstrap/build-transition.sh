#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
out=$(realpath -m "${1:?usage: sh bootstrap/build-transition.sh OUTPUT [LEGACY_SEED]}")
sha256sum --check bootstrap/transition/SHA256SUMS
mkdir -p "$(dirname "$out")"
work=$(mktemp -d "$(dirname "$out")/.ailang-transition.XXXXXX")
trap 'rm -rf -- "$work"' EXIT
if [ "$#" -ge 2 ]; then
    seed=$(realpath "$2")
else
    seed=$work/legacy-seed
    gzip -dc bootstrap/transition/legacy-seed.gz > "$seed"
    chmod 0755 "$seed"
fi
legacy=$(cat bootstrap/transition/SEED_SHA256)
actual=$(sha256sum "$seed" | cut -d ' ' -f 1)
if [ "$actual" != "$legacy" ]; then
    printf '%s\n' 'The transition sources require the recorded legacy seed.' >&2
    exit 1
fi
mkdir "$work/sources"
tar -xzf bootstrap/transition/sources.tar.gz -C "$work/sources"
(cd "$work/sources" && sh bootstrap/build.sh "$work/build" "$seed")
expected=$(cat bootstrap/transition/COMPILER_SHA256)
actual=$(sha256sum "$work/build/stage3/ailangc" | cut -d ' ' -f 1)
if [ "$actual" != "$expected" ]; then
    printf '%s\n' 'The rebuilt transition compiler differs from its recorded SHA-256.' >&2
    exit 1
fi
mv -fT -- "$work/build/stage3/ailangc" "$out"
sha256sum "$out"
