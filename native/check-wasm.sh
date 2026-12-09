#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

compiler=$(realpath "${1:-${AILAC:-target/native/ailac}}")
mkdir -p target/aila-ui/wasm-check
work=$(mktemp -d "$PWD/target/aila-ui/wasm-check/run.XXXXXXXX")
wasm=wasm32-unknown-unknown

"$compiler" --targets | awk -F '\t' -v target="$wasm" '
    $1 == target && $3 == "wasm32" && $5 == "Wasm" && $8 == "32" && $9 == "4" &&
        $11 == "experimental" && $12 == "pending" && $13 == "pending" { found = 1 }
    END { exit !found }
'
"$compiler" --require-target backend --target "$wasm" > "$work/target"
printf '%s\0' "$wasm" > "$work/expected-target"
cmp "$work/target" "$work/expected-target"

cat > "$work/handler.aila" <<'AILA'
function bounded(value: i64, maximum: i64) -> i64 {
    if (value < 0) { return 0; }
    if (value > maximum) { return maximum; }
    return value;
}

export function dispatch(kind: i64, origin: i64, delta: i64, maximum: i64) -> i64 {
    if (kind === 0) { return origin; }
    return bounded(origin + delta, maximum);
}

export function sum(limit: i64) -> i64 {
    let value = 0;
    let index = 0;
    while (index < limit) {
        value = value + index;
        index = index + 1;
    }
    return value;
}

export function setCell(index: i64, value: i64) -> i64 {
    memory[index] = value;
    return memory[index];
}

export function getCell(index: i64) -> i64 { return memory[index]; }
export function signedLiteral() -> i64 { return -9223372036854775807i64; }
export function remainder(left: i64, right: i64) -> i64 { return left % right; }
AILA

cat > "$work/native.aila" <<'AILA'
import { dispatch, sum, setCell, getCell, signedLiteral, remainder } from "./handler.aila";
write(dispatch(0, 40, 100, 160));
write(dispatch(1, 40, -200, 160));
write(dispatch(1, 40, 20, 160));
write(dispatch(1, 40, 200, 160));
write(sum(12));
write(setCell(14, 223));
write(getCell(14));
if (signedLiteral() !== -9223372036854775807i64 || remainder(-13, 5) !== -3) { fail(); }
AILA

"$compiler" "$work/native.aila" -o "$work/native"
"$work/native" > "$work/native-result"
"$compiler" "$work/handler.aila" --target "$wasm" -o "$work/debug.wasm"
"$compiler" "$work/handler.aila" --target "$wasm" --release -o "$work/release.wasm"

node --input-type=module - "$work" <<'JS'
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { join } from "node:path";

const directory = process.argv[2];
const expected = await readFile(join(directory, "native-result"));
for (const profile of ["debug", "release"]) {
    const bytes = await readFile(join(directory, profile + ".wasm"));
    const { instance } = await WebAssembly.instantiate(bytes);
    const output = instance.exports;
    const result = Buffer.from([
        output.dispatch(0n, 40n, 100n, 160n),
        output.dispatch(1n, 40n, -200n, 160n),
        output.dispatch(1n, 40n, 20n, 160n),
        output.dispatch(1n, 40n, 200n, 160n),
        output.sum(12n),
        output.setCell(14n, 223n),
        output.getCell(14n),
    ].map(Number));
    assert.deepEqual(result, expected);
    assert.equal(new DataView(output.memory.buffer).getBigInt64(14 * 8, true), 223n);
    assert.throws(() => output.getCell(-1n), WebAssembly.RuntimeError);
    assert.throws(() => output.getCell(1n << 32n), WebAssembly.RuntimeError);
    assert.throws(() => output.remainder(-(1n << 63n), -1n), WebAssembly.RuntimeError);
    assert.equal(output.signedLiteral(), -9223372036854775807n);
    assert.equal(output.remainder(-13n, 5n), -3n);
    assert.equal((await WebAssembly.instantiate(bytes)).instance.exports.getCell(14n), 0n);
}
JS

printf '%s\n' 'export function unsupported() -> i64 { return read(); }' > "$work/unsupported.aila"
cp "$work/debug.wasm" "$work/unchanged.wasm"
status=0
"$compiler" source compile "$work/unsupported.aila" "$work/unchanged.wasm" --target "$wasm" --diagnostics=json \
    > "$work/diagnostic-output" 2> "$work/diagnostic" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/diagnostic-output" ]
grep -Fq '"code":"TARGET006"' "$work/diagnostic"
cmp "$work/debug.wasm" "$work/unchanged.wasm"
status=0
"$compiler" --require-target ffi --target "$wasm" --diagnostics=json > "$work/ffi-output" 2> "$work/ffi-diagnostic" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/ffi-output" ]
grep -Fq '"code":"TARGET006"' "$work/ffi-diagnostic"
printf 'Wasm and native scalar control flow, call results, memory bounds, and diagnostics verified in %s\n' "$work"
