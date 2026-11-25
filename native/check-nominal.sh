#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

cat > "$work/main.ail" <<'AILANG'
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
AILANG
"$compiler" "$work/main.ail" -o "$work/program"
[ "$("$work/program")" = 'nominal time ok' ]

reject() {
    diagnostic=$1
    printf '%s\n' 'type MeasuredAt = distinct i64;' 'type ReceivedAt = distinct i64;' > "$work/wrong.ail"
    cat >> "$work/wrong.ail"
    status=0
    "$compiler" "$work/wrong.ail" -o "$work/rejected" > "$work/stdout" 2> "$work/stderr" || status=$?
    [ "$status" = 2 ]
    [ ! -e "$work/rejected" ]
    [ ! -s "$work/stdout" ]
    grep -Fq "$diagnostic" "$work/stderr"
}

mismatch="TYPE001 expected 'MeasuredAt', found 'ReceivedAt'"
reject "$mismatch" <<'AILANG'
let latest = MeasuredAt(11);
latest = ReceivedAt(12);
AILANG
reject "$mismatch" <<'AILANG'
accept(ReceivedAt(12));
function accept(time: MeasuredAt) {}
AILANG
reject "$mismatch" <<'AILANG'
function measurement() -> MeasuredAt { return ReceivedAt(12); }
AILANG
reject "$mismatch" <<'AILANG'
const previous: MeasuredAt = received();
function received() -> ReceivedAt { return ReceivedAt(12); }
AILANG
reject "$mismatch" <<'AILANG'
if (MeasuredAt(12) >= ReceivedAt(12)) { fail(); }
AILANG
reject "TYPE001 expected 'i64', found 'MeasuredAt'" <<'AILANG'
const value = memory[MeasuredAt(12)];
AILANG
reject "TYPE002 cannot expose 'ReceivedAt' from 'MeasuredAt'" <<'AILANG'
const value = MeasuredAt(12) as ReceivedAt;
AILANG
reject 'TYPE003 nominal return needs a value on every normal path' <<'AILANG'
function measurement(valid) -> MeasuredAt { if (valid) { return MeasuredAt(12); } }
AILANG
reject 'nominal task results require a typed join' <<'AILANG'
const task = spawn measurement();
function measurement() -> MeasuredAt { return MeasuredAt(12); }
AILANG

cat > "$work/clock.ail" <<'AILANG'
type MeasuredAt = distinct i64;
export function sample() -> MeasuredAt { return MeasuredAt(12); }
export function elapsed(start: MeasuredAt) -> i64 { return (start as i64) - 10; }
AILANG
cat > "$work/local.ail" <<'AILANG'
import { elapsed, sample } from "./clock.ail";
if (elapsed(sample()) !== 2) { fail(); }
AILANG
"$compiler" "$work/local.ail" -o "$work/program"
"$work/program"
printf '%s\n' 'elapsed(12);' >> "$work/local.ail"
status=0
"$compiler" --check "$work/local.ail" 2> "$work/stderr" || status=$?
[ "$status" = 2 ]
grep -Fq "TYPE001 expected 'MeasuredAt', found 'i64'" "$work/stderr"

cat > "$work/raw.ail" <<'AILANG'
function type(value) { return value + 1; }
function id(value) { return value; }
type(1);
id /* contextual declaration lookahead */ (2);
AILANG
"$compiler" "$work/raw.ail" -o "$work/program"
"$work/program"

awk 'BEGIN { for (i = 0; i < 2100; i++) print "raw(1,2,3,4,5,6,7,8);";
    print "function raw(a,b,c,d,e,f,g,h) { return a; }"; }' > "$work/large.ail"
"$compiler" "$work/large.ail" -o "$work/program"
"$work/program"
printf '%s\n' 'Nominal types, deferred calls, explicit conversion and raw compatibility verified.'
