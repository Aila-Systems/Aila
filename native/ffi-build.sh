#!/bin/sh
set -eu
project=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
compiler=${AILANGC:-$project/target/native/ailangc}

if [ "$#" -ne 2 ]; then
    printf '%s\n' 'usage: ffi-build.sh source.ail program' >&2
    exit 2
fi
if [ "$1" -ef "$2" ] || [ -d "$2" ] || [ "$(basename -- "$2")" = libailang-ffi.so ]; then
    printf '%s\n' 'Choose a separate output file for the FFI executable.' >&2
    exit 2
fi

directory=$(dirname -- "$2")
if [ "$1" -ef "$directory/libailang-ffi.so" ]; then
    printf '%s\n' 'The input file overlaps the companion library.' >&2
    exit 2
fi
mkdir -p -- "$directory"
work=$(mktemp -d "$directory/.ailang-ffi.XXXXXX")
trap 'rm -rf -- "$work"' EXIT
"$compiler" "$1" -o "$work/program" --ffi --ffi-prelude

sh "$project/stdlib/native/build-ffi.sh" "$project/stdlib/native/ffi.c" "$work/libailang-ffi.so"
mv -fT -- "$work/libailang-ffi.so" "$directory/libailang-ffi.so"
mv -fT -- "$work/program" "$2"
