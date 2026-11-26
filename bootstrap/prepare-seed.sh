#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
seed=$(realpath "${1:?usage: sh bootstrap/prepare-seed.sh SEED DIRECTORY}")
out=$(realpath -m "${2:?usage: sh bootstrap/prepare-seed.sh SEED DIRECTORY}")
fingerprint=$(sha256sum "$seed" | cut -d ' ' -f 1)
legacy=$(cat bootstrap/transition/SEED_SHA256)
before_sdk=$(cat bootstrap/sdk-transition/SEED_SHA256)
if [ "$fingerprint" = "$legacy" ]; then
    sh bootstrap/build-transition.sh "$out/transition/ailangc" "$seed" >&2
    sh bootstrap/build-transition.sh "$out/sdk-transition/ailangc" '' bootstrap/sdk-transition >&2
    seed=$out/sdk-transition/ailangc
elif [ "$fingerprint" = "$before_sdk" ]; then
    sh bootstrap/build-transition.sh "$out/sdk-transition/ailangc" "$seed" bootstrap/sdk-transition >&2
    seed=$out/sdk-transition/ailangc
fi
printf '%s\n' "$seed"
