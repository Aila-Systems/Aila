#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

reject() {
    diagnostic=$1
    source=$2
    status=0
    "$compiler" --safe --check "$source" > "$work/out" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/out" ]
    grep -Fq "$diagnostic" "$work/error"
}

cat > "$work/ownership.ail" <<'AIL'
class Counter { init() {} }
function visit(use object: Counter) -> i64 { return 5; }
function consume(take object: Counter) -> i64 { return 7; }
const new = 11;
const class = 2;
const object = new Counter();
if (visit(use object) !== 5 || consume(give object) !== 7 || new + class !== 13) { fail(); }
write("class ownership ok\n");
AIL
"$compiler" --safe "$work/ownership.ail" -o "$work/ownership"
[ "$("$work/ownership")" = 'class ownership ok' ]
printf '%s\n' 'consume(give object);' >> "$work/ownership.ail"
reject 'OWN007 resource is not live on every path to this operation' "$work/ownership.ail"

cat > "$work/task.ail" <<'AIL'
class Counter { init() {} }
function worker(take object: Counter) { return 0; }
const object = new Counter();
match spawn worker(give object) {
    Started(task) { join(give task); }
    NotStarted(error, returned) { fail(); }
}
AIL
reject "OOP002 task transfer needs a field transport for 'Counter'" "$work/task.ail"

printf '%s\n' 'record Counter { value: i64 }' 'const object = new Counter();' > "$work/wrong.ail"
reject "OOP001 expected a class 'Counter'" "$work/wrong.ail"
printf '%s\n' 'Contextual class and new syntax, class ownership and task boundary verified.'
