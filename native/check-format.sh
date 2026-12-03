#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=$PWD
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

format() { "$project/native/aila" fmt "$@"; }

cat > "$work/script.rough" <<'AILA'
import{lookup as check}from "./missing.aila"; // keep  import comment
// Keep this note with the function.
function  decide (x :i64)->i64
{
const bytes=Bytes("ёж\n\\\"");
if(!(x<0)){
return check (x,
  1 + (2*3));
}
else{
/* keep
this indentation */
return  - 1;
}
}

function wait_for_workers () {
join   all ( give first ,give second ) ;
}
AILA
cat > "$work/script.expected" <<'AILA'
import { lookup as check } from "./missing.aila"; // keep  import comment

// Keep this note with the function.
function decide(x: i64) -> i64 {
    const bytes = Bytes("ёж\n\\\"");
    if (!(x < 0)) {
        return check(x,
            1 + (2 * 3));
    } else {
        /* keep
this indentation */
        return -1;
    }
}

function wait_for_workers() {
    join all(give first, give second);
}
AILA
cat > "$work/asm.rough" <<'AILA'
function emit(){
!#asm x86_64
    /* The next line is part of this comment.
    !#asm
    */
      mov r10d, ${value(  2 )}
      xor r9d, r9d
    !#asm
return  1;
}
AILA
cat > "$work/asm.expected" <<'AILA'
function emit() {
    !#asm x86_64
    /* The next line is part of this comment.
    !#asm
    */
      mov r10d, ${value(  2 )}
      xor r9d, r9d
    !#asm
    return 1;
}
AILA
format - < "$work/asm.rough" > "$work/asm.actual"
cmp "$work/asm.expected" "$work/asm.actual"
format --dialect script --check - < "$work/asm.actual"
cat > "$work/wrapped.rough" <<'AILA'
function adjust(value: i64,
factor: i64) -> i64 {
if (value > 0
&& factor > 0) {
return value * factor;
}
return 0;
}
AILA
cat > "$work/wrapped.expected" <<'AILA'
function adjust(value: i64,
    factor: i64) -> i64 {
    if (value > 0
        && factor > 0) {
        return value * factor;
    }
    return 0;
}
AILA
format --dialect script - < "$work/wrapped.rough" > "$work/wrapped.actual"
cmp "$work/wrapped.expected" "$work/wrapped.actual"
format --dialect script --check - < "$work/wrapped.actual"
cat > "$work/core.rough" <<'CORE'
   # The comment keeps  its spacing.
 rule start lit 0 65
write   0   halt
CORE
cat > "$work/core.expected" <<'CORE'
# The comment keeps  its spacing.
rule start
  lit 0 65
  write 0
  halt
CORE
cat > "$work/packet.rough" <<'POLICY'
 rule   fresh  on Packet
given     packet.measured_at > position.measured_at # keep  this
    replace position with packet
   property no_stale on   Packet
require   after.measured_at >= before.measured_at
POLICY
cat > "$work/packet.expected" <<'POLICY'
rule fresh on Packet
  given packet.measured_at > position.measured_at # keep  this
  replace position with packet

property no_stale on Packet
  require after.measured_at >= before.measured_at
POLICY
cat > "$work/probe.rough" <<'POLICY'
  rule outage on   Probe
given before.status == Up
 and  probe.failures >= 3
  replace   status with Down
 emit IncidentOpened
   property opens_once on Probe
given emitted.incident == IncidentOpened
 require before.status == Up
POLICY
cat > "$work/probe.expected" <<'POLICY'
rule outage on Probe
  given before.status == Up
  and probe.failures >= 3
  replace status with Down
  emit IncidentOpened

property opens_once on Probe
  given emitted.incident == IncidentOpened
  require before.status == Up
POLICY
for dialect in script core packet probe; do
    format - < "$work/$dialect.rough" > "$work/$dialect.actual"
    diff -u "$work/$dialect.expected" "$work/$dialect.actual"
    format --dialect "$dialect" - < "$work/$dialect.actual" > "$work/$dialect.second"
    cmp "$work/$dialect.second" "$work/$dialect.actual"
done
printf 'export   enum  Choice{First,Second}\n' | format - > "$work/enum.actual"
printf 'export enum Choice { First, Second }\n' > "$work/enum.expected"
cmp "$work/enum.expected" "$work/enum.actual"
printf 'write  ("ok") ;\r\n' | format - > "$work/crlf"
printf 'write("ok");\n' > "$work/lf"
cmp "$work/crlf" "$work/lf"
printf '  \n\n' | format - > "$work/empty"
[ ! -s "$work/empty" ]

source="$work/source with spaces.aila"
cp "$work/script.rough" "$source"
chmod 0640 "$source"
inode=$(stat -c '%i' "$source")
status=0
format --check "$source" > "$work/check" || status=$?
[ "$status" -eq 1 ]
grep -Fxq "$source" "$work/check"
cmp "$source" "$work/script.rough"
[ "$(stat -c '%i' "$source")" = "$inode" ]
format "$source"
cmp "$source" "$work/script.expected"
[ "$(stat -c '%a' "$source")" = 640 ]
inode=$(stat -c '%i' "$source")
format "$source"
[ "$(stat -c '%i' "$source")" = "$inode" ]
format --check "$source"

printf 'let value = 1;\nfunction broken() { return ; let x = ; }\n' > "$work/invalid.aila"
cp "$work/invalid.aila" "$work/old-invalid"
inode=$(stat -c '%i' "$work/invalid.aila")
status=0
format "$work/invalid.aila" 2> "$work/diagnostic" || status=$?
[ "$status" -eq 2 ]
grep -Fq "$work/invalid.aila:2:38:" "$work/diagnostic"
cmp "$work/invalid.aila" "$work/old-invalid"
[ "$(stat -c '%i' "$work/invalid.aila")" = "$inode" ]
status=0
printf '\nrule start\nmadeup 0\n' | format --dialect core - 2> "$work/diagnostic" || status=$?
[ "$status" -eq 2 ]
grep -Fxq '<stdin>:3: unknown Core instruction' "$work/diagnostic"
status=0
sed 's/position.measured_at #/time.unknown #/' "$work/packet.rough" | format - > "$work/bad-packet" 2> "$work/diagnostic" || status=$?
[ "$status" -eq 2 ]
[ ! -s "$work/bad-packet" ]
grep -Fxq '<stdin>:2: invalid time field or comparison' "$work/diagnostic"
status=0
sed '/^ emit /d' "$work/probe.rough" | format - > "$work/bad-probe" 2> "$work/diagnostic" || status=$?
[ "$status" -eq 2 ]
[ ! -s "$work/bad-probe" ]
grep -Eq '^<stdin>:[0-9]+: expected emit in rule$' "$work/diagnostic"

cat > "$work/behavior.aila" <<'AILA'
enum Result{Yes,No}
record Point{x:i64,y:i64}
function difference (point:Point)->i64{
  try{
    if(point.y<0){throw  12;}
    return (point.x - (0 - point.y))*2;
  }catch(code){return code;}
}
const data=Point { y:3,x: 2};
const expected=difference(data) === 10;
const answer=Result.Yes;
match answer{ Result.Yes{ if(expected){write("ok\n");} }Result.No{fail();} }
AILA
"$project/native/aila" compile "$work/behavior.aila" "$work/before"
format "$work/behavior.aila"
format --check "$work/behavior.aila"
"$project/native/aila" compile "$work/behavior.aila" "$work/after"
"$work/before" > "$work/behavior.before"
"$work/after" > "$work/behavior.after"
grep -Fxq ok "$work/behavior.before"
cmp "$work/behavior.before" "$work/behavior.after"

cp tests/native/type-collections.aila "$work/collections.aila"
format "$work/collections.aila"
format --check "$work/collections.aila"
"$project/native/aila" compile "$work/collections.aila" "$work/collections"
"$work/collections" > "$work/collections.actual"
grep -Fxq 'collections ok' "$work/collections.actual"

workspace="$work/workspace with spaces"
first="$workspace/first package"
second="$workspace/second package"
mkdir -p "$first/src/vendor" "$first/fixtures" "$first/generated output" "$second/src" "$workspace/standalone"
cat > "$workspace/aila.toml" <<'TOML'
[workspace]
members = ["first package", "second package"]
target-dir = "first package/generated output"
TOML
cat > "$first/aila.toml" <<'TOML'
[package]
name = "first"
version = "0.1.0"

[dependencies]
unavailable = { path = "../unavailable" }
TOML
printf '[package]\nname = "second"\nversion = "0.1.0"\n' > "$second/aila.toml"
printf '[package]\nname = "vendored"\nversion = "0.1.0"\n' > "$first/src/vendor/aila.toml"
printf 'fixtures/*.aila\n' > "$first/.ailafmtignore"
printf 'second package/skipped-*.aila\n' > "$workspace/.ailafmtignore"
printf 'standalone\n' > "$workspace/.ailafmtpaths"
for excluded in "$first/src/vendor/invalid.aila" "$first/fixtures/invalid.aila" \
    "$first/generated output/result.aila" "$second/skipped-source.aila"; do
    cp "$work/old-invalid" "$excluded"
done
ln -s "$first/fixtures/invalid.aila" "$second/src/symlink.aila"
cp "$work/script.rough" "$first/src/main.aila"
cp "$work/script.rough" "$second/src/main.aila"
cp "$work/core.rough" "$workspace/standalone/example.aila"

format -p first --manifest-path "$workspace/aila.toml"
cmp "$work/script.expected" "$first/src/main.aila"
cmp "$work/script.rough" "$second/src/main.aila"
cmp "$work/core.rough" "$workspace/standalone/example.aila"
format --workspace --manifest-path "$workspace/aila.toml"
cmp "$work/script.expected" "$second/src/main.aila"
cmp "$work/core.expected" "$workspace/standalone/example.aila"
format --check --workspace --manifest-path "$workspace/aila.toml"
(cd "$workspace" && format --check)
for excluded in "$first/src/vendor/invalid.aila" "$first/fixtures/invalid.aila" \
    "$first/generated output/result.aila" "$second/skipped-source.aila"; do
    cmp "$work/old-invalid" "$excluded"
done
if find "$work" -name '.aila-fmt.*' -print | grep -q .; then exit 1; fi
printf '%s\n' 'Native formatter golden, idempotence, diagnostics, behavior and package selection checks passed.'
