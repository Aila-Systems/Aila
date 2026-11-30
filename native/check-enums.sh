#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

cat > "$work/write.aila" <<'AILA'
enum Answer { Yes, No, Maybe }
record ReplyV1 schema "offer.reply" version 1 { offer @1: i64, answer @2: Answer }
trace.write(ReplyV1 { offer: 10, answer: Answer.Yes });
trace.write(ReplyV1 { offer: 20, answer: Answer.No });
trace.write(ReplyV1 { offer: 30, answer: Answer.Maybe });
AILA

cat > "$work/read.aila" <<'AILA'
enum Answer { Yes, No, Maybe }
record ReplyV1 schema "offer.reply" version 1 { offer @1: i64, answer @2: Answer }
record Reply schema "offer.reply" version 2 {
    offer @1: i64, answer @2: Answer, annotation @3: Answer = Answer.Maybe
}
state Replies[i64]: Reply;
while (trace.more()) {
    const reply = trace.read(Reply);
    if (reply.annotation !== Answer.Maybe) { fail(); }
    Replies.seed(reply.offer, reply);
}
function label(offer: i64) -> i64 {
    match Replies[offer].answer {
        Answer.Maybe { return 3; }
        Answer.Yes { return 1; }
        Answer.No { return 2; }
    }
}
function checkForwardCall() -> i64 {
    match recommendation() {
        Answer.Yes { return 1; }
        Answer.No { return 2; }
        Answer.Maybe { return 3; }
    }
}
function recommendation() -> Answer { return Answer.Maybe; }
if (trace.more() || checkForwardCall() !== 3) { fail(); }
if (label(10) === 1) { write("Yes\n"); }
if (label(20) === 2) { write("No\n"); }
if (label(30) === 3) { write("Maybe\n"); }
try { label(40); fail(); }
catch (error) {
    if (error !== -2201) { throw error; }
    write("Absent\n");
}
AILA

"$compiler" --safe "$work/write.aila" -o "$work/write"
"$compiler" --safe "$work/read.aila" -o "$work/read"
"$work/write" > "$work/answers.trace"
printf '%s\n' Yes No Maybe Absent > "$work/expected"
"$work/read" < "$work/answers.trace" > "$work/actual"
cmp "$work/expected" "$work/actual"

cat > "$work/replay.aila" <<'AILA'
enum Answer { Yes, No, Maybe }
record Reply schema "offer.reply" version 1 { offer @1: i64, answer @2: Answer }
state Latest[i64]: Reply;
transition receive(reply: Reply)
    reads Latest[reply.offer]
    inserts Latest[reply.offer]
{
    Latest.insert(reply.offer, reply);
}
property preserves_answer on receive(reply)
    given !before.Latest.has(reply.offer)
    require after.Latest.has(reply.offer) && after.Latest[reply.offer].answer === reply.answer;
while (trace.more()) {
    const reply = trace.read(Reply);
    receive(reply);
    trace.write(Latest[reply.offer]);
}
AILA
AILAC="$compiler" sh native/aila compare "$work/replay.aila" "$work/replay.aila" "$work/answers.trace" > "$work/compare"
grep -Fxq 'Baseline properties PASSED ON TRACE.' "$work/compare"
grep -Fxq 'No behavioral difference observed on this trace.' "$work/compare"
AILAC="$compiler" sh native/aila run "$work/replay.aila" "$work/answers.trace" --explain > "$work/replayed.trace" 2> "$work/explain"
cmp "$work/answers.trace" "$work/replayed.trace"
awk -F '\t' '
    $1 == "AILSTATE" && $2 == 3 && $6 == "delta" && $12 == "answer" && $13 == "absent" && $14 == 3 { inserted=1 }
    END { exit !inserted }
' "$work/explain"

reject_trace() {
    expected=$1
    status=0
    "$work/read" < "$work/invalid.trace" > "$work/actual" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/actual" ]
    grep -Fq -- "$expected" "$work/error"
}

for tag in '\000' '\004'; do
    head -c -8 "$work/answers.trace" > "$work/invalid.trace"
    printf '%b\000\000\000\000\000\000\000' "$tag" >> "$work/invalid.trace"
    reject_trace -2001
done

sed 's/Yes, No, Maybe/Maybe, No, Yes/' "$work/write.aila" > "$work/reordered.aila"
"$compiler" --safe "$work/reordered.aila" -o "$work/reordered"
"$work/reordered" > "$work/invalid.trace"
reject_trace -2002

reject() {
    message=$1
    cat > "$work/invalid.aila"
    status=0
    "$compiler" --safe --check "$work/invalid.aila" > "$work/actual" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    grep -Fq "$message" "$work/error"
}

reject 'ENUM006 a condition needs a boolean' <<'AILA'
enum Answer { Yes, No, Maybe }
const answer = Answer.Maybe;
if (answer) { fail(); }
AILA
reject 'ENUM006 a condition needs a boolean' <<'AILA'
enum Answer { Yes, No, Maybe }
write(!recommendation());
function recommendation() -> Answer { return Answer.Maybe; }
AILA
reject "ENUM003 missing match arm for variant 'Maybe'" <<'AILA'
enum Answer { Yes, No, Maybe }
const answer = Answer.Maybe;
match answer { Answer.Yes {} Answer.No {} }
AILA
reject "ENUM002 duplicate enum variant or match arm 'Maybe'" <<'AILA'
enum Answer { Yes, No, Maybe }
match Answer.Maybe { Answer.Yes {} Answer.No {} Answer.Maybe {} Answer.Maybe {} }
AILA
reject 'ENUM004 all match arms must use the same enum' <<'AILA'
enum Answer { Yes, No, Maybe }
match Answer.Maybe { Answer.Yes {} Answer.No {} Truth3.Maybe {} }
AILA
reject 'ENUM005 use a named enum variant' <<'AILA'
enum Answer { Yes, No, Maybe }
const forged = Answer(3);
AILA
reject 'TYPE002 cannot expose' <<'AILA'
enum Answer { Yes, No, Maybe }
const weight = Answer.Maybe as i64;
AILA
reject 'TYPE010 ordering requires numeric values' <<'AILA'
enum Answer { Yes, No, Maybe }
write(Answer.Maybe < Answer.Yes);
AILA

cat > "$work/types.aila" <<'AILA'
export enum Choice { First, Second }
enum Hidden { Private }
export function choice() -> Choice { return Choice.Second; }
AILA
cat > "$work/exports.aila" <<'AILA'
export { Choice as PublicChoice, choice } from "./types.aila";
AILA
cat > "$work/consumer.aila" <<'AILA'
import { PublicChoice as Selection, choice } from "./exports.aila";
import { Choice as Original } from "./types.aila";

class Reader {
    init() {}

    public method selected(view self) -> Selection { return choice(); }
}

const reader = new Reader();
const selected: Original = reader.selected();
match selected {
    Selection.First { fail(); }
    Original.Second { write("second\n"); }
}
if (selected !== Selection.Second) { fail(); }
AILA
"$compiler" --safe "$work/consumer.aila" -o "$work/consumer"
"$work/consumer" > "$work/actual"
grep -Fxq second "$work/actual"
reject "unit does not export 'Hidden'" <<'AILA'
import { Hidden } from "./types.aila";
AILA
reject "ENUM003 missing match arm for variant 'Second'" <<'AILA'
import { Choice } from "./types.aila";
match Choice.First { Choice.First {} }
AILA
reject 'ENUM004 all match arms must use the same enum' <<'AILA'
import { Choice } from "./types.aila";
enum Local { First, Second }
match Choice.First { Choice.First {} Local.Second {} }
AILA

printf '%s\n' 'native enums ok'
