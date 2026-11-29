#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
seed=$(realpath "${AILANGC:-target/native/ailangc}")
sh bootstrap/verify-native.sh "$seed"
sh native/check-core.sh "$seed"
sh native/check-core-flow.sh "$seed"
sh native/check-capacity.sh "$seed"
sh native/check-compiler-diagnostics.sh "$seed"
sh native/check-files.sh "$seed"
AILANGC="$seed" python3 native/check-file-ranges.py
sh native/check-sockets.sh "$seed"
sh native/check-owned-sockets.sh "$seed"
sh native/check-ipv6.sh "$seed"
sh native/check-http.sh "$seed"
sh native/check-json.sh "$seed"
sh native/check-concurrency.sh "$seed"
sh native/check-task-staging.sh "$seed"
sh native/check-tasks.sh "$seed"
sh native/check-task-groups.sh "$seed"
sh native/check-units.sh "$seed"
sh native/check-nominal.sh "$seed"
AILANGC="$seed" python3 native/check-floats.py
AILANGC="$seed" python3 native/check-types.py
sh native/check-enums.sh "$seed"
sh native/check-truth3.sh "$seed"
sh native/check-records.sh "$seed"
sh native/check-owned-bytes.sh "$seed"
sh native/check-object-storage.sh "$seed"
sh native/check-objects.sh "$seed"
sh native/check-object-state.sh "$seed"
sh native/check-object-api.sh "$seed"
sh native/check-safe.sh "$seed"
sh native/check-safe-ffi.sh "$seed"
sh native/check-traces.sh "$seed"
sh native/check-state.sh "$seed"
sh native/check-maybe.sh "$seed"
sh native/check-packages.sh "$seed"
sh native/check-versions.sh "$seed"
sh native/check-build.sh "$seed"
python3 native/check-native-publication.py
sh native/check-targets.sh "$seed"
AILANGC="$seed" python3 native/check-aarch64.py
AILANGC="$seed" python3 native/check-windows.py
AILANGC="$seed" python3 native/check-riscv64.py
AILANGC="$seed" python3 native/check-target-execution.py
AILANGC="$seed" python3 native/check-conditionals.py
AILANGC="$seed" python3 native/check-dependency-plan.py
AILANGC="$seed" python3 native/check-build-plan.py
AILANGC="$seed" python3 native/measure-build-timings.py --package csv-json --repeats 1
sh native/check-test-runner.sh "$seed"
sh native/check-workspace.sh "$seed"
AILANGC="$seed" python3 native/check-workspace-jobs.py
sh native/check-package-edit.sh "$seed"
sh native/check-generation.sh "$seed"
AILANGC="$seed" python3 native/check-generator-audit.py
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

run_native() { AILANGC="$seed" sh native/ailang "$@"; }

sh bootstrap/install-native.sh "$work/ailangc" > "$work/install.log"
cmp "$seed" "$work/ailangc"
status=0
sh bootstrap/install-native.sh "$work/ailangc" "$work/missing-seed" > "$work/install.out" 2> "$work/install.err" || status=$?
[ "$status" = 1 ]
cmp "$seed" "$work/ailangc"

run_native test --manifest-path tools/rule-text/ailang.toml --target-dir "$work/lexer-build"

cat > "$work/language.ail" <<'AILANG'
function fib(n) {
    if (n <= 1) { return n; }
    return fib(n - 1) + fib(n - 2);
}
const limit = 4294967295 * 2147483648 + 2147483647;
const size = copyBytes(32, "AILang\n");
if (limit + 1 >= 0 || -7 / 3 !== -2 || -7 % 3 !== -1 || fib(8) !== 21) { fail(); }
let index = 0;
while (index < size) {
    write(memory[32 + index]);
    index = index + 1;
}
if (false && read()) { fail(); }
write(read());
AILANG
printf '!' > "$work/input"
run_native run "$work/language.ail" --input "$work/input" > "$work/language.actual"
printf 'AILang\n!' > "$work/language.expected"
cmp "$work/language.expected" "$work/language.actual"

printf 'const value = 1;\nvalue = 2;\n' > "$work/invalid.ail"
status=0
run_native compile "$work/invalid.ail" "$work/should-not-exist" > "$work/invalid.out" 2> "$work/invalid.err" || status=$?
[ "$status" = 2 ]
[ ! -e "$work/should-not-exist" ]
[ ! -s "$work/invalid.out" ]
grep -Fxq "2:1: cannot assign to const 'value'" "$work/invalid.err"

check_script_diagnostic() {
    message=$1
    cat > "$work/invalid.ail"
    status=0
    run_native compile "$work/invalid.ail" "$work/ailangc" > "$work/invalid.out" 2> "$work/invalid.err" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/invalid.out" ]
    grep -Fxq "$message" "$work/invalid.err"
    cmp "$seed" "$work/ailangc"
}

check_script_diagnostic "1:7: unknown function 'absent'" <<'AILANG'
write(absent());
AILANG
check_script_diagnostic "2:1: duplicate variable 'x'" <<'AILANG'
let x = 1;
let x = 2;
AILANG
check_script_diagnostic "2:1: wrong number of arguments 'f'" <<'AILANG'
function f(a) {}
f();
AILANG
check_script_diagnostic '1:1: break or continue outside a loop' <<'AILANG'
continue;
AILANG
check_script_diagnostic '1:9: invalid token' <<'AILANG'
let x = 0x;
AILANG
printf 'while (true) {' | check_script_diagnostic '1:15: unexpected punctuation or end of input'

printf 'write("discard");\nwrite(memory[-1]);\n' > "$work/failure.ail"
status=0
run_native run "$work/failure.ail" > "$work/failure.out" 2> "$work/failure.err" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/failure.out" ]
grep -Fxq 'memory address out of range' "$work/failure.err"

run_native run examples/position.ail examples/late-packet.trace > "$work/run"
grep -Fxq '  event 2: 11:55 12:02 P2 -> 12:00 12:01 P1 (ignored)' "$work/run"
grep -Fxq 'program: position_stays_fresh PASSED ON TRACE (1 checked)' "$work/run"
run_native compare examples/position.ail examples/position.ail examples/late-packet.trace > "$work/same"
grep -Fxq 'No behavioral difference observed on this trace.' "$work/same"

status=0
run_native compare examples/position.ail examples/position-regression.ail examples/late-packet.trace > "$work/regressed" || status=$?
[ "$status" = 1 ]
grep -Fxq 'First behavioral difference at event 2: 11:55 12:02 P2' "$work/regressed"
grep -Fxq '  baseline:  12:00 12:01 P1 (ignored)' "$work/regressed"
grep -Fxq '  candidate: 11:55 12:02 P2 (updated)' "$work/regressed"

sed 's/require after.measured_at >= before.measured_at/require after.received_at >= before.received_at/' \
    examples/position-regression.ail > "$work/changed-property.ail"
status=0
run_native compare examples/position.ail "$work/changed-property.ail" examples/late-packet.trace > "$work/properties" || status=$?
[ "$status" = 1 ]
grep -Fxq 'candidate: position_stays_fresh VIOLATED at event 2 (after.measured_at >= before.measured_at)' "$work/properties"
grep -Fxq 'candidate: position_stays_fresh PASSED ON TRACE (1 checked)' "$work/properties"

printf '09:25 10:00 P0\n' > "$work/initial.trace"
run_native run examples/position.ail "$work/initial.trace" > "$work/initial"
grep -Fxq 'program: position_stays_fresh NOT CHECKED (no transition after initialization)' "$work/initial"

printf '12:89 00:00 invalid\n' > "$work/invalid.trace"
status=0
run_native run examples/position.ail "$work/invalid.trace" > "$work/bad.out" 2> "$work/bad.err" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/bad.out" ]
grep -Fxq "$work/invalid.trace:1: invalid time, expected HH:MM" "$work/bad.err"

invalid_policy="$work/invalid [rules].ail"
printf 'malformed Packet policy\n' > "$invalid_policy"
status=0
run_native compare examples/position.ail "$invalid_policy" examples/late-packet.trace > "$work/bad.out" 2> "$work/bad.err" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/bad.out" ]
grep -Fq "$invalid_policy:1:" "$work/bad.err"

# The UTF-8 space begins in the last byte of a read block. Preserve comments,
# CRLF, position bytes and a final record without a newline.
awk 'BEGIN { printf "#"; for (i = 0; i < 4093; i++) printf "x"; printf "\n" }' > "$work/unicode.trace"
printf '\342\200\20312:00 12:01 П1\r\n11:55 12:02 П2 # old comment' >> "$work/unicode.trace"
ln -s unicode.trace "$work/linked.trace"
run_native run examples/position.ail "$work/linked.trace" > "$work/unicode-report"
grep -Fxq '  event 1: 12:00 12:01 П1 -> 12:00 12:01 П1 (initial position)' "$work/unicode-report"
grep -Fxq '  event 2: 11:55 12:02 П2 -> 12:00 12:01 П1 (ignored)' "$work/unicode-report"

awk 'BEGIN { for (i = 0; i < 50001; i++) print "12:00 12:01 P1" }' > "$work/large.trace"
run_native compare examples/position.ail examples/position.ail "$work/large.trace" > "$work/large-report"
grep -Fxq 'No behavioral difference observed on this trace.' "$work/large-report"
grep -Fxq 'candidate: position_stays_fresh PASSED ON TRACE (50000 checked)' "$work/large-report"
printf '%s\n' 'Native run, comparison, invariant checks and diagnostics passed.'
