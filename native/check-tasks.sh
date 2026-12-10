#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=$PWD
compiler=$(realpath "${1:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

mkdir -p "$work/safe/src"
manifest=$work/safe/aila.toml
cat > "$manifest" <<'TOML'
[package]
name = "checked-tasks"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/bytes"]
TOML
printf %s 'test content' > "$work/safe/file"
cat > "$work/safe/src/worker.aila" <<'AILA'
import { appendBytes, setBufferByte } from "std/bytes";
export function expand(take buffer: Buffer<Byte>, suffix: Bytes) -> Buffer<Byte> {
    appendBytes(use buffer, suffix);
    return give buffer;
}

export function fill(value: Bytes) -> Buffer<Byte> {
    const buffer = Buffer.bytes(64);
    appendBytes(use buffer, value);
    setBufferByte(use buffer, 0, 90);
    return give buffer;
}
AILA
cat > "$work/safe/src/main.aila" <<'AILA'
import { appendBytes, close, freeze, openRead, readInto } from "std/bytes";
import { expand, fill } from "./worker.aila";

record Count { value: i64 }
record Request { count: Count, name: Bytes }
function count(packet: Request) -> Request {
    return Request { count: Count { value: packet.count.value + 1 }, name: packet.name };
}

function relay(take buffer: Buffer<Byte>) -> Buffer<Byte> {
    match spawn expand(give buffer, Bytes("unused")) {
        Started(task) { return join(give task); }
        NotStarted(code, restored) {
            if (code !== -1014) { throw code; }
            appendBytes(use restored, Bytes(" restored"));
            return give restored;
        }
    }
}

function relayFile(take input: File) -> File { return give input; }
function error() { throw 77; }

const buffer = Buffer.bytes(32);
appendBytes(use buffer, Bytes("hello"));
match spawn expand(give buffer, Bytes(" world")) {
    Started(task) {
        const output = join(give task);
        if (freeze(give output) !== Bytes("hello world")) { fail(); }
    }
    NotStarted(code, restored) { throw code; }
}

const initial = Buffer.bytes(32);
appendBytes(use initial, Bytes("worker"));
match spawn relay(give initial) {
    Started(task) {
        const output = join(give task);
        if (freeze(give output) !== Bytes("worker restored")) { fail(); }
    }
    NotStarted(code, restored) { throw code; }
}

const backing = Bytes("0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef");
match spawn fill(backing) {
    Started(task) {
        const output = join(give task);
        if (freeze(give output) !== Bytes("Z123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")) { fail(); }
    }
    NotStarted(code) { throw code; }
}

const file = openRead(Bytes("file"));
match spawn relayFile(give file) {
    Started(task) {
        const input = join(give task);
        const bytes = Buffer.bytes(32);
        if (readInto(use input, use bytes, 32) !== 12 || close(give input) !== 0
            || freeze(give bytes) !== Bytes("test content")) { fail(); }
    }
    NotStarted(code, restored) { throw code; }
}

const request = Request { count: Count { value: 41 }, name: Bytes("record") };
match spawn count(request) {
    Started(task) {
        const result = join(give task);
        if (result.count.value !== 42 || result.name !== Bytes("record")) { fail(); }
    }
    NotStarted(code) { throw code; }
}

match spawn error() {
    Started(task) {
        try { join(give task); fail(); }
        catch (code) { if (code !== 77) { throw code; } }
    }
    NotStarted(code) { fail(); }
}
write("checked tasks ok\n");
AILA
AILAC="$compiler" "$project/native/aila" build --manifest-path "$manifest"
[ "$(cd "$work/safe" && timeout 12 ./target/debug/checked-tasks)" = 'checked tasks ok' ]

# Raw calls fill the native table and expose the descriptor only for this test.
cat > "$work/refusal.aila" <<'AILA'
import { appendBytes, close, freeze, openRead, readInto } from "std/bytes";
import { fileClose, fileOpen } from "std/fs";
function idle() { return 0; }
function relayBuffer(take buffer: Buffer<Byte>, stamp, take file: File) -> Buffer<Byte> { return give buffer; }
function relayFile(take file: File) -> File {
    write("discarded output");
    return give file;
}
function throws() { throw 99; }
function throwsWithFile(take file: File) { throw 80; }

let index = 0;
while (index < 64) {
    const task = spawn idle();
    memory[2000 + index] = task;
    index = index + 1;
}
const buffer = Buffer.bytes(8);
appendBytes(use buffer, Bytes("kept"));
const offered = openRead(Bytes("file"));
match spawn relayBuffer(give buffer, 42, give offered) {
    Started(task) { const unexpected = join(give task); fail(); }
    NotStarted(code, restored, restoredFile) {
        if (code !== -11 || freeze(give restored) !== Bytes("kept")) { fail(); }
        const prefix = Buffer.bytes(4);
        if (readInto(use restoredFile, use prefix, 4) !== 4 || close(give restoredFile) !== 0
            || freeze(give prefix) !== Bytes("test")) { fail(); }
    }
}
while (index > 0) {
    index = index - 1;
    join(memory[2000 + index]);
}

copyBytes(100, "file\0");
const fd = fileOpen(100);
if (fd < 3 || fileClose(fd) !== 0) { fail(); }
const file = openRead(Bytes("file"));
try {
    match spawn relayFile(give file) {
        Started(task) { throw 78; }
        NotStarted(code, restored) { throw code; }
    }
} catch (code) { if (code !== 78) { throw code; } }
if (fileClose(fd) !== -9) { fail(); }

const owned = openRead(Bytes("file"));
try {
    match spawn throwsWithFile(give owned) {
        Started(task) { join(give task); fail(); }
        NotStarted(code, restored) { throw code; }
    }
} catch (code) { if (code !== 80) { throw code; } }
if (fileClose(fd) !== -9) { fail(); }

try {
    match spawn throws() {
        Started(task) { throw 79; }
        NotStarted(code) { throw code; }
    }
} catch (code) { if (code !== 79) { throw code; } }
write("rollback and unwind ok\n");
AILA
"$compiler" "$work/refusal.aila" -o "$work/refusal"
[ "$(cd "$work/safe" && timeout 12 ../refusal 2> "$work/unwind")" = 'rollback and unwind ok' ]
[ "$(cat "$work/unwind")" = 'error discarding a task during cleanup: 99' ]

reject() {
    diagnostic=$1
    cat > "$work/wrong.aila"
    status=0
    "$compiler" --safe "$work/wrong.aila" -o "$work/rejected" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -e "$work/rejected" ]
    grep -Fq "$diagnostic" "$work/error"
}

reject "TASK002 scope can exit with an unjoined task 'task'" <<'AILA'
function idle() { return 1; }
match spawn idle() {
    Started(task) { if (read() >= 0) { join(give task); } }
    NotStarted(code) { throw code; }
}
AILA

reject "OWN007 resource is not live on every path to this operation 'task'" <<'AILA'
function idle() { return 1; }
match spawn idle() {
    Started(task) { join(give task); join(give task); }
    NotStarted(code) { throw code; }
}
AILA

reject "OWN007 resource is not live on every path to this operation 'buffer'" <<'AILA'
import { bufferLength } from "std/bytes";
function work(take buffer: Buffer<Byte>) { return 0; }
const buffer = Buffer.bytes(1);
match spawn work(give buffer) {
    Started(task) { join(give task); }
    NotStarted(code, restored) { bufferLength(use restored); }
}
bufferLength(use buffer);
AILA

reject "TASK003 a task can only be consumed by join(give task) or join all(give task, ...) 'task'" <<'AILA'
function idle() { return 1; }
match spawn idle() {
    Started(task) { const escaped = give task; }
    NotStarted(code) { throw code; }
}
AILA

reject "TASK004 a worker argument cannot borrow a resource 'buffer'" <<'AILA'
function work(use buffer: Buffer<Byte>) { return 0; }
const buffer = Buffer.bytes(1);
match spawn work(use buffer) {
    Started(task) { join(give task); }
    NotStarted(code) { throw code; }
}
AILA

cp ailac/tests/fixtures/task_scopes.aila "$work/safe/src/main.aila"
for profile in '' --release; do
    "$compiler" --manifest-path "$manifest" ${profile:+"$profile"} -o "$work/scopes"
    (cd "$work/safe" && timeout 12 "$work/scopes") > "$work/scopes.out" 2> "$work/scopes.err"
    printf '%s\n' 'scope stdout before failure' 'task scopes ok' | cmp - "$work/scopes.out"
    printf '%s\n' 'scope stderr before failure' | cmp - "$work/scopes.err"
done

cat > "$work/scopes-target.aila" <<'AILA'
function worker() -> i64 { return 73; }
const answer = scope worker();
AILA
for target in x86_64-pc-windows-msvc aarch64-apple-darwin wasm32-unknown-unknown; do
    status=0
    "$compiler" --safe --check --target "$target" "$work/scopes-target.aila" > "$work/output" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    grep -Fq "TARGET007 the selected target does not support 'scope'" "$work/error"
done

printf '%s\n' 'Checked spawn, ownership restoration, typed join and synchronous task scopes verified.'
