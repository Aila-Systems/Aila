#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=${1:-target/native/ailac}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
first=$work/first
for package in app left right 'shared source'; do
    mkdir -p "$first/$package/src"
done
cp "$compiler" "$first/ailac"
cat > "$first/app/aila.toml" <<'TOML'
[package]
name = "app"
version = '0.1.0'

[dependencies]
policy-left = { path = "../left" } # an alias differs from the package name
right = { path = '../right' }
TOML
cat > "$first/left/aila.toml" <<'TOML'
[package]
name = "left"
version = "0.1.0"
[dependencies]
shared = { path = "../shared source" }
TOML
cat > "$first/right/aila.toml" <<'TOML'
[dependencies]
shared = { path = "../shared-alias" }
[package]
name = "right"
version = "0.1.0"
TOML
cat > "$first/shared source/aila.toml" <<'TOML'
[package]
name = "shared"
version = "0.1.0"
TOML
ln -s 'shared source' "$first/shared-alias"
cat > "$first/app/src/main.aila" <<'AILA'
import { value } from "policy-left";
import { value as next } from "right";
write(value()); write(next());
AILA
cat > "$first/left/src/lib.aila" <<'AILA'
import { marker } from "shared";
function adjust() { return marker(); }
export function value() { return adjust(); }
AILA
cat > "$first/right/src/lib.aila" <<'AILA'
import { marker } from "shared";
function adjust() { return marker() + 1; }
export function value() { return adjust(); }
AILA
cat > "$first/shared source/src/lib.aila" <<'AILA'
export function marker() { return 65; }
AILA

isolated() {
    root=$1
    directory=$2
    shift 2
    bwrap --unshare-all --die-with-parent --clearenv --bind "$root" / --chdir "$directory" "$@"
}

isolated "$first" /app/src /ailac --package -o /program
isolated "$first" / /program > "$work/actual"
printf 'AB' > "$work/expected"
cmp "$work/expected" "$work/actual"
isolated "$first" / /ailac /app/src/main.aila -o /explicit --manifest-path /app/aila.toml
cmp "$first/program" "$first/explicit"
isolated "$first" /app/src /ailac --check --package > "$work/actual"
[ ! -s "$work/actual" ]
isolated "$first" /left/src /ailac --check --package
cp -R stdlib "$first/stdlib"
AILAC="$first/ailac" native/aila check --manifest-path "$first/app/aila.toml"
cp -a "$first" "$work/second"
isolated "$work/second" / /ailac --manifest-path /app/aila.toml -o /rebuilt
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

printf '%s\n' 'import { marker } from "shared";' > "$first/app/src/bad.aila"
check_failure '/app/src/bad.aila:1:24: undeclared package dependency' \
    /ailac /app/src/bad.aila --manifest-path /app/aila.toml -o /program
printf '%s\n' 'import { value } from "../../right/src/lib.aila";' > "$first/app/src/bad.aila"
check_failure '/app/src/bad.aila:1:23: import escapes its package directory' \
    /ailac /app/src/bad.aila --manifest-path /app/aila.toml -o /program
ln -s ../../right/src/lib.aila "$first/app/src/external.aila"
printf '%s\n' 'import { value } from "./external.aila";' > "$first/app/src/bad.aila"
check_failure '/app/src/bad.aila:1:23: import escapes its package directory' \
    /ailac /app/src/bad.aila --manifest-path /app/aila.toml -o /program
printf '%s\n' 'version = "0.1.0"' > "$first/bad.toml"
check_failure '/bad.toml:1:1: manifest feature is not supported by this resolver yet' \
    /ailac --check --manifest-path /bad.toml
printf '%s\n' '[package]' 'name = 3' > "$first/bad.toml"
check_failure '/bad.toml:2:1: invalid manifest value' /ailac --check --manifest-path /bad.toml
printf '%s\n' '[package]' 'name = "one"' 'name = "two"' > "$first/bad.toml"
check_failure '/bad.toml:3:1: duplicate manifest key or section' /ailac --check --manifest-path /bad.toml
cp "$first/app/aila.toml" "$work/app.toml"
check_failure '/app/aila.toml: compiler output refers to an input file' /ailac --manifest-path /app/aila.toml -o /app/aila.toml
cmp "$first/app/aila.toml" "$work/app.toml"

cat >> "$first/shared source/aila.toml" <<'TOML'
[dependencies]
app = { path = "../app" }
TOML
check_failure 'app -> left -> shared -> app' /ailac --manifest-path /app/aila.toml -o /program
printf '%s\n' 'Manifest discovery, local dependency resolution and package diagnostics verified.'
