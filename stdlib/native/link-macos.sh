#!/bin/sh
set -eu
native=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
. "$native/macos-toolchain.sh"
if [ "$#" -eq 1 ] && [ "$1" = --probe ]; then
    macos_compile c --probe >/dev/null 2>&1
    exit
fi
case "$#:${3:-}" in
    2:|3:--ffi) ;;
    *) printf '%s\n' 'usage: sh native/link-macos.sh INPUT.o OUTPUT [--ffi]' >&2; exit 2 ;;
esac
object=$1
output=$2
ffi=${3:-}
if [ -d "$output" ]; then
    printf 'output names a directory: %s\n' "$output" >&2
    exit 2
fi
stage=$(mktemp -d "$(dirname "$output")/.aila-macos.XXXXXX")
trap 'rm -f -- "$stage/program"; rmdir -- "$stage"' EXIT
set --
if [ "$ffi" = --ffi ]; then set -- -DAILA_DARWIN_FFI; fi
# The linker debug map would embed the random staging paths in every image.
macos_compile c "$@" -std=c11 -O2 -g0 -Wall -Wextra -Werror -Wl,-S \
    "$object" "$native/darwin-arm64.c" "$native/darwin-sockets.c" "$native/darwin-tasks.c" -o "$stage/program"
mv -- "$stage/program" "$output"
