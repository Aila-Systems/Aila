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
sdk=$(pwd -P)/stdlib
for stage in 0 1 2 3; do
    ln -sfnT "$sdk" "$out/stage$stage/stdlib"
done

cp "$seed" "$out/stage0/ailangc"
bridge=
legacy=$(cat bootstrap/transition/SEED_SHA256)
if [ "$(sha256sum "$seed" | cut -d ' ' -f 1)" = "$legacy" ]; then
    bridge=$out/transition/ailangc
    sh bootstrap/build-transition.sh "$bridge" "$seed"
    ln -sfnT "$sdk" "$out/transition/stdlib"
fi
for stage in 0 1 2; do
    next=$((stage + 1))
    compiler=$out/stage$stage/ailangc
    if [ "$stage" = 0 ] && [ -n "$bridge" ]; then compiler=$bridge; fi
    "$compiler" --package --manifest-path compiler/ailang.toml -o "$out/stage$next/ailangc"
done
cmp "$out/stage2/ailangc" "$out/stage3/ailangc"
"$out/stage3/ailangc" --safe --check compiler/src/core-operands.ail
"$out/stage3/ailangc" --dependencies --package --manifest-path compiler/ailang.toml > "$out/dependencies.nul"
xargs -0 sh -c '
    root=$1; shift
    for path do
        case "$path" in
            "$root"/*.ail|"$root"/*/ailang.toml) sha256sum -- "${path#"$root"/}" || exit ;;
        esac
    done
' sh "$(pwd -P)" < "$out/dependencies.nul" > "$out/sources.sha256"
test -s "$out/sources.sha256"
sha256sum "$out/sources.sha256" "$out"/stage[0-3]/ailangc > "$out/provenance.txt"
if [ -n "$bridge" ]; then sha256sum "$bridge" >> "$out/provenance.txt"; fi
cat "$out/provenance.txt"
