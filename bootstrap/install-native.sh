#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
destination=${1:-target/native/ailangc}
directory=$(dirname "$destination")
mkdir -p "$directory"
work=$(mktemp -d "$directory/.ailangc-install.XXXXXX")
trap 'rm -rf -- "$work"' EXIT

if [ "$#" -ge 2 ]; then
    sh bootstrap/build.sh "$work" "$2" > "$work/build.log"
elif [ -x "$destination" ]; then
    if ! sh bootstrap/build.sh "$work" "$destination" > "$work/build.log" 2> "$work/build.error"; then
        printf '%s\n' 'Installed compiler could not rebuild the current sources. Retrying with the repository seed.' >&2
        sh bootstrap/build.sh "$work" > "$work/build.log"
    fi
else
    sh bootstrap/build.sh "$work" > "$work/build.log"
fi
candidate=$work/stage3/ailangc
"$candidate" examples/script/hello.ail -o "$work/hello"
"$candidate" tools/build/src/main.ail -o "$work/bootstrap-build"
AILANGC="$candidate" AILANGBUILD="$work/bootstrap-build" native/ailang build \
    --manifest-path tools/build/ailang.toml --target-dir "$work/builder"
builder=$work/builder/debug/ailang-build
AILANGC="$candidate" AILANGBUILD="$builder" native/ailang build \
    --manifest-path tools/format/ailang.toml --target-dir "$work/formatter"
formatter=$work/formatter/debug/ailang-fmt
"$work/hello" > "$work/hello.actual"
printf 'Привет, AILang!\n' > "$work/hello.expected"
cmp "$work/hello.expected" "$work/hello.actual"
for image in "$candidate" "$builder" "$formatter"; do
    readelf -lW "$image" > "$work/headers"
    readelf -dW "$image" > "$work/dynamic"
    if grep -q INTERP "$work/headers" || grep -q NEEDED "$work/dynamic"; then
        printf '%s requires a dynamic interpreter or library.\n' "$image" >&2
        exit 1
    fi
done

bundle=$work/bundle
mkdir "$bundle"
cp -R stdlib "$bundle/stdlib"
mv -T -- "$candidate" "$bundle/ailangc"
mv -T -- "$builder" "$bundle/ailang-build"
mv -T -- "$formatter" "$bundle/ailang-fmt"
# Validate that the compiler finds and imports the SDK in its final layout.
"$bundle/ailangc" --require-target sdk --target native > "$work/target"
"$bundle/ailangc" --check --package --manifest-path tools/build/ailang.toml

sh bootstrap/publish-native.sh "$destination" "$work" "$bundle"
