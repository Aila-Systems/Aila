#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
out=${1:-target/native-bootstrap}
seed=${2:-bootstrap/seed/ailangc-linux-x86_64}
if [ "$seed" = bootstrap/seed/ailangc-linux-x86_64 ]; then
    sha256sum --check bootstrap/seed/SHA256SUMS
fi
if [ ! -x "$seed" ]; then
    printf 'Bootstrap compiler is not executable: %s\n' "$seed" >&2
    exit 1
fi
mkdir -p "$out/stage0" "$out/stage1" "$out/stage2" "$out/stage3"

cp "$seed" "$out/stage0/ailangc"
sed 's/^export function /function /' bootstrap/lexer.ail > "$out/compiler.ail"
cat bootstrap/frontend.ail bootstrap/types.ail bootstrap/enums.ail bootstrap/ownership.ail bootstrap/tasks.ail bootstrap/records.ail bootstrap/state.ail bootstrap/state-replay.ail bootstrap/trace.ail bootstrap/migrations.ail bootstrap/units.ail bootstrap/packages.ail bootstrap/ffi-adapters.ail bootstrap/safe.ail bootstrap/generation.ail bootstrap/stdlib.ail bootstrap/aot.ail bootstrap/ailangc.ail >> "$out/compiler.ail"
"$out/stage0/ailangc" "$out/compiler.ail" -o "$out/stage1/ailangc"
"$out/stage1/ailangc" < "$out/compiler.ail" > "$out/stage2/ailangc"
chmod +x "$out/stage2/ailangc"
"$out/stage2/ailangc" < "$out/compiler.ail" > "$out/stage3/ailangc"
chmod +x "$out/stage3/ailangc"
cmp "$out/stage2/ailangc" "$out/stage3/ailangc"
sha256sum "$out/compiler.ail" "$out"/stage[0-3]/ailangc > "$out/provenance.txt"
cat "$out/provenance.txt"
