#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

"$compiler" tests/native/records.aila -o "$work/program"
[ "$("$work/program")" = 'transport records ok' ]
"$compiler" --dependencies tests/native/records.aila > "$work/deps"
printf '%s\0%s\0' "$compiler" "$(realpath tests/native/records.aila)" > "$work/expected-deps"
cmp "$work/expected-deps" "$work/deps"

cat > "$work/position.aila" <<'AILA'
record Point { x: i64 }
record Position { point: Point }
export function position(x) -> Position { return Position { point: Point { x: x } }; }
AILA
cat > "$work/main.aila" <<'AILA'
import { position } from "./position.aila";
if (position(19).point.x !== 19 || position(19) !== position(19) || position(19) === position(20)) { fail(); }
AILA
"$compiler" "$work/main.aila" -o "$work/imported"
"$work/imported"

cat > "$work/literals.aila" <<'AILA'
function label() -> Bytes {
    return Bytes("immutable literal reused across a bounded streaming workload");
}
const first = label();
let index = 0;
while (index < 300000) {
    if (label() !== first) { fail(); }
    index = index + 1;
}
AILA
"$compiler" "$work/literals.aila" -o "$work/literals"
(ulimit -v 262144; "$work/literals")

reject() {
    diagnostic=$1
    cat > "$work/wrong.aila" <<'AILA'
type MeasuredAt = distinct i64;
type ReceivedAt = distinct i64;
record Position schema "transport.position" version 1 { measured_at @1: MeasuredAt }
AILA
    cat >> "$work/wrong.aila"
    status=0
    "$compiler" "$work/wrong.aila" -o "$work/rejected" > "$work/stdout" 2> "$work/stderr" || status=$?
    [ "$status" = 2 ]
    [ ! -e "$work/rejected" ]
    [ ! -s "$work/stdout" ]
    grep -Fq "$diagnostic" "$work/stderr"
}

reject "TYPE001 expected 'MeasuredAt', found 'ReceivedAt'" <<'AILA'
const value = Position { measured_at: ReceivedAt(7) };
AILA
reject "TYPE005 unknown record field 'received_at'" <<'AILA'
sample().received_at;
function sample() -> Position { return Position { measured_at: MeasuredAt(7) }; }
AILA
reject "TYPE006 duplicate record field or field number 'other'" <<'AILA'
record Repeated schema "transport.other" version 1 { time @1: i64, other @1: i64 }
AILA
reject "TYPE007 missing record field 'measured_at'" <<'AILA'
Position {};
AILA
reject "TYPE008 duplicate schema version 'transport.position'" <<'AILA'
record Duplicate schema "transport.position" version 1 { point @2: i64 }
AILA
reject 'wrong.aila:4:64: TYPE009 expected a schema name, positive version or field number' <<'AILA'
record MissingNumber schema "transport.other" version 1 { point: i64 }
AILA
reject "TYPE002 cannot expose 'i64' from 'Position'" <<'AILA'
const leaked = Position { measured_at: MeasuredAt(7) } as i64;
AILA
reject "TYPE010 ordering requires numeric values 'Position'" <<'AILA'
sample() < sample();
function sample() -> Position { return Position { measured_at: MeasuredAt(7) }; }
AILA
reject "TYPE012 record argument requires a task with value transfer 'Position'" <<'AILA'
const task = spawn run(Position { measured_at: MeasuredAt(7) });
function run(value: Position) { return value.measured_at as i64; }
AILA
reject "unknown function 'valueIo'" <<'AILA'
valueIo(57, 0, 0);
AILA
printf '%s\n' 'Record values, nested projections, protected layouts and field diagnostics verified.'
