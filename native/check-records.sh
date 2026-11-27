#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

"$compiler" tests/native/records.ail -o "$work/program"
[ "$("$work/program")" = 'transport records ok' ]
"$compiler" --dependencies tests/native/records.ail > "$work/deps"
tr '\000' '\n' < "$work/deps" | grep -q '/src/internal/records\.ail$'

cat > "$work/position.ail" <<'AILANG'
record Point { x: i64 }
record Position { point: Point }
export function position(x) -> Position { return Position { point: Point { x: x } }; }
AILANG
cat > "$work/main.ail" <<'AILANG'
import { position } from "./position.ail";
if (position(19).point.x !== 19 || position(19) !== position(19) || position(19) === position(20)) { fail(); }
AILANG
"$compiler" "$work/main.ail" -o "$work/imported"
"$work/imported"

cat > "$work/literals.ail" <<'AILANG'
function label() -> Bytes {
    return Bytes("immutable literal reused across a bounded streaming workload");
}
const first = label();
let index = 0;
while (index < 300000) {
    if (label() !== first) { fail(); }
    index = index + 1;
}
AILANG
"$compiler" "$work/literals.ail" -o "$work/literals"
(ulimit -v 262144; "$work/literals")

reject() {
    diagnostic=$1
    cat > "$work/wrong.ail" <<'AILANG'
type MeasuredAt = distinct i64;
type ReceivedAt = distinct i64;
record Position schema "transport.position" version 1 { measured_at @1: MeasuredAt }
AILANG
    cat >> "$work/wrong.ail"
    status=0
    "$compiler" "$work/wrong.ail" -o "$work/rejected" > "$work/stdout" 2> "$work/stderr" || status=$?
    [ "$status" = 2 ]
    [ ! -e "$work/rejected" ]
    [ ! -s "$work/stdout" ]
    grep -Fq "$diagnostic" "$work/stderr"
}

reject "TYPE001 expected 'MeasuredAt', found 'ReceivedAt'" <<'AILANG'
const value = Position { measured_at: ReceivedAt(7) };
AILANG
reject "TYPE005 unknown record field 'received_at'" <<'AILANG'
sample().received_at;
function sample() -> Position { return Position { measured_at: MeasuredAt(7) }; }
AILANG
reject "TYPE006 duplicate record field or field number 'other'" <<'AILANG'
record Repeated schema "transport.other" version 1 { time @1: i64, other @1: i64 }
AILANG
reject "TYPE007 missing record field 'measured_at'" <<'AILANG'
Position {};
AILANG
reject "TYPE008 duplicate schema version 'transport.position'" <<'AILANG'
record Duplicate schema "transport.position" version 1 { point @2: i64 }
AILANG
reject "TYPE009 expected a schema name, positive version or field number 'point'" <<'AILANG'
record MissingNumber schema "transport.other" version 1 { point: i64 }
AILANG
reject "TYPE002 cannot expose 'i64' from 'Position'" <<'AILANG'
const leaked = Position { measured_at: MeasuredAt(7) } as i64;
AILANG
reject "TYPE010 ordering requires numeric values 'Position'" <<'AILANG'
sample() < sample();
function sample() -> Position { return Position { measured_at: MeasuredAt(7) }; }
AILANG
reject "TYPE012 record argument requires a task with value transfer 'Position'" <<'AILANG'
const task = spawn run(Position { measured_at: MeasuredAt(7) });
function run(value: Position) { return value.measured_at as i64; }
AILANG
reject "unknown function 'valueIo'" <<'AILANG'
valueIo(57, 0, 0);
AILANG
printf '%s\n' 'Record values, nested projections, protected layouts and field diagnostics verified.'
