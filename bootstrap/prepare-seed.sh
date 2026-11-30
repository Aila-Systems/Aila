#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
seed=$(realpath "${1:?usage: sh bootstrap/prepare-seed.sh SEED DIRECTORY}")
out=$(realpath -m "${2:?usage: sh bootstrap/prepare-seed.sh SEED DIRECTORY}")
fingerprint=$(sha256sum "$seed" | cut -d ' ' -f 1)
legacy=$(cat bootstrap/transition/SEED_SHA256)
before_sdk=$(cat bootstrap/sdk-transition/SEED_SHA256)
name_transition=false
if [ "$fingerprint" = "$legacy" ]; then
    sh bootstrap/build-transition.sh "$out/transition/ailangc" "$seed" >&2
    sh bootstrap/build-transition.sh "$out/sdk-transition/ailangc" '' bootstrap/sdk-transition >&2
    seed=$out/sdk-transition/ailangc
    name_transition=true
elif [ "$fingerprint" = "$before_sdk" ]; then
    sh bootstrap/build-transition.sh "$out/sdk-transition/ailangc" "$seed" bootstrap/sdk-transition >&2
    seed=$out/sdk-transition/ailangc
    name_transition=true
fi
case "$fingerprint" in
    3eadce413252b92ef4b65cf73c4e4a2bc754ecfe3f44f80cb0c6976b08c70a30|\
    36fb7688f164565340a9d62c815af4118ec16ab2f4591e492efd35aac5518d24)
        name_transition=true ;;
esac
if "$name_transition"; then
    sh bootstrap/build-rename-bridge.sh "$out/rename-bridge/ailac" "$seed" >&2
    seed=$out/rename-bridge/ailac
fi
printf '%s\n' "$seed"
