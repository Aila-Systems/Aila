#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
destination=${1:-target/native/ailac}
directory=$(dirname "$destination")
mkdir -p "$directory"
work=$(mktemp -d "$directory/.ailac-install.XXXXXX")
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
candidate=$work/stage3/ailac
"$candidate" examples/script/hello.aila -o "$work/hello"
"$candidate" tools/build/src/main.aila -o "$work/bootstrap-build"
AILAC="$candidate" AILABUILD="$work/bootstrap-build" native/aila build \
    --manifest-path tools/build/aila.toml --target-dir "$work/builder"
builder=$work/builder/debug/aila-build
AILAC="$candidate" AILABUILD="$builder" native/aila build \
    --manifest-path tools/format/aila.toml --target-dir "$work/formatter"
formatter=$work/formatter/debug/aila-fmt
"$work/hello" > "$work/hello.actual"
printf 'Привет, Aila!\n' > "$work/hello.expected"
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
mv -T -- "$candidate" "$bundle/ailac"
mv -T -- "$builder" "$bundle/aila-build"
mv -T -- "$formatter" "$bundle/aila-fmt"
# Validate that the compiler finds and imports the SDK in its final layout.
"$bundle/ailac" --require-target sdk --target native > "$work/target"
"$bundle/ailac" --check --package --manifest-path tools/build/aila.toml

sh bootstrap/publish-native.sh "$destination" "$work" "$bundle"
