#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
seed=$(realpath "${AILAC:-target/native/ailac}")
sh bootstrap/verify-native.sh "$seed"
sh native/check-core.sh "$seed"
sh native/check-core-flow.sh "$seed"
sh native/check-capacity.sh "$seed"
sh native/check-compiler-diagnostics.sh "$seed"
sh native/check-files.sh "$seed"
AILAC="$seed" python3 native/check-file-ranges.py
sh native/check-sockets.sh "$seed"
sh native/check-linux-tun.sh "$seed"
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
AILAC="$seed" python3 native/check-floats.py
AILAC="$seed" python3 native/check-types.py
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
sh native/check-package-ffi-dependencies.sh "$seed"
sh native/check-traces.sh "$seed"
sh native/check-state.sh "$seed"
sh native/check-maybe.sh "$seed"
sh native/check-packages.sh "$seed"
sh native/check-versions.sh "$seed"
sh native/check-build.sh "$seed"
python3 native/check-native-publication.py
sh native/check-targets.sh "$seed"
AILAC="$seed" python3 native/check-aarch64.py
AILAC="$seed" python3 native/check-windows.py
AILAC="$seed" python3 native/check-riscv64.py
AILAC="$seed" python3 native/check-target-execution.py
AILAC="$seed" python3 native/check-conditionals.py
AILAC="$seed" python3 native/check-dependency-plan.py
AILAC="$seed" python3 native/check-build-plan.py
AILAC="$seed" python3 native/measure-build-timings.py --package csv-json --repeats 1
sh native/check-test-runner.sh "$seed"
sh native/check-workspace.sh "$seed"
AILAC="$seed" python3 native/check-workspace-jobs.py
sh native/check-package-edit.sh "$seed"
sh native/check-generation.sh "$seed"
AILAC="$seed" python3 native/check-generator-audit.py
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

run_native() { AILAC="$seed" sh native/aila "$@"; }

sh bootstrap/install-native.sh "$work/ailac" > "$work/install.log"
cmp "$seed" "$work/ailac"
status=0
sh bootstrap/install-native.sh "$work/ailac" "$work/missing-seed" > "$work/install.out" 2> "$work/install.err" || status=$?
[ "$status" = 1 ]
cmp "$seed" "$work/ailac"

run_native test --manifest-path tools/rule-text/aila.toml --target-dir "$work/lexer-build"

cat > "$work/language.aila" <<'AILA'
function fib(n) {
    if (n <= 1) { return n; }
    return fib(n - 1) + fib(n - 2);
}
const limit = 4294967295 * 2147483648 + 2147483647;
const size = copyBytes(32, "Aila\n");
if (limit + 1 >= 0 || -7 / 3 !== -2 || -7 % 3 !== -1 || fib(8) !== 21) { fail(); }
let index = 0;
while (index < size) {
    write(memory[32 + index]);
    index = index + 1;
}
if (false && read()) { fail(); }
write(read());
AILA
printf '!' > "$work/input"
run_native run "$work/language.aila" --input "$work/input" > "$work/language.actual"
printf 'Aila\n!' > "$work/language.expected"
cmp "$work/language.expected" "$work/language.actual"

printf 'const value = 1;\nvalue = 2;\n' > "$work/invalid.aila"
status=0
run_native compile "$work/invalid.aila" "$work/should-not-exist" > "$work/invalid.out" 2> "$work/invalid.err" || status=$?
[ "$status" = 2 ]
[ ! -e "$work/should-not-exist" ]
[ ! -s "$work/invalid.out" ]
grep -Fxq "$work/invalid.aila:2:1: cannot assign to const 'value'" "$work/invalid.err"

check_script_diagnostic() {
    message=$1
    cat > "$work/invalid.aila"
    status=0
    run_native compile "$work/invalid.aila" "$work/ailac" > "$work/invalid.out" 2> "$work/invalid.err" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/invalid.out" ]
    grep -Fxq "$work/invalid.aila:$message" "$work/invalid.err"
    cmp "$seed" "$work/ailac"
}

check_script_diagnostic "1:7: unknown function 'absent'" <<'AILA'
write(absent());
AILA
check_script_diagnostic "2:1: duplicate variable 'x'" <<'AILA'
let x = 1;
let x = 2;
AILA
check_script_diagnostic "2:1: wrong number of arguments 'f'" <<'AILA'
function f(a) {}
f();
AILA
check_script_diagnostic '1:1: break or continue outside a loop' <<'AILA'
continue;
AILA
check_script_diagnostic '1:9: invalid token' <<'AILA'
let x = 0x;
AILA
printf 'while (true) {' | check_script_diagnostic '1:15: unexpected punctuation or end of input'

printf 'write("discard");\nwrite(memory[-1]);\n' > "$work/failure.aila"
status=0
run_native run "$work/failure.aila" > "$work/failure.out" 2> "$work/failure.err" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/failure.out" ]
grep -Fxq 'memory address out of range' "$work/failure.err"

run_native run examples/position.aila examples/late-packet.trace > "$work/run"
grep -Fxq '  event 2: 11:55 12:02 P2 -> 12:00 12:01 P1 (ignored)' "$work/run"
grep -Fxq 'program: position_stays_fresh PASSED ON TRACE (1 checked)' "$work/run"
run_native compare examples/position.aila examples/position.aila examples/late-packet.trace > "$work/same"
grep -Fxq 'No behavioral difference observed on this trace.' "$work/same"

status=0
run_native compare examples/position.aila examples/position-regression.aila examples/late-packet.trace > "$work/regressed" || status=$?
[ "$status" = 1 ]
grep -Fxq 'First behavioral difference at event 2: 11:55 12:02 P2' "$work/regressed"
grep -Fxq '  baseline:  12:00 12:01 P1 (ignored)' "$work/regressed"
grep -Fxq '  candidate: 11:55 12:02 P2 (updated)' "$work/regressed"

sed 's/require after.measured_at >= before.measured_at/require after.received_at >= before.received_at/' \
    examples/position-regression.aila > "$work/changed-property.aila"
status=0
run_native compare examples/position.aila "$work/changed-property.aila" examples/late-packet.trace > "$work/properties" || status=$?
[ "$status" = 1 ]
grep -Fxq 'candidate: position_stays_fresh VIOLATED at event 2 (after.measured_at >= before.measured_at)' "$work/properties"
grep -Fxq 'candidate: position_stays_fresh PASSED ON TRACE (1 checked)' "$work/properties"

printf '09:25 10:00 P0\n' > "$work/initial.trace"
run_native run examples/position.aila "$work/initial.trace" > "$work/initial"
grep -Fxq 'program: position_stays_fresh NOT CHECKED (no transition after initialization)' "$work/initial"

printf '12:89 00:00 invalid\n' > "$work/invalid.trace"
status=0
run_native run examples/position.aila "$work/invalid.trace" > "$work/bad.out" 2> "$work/bad.err" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/bad.out" ]
grep -Fxq "$work/invalid.trace:1: invalid time, expected HH:MM" "$work/bad.err"

invalid_policy="$work/invalid [rules].aila"
printf 'malformed Packet policy\n' > "$invalid_policy"
status=0
run_native compare examples/position.aila "$invalid_policy" examples/late-packet.trace > "$work/bad.out" 2> "$work/bad.err" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/bad.out" ]
grep -Fq "$invalid_policy:1:" "$work/bad.err"

# The UTF-8 space begins in the last byte of a read block. Preserve comments,
# CRLF, position bytes and a final record without a newline.
awk 'BEGIN { printf "#"; for (i = 0; i < 4093; i++) printf "x"; printf "\n" }' > "$work/unicode.trace"
printf '\342\200\20312:00 12:01 П1\r\n11:55 12:02 П2 # old comment' >> "$work/unicode.trace"
ln -s unicode.trace "$work/linked.trace"
run_native run examples/position.aila "$work/linked.trace" > "$work/unicode-report"
grep -Fxq '  event 1: 12:00 12:01 П1 -> 12:00 12:01 П1 (initial position)' "$work/unicode-report"
grep -Fxq '  event 2: 11:55 12:02 П2 -> 12:00 12:01 П1 (ignored)' "$work/unicode-report"

awk 'BEGIN { for (i = 0; i < 50001; i++) print "12:00 12:01 P1" }' > "$work/large.trace"
run_native compare examples/position.aila examples/position.aila "$work/large.trace" > "$work/large-report"
grep -Fxq 'No behavioral difference observed on this trace.' "$work/large-report"
grep -Fxq 'candidate: position_stays_fresh PASSED ON TRACE (50000 checked)' "$work/large-report"
printf '%s\n' 'Native run, comparison, invariant checks and diagnostics passed.'
