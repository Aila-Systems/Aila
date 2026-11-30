#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=${1:-target/native/ailac}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

"$compiler" --manifest-path compiler/aila.toml compiler/tests/core-flow.aila -o "$work/flow"
"$work/flow" > "$work/actual"
printf 'Core flow ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

for invalid in target handler return endtry; do
    status=0
    "$work/flow" "$invalid" > "$work/actual" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/actual" ]
    grep -Fxq 'invalid lowered Core control flow' "$work/error"
    grep -Eq '^Core graph instruction [0-9]+: .+' "$work/error"
done

for invalid in operand metadata unknown; do
    status=0
    "$work/flow" "$invalid" > "$work/actual" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/actual" ]
    case "$invalid" in
        operand) reason='invalid operands' ;;
        metadata) reason='invalid ownership metadata' ;;
        unknown) reason='unknown opcode' ;;
    esac
    grep -Fxq "lowered Core instruction 3: $reason" "$work/error"
done

"$compiler" --manifest-path compiler/aila.toml compiler/tests/core-flow-simplify.aila -o "$work/simplify"
"$work/simplify" > "$work/actual"
printf 'Core simplification ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --manifest-path compiler/aila.toml compiler/tests/core-liveness.aila -o "$work/liveness"
"$work/liveness" > "$work/actual"
printf 'Core liveness ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --manifest-path compiler/aila.toml compiler/tests/core-unsigned-ranges.aila -o "$work/unsigned-ranges"
"$work/unsigned-ranges" > "$work/actual"
printf 'Core unsigned ranges ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --manifest-path compiler/aila.toml compiler/tests/core-remainder-loops.aila -o "$work/core-remainder-loops"
"$work/core-remainder-loops" > "$work/actual"
printf 'Core remainder loops ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --release tests/native/release-flow.aila -o "$work/release-flow"
"$work/release-flow" > "$work/actual"
printf 'ABC\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --release tests/native/release-update-loops.aila -o "$work/update-loops"
"$work/update-loops" > "$work/actual"
printf 'vector updates ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --release tests/native/unsigned.aila -o "$work/unsigned"
"$work/unsigned" > "$work/actual"
printf 'unsigned ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --release tests/native/release-scalar-result.aila -o "$work/scalar-result"
"$work/scalar-result" > "$work/actual"
printf 'scalar results ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --release tests/native/release-scalar-records.aila -o "$work/scalar-records"
"$work/scalar-records" > "$work/actual"
printf 'scalar records ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --release tests/native/release-remainder-loops.aila -o "$work/remainder-loops"
"$work/remainder-loops" > "$work/actual"
printf 'remainder loops ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --release tests/native/release-borrowed-slices.aila -o "$work/borrowed-slices"
"$work/borrowed-slices" > "$work/actual"
printf 'borrowed slices ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --release tests/native/release-append-loops.aila -o "$work/append-loops"
"$work/append-loops" > "$work/actual"
printf 'append loops ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --release tests/native/release-take-inline.aila -o "$work/take-inline"
"$work/take-inline" > "$work/actual"
printf 'take inlining ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --release tests/native/release-arena-loops.aila -o "$work/arena-loops"
"$work/arena-loops" > "$work/actual"
printf 'arena loops ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --release tests/native/release-arena-stack.aila -o "$work/arena-stack"
"$work/arena-stack" > "$work/actual"
printf 'SSSSSESESEEEEEEE\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

cat > "$work/arena-output.aila" <<'AIL'
import { byteAt } from "std/bytes";
const bytes = Bytes("AB");
let index = 0;
while (index < 8194) {
    write(byteAt(bytes, index % 2));
    index = index + 1;
}
AIL
"$compiler" --release "$work/arena-output.aila" -o "$work/arena-output"
"$work/arena-output" > "$work/actual"
LC_ALL=C awk 'BEGIN { for (i = 0; i < 4097; i++) printf "AB" }' > "$work/expected"
cmp "$work/expected" "$work/actual"
printf '%s\n' 'Core blocks, handler edges, constant folding, slot liveness and native release effects verified.'
