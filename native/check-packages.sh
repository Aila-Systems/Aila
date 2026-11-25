#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=${1:-target/native/ailangc}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
first=$work/first
for package in app left right 'shared source'; do
    mkdir -p "$first/$package/src"
done
cp "$compiler" "$first/ailangc"
cat > "$first/app/ailang.toml" <<'TOML'
[package]
name = "app"
version = '0.1.0'

[dependencies]
policy-left = { path = "../left" } # an alias differs from the package name
right = { path = '../right' }
TOML
cat > "$first/left/ailang.toml" <<'TOML'
[package]
name = "left"
version = "0.1.0"
[dependencies]
shared = { path = "../shared source" }
TOML
cat > "$first/right/ailang.toml" <<'TOML'
[dependencies]
shared = { path = "../shared-alias" }
[package]
name = "right"
version = "0.1.0"
TOML
cat > "$first/shared source/ailang.toml" <<'TOML'
[package]
name = "shared"
version = "0.1.0"
TOML
ln -s 'shared source' "$first/shared-alias"
cat > "$first/app/src/main.ail" <<'AILANG'
import { value } from "policy-left";
import { value as next } from "right";
write(value()); write(next());
AILANG
cat > "$first/left/src/lib.ail" <<'AILANG'
import { marker } from "shared";
function adjust() { return marker(); }
export function value() { return adjust(); }
AILANG
cat > "$first/right/src/lib.ail" <<'AILANG'
import { marker } from "shared";
function adjust() { return marker() + 1; }
export function value() { return adjust(); }
AILANG
cat > "$first/shared source/src/lib.ail" <<'AILANG'
export function marker() { return 65; }
AILANG

isolated() {
    root=$1
    directory=$2
    shift 2
    bwrap --unshare-all --die-with-parent --clearenv --bind "$root" / --chdir "$directory" "$@"
}

isolated "$first" /app/src /ailangc --package -o /program
isolated "$first" / /program > "$work/actual"
printf 'AB' > "$work/expected"
cmp "$work/expected" "$work/actual"
isolated "$first" / /ailangc /app/src/main.ail -o /explicit --manifest-path /app/ailang.toml
cmp "$first/program" "$first/explicit"
isolated "$first" /app/src /ailangc --check --package > "$work/actual"
[ ! -s "$work/actual" ]
isolated "$first" /left/src /ailangc --check --package
cp -R stdlib "$first/stdlib"
AILANGC="$first/ailangc" native/ailang check --manifest-path "$first/app/ailang.toml"
cp -a "$first" "$work/second"
isolated "$work/second" / /ailangc --manifest-path /app/ailang.toml -o /rebuilt
cmp "$first/program" "$work/second/rebuilt"

check_failure() {
    expected=$1
    shift
    status=0
    isolated "$first" / "$@" > "$work/actual" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/actual" ]
    grep -Fq -- "$expected" "$work/error"
    cmp "$first/program" "$first/explicit"
}

printf '%s\n' 'import { marker } from "shared";' > "$first/app/src/bad.ail"
check_failure "bad.ail:1:24: undeclared package dependency 'shared'" \
    /ailangc /app/src/bad.ail --manifest-path /app/ailang.toml -o /program
printf '%s\n' 'import { value } from "../../right/src/lib.ail";' > "$first/app/src/bad.ail"
check_failure "source lies outside its package '/right/src/lib.ail'" \
    /ailangc /app/src/bad.ail --manifest-path /app/ailang.toml -o /program
ln -s ../../right/src/lib.ail "$first/app/src/external.ail"
printf '%s\n' 'import { value } from "./external.ail";' > "$first/app/src/bad.ail"
check_failure "source lies outside its package '/right/src/lib.ail'" \
    /ailangc /app/src/bad.ail --manifest-path /app/ailang.toml -o /program
printf '%s\n' 'version = "0.1.0"' > "$first/bad.toml"
check_failure "/bad.toml:1:1: unsupported manifest section or key 'version'" \
    /ailangc --check --manifest-path /bad.toml
printf '%s\n' '[package]' 'name = 3' > "$first/bad.toml"
check_failure '/bad.toml:2:8: expected quoted string' /ailangc --check --manifest-path /bad.toml
printf '%s\n' '[package]' 'name = "one"' 'name = "two"' > "$first/bad.toml"
check_failure "/bad.toml:3:1: duplicate manifest section or key 'name'" /ailangc --check --manifest-path /bad.toml
cp "$first/app/ailang.toml" "$work/app.toml"
check_failure 'output refers to a package manifest' /ailangc --manifest-path /app/ailang.toml -o /app/ailang.toml
cmp "$first/app/ailang.toml" "$work/app.toml"

cat >> "$first/shared source/ailang.toml" <<'TOML'
[dependencies]
app = { path = "../app" }
TOML
check_failure 'app -> left -> shared -> app' /ailangc --manifest-path /app/ailang.toml -o /program
printf '%s\n' 'Manifest discovery, local dependency resolution and package diagnostics verified.'
