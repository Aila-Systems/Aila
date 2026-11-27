#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=$PWD
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export AILANGC="$compiler"
native/ailang build --manifest-path tools/build/ailang.toml --target-dir "$work/builder"
export AILANGBUILD="$work/builder/debug/ailang-build"
mkdir -p "$work/monitor/src" "$work/rules/src"

cat > "$work/monitor/ailang.toml" <<'TOML'
[package]
name = "monitor"
version = "0.1.0"
[dependencies]
rules = { path = "../rules" }
[generate.prefix]
tool = "src/generator.ail"
args = ["two words", "", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15", "16", "17"]
inputs = ["prefix.txt", "input1", "input2", "input3", "input4", "input5", "input6", "input7", "input8", "input9", "input10", "input11", "input12", "input13", "input14", "input15", "last.txt"]
output = "prefix.ail"
TOML
cat > "$work/monitor/src/generator.ail" <<'AILANG'
import { fileAppend, fileClose } from "std/fs";
import { fileWriteAll } from "std/io";

if (argument(1, 1000) !== 9 || argument(2, 2000) !== 0 || argument(17, 3000) !== 2) { fail(); }
if (memory[1003] !== 32) { fail(); }
if (memory[3000] !== 49 || memory[3001] !== 55 || argument(18, 3000) < 1) { fail(); }
copyBytes(8000, "prefix.txt\0");
if (linuxIo(42, 8000, 0, 0) < 0) { fail(); }
inputFrom(3000);
if (read() !== 88) { fail(); }
if (argument(34, 3000) < 1) { fail(); }
inputFrom(3000);
if (read() !== 90) { fail(); }
copyBytes(8000, "prefix-runs\0");
const count = fileAppend(8000);
if (count < 0 || fileWriteAll(count, 8100, copyBytes(8100, "x")) < 0 || fileClose(count) < 0) { fail(); }
write("export function prefix() { return 88; }\n");
AILANG
printf X > "$work/monitor/prefix.txt"
printf Z > "$work/monitor/last.txt"
i=1
while [ "$i" -le 15 ]; do
    : > "$work/monitor/input$i"
    i=$((i + 1))
done
cat > "$work/monitor/src/main.ail" <<'AILANG'
import { prefix } from "generated/prefix.ail";
import { checkOpen } from "rules";
write(prefix()); write(checkOpen());
AILANG
cat > "$work/rules/ailang.toml" <<'TOML'
[package]
name = "rules"
version = "0.1.0"
[dependencies]
probe = { path = "../probe" }
[generate.probe]
tool = "src/policy-compile.ail"
inputs = ["policy.ail"]
output = "policy.ail"
TOML
for tool in probe rule-text; do
    mkdir -p "$work/$tool"
    cp -R "tools/$tool/ailang.toml" "tools/$tool/src" "$work/$tool/"
done
cp examples/probe-policy/src/policy-compile.ail "$work/rules/src/"
cp examples/monitor/policy.ail "$work/rules/policy.ail"
cat > "$work/rules/src/lib.ail" <<'AILANG'
import { monitorGiven } from "generated/policy.ail";
export function checkOpen() {
    if (monitorGiven(1, true, 2, 0, false, true, 0)) { return 89; }
    return 78;
}
AILANG

cli() { (cd "$work/monitor/src" && "$project/native/ailang" "$@"); }
artifact=$work/monitor/target/debug/monitor
cli check
[ ! -e "$artifact" ]
[ "$(cat "$work/monitor/prefix-runs")" = x ]
cached_generator=$(find "$work/monitor/target/.ailang-cache/debug" -name prefix.ail -type f)
generator_executable=$(dirname "$cached_generator")/.host/program
generator_inode=$(stat -c %i "$generator_executable")
sha256sum "$generator_executable" > "$work/generator.sha256"
printf XX > "$work/monitor/prefix.txt"
cli build 2> "$work/concurrent-a" &
first=$!
cli build 2> "$work/concurrent-b" &
second=$!
wait "$first"
wait "$second"
cat "$work/concurrent-a" "$work/concurrent-b" > "$work/concurrent"
[ "$(grep -Fxc "rebuild: $work/monitor/prefix.txt" "$work/concurrent")" = 1 ]
[ "$(grep -Fxc "rebuild: $artifact" "$work/concurrent")" = 1 ]
[ "$(cat "$work/monitor/prefix-runs")" = xx ]
[ "$(stat -c %i "$generator_executable")" = "$generator_inode" ]
sha256sum --status -c "$work/generator.sha256"
"$artifact" > "$work/actual"
printf XN > "$work/expected"
cmp "$work/expected" "$work/actual"
test -n "$(find "$work/monitor/target/generated" -name policy.ail -print -quit)"

cached_inode=$(stat -c %i "$artifact")
cli build 2> "$work/cache.err"
[ ! -s "$work/cache.err" ]
[ "$(stat -c %i "$artifact")" = "$cached_inode" ]
[ "$(cat "$work/monitor/prefix-runs")" = xx ]
printf 'incomplete' > "$cached_generator"
cli build 2> "$work/cache.err"
grep -Fxq "rebuild: $cached_generator" "$work/cache.err"
[ "$(cat "$work/monitor/prefix-runs")" = xxx ]
[ "$(stat -c %i "$artifact")" = "$cached_inode" ]

printf 'damaged executable' > "$generator_executable"
cli build 2> "$work/cache.err"
grep -Fxq "rebuild: $generator_executable" "$work/cache.err"
sha256sum --status -c "$work/generator.sha256"
[ "$(cat "$work/monitor/prefix-runs")" = xxx ]
[ "$(stat -c %i "$artifact")" = "$cached_inode" ]

sed -i 's/probe.failures >= 3/probe.failures >= 2/' "$work/rules/policy.ail"
cli run > "$work/actual"
printf XY > "$work/expected"
cmp "$work/expected" "$work/actual"
cp "$artifact" "$work/previous"
find "$work/monitor/target/generated" -maxdepth 1 -type d | sort > "$work/snapshots"

sed -i 's/probe.failures >= 2/probe.failures >= Down/' "$work/rules/policy.ail"
status=0
cli build > "$work/stdout" 2> "$work/stderr" || status=$?
[ "$status" = 2 ]
grep -Fq "run generator 'probe' failed (exit 2)" "$work/stderr"
cmp "$artifact" "$work/previous"
find "$work/monitor/target/generated" -maxdepth 1 -type d | sort > "$work/after"
cmp "$work/snapshots" "$work/after"

sed -i 's/probe.failures >= Down/probe.failures >= 2/' "$work/rules/policy.ail"
sed -i 's|generated/prefix.ail|generated/missing.ail|' "$work/monitor/src/main.ail"
status=0
cli build > "$work/stdout" 2> "$work/stderr" || status=$?
[ "$status" = 2 ]
grep -Fq "undeclared generated unit 'generated/missing.ail'" "$work/stderr"
cmp "$artifact" "$work/previous"
printf '%s\n' 'Manifest generators, concurrent cache reuse, cache repair and transactional failure verified.'
