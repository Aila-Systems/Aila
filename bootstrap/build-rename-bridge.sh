#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
output=$(realpath -m "${1:?usage: sh bootstrap/build-rename-bridge.sh OUTPUT PREDECESSOR}")
predecessor=$(realpath "${2:?missing predecessor}")
mkdir -p "$(dirname "$output")"
work=$(mktemp -d "$(dirname "$output")/.aila-rename.XXXXXX")
trap 'rm -rf -- "$work"' EXIT

# The predecessor resolves units using its original names. Only the staged
# imports and paths use that spelling. The compiled code uses the new names.
mkdir -p "$work/compiler" "$work/stdlib" "$work/tools/rule-text"
for package in compiler stdlib tools/rule-text; do
    cp -R "$package/src" "$work/$package/"
    cp "$package/aila.toml" "$work/$package/ailang.toml"
done
find "$work/compiler/src" "$work/stdlib/src" "$work/tools/rule-text/src" \
    -type f -name '*.aila' -exec sh -c '
        set -eu
        for file do
            sed -E '\''s@(from "\.\.?/[^"]*)\.aila"@\1.ail"@g'\'' "$file" > "${file%a}"
            rm -- "$file"
        done
    ' sh {} +
cp -p "$predecessor" "$work/predecessor"
"$work/predecessor" --package --manifest-path "$work/compiler/ailang.toml" -o "$work/ailac"
mv -fT -- "$work/ailac" "$output"
