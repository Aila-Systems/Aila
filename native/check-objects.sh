#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

reject() {
    diagnostic=$1
    source=$2
    shift 2
    status=0
    "$compiler" --safe --check "$source" "$@" > "$work/out" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/out" ]
    if ! grep -Fq "$diagnostic" "$work/error"; then
        cat "$work/error" >&2
        return 1
    fi
}

cat > "$work/ownership.aila" <<'AIL'
class Counter { init() {} }
function visit(use object: Counter) -> i64 { return 5; }
function consume(take object: Counter) -> i64 { return 7; }
const new = 11;
const class = 2;
const object = new Counter();
if (visit(use object) !== 5 || consume(give object) !== 7 || new + class !== 13) { fail(); }
write("class ownership ok\n");
AIL
"$compiler" --safe "$work/ownership.aila" -o "$work/ownership"
[ "$("$work/ownership")" = 'class ownership ok' ]
printf '%s\n' 'consume(give object);' >> "$work/ownership.aila"
reject 'OWN007 resource is not live on every path to this operation' "$work/ownership.aila"

cat > "$work/task.aila" <<'AIL'
class Counter { init() {} }
function worker(take object: Counter) { return 0; }
const object = new Counter();
match spawn worker(give object) {
    Started(task) { join(give task); }
    NotStarted(error, returned) { fail(); }
}
AIL
reject "OOP002 task transfer needs a field transport for 'Counter'" "$work/task.aila"

printf '%s\n' 'record Counter { value: i64 }' 'const object = new Counter();' > "$work/wrong.aila"
reject "OOP001 expected a class 'Counter'" "$work/wrong.aila"
printf '%s\n' 'Contextual class and new syntax, class ownership and task boundary verified.'

cat > "$work/fields.aila" <<'AIL'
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
"$compiler" --safe "$work/fields.aila" -o "$work/fields"
[ "$("$work/fields")" = 'private fields initialized' ]
printf '%s\n' 'first.value;' >> "$work/fields.aila"
reject "OOP004 private object field 'value'" "$work/fields.aila"

cat > "$work/missing.aila" <<'AIL'
class Counter {
    value: i64;
    init(flag) { if (flag) { self.value = 1; } }
}
AIL
reject "OOP008 field is not initialized on every path 'value'" "$work/missing.aila"
cat > "$work/repeated.aila" <<'AIL'
class Counter {
    value: i64;
    init(flag) {
        self.value = 1;
        if (flag) { self.value = 2; }
    }
}
AIL
reject "OOP009 initialization may repeat for field 'value'" "$work/repeated.aila"
cat > "$work/escape.aila" <<'AIL'
class Counter {
    init() { viaHelper(use self); }
}
function viaHelper(use object: Counter) {}
AIL
reject "OOP010 cannot lend or move the object during initialization" "$work/escape.aila"

cat > "$work/aila.toml" <<'TOML'
[package]
name = "object-cleanup-check"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/bytes"]
TOML
touch "$work/payload"
cat > "$work/cleanup.aila" <<'AIL'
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
"$compiler" --manifest-path "$work/aila.toml" "$work/cleanup.aila" -o "$work/cleanup" 2> "$work/compiler.err"
[ "$(cd "$work" && ulimit -n 32 && ./cleanup 2>run.err)" = 'nested object cleanup ok' ]
[ ! -s "$work/run.err" ]
printf '%s\n' 'Private fields, constructor flow and nested resource cleanup verified.'

cat > "$work/methods.aila" <<'AIL'
class Counter {
    value: i64;
    init(initial: i64) { self.value = initial; }
    method doubled(view self) -> i64 { return self.value * 2; }
    public method size(view self) -> i64 { return self.doubled(); }
    public method reset(use self, value: i64) { self.value = value; }
    public method finish(take self) -> i64 { return self.value; }
}
function total(view left: Counter, view right: Counter) -> i64 { return left.size() + right.size(); }

const counter = new Counter(7);
if (counter.size() !== 14) { fail(); }
(use counter).reset(8);
if (total(view counter, view counter) !== 32 || (give counter).finish() !== 8) { fail(); }
write("receiver modes ok\n");
AIL
"$compiler" --safe "$work/methods.aila" -o "$work/methods"
[ "$("$work/methods")" = 'receiver modes ok' ]
cp "$work/methods.aila" "$work/private-method.aila"
printf '%s\n' 'const other = new Counter(1);' 'other.doubled();' >> "$work/private-method.aila"
reject "OOP015 private object method 'doubled'" "$work/private-method.aila"
sed 's/reset(use self/reset(view self/' "$work/methods.aila" > "$work/view-write.aila"
reject 'OOP013 a view cannot mutate or transfer the object' "$work/view-write.aila"
sed 's/(use counter).reset(8)/counter.reset(8)/' "$work/methods.aila" > "$work/use-marker.aila"
reject 'OOP019 argument mode must match view, use or take' "$work/use-marker.aila"
cat > "$work/mixed-borrows.aila" <<'AIL'
class Counter {}
function mix(view left: Counter, use right: Counter) {}
const counter = new Counter();
mix(view counter, use counter);
AIL
reject 'OWN005 resource appears twice in this call' "$work/mixed-borrows.aila"
printf '%s\n' 'Public and private methods, read-only views and exclusive receivers verified.'

for unit in road rail; do
    mkdir -p "$work/$unit/src"
    cat > "$work/$unit/aila.toml" <<EOF
[package]
name = "$unit"
version = "0.1.0"
mode = "safe"
EOF
    printf '%s\n' 'export { Meter } from "./units.aila";' > "$work/$unit/src/lib.aila"
    cat > "$work/$unit/src/units.aila" <<'AIL'
export class Meter {
    value: i64;
    init(value: i64) { self.value = value; }
    public method size(view self) -> i64 { return self.value; }
}
AIL
done
mkdir -p "$work/app/src"
cat > "$work/app/aila.toml" <<'TOML'
[package]
name = "object-client"
version = "0.1.0"
mode = "safe"

[dependencies]
road = { path = "../road" }
rail = { path = "../rail" }
TOML
cat > "$work/app/src/main.aila" <<'AIL'
import { Meter as Road } from "road";
import { Meter as Rail } from "rail";

function size(view meter: Road) -> i64 { return meter.size(); }
const road = new Road(17);
const rail = new Rail(29);
if (size(view road) !== 17 || rail.size() !== 29) { fail(); }
write("package object types ok\n");
AIL
"$compiler" --package --manifest-path "$work/app/aila.toml" -o "$work/client"
[ "$("$work/client")" = 'package object types ok' ]
printf '%s\n' 'road.value;' >> "$work/app/src/main.aila"
reject "OOP004 private object field 'value'" "$work/app/src/main.aila" --manifest-path "$work/app/aila.toml"
sed -i '$d' "$work/app/src/main.aila"
printf '%s\n' 'size(view rail);' >> "$work/app/src/main.aila"
reject "TYPE001 expected 'road::src/units.aila::Meter', found 'rail::src/units.aila::Meter'" \
    "$work/app/src/main.aila" --manifest-path "$work/app/aila.toml"
printf '%s\n' 'Package classes, re-exports and qualified type diagnostics verified.'

sed -n '/^```aila$/,/^```$/p' tech_doc/BACKLOG-OOP.md |
    sed -e '/^```/d' -e '/^protocol Measure {/,/^}/d' -e '/Measure/d' -e '/throughProtocol/d' > "$work/inheritance.aila"
"$compiler" --safe "$work/inheritance.aila" -o "$work/inheritance"
"$work/inheritance"
sed -e 's/public override method size(view self) -> i64 { return super.size() \* 2; }/public override method size(view self) -> Bytes { return Bytes("x"); }/' \
    "$work/inheritance.aila" > "$work/wrong-override.aila"
reject "OOP028 override does not preserve its public signature 'size'" "$work/wrong-override.aila"
sed 's/public override method size/public method size/' "$work/inheritance.aila" > "$work/shadowed.aila"
reject "OOP026 method must explicitly override its public ancestor 'size'" "$work/shadowed.aila"
sed 's/^open class Page/class Page/' "$work/inheritance.aila" > "$work/closed-base.aila"
reject "OOP021 base class must be open 'Page'" "$work/closed-base.aila"
printf '%s\n' 'open class Page extends Page {}' > "$work/cycle.aila"
reject "OOP022 inheritance cycle for 'Page'" "$work/cycle.aila"
sed 's/init() { super.init(); }/init() {}/' "$work/inheritance.aila" > "$work/base-init.aila"
reject "OOP023 super.init must be the first action of the constructor" "$work/base-init.aila"

cat > "$work/reborrow.aila" <<'AIL'
protocol Setter { method set(use self, value: i64); }
open class Base {
    count: i64;
    init(value: i64) { self.count = value; }
    public method size(view self) -> i64 { return self.count; }
    public virtual method set(use self, value: i64) {
        if (value < 0) { throw 91; }
        self.count = value;
    }
    public method consume(take self) -> i64 { return self.count; }
}
impl Setter for Base;
class Child extends Base {
    offset: i64;
    init(value: i64, offset: i64) { super.init(value); self.offset = offset; }
    public method total(view self) -> i64 { return super.size() + self.offset; }
    public method reset(use self, value: i64) {
        try { super.set(value); self.offset = 1; }
        catch (error) { if (error !== 91) { throw error; } self.offset = 2; }
    }
    public method finish(take self) -> i64 { return super.consume(); }
}

function setProtocol(use owner: Setter, value: i64) { (use owner).set(value); }

const child = new Child(11, 5);
if (child.total() !== 16) { fail(); }
(use child).reset(-1);
if (child.total() !== 13) { fail(); }
(use child).reset(18);
if (child.total() !== 19) { fail(); }
try { setProtocol(use child, -1); fail(); }
catch (error) { if (error !== 91) { throw error; } }
if (child.total() !== 19) { fail(); }
setProtocol(use child, 20);
if (child.total() !== 21 || (give child).finish() !== 20) { fail(); }
write("super borrows and move ok\n");
AIL
"$compiler" --safe "$work/reborrow.aila" -o "$work/reborrow"
[ "$("$work/reborrow")" = 'super borrows and move ok' ]
"$compiler" --safe --release "$work/reborrow.aila" -o "$work/reborrow-release"
[ "$("$work/reborrow-release")" = 'super borrows and move ok' ]
sed 's/return super.consume();/super.consume(); return self.offset;/' "$work/reborrow.aila" > "$work/late-move.aila"
reject 'OOP025 a consuming super call must be the returned expression' "$work/late-move.aila"
printf '%s\n' 'Virtual calls, shared base layout, super dispatch and receiver restoration verified.'

python3 - "$work/inheritance.aila" "$work/reordered.aila" <<'PY'
from pathlib import Path
import re
import sys

source, output = map(Path, sys.argv[1:])
program = source.read_text()
classes = re.findall(r"^(?:open )?class .*?^}", program, re.MULTILINE | re.DOTALL)
assert len(classes) == 3
remainder = program[program.index(classes[-1]) + len(classes[-1]):]
output.write_text("\n\n".join(reversed(classes)) + remainder)
PY
"$compiler" --safe "$work/reordered.aila" -o "$work/reordered"
"$work/reordered"
printf '%s\n' 'open class First extends Second {}' 'open class Second extends First {}' > "$work/cyclic-bases.aila"
reject "OOP022 inheritance cycle for 'First'" "$work/cyclic-bases.aila"
sed 's/extends DoublePage/extends DoublePage, Page/' "$work/inheritance.aila" > "$work/multiple-bases.aila"
reject 'OOP029 a class has one immediate base' "$work/multiple-bases.aila"
sed 's/super.size()/super.absent()/' "$work/inheritance.aila" > "$work/no-super.aila"
reject "OOP024 super has no accessible parent implementation 'absent'" "$work/no-super.aila"
printf '%s\n' 'super.size();' > "$work/outside-super.aila"
reject "OOP024 super has no accessible parent implementation 'size'" "$work/outside-super.aila"
cat > "$work/partial-self.aila" <<'AIL'
open class Page {
    public virtual method size(view self) -> i64 { return 2; }
    init() { self.size(); }
}
class Child extends Page {
    init() { super.init(); }
    public override method size(view self) -> i64 { return 17; }
}
AIL
reject 'OOP010 cannot lend or move the object during initialization' "$work/partial-self.aila"
printf '%s\n' 'Declaration order and inheritance diagnostics verified.'

sed -n '/^```aila$/,/^```$/p' tech_doc/BACKLOG-OOP.md | sed '/^```/d' > "$work/protocol.aila"
"$compiler" --safe "$work/protocol.aila" -o "$work/protocol"
"$work/protocol"
"$compiler" --safe --release "$work/protocol.aila" -o "$work/protocol-release"
"$work/protocol-release"
cp "$work/protocol.aila" "$work/repeated-impl.aila"
printf '%s\n' 'impl Measure for Page;' >> "$work/repeated-impl.aila"
reject "OOP034 duplicate protocol conformance 'Measure'" "$work/repeated-impl.aila"
sed 's/method size(view self) -> i64;/method size(use self) -> i64;/' \
    "$work/protocol.aila" > "$work/wrong-protocol.aila"
reject "OOP033 protocol method has an incompatible signature 'size'" "$work/wrong-protocol.aila"
sed 's/method size(view self) -> i64;/method unavailable(view self) -> i64;/' \
    "$work/protocol.aila" > "$work/missing-protocol.aila"
reject "OOP032 conformance needs a public method 'unavailable'" "$work/missing-protocol.aila"
printf '%s\n' 'protocol Measure {}' 'const value = new Measure();' > "$work/new-protocol.aila"
reject "OOP001 expected a class 'Measure'" "$work/new-protocol.aila"

mkdir -p "$work/decoder-api/src"
cat > "$work/decoder-api/aila.toml" <<'TOML'
[package]
name = "decoder-api"
version = "0.1.0"
mode = "safe"
TOML
cat > "$work/decoder-api/src/lib.aila" <<'AIL'
export protocol Decoder { method decode(view self, byte: i64) -> i64; }
export function decode(view reader: Decoder, byte: i64) -> i64 { return reader.decode(byte); }
AIL
sha256sum "$work/decoder-api/src/lib.aila" > "$work/decoder-api.sha256"

for number in 1 2 3; do
    mkdir -p "$work/decoder-$number/src"
    cat > "$work/decoder-$number/aila.toml" <<EOF
[package]
name = "decoder-$number"
version = "0.1.0"
mode = "safe"

[dependencies]
api = { path = "../decoder-api" }
EOF
    cat > "$work/decoder-$number/src/lib.aila" <<EOF
import { Decoder } from "api";
export class Format {
    public method decode(view self, byte: i64) -> i64 { return byte + $number; }
}
impl Decoder for Format;
EOF
done

mkdir -p "$work/decoding/src"
cat > "$work/decoding/aila.toml" <<'TOML'
[package]
name = "decoding"
version = "0.1.0"
mode = "safe"

[dependencies]
api = { path = "../decoder-api" }
one = { path = "../decoder-1" }
two = { path = "../decoder-2" }
TOML
cat > "$work/decoding/src/main.aila" <<'AIL'
import { decode } from "api";
import { Format as First } from "one";
import { Format as Second } from "two";

const first = new First();
const second = new Second();
if (decode(view first, 12) !== 13 || decode(view second, 12) !== 14) { fail(); }
AIL
"$compiler" --package --manifest-path "$work/decoding/aila.toml" -o "$work/decode"
"$work/decode"
"$compiler" --release --package --manifest-path "$work/decoding/aila.toml" -o "$work/decode-release"
"$work/decode-release"
printf '%s\n' 'three = { path = "../decoder-3" }' >> "$work/decoding/aila.toml"
cat >> "$work/decoding/src/main.aila" <<'AIL'
import { Format as Third } from "three";
const third = new Third();
if (decode(view third, 12) !== 15) { fail(); }
AIL
"$compiler" --package --manifest-path "$work/decoding/aila.toml" -o "$work/decode"
"$work/decode"
"$compiler" --release --package --manifest-path "$work/decoding/aila.toml" -o "$work/decode-release"
"$work/decode-release"
sed -i 's/return byte + 3;/if (byte < 0) { throw 73; } return byte + 3;/' "$work/decoder-3/src/lib.aila"
cat >> "$work/decoding/src/main.aila" <<'AIL'
try { decode(view third, -1); fail(); }
catch (error) { if (error !== 73) { throw error; } }
if (decode(view first, 15) !== 16 || decode(view third, 15) !== 18) { fail(); }
AIL
"$compiler" --release --package --manifest-path "$work/decoding/aila.toml" -o "$work/decode-release"
"$work/decode-release"
sha256sum --check --status "$work/decoder-api.sha256"
cat >> "$work/decoding/src/main.aila" <<'AIL'
import { Decoder } from "api";
impl Decoder for Third;
AIL
reject 'OOP031 conformance belongs in the class package' "$work/decoding/src/main.aila" --manifest-path "$work/decoding/aila.toml"
printf '%s\n' 'Protocol dispatch, inherited conformance and independent third implementation verified.'

sed -i 's/export class Format/export open class Format/; s/public method decode/public virtual method decode/' \
    "$work/decoder-1/src/lib.aila"
printf '%s\n' 'parent = { path = "../decoder-1" }' >> "$work/decoder-3/aila.toml"
cat > "$work/decoder-3/src/lib.aila" <<'AIL'
import { Format as Parent } from "parent";
export class Format extends Parent {
    init() { super.init(); }
    public override method decode(view self, byte: i64) -> i64 { return super.decode(byte) + 2; }
}
AIL
sed -i '/^try { decode(view third/,$d' "$work/decoding/src/main.aila"
"$compiler" --package --manifest-path "$work/decoding/aila.toml" -o "$work/decode"
"$work/decode"
"$compiler" --release --package --manifest-path "$work/decoding/aila.toml" -o "$work/decode-release"
"$work/decode-release"

cat > "$work/owned-protocol.aila" <<'AIL'
import { openRead } from "std/bytes";
protocol Closer { method finish(take self) -> i64; }
open class Base {
    init() {}
    public virtual method finish(take self) -> i64 { return 1; }
}
impl Closer for Base;
class Child extends Base {
    file: File;
    init(take file: File) { super.init(); self.file = give file; }
    public override method finish(take self) -> i64 { return super.finish(); }
}
const path = Bytes("payload");
let trial = 0;
while (trial < 300) {
    const file = openRead(path);
    const owner = new Child(give file);
    const service: Closer = give owner;
    if ((give service).finish() !== 1) { fail(); }
    trial = trial + 1;
}
AIL
"$compiler" --manifest-path "$work/aila.toml" "$work/owned-protocol.aila" -o "$work/owned-protocol" 2>"$work/compiler.err"
(cd "$work" && ulimit -n 32 && ./owned-protocol 2> run.err)
[ ! -s "$work/run.err" ]
"$compiler" --release --manifest-path "$work/aila.toml" "$work/owned-protocol.aila" -o "$work/owned-protocol-release"
(cd "$work" && ulimit -n 32 && ./owned-protocol-release 2> release.err)
[ ! -s "$work/release.err" ]
printf '%s\n' 'Cross-package inheritance and cleanup through consuming protocol dispatch verified.'

printf 'A' > "$work/payload"
cat > "$work/owned-fields.aila" <<'AIL'
import { openRead, readInto, bufferByteAt } from "std/bytes";

class Input {
    file: File;
    buffer: Buffer<Byte>;
    init(take file: File) {
        self.file = give file;
        self.buffer = Buffer.bytes(1);
    }
    public method read(use self) -> i64 io {
        if (readInto(use self.file, use self.buffer, 1) !== 1) { fail(); }
        return bufferByteAt(use self.buffer, 0);
    }
    public method capacity(view self) -> i64 { return 1; }
}
class Box {
    input: Input;
    init(take file: File) { self.input = new Input(give file); }
    public method next(use self) -> i64 io { return (use self.input).read(); }
    public method capacity(view self) -> i64 { return self.input.capacity(); }
}

const file = openRead(Bytes("payload"));
const owner = new Box(give file);
if (owner.capacity() !== 1 || (use owner).next() !== 65) { fail(); }
AIL
"$compiler" --manifest-path "$work/aila.toml" "$work/owned-fields.aila" -o "$work/owned-fields" 2>"$work/compiler.err"
(cd "$work" && ./owned-fields)
sed 's/public method next(use self)/public method next(view self)/' "$work/owned-fields.aila" > "$work/view-fields.aila"
reject 'OOP013 a view cannot mutate or transfer the object' "$work/view-fields.aila" --manifest-path "$work/aila.toml"
sed 's/readInto(use self.file, use self.buffer, 1)/readInto(give self.file, use self.buffer, 1)/' \
    "$work/owned-fields.aila" > "$work/move-field.aila"
reject 'OOP038 an owned field can be borrowed through its instance' "$work/move-field.aila" --manifest-path "$work/aila.toml"
printf '%s\n' 'Scoped borrowing through composed File, Buffer and class fields verified.'

cat > "$work/constructor-failures.aila" <<'AIL'
import { close, openRead } from "std/bytes";

open class Base {
    first: File;
    init(take file: File, stage: i64) {
        self.first = give file;
        if (stage === 1) { throw 81; }
    }
}
class Derived extends Base {
    second: File;
    init(take first: File, take second: File, stage: i64) {
        super.init(give first, stage);
        self.second = give second;
        if (stage === 2) { throw 82; }
    }
}
function rejectArgument() -> i64 { throw 80; }

const path = Bytes("payload");
const first = openRead(path);
const second = openRead(path);
try { const unused = new Derived(give first, give second, rejectArgument()); }
catch (error) {
    if (error !== 80 || close(give first) !== 0 || close(give second) !== 0) { fail(); }
}

let trial = 0;
while (trial < 1000) {
    const a = openRead(path);
    const b = openRead(path);
    const stage = 1 + trial % 2;
    try { const unused = new Derived(give a, give b, stage); fail(); }
    catch (error) { if (error !== 80 + stage) { throw error; } }
    trial = trial + 1;
}
AIL
"$compiler" --manifest-path "$work/aila.toml" "$work/constructor-failures.aila" -o "$work/constructor-failures" 2>"$work/compiler.err"
(cd "$work" && ulimit -n 32 && ./constructor-failures 2>run.err)
[ ! -s "$work/run.err" ]
printf '%s\n' 'Argument evaluation, base failure and derived failure preserve resource ownership.'
