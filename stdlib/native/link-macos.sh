#!/bin/sh
set -eu
if [ "$#" -ne 2 ]; then
    printf '%s\n' 'usage: sh native/link-macos.sh INPUT.o OUTPUT' >&2
    exit 2
fi
object=$1
output=$2
native=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
if [ -n "${DARWIN_ZIG:-}" ]; then
    set -- "$DARWIN_ZIG" cc -target aarch64-macos.11.0
else
    if [ "$(uname -s)" = Darwin ]; then
        sdk=${SDKROOT:-$(xcrun --sdk macosx --show-sdk-path)}
        compiler=${DARWIN_CC:-$(xcrun --sdk macosx --find clang)}
    else
        sdk=${SDKROOT:?set SDKROOT to a macOS SDK or DARWIN_ZIG to a Zig executable}
        compiler=${DARWIN_CC:-clang}
    fi
    if [ ! -f "$sdk/usr/lib/libSystem.tbd" ]; then
        printf 'macOS SDK is missing usr/lib/libSystem.tbd in %s\n' "$sdk" >&2
        exit 2
    fi
    set -- "$compiler" --target=arm64-apple-macos11 -isysroot "$sdk" -Wl,-adhoc_codesign
    if [ -n "${DARWIN_LINKER:-}" ]; then set -- "$@" "--ld-path=$DARWIN_LINKER"; fi
fi
if [ -d "$output" ]; then
    printf 'output names a directory: %s\n' "$output" >&2
    exit 2
fi
stage=$(mktemp -d "$(dirname "$output")/.ailang-macos.XXXXXX")
trap 'rm -f -- "$stage/program"; rmdir -- "$stage"' EXIT
# The linker debug map would embed the random staging paths in every image.
"$@" -std=c11 -O2 -g0 -Wall -Wextra -Werror -Wl,-S "$object" "$native/darwin-arm64.c" -o "$stage/program"
mv -- "$stage/program" "$output"
