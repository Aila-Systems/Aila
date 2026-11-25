#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
native/ailang build --manifest-path examples/gtk/ailang.toml
program=$(realpath examples/gtk/target/debug/window)
output=${1:-target/gtk/window}
if [ "$program" -ef "$output" ]; then exit 0; fi
if [ -d "$output" ] || [ "$output" -ef examples/gtk/src/main.ail ] || [ "$(basename -- "$output")" = libailang-ffi.so ]; then
    printf '%s\n' 'Choose a separate output file for the GTK executable.' >&2
    exit 2
fi
directory=$(dirname -- "$output")
mkdir -p -- "$directory"
install -m 0644 -T -- "$(dirname -- "$program")/libailang-ffi.so" "$directory/libailang-ffi.so"
install -m 0755 -T -- "$program" "$output"
