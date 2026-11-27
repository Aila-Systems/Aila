#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/tree/sub"
touch "$work/tree/a.log" "$work/tree/b.txt" "$work/tree/sub/c.log"
ln -s .. "$work/tree/sub/back"
ln -s a.log "$work/tree/linked.log"
invalid_name=$(printf '\377.raw')
control_name=$(printf '\001.ord')
touch "$work/tree/$invalid_name" "$work/tree/$control_name" "$work/tree/A.ord"
printf '%s\n' 'a.log' 'sub/c.log' > "$work/expected"
printf '%s\n' '\xff.raw' > "$work/raw"
printf '%s\n' '\x01.ord' 'A.ord' > "$work/byte-order"

for profile in debug release; do
    record_example_profile "$profile" START
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path examples/tree-search/ailang.toml --target-dir "$work/build"
    program=$work/build/$profile/tree-search
    "$program" "$work/tree" '*.log' > "$work/actual"
    cmp "$work/expected" "$work/actual"
    "$program" "$work/tree" '*.raw' > "$work/actual"
    cmp "$work/raw" "$work/actual"
    "$program" "$work/tree" '*.ord' > "$work/actual"
    cmp "$work/byte-order" "$work/actual"
    status=0
    "$program" "$work/missing" '*.log' > "$work/actual" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/actual" ]
    grep -Fxq "directory search failed for $work/missing" "$work/error"
    record_example_profile "$profile" PASS
done
printf '%s\n' 'PASS tree-search: relative traversal, symlink cycle, raw names and byte order'
