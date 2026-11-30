#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

"$compiler" tests/native/trace-write.aila -o "$work/write"
"$compiler" tests/native/trace-read.aila -o "$work/read"
"$work/write" > "$work/old.trace"
[ "$("$work/read" < "$work/old.trace")" = 'transport trace ok' ]

reject_trace() {
    status=0
    "$1" < "$2" > "$work/actual" 2> "$work/stderr" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/actual" ]
    grep -Fq -- "$3" "$work/stderr"
}

sed 's/measured_at/stamped/g' tests/native/trace-write.aila > "$work/edited.aila"
"$compiler" "$work/edited.aila" -o "$work/edited"
"$work/edited" > "$work/edited.trace"
reject_trace "$work/read" "$work/edited.trace" '-2002'

sed -E 's/(quality @4[[:blank:]]*:[[:blank:]]*i64) = -7/\1/' tests/native/trace-read.aila > "$work/required.aila"
"$compiler" "$work/required.aila" -o "$work/required"
reject_trace "$work/required" "$work/old.trace" '-2002'

cp "$work/required.aila" "$work/migrating.aila"
cat >> "$work/migrating.aila" <<'AILA'
migrate PositionV1 -> Position using upgrade;
function upgrade(old: PositionV1) -> Position {
    const point = Point { east: old.point.x, north: old.point.y };
    return Position { point: point, time: old.measured_at, vehicle: old.vehicle, quality: initialQuality() };
}
function initialQuality() { return -7; }
AILA
"$compiler" "$work/migrating.aila" -o "$work/migrating"
[ "$("$work/migrating" < "$work/old.trace" 2> "$work/migrations")" = 'transport trace ok' ]
printf '%s\n' 'migration transport.position@1->2:upgrade' 'migration transport.position@1->2:upgrade' > "$work/expected"
cmp "$work/expected" "$work/migrations"
reject_trace "$work/migrating" "$work/edited.trace" '-2002'

cat > "$work/normalized.aila" <<'AILA'
record ReplayResult schema "transport.comparison" version 1 { time @1: i64, quality @2: i64, east @3: i64 }
trace.write(ReplayResult { time: first.time as i64, quality: first.quality, east: first.point.east });
trace.write(ReplayResult { time: second.time as i64, quality: second.quality, east: second.point.east });
AILA
sed '/^write("transport trace ok/d' tests/native/trace-read.aila > "$work/baseline.aila"
sed '/^write("transport trace ok/d' "$work/migrating.aila" > "$work/candidate.aila"
cat "$work/normalized.aila" >> "$work/baseline.aila"
cat "$work/normalized.aila" >> "$work/candidate.aila"
AILAC="$compiler" sh native/aila compare "$work/baseline.aila" "$work/candidate.aila" "$work/old.trace" \
    > "$work/compare" 2> "$work/migrations"
grep -Fxq 'No behavioral difference observed on this trace.' "$work/compare"
grep -Fxq 'candidate replay:' "$work/migrations"
grep -Fxq 'migration transport.position@1->2:upgrade' "$work/migrations"
AILAC="$compiler" sh native/aila run "$work/migrating.aila" "$work/old.trace" > "$work/actual" 2> "$work/migrations"
grep -Fxq 'transport trace ok' "$work/actual"
grep -Fxq 'migration transport.position@1->2:upgrade' "$work/migrations"
sed 's/quality: first.quality/quality: first.quality + 1/' "$work/candidate.aila" > "$work/different.aila"
status=0
AILAC="$compiler" sh native/aila compare "$work/baseline.aila" "$work/different.aila" "$work/old.trace" \
    > "$work/compare" 2> "$work/stderr" || status=$?
[ "$status" = 1 ]
grep -Fxq 'Program output differs on this trace.' "$work/compare"
status=0
AILAC="$compiler" sh native/aila compare "$work/baseline.aila" "$work/required.aila" "$work/old.trace" \
    > "$work/compare" 2> "$work/stderr" || status=$?
[ "$status" = 2 ]
grep -Fxq 'Trace replay failed (baseline exit 0, candidate exit 2).' "$work/stderr"

sed 's/north @2: i64, east @1: i64/north @2: i64, east @1: i64, zone @5: i64/' \
    tests/native/trace-read.aila > "$work/nested.aila"
cat >> "$work/nested.aila" <<'AILA'
if (first.point.zone !== 42 || second.point.zone !== 42) { fail(); }
migrate PointV1 -> Point using addZone;
function addZone(old: PointV1) -> Point { return Point { east: old.x, north: old.y, zone: 42 }; }
AILA
"$compiler" "$work/nested.aila" -o "$work/nested"
[ "$("$work/nested" < "$work/old.trace" 2> "$work/migrations")" = 'transport trace ok' ]
printf '%s\n' 'migration transport.point@1->2:addZone' 'migration transport.point@1->2:addZone' > "$work/expected"
cmp "$work/expected" "$work/migrations"

# The legacy field follows the nested point. A successful nested transform
# must stay out of the report if the rest of this frame cannot be read.
sed '/^trace.write(position(13,/d' tests/native/trace-write.aila > "$work/one.aila"
"$compiler" "$work/one.aila" -o "$work/one"
"$work/one" > "$work/one.trace"
head -c -1 "$work/one.trace" > "$work/broken-after-nested.trace"
reject_trace "$work/nested" "$work/broken-after-nested.trace" '-2001'
if grep -q '^migration ' "$work/stderr"; then exit 1; fi

head -c -1 "$work/old.trace" > "$work/truncated.trace"
reject_trace "$work/read" "$work/truncated.trace" '-2001'

cat > "$work/pair-write.aila" <<'AILA'
record Pair schema "example.pair" version 1 { left @1: i64, right @2: i64 }
trace.write(Pair { left: 11, right: 22 });
AILA
cat > "$work/pair-read.aila" <<'AILA'
record Pair schema "example.pair" version 1 { left @1: i64, right @2: i64 }
const pair = trace.read(Pair);
if (pair.left !== 11 || pair.right !== 22) { fail(); }
AILA
"$compiler" "$work/pair-write.aila" -o "$work/pair-write"
"$compiler" "$work/pair-read.aila" -o "$work/pair-read"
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

cat > "$work/chain.aila" <<'AILA'
record PairV1 schema "example.pair" version 1 { left @1: i64, right @2: i64 }
record PairV2 schema "example.pair" version 2 { left @1: i64, right @2: i64, sum @3: i64 }
record Pair schema "example.pair" version 3 { answer @4: i64 }
migrate PairV2 -> Pair using finish;
migrate PairV1 -> PairV2 using total;

const migrated = trace.read(Pair);
if (migrated.answer !== 33) { fail(); }

function total(old: PairV1) -> PairV2 { return PairV2 { left: old.left, right: old.right, sum: old.left + old.right }; }
function finish(old: PairV2) -> Pair { return Pair { answer: old.sum }; }
AILA
"$compiler" "$work/chain.aila" -o "$work/chain"
"$work/chain" < "$work/pair.trace" 2> "$work/migrations"
printf '%s\n' 'migration example.pair@1->2:total' 'migration example.pair@2->3:finish' > "$work/expected"
cmp "$work/expected" "$work/migrations"

cp "$work/chain.aila" "$work/direct.aila"
cat >> "$work/direct.aila" <<'AILA'
migrate PairV1 -> Pair using direct;
function direct(old: PairV1) -> Pair { return Pair { answer: old.left + old.right }; }
AILA
"$compiler" "$work/direct.aila" -o "$work/direct"
"$work/direct" < "$work/pair.trace" 2> "$work/migrations"
printf '%s\n' 'migration example.pair@1->3:direct' > "$work/expected"
cmp "$work/expected" "$work/migrations"

sed 's/version 3 { answer/version 4 { answer/' "$work/chain.aila" > "$work/tie.aila"
cat >> "$work/tie.aila" <<'AILA'
record PairV3 schema "example.pair" version 3 { other @5: i64 }
migrate PairV1 -> PairV3 using alternative;
migrate PairV3 -> Pair using finishAlternative;
function alternative(old: PairV1) -> PairV3 { return PairV3 { other: old.left }; }
function finishAlternative(old: PairV3) -> Pair { return Pair { answer: old.other }; }
AILA
"$compiler" "$work/tie.aila" -o "$work/tie"
"$work/tie" < "$work/pair.trace" 2> "$work/migrations"
printf '%s\n' 'migration example.pair@1->2:total' 'migration example.pair@2->4:finish' > "$work/expected"
cmp "$work/expected" "$work/migrations"

sed 's/return Pair { answer: old.sum };/throw -777;/' "$work/chain.aila" > "$work/failed.aila"
"$compiler" "$work/failed.aila" -o "$work/failed"
reject_trace "$work/failed" "$work/pair.trace" '-777'
if grep -q '^migration ' "$work/stderr"; then exit 1; fi

reject_schema() {
    diagnostic=$1
    cat > "$work/invalid.aila"
    status=0
    "$compiler" "$work/invalid.aila" -o "$work/rejected" 2> "$work/stderr" || status=$?
    [ "$status" = 2 ]
    [ ! -e "$work/rejected" ]
    grep -Fq "$diagnostic" "$work/stderr"
}

sed 's/first\.time as/first.measured_at as/' tests/native/trace-read.aila \
    | reject_schema "TYPE005 unknown record field 'measured_at'"

reject_schema "SCHEMA002 published field number changes its type 'time'" <<'AILA'
type MeasuredAt = distinct i64;
type ReceivedAt = distinct i64;
record V2 schema "example.fix" version 2 { time @1: ReceivedAt }
record V1 schema "example.fix" version 1 { time @1: MeasuredAt }
AILA
reject_schema "SCHEMA003 retired field number cannot be reused 'other'" <<'AILA'
record V3 schema "example.fix" version 3 { other @1: i64 }
record V1 schema "example.fix" version 1 { time @1: i64 }
record V2 schema "example.fix" version 2 {}
AILA
reject_schema "SCHEMA004 trace values require published record schemas 'point'" <<'AILA'
record Local { x: i64 }
record Public schema "example.fix" version 1 { point @1: Local }
trace.write(Public { point: Local { x: 42 } });
AILA

reject_schema "SCHEMA005 expected migration between increasing versions" <<'AILA'
record V1 schema "example.m" version 1 { old @1: i64 }
record V2 schema "example.m" version 2 { new @2: i64 }
migrate V2 -> V1 using downgrade;
AILA
reject_schema "SCHEMA006 duplicate migration between schema versions 'again'" <<'AILA'
record V1 schema "example.m" version 1 { old @1: i64 }
record V2 schema "example.m" version 2 { new @2: i64 }
migrate V1 -> V2 using upgrade;
migrate V1 -> V2 using again;
AILA
reject_schema "SCHEMA008 migration function must accept the source record and return the target record 'upgrade'" <<'AILA'
record V1 schema "example.m" version 1 { old @1: i64 }
record V2 schema "example.m" version 2 { new @2: i64 }
migrate V1 -> V2 using upgrade;
function upgrade(previous: V2) -> V2 { return previous; }
AILA
cat > "$work/effect.aila" <<'AILA'
export function load() { return read(); }
AILA
reject_schema "SCHEMA007 migration has a reachable external effect 'upgrade'" <<'AILA'
import { load } from "./effect.aila";
record V1 schema "example.m" version 1 { old @1: i64 }
record V2 schema "example.m" version 2 { new @2: i64 }
migrate V1 -> V2 using upgrade;
function upgrade(previous: V1) -> V2 { return V2 { new: indirect() }; }
function indirect() { return load(); }
AILA
grep -Fq ": effect 'read' in 'load'" "$work/stderr"
reject_schema "SCHEMA007 migration has a reachable external effect 'upgrade'" <<'AILA'
record V1 schema "example.m" version 1 { old @1: i64 }
record V2 schema "example.m" version 2 { new @2: i64 }
migrate V1 -> V2 using upgrade;
function upgrade(previous: V1) -> V2 { trace.write(previous); return V2 { new: previous.old }; }
AILA
grep -Fq ": effect 'trace' in 'upgrade'" "$work/stderr"

printf '%s\n' 'Trace replay, schema history, pure migration routes, defaults and incompatible revisions verified.'
