#!/bin/sh
set -eu
if [ "$#" -ne 1 ]; then
    printf '%s\n' 'usage: sh native/check-sdk-archive.sh SDK.tar.gz' >&2
    exit 2
fi
archive=$(realpath -- "$1")
(cd "$(dirname -- "$archive")" && sha256sum --check "$(basename -- "$archive").sha256")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/sdk" "$work/внешнее приложение/src" "$work/внешнее приложение/tests" "$work/proc"
tar -xzf "$archive" -C "$work/sdk"
(cd "$work/sdk" && sha256sum --check SHA256SUMS)
target=$(awk -F '\t' '$1 == "target" { print $2 }' "$work/sdk/build-info.tsv")
case "$target" in
    x86_64-unknown-linux-gnu|aarch64-unknown-linux-gnu|riscv64-unknown-linux-gnu) ;;
    *) printf 'Unsupported archive target %s\n' "$target" >&2; exit 2 ;;
esac
app="$work/внешнее приложение"

cat > "$app/ailang.toml" <<'CONFIG'
[package]
name = "sdk-client"
version = "0.1.0"
mode = "raw"
CONFIG
cat > "$app/src/main.ail" <<'AILANG'
import { writeI64 } from "std/io";
const size = argument(1, 10000);
if (size !== 6 || memory[10003] !== 32) { fail(); }
writeI64(10100, 42);
write("\n");
AILANG
printf '%s\n' 'if (-7 % 3 !== -1) { fail(); }' > "$app/tests/arithmetic.ail"

isolated() {
    bwrap --unshare-all --die-with-parent --clearenv --bind "$work" / --proc /proc         --chdir '/внешнее приложение' "$@"
}

isolated /sdk/ailang targets > "$work/targets"
awk -F '\t' -v target="$target" '$1 == target && $12 == "available" && $13 == "available" { found = 1 } END { exit !found }' "$work/targets"
isolated /sdk/ailang compile '/внешнее приложение/src/main.ail' direct
isolated './direct' 'one ok' > "$work/direct.out"
isolated /sdk/ailang build --release
isolated /sdk/ailang run --release -- 'one ok' > "$work/run.out"
printf '42\n' > "$work/expected"
cmp "$work/expected" "$work/direct.out"
cmp "$work/expected" "$work/run.out"
isolated /sdk/ailang test --release > "$work/tests" 2>&1
grep -Fxq '1 passed, 0 failed' "$work/tests"
isolated /sdk/ailang-fmt script src/main.ail src/main.ail > "$work/formatted.ail"
test -s "$work/formatted.ail"
isolated /sdk/ailang-fmt script /formatted.ail src/main.ail > "$work/formatted-again.ail"
cmp "$work/formatted.ail" "$work/formatted-again.ail"
printf '%s\n' 'The extracted native SDK compiled, built, ran, tested and formatted an external project in a clean root.'
