#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

"$compiler" tests/native/state-permissions.ail -o "$work/permissions"
[ "$("$work/permissions")" = 'state permissions ok' ]

source=examples/state-transport.ail
"$compiler" "$source" -o "$work/transport"
"$work/transport" --emit > "$work/packets.ailtr"
AILANGC="$compiler" sh native/ailang run "$source" "$work/packets.ailtr" > "$work/replay"
cat > "$work/expected" <<'EOF'
event 1 vehicle 7 version 2 measured 10 point 70
event 2 vehicle 7 version 2 measured 10 point 70
event 3 vehicle 8 version 2 measured 20 point 80
event 4 vehicle 7 version 2 measured 10 point 70
EOF
cmp "$work/expected" "$work/replay"

compare() { AILANGC="$compiler" sh native/ailang compare "$source" "$1" "$work/packets.ailtr"; }

sed 's/fix.measured_at > position.measured_at/fix.measured_at >= position.measured_at/' "$source" > "$work/regression.ail"
status=0
compare "$work/regression.ail" > "$work/diff" 2> "$work/diagnostics" || status=$?
[ "$status" = 1 ]
grep -Fxq 'StateProperty: equal_time_keeps_point' "$work/diagnostics"
grep -Eq '^First output difference at byte [0-9]+, line 2$' "$work/diff"

sed 's/{measured_at, point}/{measured_at, point, confirmed}/' "$source" > "$work/rights.ail"
status=0
compare "$work/rights.ail" > "$work/diff" 2> "$work/diagnostics" || status=$?
[ "$status" = 1 ]
grep -Fxq 'Transition contracts differ.' "$work/diff"
grep -Fxq '+accept_fix writes Latest[$1.vehicle].confirmed' "$work/diff"
grep -Fxq 'No behavioral difference observed on this trace.' "$work/diff"

reject() {
    pattern=$1
    status=0
    "$compiler" "$work/invalid.ail" -o "$work/invalid" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -e "$work/invalid" ]
    grep -Fq "$pattern" "$work/error"
}

sed 's/{measured_at, point}/measured_at/' "$source" > "$work/invalid.ail"
reject "STATE008 transition contract does not cover this path 'point'"
sed 's/position.point = fix.point;/external();/' "$source" > "$work/invalid.ail"
printf '\nfunction external() { write(65); }\n' >> "$work/invalid.ail"
reject 'STATE011 transition reaches an external effect'
printf '%s\n' 'import { stageState } from "std/internal/state";' > "$work/invalid.ail"
reject 'invalid standard library unit name'

cp "$compiler" "$work/ailangc"
cp -R "$(realpath "$(dirname "$compiler")/stdlib")" "$work/stdlib"
cat >> "$work/stdlib/src/internal/state.ail" <<'AILANG'

export function testValue(value) {
    const record = recordNew(1);
    recordInitialize(record, 0, value, false);
    return record;
}
export function testField(record) { return readCell(record + 2); }
export function testLargeRecord(count) { return recordNew(count); }
AILANG
cat > "$work/stdlib/src/state-test.ail" <<'AILANG'
export { seedState, snapshotState, versionState, beginState, readState, stageState,
    commitState, testValue, testField, testLargeRecord } from "./internal/state.ail";
AILANG
"$work/ailangc" tests/native/state-concurrency.ail -o "$work/concurrency"
[ "$(timeout 15 "$work/concurrency")" = 'state conflicts ok' ]

cat > "$work/allocation.ail" <<'AILANG'
import { seedState, snapshotState, versionState, beginState, stageState, commitState,
    testValue, testField, testLargeRecord } from "std/state-test";
seedState(1, 7, testValue(10));
seedState(1, 8, testValue(20));
const large = testLargeRecord(150000);
const tx = beginState();
stageState(tx, 1, 7, large);
stageState(tx, 1, 8, testValue(21));
try { commitState(tx); fail(); } catch (error) { if (error !== -12) { throw error; } }
if (testField(snapshotState(1, 7)) !== 10 || testField(snapshotState(1, 8)) !== 20
    || versionState(1, 7) !== 1 || versionState(1, 8) !== 1) { fail(); }
const retry = beginState();
stageState(retry, 1, 8, testValue(22));
if (commitState(retry) !== 1 || testField(snapshotState(1, 8)) !== 22) { fail(); }
AILANG
"$work/ailangc" "$work/allocation.ail" -o "$work/allocation"
(ulimit -v 47000; "$work/allocation")
printf '%s\n' 'Named state, transition rights, properties, version conflicts and replay comparison verified.'
