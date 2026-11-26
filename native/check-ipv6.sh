#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=$PWD
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

mkdir -p "$work/package/src"
cp tests/native/owned-ipv6.ail "$work/package/src/main.ail"
manifest=$work/package/ailang.toml
cat > "$manifest" <<'TOML'
[package]
name = "owned-ipv6"
version = "0.1.0"
mode = "safe"
TOML
status=0
"$compiler" --check --manifest-path "$manifest" 2> "$work/error" || status=$?
[ "$status" = 2 ]
grep -Fq "SAFE003 adapter must be named in [package].trusted-adapters 'std/socket'" "$work/error"
printf '%s\n' 'trusted-adapters = ["std/socket"]' >> "$manifest"
[ "$("$compiler" --adapters --manifest-path "$manifest")" = 'std/socket' ]

for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    AILANGC="$compiler" "$project/native/ailang" build ${flag:+"$flag"} --manifest-path "$manifest" 2> "$work/build"
    grep -Fxq 'Trusted adapter: std/socket' "$work/build"
    unshare --user --map-root-user --net sh -eu -c '
        ip link set lo up
        timeout 12 "$1"
    ' sh "$work/package/target/$profile/owned-ipv6" > "$work/output"
    grep -Fxq 'owned IPv6 sockets ok' "$work/output"
done
printf '%s\n' 'Owned IPv6 TCP and UDP, scoped peer metadata and the safe adapter gate passed.'
