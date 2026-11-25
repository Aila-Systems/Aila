#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

cat > "$work/evidence.ail" <<'AILANG'
export function uncertain() -> Truth3 { return Truth3.Maybe; }
AILANG

cat > "$work/logic.ail" <<'AILANG'
import { uncertain } from "./evidence.ail";

function check(expected: Truth3, actual: Truth3) { if (actual !== expected) { fail(); } }
const yes = Truth3.Yes;
const no = Truth3.No;
const maybe = Truth3.Maybe;

check(no, not yes);
check(yes, not no);
check(maybe, not maybe);

check(yes, yes and yes);
check(no, yes and no);
check(maybe, yes and maybe);
check(no, no and yes);
check(no, no and no);
check(no, no and maybe);
check(maybe, maybe and yes);
check(no, maybe and no);
check(maybe, maybe and maybe);

check(yes, yes or yes);
check(yes, yes or no);
check(yes, yes or maybe);
check(yes, no or yes);
check(no, no or no);
check(maybe, no or maybe);
check(yes, maybe or yes);
check(maybe, maybe or no);
check(maybe, maybe or maybe);

check(maybe, maybe or not maybe);
check(yes, not no or yes and no);
check(yes, not (maybe and no));
check(maybe, yes and uncertain());
check(yes, not later());
function later() -> Truth3 { return noValue(); }
function noValue() -> Truth3 { return Truth3.No; }

function testedRightSide() -> Truth3 { throw 79; }
check(no, no and testedRightSide());
check(yes, yes or testedRightSide());
try { check(no, maybe and testedRightSide()); fail(); }
catch (error) { if (error !== 79) { throw error; } }
try { check(yes, maybe or testedRightSide()); fail(); }
catch (error) { if (error !== 79) { throw error; } }

record Evidence { confidence: Truth3 }
state Facts[i64]: Evidence;

function stillUncertain(key: i64) {
    if (!Facts.has(key)) { return false; }
    return (not Facts[key].confidence) === Truth3.Maybe;
}

transition strengthen(key: i64)
    reads Facts[key]
    writes Facts[key].confidence
{
    change Facts[key] as fact { fact.confidence = Truth3.Yes; }
}

property resolved_maybe on strengthen(key)
    given (not before.Facts[key].confidence) === Truth3.Maybe
    require (after.Facts[key].confidence and Truth3.Yes) === Truth3.Yes;

Facts.seed(1, Evidence { confidence: Truth3.Maybe });
if (!stillUncertain(1) || stillUncertain(2)) { fail(); }
strengthen(1);
check(yes, Facts[1].confidence);
write("truth3 ok\n");
AILANG

"$compiler" --safe "$work/logic.ail" -o "$work/logic"
[ "$("$work/logic")" = 'truth3 ok' ]

reject() {
    expected=$1
    cat > "$work/invalid.ail"
    status=0
    "$compiler" --safe --check "$work/invalid.ail" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    grep -Fq "$expected" "$work/error"
}

reject "TYPE001 expected 'Truth3', found 'Answer'" <<'AILANG'
enum Answer { No, Maybe, Yes }
const judgment = not Answer.Maybe;
AILANG
reject "TYPE001 expected 'Truth3', found 'Answer'" <<'AILANG'
enum Answer { No, Maybe, Yes }
const judgment = Truth3.No and participant();
function participant() -> Answer { return Answer.Yes; }
AILANG
reject "TYPE001 expected 'Truth3', found 'Answer'" <<'AILANG'
enum Answer { No, Maybe, Yes }
const judgment = Answer.Yes or Truth3.Maybe;
AILANG
reject 'ENUM006 a condition needs a boolean' <<'AILANG'
if (Truth3.Maybe) { fail(); }
AILANG
reject 'TYPE002 cannot expose' <<'AILANG'
const number = Truth3.Maybe as i64;
AILANG

printf '%s\n' 'Truth3 tables, short circuiting, explicit conditions and nominal separation verified.'
