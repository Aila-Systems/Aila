#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
out=${1:-target/native-bootstrap}
mkdir -p "$out/stage0" "$out/stage1" "$out/stage2" "$out/stage3"

cargo build --locked --bin ailangc
cp target/debug/ailangc "$out/stage0/ailangc"
cat bootstrap/lexer.ail bootstrap/frontend.ail bootstrap/aot.ail bootstrap/ailangc.ail > "$out/compiler.ail"
"$out/stage0/ailangc" "$out/compiler.ail" -o "$out/stage1/ailangc"
"$out/stage1/ailangc" < "$out/compiler.ail" > "$out/stage2/ailangc"
chmod +x "$out/stage2/ailangc"
"$out/stage2/ailangc" < "$out/compiler.ail" > "$out/stage3/ailangc"
chmod +x "$out/stage3/ailangc"
cmp "$out/stage2/ailangc" "$out/stage3/ailangc"
{
    rustc --version
    cargo --version
    sha256sum Cargo.lock "$out/compiler.ail" "$out"/stage*/ailangc
} > "$out/provenance.txt"
cat "$out/provenance.txt"
