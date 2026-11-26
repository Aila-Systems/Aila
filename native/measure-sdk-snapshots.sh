#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=${AILANGC:-target/native/ailangc}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

cat > "$work/measure.ail" <<'AILANG'
import { Arguments } from "std/cli";
import { StringBuilder } from "std/string";
import { I64Lookup, StringI64Map } from "std/string-map";

function retain(view data: StringI64Map, depth: i64) -> i64 {
    if (depth === 0) { return 0; }
    const snapshot = data.snapshot();
    const total = retain(view data, depth - 1);
    return total + snapshot.length();
}

function release(view data: StringI64Map, count: i64) -> i64 {
    let total = 0;
    let index = 0;
    while (index < count) {
        const snapshot = data.snapshot();
        total = total + snapshot.length();
        index = index + 1;
    }
    return total;
}

const keys = 1024;
const copies = 128;
const data = new StringI64Map(keys, keys * 8);
(use data).reserve(keys);
let index = 0;
while (index < keys) {
    const builder = new StringBuilder(8);
    (use builder).appendI64(index);
    const key = (give builder).finish();
    const previous: I64Lookup = (use data).put(view key, index);
    index = index + 1;
}
const arguments = new Arguments();
const mode = arguments.get(1);
if (!mode.present()) { fail(); }
let count = 0;
if (mode.bytes() === Bytes("retain")) { count = retain(view data, copies); }
else if (mode.bytes() === Bytes("release")) { count = release(view data, copies); }
else { fail(); }
if (count !== keys * copies) { fail(); }
AILANG

"$compiler" --safe "$work/measure.ail" -o "$work/measure"
printf 'mode\tkeys\tsnapshots\tpeak_rss_kib\telapsed_seconds\n'
for mode in release retain; do
    format=$(printf '%s\t1024\t128\t%%M\t%%e' "$mode")
    /usr/bin/time -f "$format" -o "$work/$mode" "$work/measure" "$mode"
    cat "$work/$mode"
done
