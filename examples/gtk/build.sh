#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
native/aila build --manifest-path examples/gtk/aila.toml
program=$(realpath examples/gtk/target/debug/window)
output=${1:-target/gtk/window}
if [ "$program" -ef "$output" ]; then exit 0; fi
name=$(basename -- "$output")
if [ -d "$output" ] || [ "$output" -ef examples/gtk/src/main.aila ] ||
    [ "$name" = libaila-ffi.so ] || [ "$name" = libaila-gtk.so ]; then
    printf '%s\n' 'Choose a separate output file for the GTK executable.' >&2
    exit 2
fi
directory=$(dirname -- "$output")
mkdir -p -- "$directory"
for library in libaila-ffi.so libaila-gtk.so; do
    source=$(dirname -- "$program")/$library
    if [ ! "$source" -ef "$directory/$library" ]; then
        install -m 0644 -T -- "$source" "$directory/$library"
    fi
done
install -m 0755 -T -- "$program" "$output"
