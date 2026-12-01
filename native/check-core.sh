#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
seed=${1:-target/native/ailac}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

core() { AILAC="$seed" sh native/aila core "$@"; }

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
core compile bootstrap/compiler.aila "$work/assembler.alc"
core link "$work/assembler.alc" "$work/assembler"
"$work/assembler" < bootstrap/compiler.aila > "$work/rebuilt.alc"
cmp "$work/assembler.alc" "$work/rebuilt.alc"
"$work/assembler" < examples/core/echo.aila > "$work/echo.alc"
core compile examples/core/echo.aila - > "$work/echo.expected.alc"
cmp "$work/echo.alc" "$work/echo.expected.alc"
LC_ALL=C awk 'BEGIN { for (byte = 0; byte < 256; byte++) printf "%c", byte }' > "$work/input"
core exec "$work/echo.alc" "$work/input" > "$work/actual"
cmp "$work/input" "$work/actual"
core run examples/core/echo.aila - < "$work/input" > "$work/actual"
cmp "$work/input" "$work/actual"

cat > "$work/calls.aila" <<'AILA'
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
AILA
core run "$work/calls.aila" > "$work/actual"
printf 'BBC' > "$work/expected"
cmp "$work/expected" "$work/actual"

{
    cat <<'AILA'
function leaf(value: i64) -> i64 {
    const result = value + 13;
    if (value < 0) { throw result; }
    return result;
}
function inner(value: i64) -> i64 {
    const saved = value - 4;
    const result = leaf(value);
    return result - saved;
}
function outer(base: i64) -> i64 {
AILA
    awk 'BEGIN { for (slot = 0; slot < 48; slot++) printf "    const keep%d = base + %d;\n", slot, slot }'
    cat <<'AILA'
    try {
        inner(-35);
        fail();
    } catch (error) {
        if (error !== -22) { fail(); }
    }
    if (inner(3) !== 17) { fail(); }
    let result = 0;
AILA
    awk 'BEGIN { for (slot = 0; slot < 48; slot++) printf "    result = result + keep%d;\n", slot }'
    cat <<'AILA'
    return result;
}
if (outer(7) !== 1464) { fail(); }
write("call registers ok\n");
AILA
} > "$work/release-calls.aila"
"$seed" --release "$work/release-calls.aila" -o "$work/release-calls"
"$work/release-calls" > "$work/actual"
printf 'call registers ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

"$seed" --release tests/native/release-call-frames.aila -o "$work/release-exceptions"
"$work/release-exceptions" > "$work/actual"
printf 'nested throw and ownership ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"

cat > "$work/floats.aila" <<'AILA'
lit64 1 0 1073217536
lit64 2 0 1073741824
f64add 3 1 2
lit64 4 0 1074528256
f64eq 5 3 4
jz 5 failed
lit 0 65
write 0
halt
rule failed
fail
AILA
core run "$work/floats.aila" > "$work/actual"
printf 'A' > "$work/expected"
cmp "$work/expected" "$work/actual"

cat > "$work/concurrency.aila" <<'AILA'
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
AILA
core run "$work/concurrency.aila" > "$work/actual"
printf 'A' > "$work/expected"
cmp "$work/expected" "$work/actual"

printf 'jmp absent\n' > "$work/bad.aila"
check_failure 'line 1: unknown Core rule' compile "$work/bad.aila" "$work/bad.alc"
[ ! -e "$work/bad.alc" ]
printf 'rule start\nrule start\nhalt\n' > "$work/bad.aila"
check_failure 'line 2: duplicate Core rule' run "$work/bad.aila"
printf 'lit 64 0\nhalt\n' > "$work/bad.aila"
check_failure 'line 1: invalid Core operand' run "$work/bad.aila"
printf 'lit 0 4294967296\nhalt\n' > "$work/bad.aila"
check_failure 'line 1: invalid Core token' compile "$work/bad.aila" "$work/bad.alc"

printf 'AILCORE\001\002' > "$work/bad.alc"
check_failure 'AILCORE input instruction 0: truncated instruction' link "$work/bad.alc" "$work/bad"
[ ! -e "$work/bad" ]
printf 'AILCORE\001\013\000\000\000\001\000\000\000\000\000\000\000\000\000\000\000' > "$work/bad.alc"
check_failure 'AILCORE input instruction 0: invalid operands for serialized instruction' exec "$work/bad.alc"
printf 'AILCORE\001\002\000\000\000\100\000\000\000\000\000\000\000\000\000\000\000' > "$work/bad.alc"
check_failure 'AILCORE input instruction 0: invalid operands for serialized instruction' exec "$work/bad.alc"
printf 'AILCORE\001\041\000\000\000\000\000\000\000\001\000\000\000\071\000\000\000' > "$work/bad.alc"
check_failure 'program rejected its input (fail)' link "$work/bad.alc" "$work/bad"

# The lowered type placeholder has no serialized encoding.
printf 'AILCORE\001\043\000\000\000\000\000\000\000\000\000\000\000\000\000\000\000' > "$work/internal.alc"
check_failure 'AILCORE input instruction 0: unknown or non-serialized opcode' link "$work/internal.alc" "$work/internal"
[ ! -e "$work/internal" ]

printf 'div 0 0 0\nhalt\n' > "$work/bad.aila"
check_failure 'division by zero or overflow' run "$work/bad.aila"
printf 'rem 0 0 0\nhalt\n' > "$work/bad.aila"
check_failure 'remainder by zero or overflow' run "$work/bad.aila"
printf 'lit 0 1048576\nload 1 0\nhalt\n' > "$work/bad.aila"
check_failure 'memory address out of range' run "$work/bad.aila"
printf 'lit 0 256\nwrite 0\nhalt\n' > "$work/bad.aila"
check_failure 'write expects a byte in 0..256' run "$work/bad.aila"
printf 'ret\n' > "$work/bad.aila"
check_failure 'return with an empty call stack' run "$work/bad.aila"
printf 'endtry\nhalt\n' > "$work/bad.aila"
check_failure 'invalid Core control flow across a try block' run "$work/bad.aila"
printf 'rule recurse\napply recurse\nhalt\n' > "$work/bad.aila"
check_failure 'call stack overflow' run "$work/bad.aila"
printf 'lit 0 65\n' > "$work/bad.aila"
check_failure 'execution reached the end without halt' run "$work/bad.aila"

awk 'BEGIN { for (record = 0; record < 18000; record++) print "lit 1 65"; print "write 1"; print "halt" }' > "$work/large.aila"
core run "$work/large.aila" > "$work/actual"
printf 'A' > "$work/expected"
cmp "$work/expected" "$work/actual"

# Exercise large instruction, rule, relocation and machine-code tables together.
awk 'BEGIN {
    print "lit 1 65\nlit 2 1\njmp r0\nrule finish\nwrite 0\nhalt";
    for (i = 0; i < 70000; i++) printf "rule r%d\ndiv 0 1 2\njmp r%d\n", i, i + 1;
    print "rule r70000\njmp finish";
}' > "$work/growing.aila"
core compile "$work/growing.aila" "$work/growing.alc"
core link "$work/growing.alc" "$work/growing"
[ "$(wc -c < "$work/growing")" -gt 2097152 ]
"$work/growing" > "$work/actual"
cmp "$work/expected" "$work/actual"

awk 'BEGIN {
    for (i = 0; i < 26000; i++) print "f(1);";
    print "function f(value) { return value; }";
    print "write(65);";
}' > "$work/script.aila"
"$seed" "$work/script.aila" -o "$work/script"
"$work/script" > "$work/actual"
cmp "$work/expected" "$work/actual"

reject_allocation() {
    status=0
    (ulimit -v 50000; "$seed" "$1" -o "$work/limited") 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -e "$work/limited" ]
    grep -Exq "$2" "$work/error"
    printf 'previous build\n' > "$work/previous"
    cp "$work/previous" "$work/limited"
    status=0
    (ulimit -v 50000; "$seed" "$1" -o "$work/limited") 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    grep -Exq "$2" "$work/error"
    cmp "$work/previous" "$work/limited"
    rm -- "$work/limited"
}

# Short names make the repeated calls exercise the compiler tables. The seed
# with numbered arenas also includes the physical arena and cell in the message.
reject_allocation "$work/script.aila" '(compiler arena [0-9]+ at cell [0-9]+: )?cannot grow the compiler work area'
# A single long literal exercises source storage with few syntax nodes.
{
    printf 'write("'
    head -c 6291456 /dev/zero | tr '\000' x
    printf '");\n'
} > "$work/long-text.aila"
reject_allocation "$work/long-text.aila" 'cannot grow compiler text storage'
printf '%s\n' 'Core assembly, bytecode validation, growing tables and large native images passed.'
