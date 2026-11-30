#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=${1:-target/native/ailac}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
first=$work/first
mkdir -p "$first/lib/sub"
cp "$compiler" "$first/ailac"
cat > "$first/lib/shared.aila" <<'AILA'
export function shared() { return 65; }
AILA
cat > "$first/lib/left.aila" <<'AILA'
import { shared } from "./shared.aila";
function privateValue() { return shared(); }
export function value() { return privateValue(); }
AILA
cat > "$first/lib/right.aila" <<'AILA'
import { shared as common } from "./sub/../shared.aila";
function privateValue() { return common() + 1; }
export function value() { return privateValue(); }
AILA
cat > "$first/lib/api.aila" <<'AILA'
export { value as advance } from "./left.aila";
export { value as other } from "./right.aila";
AILA
ln -s lib/sub/../shared.aila "$first/alias.aila"
cat > "$first/main.aila" <<'AILA'
import { advance, other as second } from "./lib/api.aila";
import { shared as again } from "./alias.aila";
write(advance()); write(second()); write(again());
AILA

isolated() {
    root=$1
    shift
    bwrap --unshare-all --die-with-parent --clearenv --bind "$root" / --chdir / "$@"
}

isolated "$first" /ailac main.aila -o program
isolated "$first" /program > "$work/actual"
printf 'ABA' > "$work/expected"
cmp "$work/expected" "$work/actual"
sed 's|\./alias.aila|./lib/shared.aila|' "$first/main.aila" > "$first/canonical.aila"
isolated "$first" /ailac canonical.aila -o canonical
cmp "$first/program" "$first/canonical"
cp -a "$first" "$work/second"
"$work/second/ailac" "$work/second/main.aila" -o "$work/second/rebuilt"
cmp "$first/program" "$work/second/rebuilt"

check_failure() {
    source=$1
    expected=$2
    status=0
    "$first/ailac" "$source" -o "$first/program" > "$work/stdout" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/stdout" ]
    grep -Fq -- "$expected" "$work/error"
    cmp "$first/program" "$first/canonical"
}

printf '%s\n' 'import { privateValue } from "./lib/left.aila";' > "$first/bad.aila"
check_failure "$first/bad.aila" "bad.aila:1:10: unit does not export 'privateValue'"
grep -Fq 'lib/left.aila:2:10' "$work/error"
printf '%s\n' 'import { value } from "./lib/left.aila";' 'value(9);' > "$first/bad.aila"
check_failure "$first/bad.aila" "bad.aila:2:1: wrong number of arguments 'value'"
grep -Fq 'lib/left.aila:3:17' "$work/error"
printf '%s\n' 'const value = 1;' 'import { value } from "./lib/left.aila";' > "$first/bad.aila"
check_failure "$first/bad.aila" "bad.aila:2:10: duplicate import or export name 'value'"
grep -Fq 'bad.aila:1:1' "$work/error"
printf '%s\n' 'import { value } from "./absent.aila";' > "$first/bad.aila"
check_failure "$first/bad.aila" "cannot open imported source '$first/./absent.aila'"
printf '%s\n' 'import { value } from "./lib/left.aila/../right.aila";' > "$first/bad.aila"
check_failure "$first/bad.aila" 'cannot open imported source'
printf '%s\n' 'export { value } from "./cycle.aila";' > "$first/bad.aila"
printf '%s\n' 'export { value } from "./bad.aila";' > "$first/cycle.aila"
check_failure "$first/bad.aila" 'cycle.aila:1:10: cyclic unit import'
grep -Fq -- "$first/bad.aila -> $first/cycle.aila -> $first/bad.aila" "$work/error"
printf '%s\n' 'import { value } from "./statements.aila";' > "$first/bad.aila"
printf '%s\n' 'export function value() { return 65; }' 'write(65);' > "$first/statements.aila"
check_failure "$first/bad.aila" 'statements.aila:2:1: imported unit may contain only declarations'

mkdir -p "$work/recursive/src"
manifest=$work/recursive/aila.toml
cat > "$manifest" <<'TOML'
[package]
name = "recursive"
version = "0.1.0"
recursive-units = false
TOML
cat > "$work/recursive/src/main.aila" <<'AILA'
import { even } from "./even.aila";
export function sentinel() { return 65; }
if (!even(8) || even(9)) { fail(); }
write("mutual imports ok\n");
AILA
cat > "$work/recursive/src/even.aila" <<'AILA'
import { odd } from "./odd.aila";
export function even(value) { return value === 0 || odd(value - 1); }
AILA
cat > "$work/recursive/src/odd.aila" <<'AILA'
import { even } from "./even.aila";
export function odd(value) { return value !== 0 && even(value - 1); }
AILA
reject_package() {
    status=0
    "$first/ailac" --check --manifest-path "$manifest" > "$work/stdout" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    grep -Fq "$1" "$work/error"
}
reject_package 'cyclic unit import'
sed -i 's/recursive-units = false/recursive-units = true/' "$manifest"
"$first/ailac" --manifest-path "$manifest" -o "$work/recursive-program"
[ "$("$work/recursive-program")" = 'mutual imports ok' ]
printf '%s\n' 'import { sentinel } from "./main.aila";' >> "$work/recursive/src/odd.aila"
reject_package 'cyclic unit import'
printf '%s\n' 'export { even } from "./odd.aila";' > "$work/recursive/src/even.aila"
printf '%s\n' 'export { even } from "./even.aila";' > "$work/recursive/src/odd.aila"
reject_package 'cyclic re-export'

cp "$first/lib/shared.aila" "$work/shared.aila"
status=0
"$first/ailac" "$first/main.aila" -o "$first/alias.aila" 2> "$work/error" || status=$?
[ "$status" = 2 ]
grep -Fq 'compiler output refers to a source unit' "$work/error"
cmp "$first/lib/shared.aila" "$work/shared.aila"
printf '%s\n' 'Named imports, re-exports, canonical units and module diagnostics verified.'
