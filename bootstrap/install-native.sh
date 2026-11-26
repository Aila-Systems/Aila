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
cp -R stdlib "$work/install-sdk"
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

sdk_sum=$(cd "$work/install-sdk" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum)
sdk_name=.stdlib-${sdk_sum%% *}
if [ ! -d "$directory/$sdk_name" ]; then
    mv -T -- "$work/install-sdk" "$directory/$sdk_name" || [ -d "$directory/$sdk_name" ]
fi
ln -s "$sdk_name" "$work/stdlib-link"
mv -fT -- "$work/stdlib-link" "$directory/stdlib"

mv -fT -- "$candidate" "$destination"
mv -fT -- "$builder" "$directory/ailang-build"
mv -fT -- "$formatter" "$directory/ailang-fmt"
sha256sum "$destination"
