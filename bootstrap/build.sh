#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
out=${1:-target/native-bootstrap}
seed=${2:-bootstrap/seed/ailac-linux-x86_64}
manifest=ailac/aila.toml
if [ "$seed" = bootstrap/seed/ailac-linux-x86_64 ]; then
    sha256sum --check bootstrap/seed/SHA256SUMS
fi
if [ ! -x "$seed" ]; then
    printf 'Bootstrap compiler is not executable: %s\n' "$seed" >&2
    exit 1
fi
mkdir -p "$out/stage0" "$out/stage1" "$out/stage2" "$out/stage3"
sdk=$(pwd -P)/stdlib
for stage in 0 1 2 3; do
    ln -sfnT "$sdk" "$out/stage$stage/stdlib"
done

cp "$seed" "$out/stage0/ailac"
for stage in 0 1 2; do
    next=$((stage + 1))
    compiler=$out/stage$stage/ailac
    "$compiler" --package --manifest-path "$manifest" -o "$out/stage$next/ailac"
done
cmp "$out/stage2/ailac" "$out/stage3/ailac"
"$out/stage3/ailac" --safe --check ailac/src/core/instructions.aila
"$out/stage3/ailac" --dependencies --package --manifest-path "$manifest" > "$out/dependencies.nul"
xargs -0 sh -c '
    root=$1; shift
    for path do
        case "$path" in
            "$root"/*.aila|"$root"/*/aila.toml) sha256sum -- "${path#"$root"/}" || exit ;;
        esac
    done
' sh "$(pwd -P)" < "$out/dependencies.nul" > "$out/sources.sha256"
test -s "$out/sources.sha256"
sha256sum "$out/sources.sha256" "$out"/stage[0-3]/ailac > "$out/provenance.txt"
cat "$out/provenance.txt"
