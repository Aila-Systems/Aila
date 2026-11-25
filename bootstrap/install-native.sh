#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
destination=${1:-target/native/ailangc}
seed=${2:-$destination}
if [ "$#" -lt 2 ] && [ ! -x "$seed" ]; then seed=target/native-bootstrap/stage3/ailangc; fi
directory=$(dirname "$destination")
mkdir -p "$directory"
work=$(mktemp -d "$directory/.ailangc-install.XXXXXX")
trap 'rm -rf -- "$work"' EXIT

cat bootstrap/lexer.ail bootstrap/frontend.ail bootstrap/aot.ail bootstrap/ailangc.ail > "$work/compiler.ail"
"$seed" "$work/compiler.ail" -o "$work/ailangc"
"$work/ailangc" "$work/compiler.ail" -o "$work/rebuilt"
"$work/rebuilt" "$work/compiler.ail" -o "$work/confirmed"
cmp "$work/rebuilt" "$work/confirmed"
"$work/confirmed" examples/script/hello.ail -o "$work/hello"
"$work/hello" > "$work/hello.actual"
printf 'Привет, AILang!\n' > "$work/hello.expected"
cmp "$work/hello.expected" "$work/hello.actual"
readelf -lW "$work/confirmed" > "$work/headers"
readelf -dW "$work/confirmed" > "$work/dynamic"
if grep -q INTERP "$work/headers" || grep -q NEEDED "$work/dynamic"; then
    printf '%s\n' 'Candidate requires a dynamic interpreter or library.' >&2
    exit 1
fi

mv -fT -- "$work/confirmed" "$destination"
sha256sum "$destination"
