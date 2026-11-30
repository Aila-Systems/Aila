#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

cat > "$work/main.aila" <<'AILA'
type Instant = distinct i64;
type MeasuredAt = distinct Instant;
type ReceivedAt = distinct Instant;
id VehicleId;

const measured: MeasuredAt = select(MeasuredAt(Instant(21)), MeasuredAt(Instant(17)));
const received = ReceivedAt(Instant(23));
let last = measured;
last = select(last, MeasuredAt(Instant(22)));
const latency = (received as Instant as i64) - (last as Instant as i64);
const vehicle: VehicleId = VehicleId(42);
if (latency !== 1 || (vehicle as i64) !== 42 || measured >= last) { fail(); }
if (recover(false) !== measured || recover(true) !== last) { fail(); }
write("nominal time ok\n");

function select(left: MeasuredAt, right: MeasuredAt) -> MeasuredAt {
    if (left > right) { return left; }
    else { return right; }
}

function recover(valid) -> MeasuredAt {
    try {
        if (!valid) { throw 7; }
        return MeasuredAt(Instant(22));
    } catch (code) {
        return MeasuredAt(Instant(code + 14));
    }
}
AILA
"$compiler" "$work/main.aila" -o "$work/program"
[ "$("$work/program")" = 'nominal time ok' ]

reject() {
    diagnostic=$1
    printf '%s\n' 'type MeasuredAt = distinct i64;' 'type ReceivedAt = distinct i64;' > "$work/wrong.aila"
    cat >> "$work/wrong.aila"
    status=0
    "$compiler" "$work/wrong.aila" -o "$work/rejected" > "$work/stdout" 2> "$work/stderr" || status=$?
    [ "$status" = 2 ]
    [ ! -e "$work/rejected" ]
    [ ! -s "$work/stdout" ]
    grep -Fq "$diagnostic" "$work/stderr"
}

mismatch="TYPE001 expected 'MeasuredAt', found 'ReceivedAt'"
reject "$mismatch" <<'AILA'
let latest = MeasuredAt(11);
latest = ReceivedAt(12);
AILA
reject "$mismatch" <<'AILA'
accept(ReceivedAt(12));
function accept(time: MeasuredAt) {}
AILA
reject "$mismatch" <<'AILA'
function measurement() -> MeasuredAt { return ReceivedAt(12); }
AILA
reject "$mismatch" <<'AILA'
const previous: MeasuredAt = received();
function received() -> ReceivedAt { return ReceivedAt(12); }
AILA
reject "$mismatch" <<'AILA'
if (MeasuredAt(12) >= ReceivedAt(12)) { fail(); }
AILA
reject "TYPE001 expected 'i64', found 'MeasuredAt'" <<'AILA'
const value = memory[MeasuredAt(12)];
AILA
reject "TYPE002 cannot expose 'ReceivedAt' from 'MeasuredAt'" <<'AILA'
const value = MeasuredAt(12) as ReceivedAt;
AILA
reject 'TYPE003 nominal return needs a value on every normal path' <<'AILA'
function measurement(valid) -> MeasuredAt { if (valid) { return MeasuredAt(12); } }
AILA
reject 'nominal task results require a typed join' <<'AILA'
const task = spawn measurement();
function measurement() -> MeasuredAt { return MeasuredAt(12); }
AILA

cat > "$work/clock.aila" <<'AILA'
type MeasuredAt = distinct i64;
export function sample() -> MeasuredAt { return MeasuredAt(12); }
export function elapsed(start: MeasuredAt) -> i64 { return (start as i64) - 10; }
AILA
cat > "$work/local.aila" <<'AILA'
import { elapsed, sample } from "./clock.aila";
if (elapsed(sample()) !== 2) { fail(); }
AILA
"$compiler" "$work/local.aila" -o "$work/program"
"$work/program"
printf '%s\n' 'elapsed(12);' >> "$work/local.aila"
status=0
"$compiler" --check "$work/local.aila" 2> "$work/stderr" || status=$?
[ "$status" = 2 ]
grep -Fq "TYPE001 expected 'MeasuredAt', found 'i64'" "$work/stderr"

cat > "$work/raw.aila" <<'AILA'
function type(value) { return value + 1; }
function id(value) { return value; }
type(1);
id /* contextual declaration lookahead */ (2);
AILA
"$compiler" "$work/raw.aila" -o "$work/program"
"$work/program"

awk 'BEGIN { for (i = 0; i < 2100; i++) print "raw(1,2,3,4,5,6,7,8);";
    print "function raw(a,b,c,d,e,f,g,h) { return a; }"; }' > "$work/large.aila"
"$compiler" "$work/large.aila" -o "$work/program"
"$work/program"
printf '%s\n' 'Nominal types, deferred calls, explicit conversion and raw compatibility verified.'
