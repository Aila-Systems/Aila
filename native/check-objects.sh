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

cat > "$work/fields.ail" <<'AIL'
class Counter {
    value: i64;
    init(initial: i64) {
        if (initial > 0) {
            self.value = initial;
            return;
        } else { self.value = 0; }
        if (self.value !== 0) { fail(); }
    }
}
const first = new Counter(8);
const second = new Counter(-1);
write("private fields initialized\n");
AIL
"$compiler" --safe "$work/fields.ail" -o "$work/fields"
[ "$("$work/fields")" = 'private fields initialized' ]
printf '%s\n' 'first.value;' >> "$work/fields.ail"
reject "OOP004 private object field 'value'" "$work/fields.ail"

cat > "$work/missing.ail" <<'AIL'
class Counter {
    value: i64;
    init(flag) { if (flag) { self.value = 1; } }
}
AIL
reject "OOP008 field is not initialized on every path 'value'" "$work/missing.ail"
cat > "$work/repeated.ail" <<'AIL'
class Counter {
    value: i64;
    init(flag) {
        self.value = 1;
        if (flag) { self.value = 2; }
    }
}
AIL
reject "OOP009 initialization may repeat for field 'value'" "$work/repeated.ail"
cat > "$work/escape.ail" <<'AIL'
class Counter {
    init() { viaHelper(use self); }
}
function viaHelper(use object: Counter) {}
AIL
reject "OOP010 cannot lend or move the object during initialization" "$work/escape.ail"

cat > "$work/ailang.toml" <<'TOML'
[package]
name = "object-cleanup-check"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/bytes"]
TOML
touch "$work/payload"
cat > "$work/cleanup.ail" <<'AIL'
import { openRead } from "std/bytes";

class Input {
    file: File;
    init(take file: File) { self.file = give file; }
}

class Container {
    input: Input;
    value: i64;
    init(take file: File, complete: i64) {
        self.input = new Input(give file);
        if (!complete) { throw 81; }
        self.value = 1;
    }
}

const path = Bytes("payload");
let trial = 0;
while (trial < 5000) {
    const file = openRead(path);
    if (trial % 2) {
        try { const incomplete = new Container(give file, false); fail(); }
        catch (error) { if (error !== 81) { throw error; } }
    } else { const complete = new Container(give file, true); }
    trial = trial + 1;
}
write("nested object cleanup ok\n");
AIL
"$compiler" --manifest-path "$work/ailang.toml" "$work/cleanup.ail" -o "$work/cleanup" 2> "$work/compiler.err"
[ "$(cd "$work" && ulimit -n 32 && ./cleanup 2>run.err)" = 'nested object cleanup ok' ]
[ ! -s "$work/run.err" ]
printf '%s\n' 'Private fields, constructor flow and nested resource cleanup verified.'
