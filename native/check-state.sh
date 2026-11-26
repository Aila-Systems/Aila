#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

"$compiler" tests/native/state-permissions.ail -o "$work/permissions"
[ "$("$work/permissions")" = 'state permissions ok' ]
"$compiler" tests/native/state-helpers.ail -o "$work/helpers"
[ "$("$work/helpers")" = 'helper rights ok' ]
"$compiler" --safe tests/native/state-read-capture.ail -o "$work/read-capture"
"$work/read-capture"

source=examples/state-transport/src/main.ail
transport=examples/state-transport/src/transport.ail
variant() {
    mkdir "$work/$1"
    cp "$source" "$work/$1/main.ail"
}
package() {
    action=$1
    shift
    AILANGC="$compiler" sh native/ailang "$action" \
        --manifest-path examples/state-transport/ailang.toml --target-dir "$work/transport-build" "$@"
}
package run -- --emit > "$work/packets.ailtr"
package run -- < "$work/packets.ailtr" > "$work/replay"
cat > "$work/expected" <<'EOF'
event 1 vehicle 7 version 2 measured 10 point 70
event 2 vehicle 7 version 2 measured 10 point 70
event 3 vehicle 8 version 2 measured 20 point 80
event 4 vehicle 7 version 2 measured 10 point 70
EOF
cmp "$work/expected" "$work/replay"
AILANGC="$compiler" sh native/ailang run examples/state-transport.ail "$work/packets.ailtr" > "$work/legacy"
cmp "$work/expected" "$work/legacy"
package test

variant switch-input
cp "$transport" "$work/switch-input/transport.ail"
cat > "$work/switch-input/main.ail" <<'AILANG'
import { replay } from "./transport.ail";
if (!trace.more() || argument(1, 1000) < 0) { fail(); }
inputFrom(1000);
replay();
AILANG
"$compiler" "$work/switch-input/main.ail" -o "$work/switch"
printf 'X' | "$work/switch" "$work/packets.ailtr" > "$work/switch.out"
cmp "$work/expected" "$work/switch.out"

compare() {
    candidate=$work/$1/main.ail
    shift
    AILANGC="$compiler" sh native/ailang compare "$source" "$candidate" "$work/packets.ailtr" "$@"
}

variant regression
sed 's/fix.measured_at > position.measured_at/fix.measured_at >= position.measured_at/' "$transport" > "$work/regression/transport.ail"
status=0
compare regression --prefix "$work/prefix.ailtr" > "$work/diff" 2> "$work/diagnostics" || status=$?
[ "$status" = 1 ]
grep -Fxq 'StateProperty: equal_time_keeps_point' "$work/diagnostics"
grep -Eq '^First output difference at byte [0-9]+, line 2$' "$work/diff"
grep -Fxq 'First transition difference at event 2.' "$work/diff"
grep -Eq '^Replay prefix: [0-9]+ bytes through event 2\.$' "$work/diff"
AILANGC="$compiler" sh native/ailang run "$work/regression/main.ail" "$work/prefix.ailtr" --explain > "$work/prefix.out" 2> "$work/prefix.err"
[ "$(wc -l < "$work/prefix.out")" -eq 2 ]
grep -Fxq 'event 2 vehicle 7 version 2 measured 10 point 70 StateProperty' "$work/prefix.out"
awk -F '\t' '
    $1 == "AILSTATE" && $2 == 2 && $6 == "result" && $7 == -2205 && $8 == "aborted" { rejected=1 }
    $1 == "AILSTATE" && $2 == 2 && $6 == "draft" && $12 == "point" && $13 == "[70,1]" && $14 == "[99,1]" { draft=1 }
    END { exit !(rejected && draft) }
' "$work/prefix.err"
AILANGC="$compiler" sh native/ailang run "$source" "$work/prefix.ailtr" --explain > /dev/null 2> "$work/prefix.err"
awk -F '\t' '$6 == "delta" && $7 == "Latest" && $10 == 7 && $11 == 1 && $12 == "point" && $13 == "[0,0]" && $14 == "[70,1]" { ok=1 } END { exit !ok }' "$work/prefix.err"

variant removed
sed '/^property equal_time_keeps_point/,/^[[:blank:]]*require /d' "$work/regression/transport.ail" > "$work/removed/transport.ail"
status=0
compare removed --prefix "$work/removed-prefix.ailtr" > "$work/diff" 2> "$work/diagnostics" || status=$?
[ "$status" = 1 ]
cmp "$work/prefix.ailtr" "$work/removed-prefix.ailtr"
grep -Fxq 'Baseline property violation on the candidate draft.' "$work/diagnostics"
awk -F '\t' '$1 == "AILPROPERTY" && $2 == 2 && $4 == "violated" && $5 == -2205 { ok=1 } END { exit !ok }' "$work/diagnostics"
grep -Fxq 'StateProperty: equal_time_keeps_point' "$work/diagnostics"
grep -Fxq 'First transition difference at event 2.' "$work/diff"
grep -Fxq -- '-property transport.ail::accept_fix.equal_time_keeps_point' "$work/diff"

for folder in baseline-unit candidate-unit; do
    variant "$folder"
    sed -e '1a import { unchanged } from "./predicate.ail";' \
        -e 's/^    require .*/    require unchanged(after.Latest[fix.vehicle].point.x, before.Latest[fix.vehicle].point.x);/' \
        "$transport" > "$work/$folder/transport.ail"
done
sed -i 's/fix.measured_at > position.measured_at/fix.measured_at >= position.measured_at/' "$work/candidate-unit/transport.ail"
printf '%s\n' 'export function unchanged(after, before) { return after === before; }' > "$work/baseline-unit/predicate.ail"
printf '%s\n' 'export function unchanged(after, before) { return true; }' > "$work/candidate-unit/predicate.ail"
status=0
AILANGC="$compiler" sh native/ailang compare "$work/baseline-unit/main.ail" "$work/candidate-unit/main.ail" \
    "$work/packets.ailtr" > "$work/diff" 2> "$work/diagnostics" || status=$?
[ "$status" = 1 ]
grep -Fxq 'Baseline property violation on the candidate draft.' "$work/diagnostics"
grep -Fxq 'StateProperty: equal_time_keeps_point' "$work/diagnostics"
grep -Fxq 'First transition difference at event 2.' "$work/diff"

variant other-key
sed 's/^    reads Latest\[fix.vehicle\]$/    reads Latest[fix.vehicle], Latest[VehicleId(8)]/' "$transport" > "$work/other-key/transport.ail"
cat >> "$work/other-key/transport.ail" <<'AILANG'

property other_vehicle_keeps_confirmation on accept_fix(fix)
    given fix.vehicle === VehicleId(7)
    require before.Latest[VehicleId(8)].confirmed === after.Latest[VehicleId(8)].confirmed;
AILANG
status=0
AILANGC="$compiler" sh native/ailang compare "$work/other-key/main.ail" "$source" "$work/packets.ailtr" \
    > "$work/diff" 2> "$work/diagnostics" || status=$?
[ "$status" = 1 ]
grep -Fxq 'Baseline properties PASSED ON TRACE.' "$work/diff"
grep -Fxq 'No behavioral difference observed on this trace.' "$work/diff"
[ ! -s "$work/diagnostics" ]

variant incompatible
sed -e 's/Coordinates { x: i64, y: i64 }/Coordinates { x: i64 }/' \
    -e 's/Coordinates { x: fix.point.x, y: fix.point.y }/Coordinates { x: fix.point.x }/' \
    -e 's/Coordinates { x: 0, y: 0 }/Coordinates { x: 0 }/g' "$work/removed/transport.ail" > "$work/incompatible/transport.ail"
status=0
compare incompatible > "$work/diff" 2> "$work/diagnostics" || status=$?
[ "$status" = 2 ]
grep -Fxq 'Baseline properties could not be checked on the full trace.' "$work/diagnostics"
awk -F '\t' '$1 == "AILPROPERTY" && $2 == 2 && $4 == "unchecked" && $5 == -2251 { ok=1 } END { exit !ok }' "$work/diagnostics"
if grep -Fq 'PASSED ON TRACE' "$work/diff"; then exit 1; fi

variant reordered
sed -e 's/Coordinates { x: i64, y: i64 }/Coordinates { y: i64, x: i64 }/' \
    -e 's/measured_at: MeasuredAt, point: Coordinates, confirmed: i64/confirmed: i64, point: Coordinates, measured_at: MeasuredAt/' "$transport" > "$work/reordered/transport.ail"
compare reordered > "$work/diff"
grep -Fxq 'Baseline properties PASSED ON TRACE.' "$work/diff"
grep -Fxq 'No behavioral difference observed on this trace.' "$work/diff"

variant rights
sed -E 's/\{[[:blank:]]*measured_at, point[[:blank:]]*\}/{ measured_at, point, confirmed }/' "$transport" > "$work/rights/transport.ail"
status=0
compare rights > "$work/diff" 2> "$work/diagnostics" || status=$?
[ "$status" = 1 ]
grep -Fxq 'Transition contracts differ.' "$work/diff"
grep -Fxq '+transport.ail::accept_fix writes Latest[$1.vehicle].confirmed' "$work/diff"
grep -Fxq 'No behavioral difference observed on this trace.' "$work/diff"

reject() {
    pattern=$1
    status=0
    "$compiler" "$work/invalid.ail" -o "$work/invalid" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -e "$work/invalid" ]
    grep -Fq "$pattern" "$work/error"
}

sed -E 's/\{[[:blank:]]*measured_at, point[[:blank:]]*\}/measured_at/' "$transport" > "$work/invalid.ail"
reject "STATE008 transition contract does not cover this path 'point'"
sed 's/position.point = Coordinates .*/external();/' "$transport" > "$work/invalid.ail"
printf '\nfunction external() { write(65); }\n' >> "$work/invalid.ail"
reject 'STATE011 transition reaches an external effect'
printf '%s\n' 'import { stageState } from "std/internal/state";' > "$work/invalid.ail"
reject 'invalid standard library unit name'

helper=tests/native/state-helpers.ail
sed 's/writes Latest\[fix.vehicle\].x/writes Latest[fix.vehicle].y/' "$helper" > "$work/invalid.ail"
reject "STATE014 helper rights are outside the caller contract 'setPosition'"
sed 's/writes Latest\[event.vehicle\].x/writes Latest[event.other].x/' "$helper" > "$work/invalid.ail"
reject "STATE014 helper rights are outside the caller contract 'setPosition'"
sed 's/^accept(fix);/setPosition(fix, 0);/' "$helper" > "$work/invalid.ail"
reject "STATE013 state helper call requires an active transition 'setPosition'"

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
    commitState, hasState, hasStateInTransaction, hadStateInTransaction, insertState,
    testValue, testField, testLargeRecord } from "./internal/state.ail";
AILANG
"$work/ailangc" tests/native/state-concurrency.ail -o "$work/concurrency"
[ "$(timeout 15 "$work/concurrency")" = 'state conflicts ok' ]

cat > "$work/allocation.ail" <<'AILANG'
import { seedState, snapshotState, versionState, beginState, stageState, commitState,
    hasState, insertState, testValue, testField, testLargeRecord } from "std/state-test";
seedState(1, 7, testValue(10));
seedState(1, 8, testValue(20));
const large = testLargeRecord(150000);
const tx = beginState();
stageState(tx, 1, 7, large);
stageState(tx, 1, 8, testValue(21));
try { commitState(tx); fail(); } catch (error) { if (error !== -12) { throw error; } }
if (testField(snapshotState(1, 7)) !== 10 || testField(snapshotState(1, 8)) !== 20
    || versionState(1, 7) !== 1 || versionState(1, 8) !== 1) { fail(); }
const insertions = beginState();
insertState(insertions, 1, 9, large);
insertState(insertions, 1, 10, testValue(23));
stageState(insertions, 1, 8, testValue(24));
try { commitState(insertions); fail(); } catch (error) { if (error !== -12) { throw error; } }
if (hasState(1, 9) || hasState(1, 10) || versionState(1, 8) !== 1) { fail(); }
const retry = beginState();
stageState(retry, 1, 8, testValue(22));
if (commitState(retry) !== 1 || testField(snapshotState(1, 8)) !== 22) { fail(); }
AILANG
"$work/ailangc" "$work/allocation.ail" -o "$work/allocation"
(ulimit -v 47000; "$work/allocation")

cat > "$work/invalid.ail" <<'AILANG'
record Item { value: i64 }
state Items[i64]: Item;
transition writeOnly(key: i64)
    writes Items[key].value
{ Items.insert(key, Item { value: 5 }); }
AILANG
reject "STATE008 transition contract does not cover this path 'Items'"

cat > "$work/invalid.ail" <<'AILANG'
record Item { value: i64 }
state Items[i64]: Item;
Items.insert(1, Item { value: 5 });
AILANG
reject "STATE005 operation is outside its transition context 'Items'"

cat > "$work/insert-property.ail" <<'AILANG'
record Item { value: i64 }
state Items[i64]: Item;
transition addItems(first: i64, second: i64, value: i64)
    reads Items[first], Items[second]
    inserts Items[first], Items[second]
{
    Items.insert(first, Item { value: value });
    Items.insert(second, Item { value: value });
}
property positive_insert on addItems(first, second, value)
    require !before.Items.has(first) && after.Items[second].value > 0;
try { addItems(1, 2, 0); fail(); } catch (error) { if (error !== -2205) { throw error; } }
if (Items.has(1) || Items.has(2)) { fail(); }
addItems(1, 2, 5);
try { addItems(3, 2, 6); fail(); } catch (error) { if (error !== -2204) { throw error; } }
if (Items.has(3) || Items[1].value !== 5 || Items[2].value !== 5 || Items.version(2) !== 1) { fail(); }
AILANG
"$compiler" --safe "$work/insert-property.ail" -o "$work/insert-property"
"$work/insert-property" 2> "$work/error"
grep -Fxq 'StateProperty: positive_insert' "$work/error"
printf '%s\n' 'Named state, transition rights, properties, version conflicts and replay comparison verified.'
