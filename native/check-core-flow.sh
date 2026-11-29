#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=${1:-target/native/ailangc}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

"$compiler" --manifest-path compiler/ailang.toml compiler/tests/core-flow.ail -o "$work/flow"
"$work/flow" > "$work/actual"
printf 'Core flow ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

for invalid in target handler return endtry; do
    status=0
    "$work/flow" "$invalid" > "$work/actual" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/actual" ]
    grep -Fxq 'invalid lowered Core control flow' "$work/error"
done

"$compiler" --manifest-path compiler/ailang.toml compiler/tests/core-flow-simplify.ail -o "$work/simplify"
"$work/simplify" > "$work/actual"
printf 'Core simplification ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --manifest-path compiler/ailang.toml compiler/tests/core-liveness.ail -o "$work/liveness"
"$work/liveness" > "$work/actual"
printf 'Core liveness ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --release tests/native/release-flow.ail -o "$work/release-flow"
"$work/release-flow" > "$work/actual"
printf 'ABC\n' > "$work/expected"
cmp "$work/expected" "$work/actual"
printf '%s\n' 'Core blocks, handler edges, constant folding, slot liveness and native release effects verified.'
