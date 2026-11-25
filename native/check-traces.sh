#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

"$compiler" tests/native/trace-write.ail -o "$work/write"
"$compiler" tests/native/trace-read.ail -o "$work/read"
"$work/write" > "$work/old.trace"
[ "$("$work/read" < "$work/old.trace")" = 'transport trace ok' ]

reject_trace() {
    status=0
    "$1" < "$2" > "$work/actual" 2> "$work/stderr" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/actual" ]
    grep -Fq -- "$3" "$work/stderr"
}

sed 's/measured_at/stamped/g' tests/native/trace-write.ail > "$work/edited.ail"
"$compiler" "$work/edited.ail" -o "$work/edited"
"$work/edited" > "$work/edited.trace"
reject_trace "$work/read" "$work/edited.trace" '-2002'

sed 's/quality @4 : i64 = -7/quality @4 : i64/' tests/native/trace-read.ail > "$work/required.ail"
"$compiler" "$work/required.ail" -o "$work/required"
reject_trace "$work/required" "$work/old.trace" '-2002'

head -c -1 "$work/old.trace" > "$work/truncated.trace"
reject_trace "$work/read" "$work/truncated.trace" '-2001'

cat > "$work/pair-write.ail" <<'AILANG'
record Pair schema "example.pair" version 1 { left @1: i64, right @2: i64 }
trace.write(Pair { left: 11, right: 22 });
AILANG
cat > "$work/pair-read.ail" <<'AILANG'
record Pair schema "example.pair" version 1 { left @1: i64, right @2: i64 }
const pair = trace.read(Pair);
if (pair.left !== 11 || pair.right !== 22) { fail(); }
AILANG
"$compiler" "$work/pair-write.ail" -o "$work/pair-write"
"$compiler" "$work/pair-read.ail" -o "$work/pair-read"
"$work/pair-write" > "$work/pair.trace"
# The payload is two 12-byte number/value pairs after the declaration.
{
    head -c -24 "$work/pair.trace"
    tail -c 12 "$work/pair.trace"
    tail -c 24 "$work/pair.trace" | head -c 12
} > "$work/reordered.trace"
"$work/pair-read" < "$work/reordered.trace"
{
    head -c -24 "$work/pair.trace"
    tail -c 12 "$work/pair.trace"
    tail -c 12 "$work/pair.trace"
} > "$work/duplicate.trace"
reject_trace "$work/pair-read" "$work/duplicate.trace" '-2001'

reject_schema() {
    diagnostic=$1
    cat > "$work/invalid.ail"
    status=0
    "$compiler" "$work/invalid.ail" -o "$work/rejected" 2> "$work/stderr" || status=$?
    [ "$status" = 2 ]
    [ ! -e "$work/rejected" ]
    grep -Fq "$diagnostic" "$work/stderr"
}

reject_schema "SCHEMA002 published field number changes its type 'time'" <<'AILANG'
type MeasuredAt = distinct i64;
type ReceivedAt = distinct i64;
record V2 schema "example.fix" version 2 { time @1: ReceivedAt }
record V1 schema "example.fix" version 1 { time @1: MeasuredAt }
AILANG
reject_schema "SCHEMA003 retired field number cannot be reused 'other'" <<'AILANG'
record V3 schema "example.fix" version 3 { other @1: i64 }
record V1 schema "example.fix" version 1 { time @1: i64 }
record V2 schema "example.fix" version 2 {}
AILANG
reject_schema "SCHEMA004 trace values require published record schemas 'point'" <<'AILANG'
record Local { x: i64 }
record Public schema "example.fix" version 1 { point @1: Local }
trace.write(Public { point: Local { x: 42 } });
AILANG

printf '%s\n' 'Trace replay, schema history, defaults and incompatible revisions verified.'
