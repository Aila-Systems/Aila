#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=${1:-target/native/ailangc}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
first=$work/first
mkdir -p "$first/lib/sub"
cp "$compiler" "$first/ailangc"
cat > "$first/lib/shared.ail" <<'AILANG'
export function shared() { return 65; }
AILANG
cat > "$first/lib/left.ail" <<'AILANG'
import { shared } from "./shared.ail";
function privateValue() { return shared(); }
export function value() { return privateValue(); }
AILANG
cat > "$first/lib/right.ail" <<'AILANG'
import { shared as common } from "./sub/../shared.ail";
function privateValue() { return common() + 1; }
export function value() { return privateValue(); }
AILANG
cat > "$first/lib/api.ail" <<'AILANG'
export { value as advance } from "./left.ail";
export { value as other } from "./right.ail";
AILANG
ln -s lib/sub/../shared.ail "$first/alias.ail"
cat > "$first/main.ail" <<'AILANG'
import { advance, other as second } from "./lib/api.ail";
import { shared as again } from "./alias.ail";
write(advance()); write(second()); write(again());
AILANG

isolated() {
    root=$1
    shift
    bwrap --unshare-all --die-with-parent --clearenv --bind "$root" / --chdir / "$@"
}

isolated "$first" /ailangc main.ail -o program
isolated "$first" /program > "$work/actual"
printf 'ABA' > "$work/expected"
cmp "$work/expected" "$work/actual"
sed 's|\./alias.ail|./lib/shared.ail|' "$first/main.ail" > "$first/canonical.ail"
isolated "$first" /ailangc canonical.ail -o canonical
cmp "$first/program" "$first/canonical"
cp -a "$first" "$work/second"
"$work/second/ailangc" "$work/second/main.ail" -o "$work/second/rebuilt"
cmp "$first/program" "$work/second/rebuilt"

check_failure() {
    source=$1
    expected=$2
    status=0
    "$first/ailangc" "$source" -o "$first/program" > "$work/stdout" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/stdout" ]
    grep -Fq -- "$expected" "$work/error"
    cmp "$first/program" "$first/canonical"
}

printf '%s\n' 'import { privateValue } from "./lib/left.ail";' > "$first/bad.ail"
check_failure "$first/bad.ail" "bad.ail:1:10: unit does not export 'privateValue'"
grep -Fq 'lib/left.ail:2:10' "$work/error"
printf '%s\n' 'import { value } from "./lib/left.ail";' 'value(9);' > "$first/bad.ail"
check_failure "$first/bad.ail" "bad.ail:2:1: wrong number of arguments 'value'"
grep -Fq 'lib/left.ail:3:17' "$work/error"
printf '%s\n' 'const value = 1;' 'import { value } from "./lib/left.ail";' > "$first/bad.ail"
check_failure "$first/bad.ail" "bad.ail:2:10: duplicate import or export name 'value'"
grep -Fq 'bad.ail:1:1' "$work/error"
printf '%s\n' 'import { value } from "./absent.ail";' > "$first/bad.ail"
check_failure "$first/bad.ail" "cannot open imported source '$first/./absent.ail'"
printf '%s\n' 'import { value } from "./lib/left.ail/../right.ail";' > "$first/bad.ail"
check_failure "$first/bad.ail" 'cannot open imported source'
printf '%s\n' 'export { value } from "./cycle.ail";' > "$first/bad.ail"
printf '%s\n' 'export { value } from "./bad.ail";' > "$first/cycle.ail"
check_failure "$first/bad.ail" 'cycle.ail:1:10: cyclic unit import'
grep -Fq -- "$first/bad.ail -> $first/cycle.ail -> $first/bad.ail" "$work/error"
printf '%s\n' 'import { value } from "./statements.ail";' > "$first/bad.ail"
printf '%s\n' 'export function value() { return 65; }' 'write(65);' > "$first/statements.ail"
check_failure "$first/bad.ail" 'statements.ail:2:1: imported unit may contain only declarations'

mkdir -p "$work/recursive/src"
manifest=$work/recursive/ailang.toml
cat > "$manifest" <<'TOML'
[package]
name = "recursive"
version = "0.1.0"
recursive-units = false
TOML
cat > "$work/recursive/src/main.ail" <<'AILANG'
import { even } from "./even.ail";
export function sentinel() { return 65; }
if (!even(8) || even(9)) { fail(); }
write("mutual imports ok\n");
AILANG
cat > "$work/recursive/src/even.ail" <<'AILANG'
import { odd } from "./odd.ail";
export function even(value) { return value === 0 || odd(value - 1); }
AILANG
cat > "$work/recursive/src/odd.ail" <<'AILANG'
import { even } from "./even.ail";
export function odd(value) { return value !== 0 && even(value - 1); }
AILANG
reject_package() {
    status=0
    "$first/ailangc" --check --manifest-path "$manifest" > "$work/stdout" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    grep -Fq "$1" "$work/error"
}
reject_package 'cyclic unit import'
sed -i 's/recursive-units = false/recursive-units = true/' "$manifest"
"$first/ailangc" --manifest-path "$manifest" -o "$work/recursive-program"
[ "$("$work/recursive-program")" = 'mutual imports ok' ]
printf '%s\n' 'import { sentinel } from "./main.ail";' >> "$work/recursive/src/odd.ail"
reject_package 'cyclic unit import'
printf '%s\n' 'export { even } from "./odd.ail";' > "$work/recursive/src/even.ail"
printf '%s\n' 'export { even } from "./even.ail";' > "$work/recursive/src/odd.ail"
reject_package 'cyclic re-export'

cp "$first/lib/shared.ail" "$work/shared.ail"
status=0
"$first/ailangc" "$first/main.ail" -o "$first/alias.ail" 2> "$work/error" || status=$?
[ "$status" = 2 ]
grep -Fq 'compiler output refers to a source unit' "$work/error"
cmp "$first/lib/shared.ail" "$work/shared.ail"
printf '%s\n' 'Named imports, re-exports, canonical units and module diagnostics verified.'
