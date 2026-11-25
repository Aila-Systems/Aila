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
    sh bootstrap/build.sh "$work" "$destination" > "$work/build.log"
else
    sh bootstrap/build.sh "$work" > "$work/build.log"
fi
candidate=$work/stage3/ailangc
"$candidate" examples/script/hello.ail -o "$work/hello"
"$candidate" tools/build/main.ail -o "$work/ailang-build"
"$work/hello" > "$work/hello.actual"
printf 'Привет, AILang!\n' > "$work/hello.expected"
cmp "$work/hello.expected" "$work/hello.actual"
readelf -lW "$candidate" > "$work/headers"
readelf -dW "$candidate" > "$work/dynamic"
if grep -q INTERP "$work/headers" || grep -q NEEDED "$work/dynamic"; then
    printf '%s\n' 'Candidate requires a dynamic interpreter or library.' >&2
    exit 1
fi

mv -fT -- "$candidate" "$destination"
mv -fT -- "$work/ailang-build" "$directory/ailang-build"
sha256sum "$destination"
