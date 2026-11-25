#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
seed=${1:-target/native/ailangc}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

core() { AILANGC="$seed" sh native/ailang core "$@"; }

check_failure() {
    diagnostic=$1
    shift
    status=0
    core "$@" > "$work/actual" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/actual" ]
    grep -Fxq "$diagnostic" "$work/error"
}

# The original Core assembler still reproduces its own bytecode and a
# separate program using the native emitter.
core compile bootstrap/compiler.ail "$work/assembler.alc"
core link "$work/assembler.alc" "$work/assembler"
"$work/assembler" < bootstrap/compiler.ail > "$work/rebuilt.alc"
cmp "$work/assembler.alc" "$work/rebuilt.alc"
"$work/assembler" < examples/core/echo.ail > "$work/echo.alc"
core compile examples/core/echo.ail - > "$work/echo.expected.alc"
cmp "$work/echo.alc" "$work/echo.expected.alc"
LC_ALL=C awk 'BEGIN { for (byte = 0; byte < 256; byte++) printf "%c", byte }' > "$work/input"
core exec "$work/echo.alc" "$work/input" > "$work/actual"
cmp "$work/input" "$work/actual"
core run examples/core/echo.ail - < "$work/input" > "$work/actual"
cmp "$work/input" "$work/actual"

cat > "$work/calls.ail" <<'AILANG'
lit 1 65
call update
write 1
apply framed
write 1
write 0
halt
rule update
lit 1 66
ret
rule framed
lit 1 68
lit 0 67
ret
AILANG
core run "$work/calls.ail" > "$work/actual"
printf 'BBC' > "$work/expected"
cmp "$work/expected" "$work/actual"

cat > "$work/concurrency.ail" <<'AILANG'
lit 1 65
spawn worker
try handled
join 1 0
endtry
fail
rule handled
write 0
halt
rule worker
throw 1
AILANG
core run "$work/concurrency.ail" > "$work/actual"
printf 'A' > "$work/expected"
cmp "$work/expected" "$work/actual"

printf 'jmp absent\n' > "$work/bad.ail"
check_failure 'line 1: unknown Core rule' compile "$work/bad.ail" "$work/bad.alc"
[ ! -e "$work/bad.alc" ]
printf 'rule start\nrule start\nhalt\n' > "$work/bad.ail"
check_failure 'line 2: duplicate Core rule' run "$work/bad.ail"
printf 'lit 64 0\nhalt\n' > "$work/bad.ail"
check_failure 'line 1: invalid Core operand' run "$work/bad.ail"

printf 'AILCORE\001\002' > "$work/bad.alc"
check_failure 'program rejected its input (fail)' link "$work/bad.alc" "$work/bad"
[ ! -e "$work/bad" ]
printf 'AILCORE\001\013\000\000\000\001\000\000\000\000\000\000\000\000\000\000\000' > "$work/bad.alc"
check_failure 'program rejected its input (fail)' exec "$work/bad.alc"
printf 'AILCORE\001\002\000\000\000\100\000\000\000\000\000\000\000\000\000\000\000' > "$work/bad.alc"
check_failure 'program rejected its input (fail)' exec "$work/bad.alc"

printf 'div 0 0 0\nhalt\n' > "$work/bad.ail"
check_failure 'division by zero or overflow' run "$work/bad.ail"
printf 'rem 0 0 0\nhalt\n' > "$work/bad.ail"
check_failure 'remainder by zero or overflow' run "$work/bad.ail"
printf 'lit 0 1048576\nload 1 0\nhalt\n' > "$work/bad.ail"
check_failure 'memory address out of range' run "$work/bad.ail"
printf 'lit 0 256\nwrite 0\nhalt\n' > "$work/bad.ail"
check_failure 'write expects a byte in 0..256' run "$work/bad.ail"
printf 'ret\n' > "$work/bad.ail"
check_failure 'return with an empty call stack' run "$work/bad.ail"
printf 'endtry\nhalt\n' > "$work/bad.ail"
check_failure 'invalid Core control flow across a try block' run "$work/bad.ail"
printf 'rule recurse\napply recurse\nhalt\n' > "$work/bad.ail"
check_failure 'call stack overflow' run "$work/bad.ail"
printf 'lit 0 65\n' > "$work/bad.ail"
check_failure 'execution reached the end without halt' run "$work/bad.ail"

awk 'BEGIN { for (record = 0; record < 18000; record++) print "lit 1 65"; print "write 1"; print "halt" }' > "$work/large.ail"
core run "$work/large.ail" > "$work/actual"
printf 'A' > "$work/expected"
cmp "$work/expected" "$work/actual"
printf '%s\n' 'Core assembly, bytecode validation and native execution passed.'
