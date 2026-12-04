#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=${1:-target/native/ailac}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

python3 -B ailac/tests/check_core.py --contracts "$compiler"

"$compiler" --release tests/native/release-flow.aila -o "$work/release-flow"
"$work/release-flow" > "$work/actual"
printf 'ABC\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --release tests/native/release-update-loops.aila -o "$work/update-loops"
"$work/update-loops" > "$work/actual"
printf 'vector updates ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$compiler" --release tests/native/release-loop-dispatch.aila -o "$work/loop-dispatch"
"$work/loop-dispatch" > "$work/actual"
printf 'loop dispatch ok\n' > "$work/expected"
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
