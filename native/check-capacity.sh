#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

run_case() {
    "$compiler" "$@" -o "$work/program"
    "$work/program" > "$work/actual"
    cmp "$work/expected" "$work/actual"
}

printf 'A' > "$work/expected"

# Cross the former token storage boundary and keep two distant copies of one name.
awk 'BEGIN {
    name = "long";
    for (i = 0; i < 20000; i++) name = name "abcdefgh";
    print "const " name " = 65; write(" name ");";
}' > "$work/text.aila"
run_case "$work/text.aila"

# One expression exceeds the old scratch area and a separate one nests deeply.
awk 'BEGIN {
    printf "const sum = ";
    for (i = 0; i < 14000; i++) printf "0 + ";
    print "65;";
    printf "write(";
    for (i = 0; i < 300; i++) printf "(";
    printf "sum";
    for (i = 0; i < 300; i++) printf ")";
    print ");";
}' > "$work/syntax.aila"
run_case "$work/syntax.aila"

# The left literal comparison fits in the final two Core slots.
awk 'BEGIN {
    print "function matches(value: Bytes) -> bool {";
    for (i = 0; i < 60; i++) printf "    const word%d = %d;\n", i, i;
    print "    return Bytes(\"key\") === value;";
    print "}";
    print "if (!matches(Bytes(\"key\")) || matches(Bytes(\"kid\"))) { fail(); }";
    print "write(65);";
}' > "$work/byte-comparison.aila"
run_case "$work/byte-comparison.aila" --release

# The native stack guard still bounds actual compiler recursion.
awk 'BEGIN {
    printf "write(";
    for (i = 0; i < 100000; i++) printf "(";
    printf "65";
    for (i = 0; i < 100000; i++) printf ")";
    print ");";
}' > "$work/stack.aila"
status=0
"$compiler" "$work/stack.aila" -o "$work/bad-stack" 2> "$work/error" || status=$?
[ "$status" = 2 ]
[ ! -e "$work/bad-stack" ]
grep -Fxq 'call stack overflow' "$work/error"
printf 'previous build\n' > "$work/previous"
cp "$work/previous" "$work/bad-stack"
status=0
"$compiler" source compile "$work/stack.aila" "$work/bad-stack" --diagnostics=json 2> "$work/error" || status=$?
[ "$status" = 2 ]
grep -Fxq '{"severity":"error","code":"MEM002","path":null,"range":null,"message":"call stack overflow"}' "$work/error"
cmp "$work/previous" "$work/bad-stack"

# Exercise late rows, including a deferred call whose signature refers to a late type.
awk 'BEGIN {
    for (i = 0; i < 520; i++) printf "id Number%d;\n", i;
    print "write(late(Number519(65)) as i64);";
    for (i = 0; i < 5440; i++) printf "function capacityFunction%d() { return 0; }\n", i;
    for (i = 0; i < 260; i++)
        printf "function t%d(x: Number%d) -> Number%d { return x; }\n", i, i, i;
    print "function late(x: Number519) -> Number519 { return x; }";
}' > "$work/declarations.aila"
run_case "$work/declarations.aila"

{
    i=0
    while [ "$i" -lt 520 ]; do
        printf 'export function value() { return 65; }\n' > "$work/u$i.aila"
        printf 'import { value as unit%s } from "./u%s.aila";\n' "$i" "$i"
        i=$((i + 1))
    done
    awk 'BEGIN {
        printf "import { value as alias0";
        for (i = 1; i < 1000; i++) printf ", value as alias%d", i;
        print " } from \"./u519.aila\";";
        print "if (unit519() !== alias999()) { fail(); } write(alias999());";
    }'
} > "$work/units.aila"
run_case "$work/units.aila"

mkdir -p "$work/packages/src"
{
    printf '[package]\nname = "root"\nversion = "1"\n[dependencies]\n'
    i=1
    while [ "$i" -le 130 ]; do
        mkdir "$work/packages/p$i"
        printf '[package]\nname = "p%s"\nversion = "1"\n' "$i" > "$work/packages/p$i/aila.toml"
        printf 'p%s = { path = "p%s" }\n' "$i" "$i"
        i=$((i + 1))
    done
    awk 'BEGIN {
        for (i = 1; i <= 930; i++) printf "alias%d = { path = \"p130\" }\n", i;
        for (i = 1; i <= 65; i++)
            printf "[generate.g%d]\ntool = \"src/main.aila\"\noutput = \"g%d.aila\"\n", i, i;
        printf "args = [";
        for (i = 1; i <= 20; i++) printf "%s\"arg%d\"", (i > 1 ? ", " : ""), i;
        print "]";
    }'
} > "$work/packages/aila.toml"
mkdir "$work/packages/p130/src"
printf 'export function value() { return 65; }\n' > "$work/packages/p130/src/lib.aila"
printf 'import { value } from "alias930"; write(value());\n' > "$work/packages/src/main.aila"
run_case --package --manifest-path "$work/packages/aila.toml"
"$compiler" --package-info --manifest-path "$work/packages/aila.toml" > "$work/package-info"
tr '\000' '\n' < "$work/package-info" > "$work/fields"
grep -Fxq 'g65.aila' "$work/fields"
grep -Fxq 'arg20' "$work/fields"

# Allocation failure must diagnose storage growth and leave no partial ELF.
awk 'BEGIN {
    printf "const long";
    for (i = 0; i < 400000; i++) printf "abcdefgh";
    print " = 65;";
}' > "$work/allocation.aila"
status=0
(ulimit -v 22000; "$compiler" "$work/allocation.aila" -o "$work/limited") 2> "$work/error" || status=$?
[ "$status" = 2 ]
[ ! -e "$work/limited" ]
grep -Fxq 'cannot grow compiler text storage' "$work/error"
printf '%s\n' 'Compiler text, syntax, declarations and unit and package graphs grow past their former caps.'
