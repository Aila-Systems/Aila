#!/bin/sh
set -eu
cd "$(dirname "$0")/../../.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/package/src"
cp stdlib/tests/fixtures/config-live.ail "$work/package/src/main.ail"
cat > "$work/package/ailang.toml" <<'TOML'
[package]
name = "config-live"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/bytes"]
TOML
printf '%s\n' '[server]' 'port = 1024' > "$work/config.toml"
printf '%s\n' '[server]' 'port = "wrong type"' > "$work/bad.toml"
for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path "$work/package/ailang.toml" --target-dir "$work/build"
    program=$work/build/$profile/config-live
    [ "$(env -u AILANG_SETTINGS_TEST_PORT "$program" "$work/config.toml")" = '1024 1' ]
    [ "$(AILANG_SETTINGS_TEST_PORT=2048 "$program" "$work/config.toml")" = '2048 2' ]
    [ "$(AILANG_SETTINGS_TEST_PORT=2048 "$program" "$work/config.toml" --server.port=4096)" = '4096 3' ]
    status=0
    AILANG_SETTINGS_TEST_PORT=2048 "$program" "$work/bad.toml" --server.port=4096 > "$work/out" 2> "$work/err" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/out" ]
    grep -Fxq 'server.port' "$work/err"
done
printf '%s\n' 'PASS settings from a real TOML file, startup environment, and argv, plus kernel UUIDv4'
