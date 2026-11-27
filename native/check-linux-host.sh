#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
architecture=${1:-}
case "$architecture" in
    aarch64|riscv64) shift ;;
    *) printf '%s\n' 'usage: sh native/check-linux-host.sh aarch64|riscv64 AILANGC QEMU' >&2; exit 2 ;;
esac
seed=$(realpath "${1:-${AILANGC:-target/native/ailangc}}")
runner=${2:-}
if [ -z "$runner" ] || [ "$#" -gt 2 ]; then
    printf '%s\n' 'usage: sh native/check-linux-host.sh aarch64|riscv64 AILANGC QEMU' >&2
    exit 2
fi
runner=$(command -v "$runner")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
ln -s "$(pwd -P)/stdlib" "$work/stdlib"
host=$architecture-unknown-linux-gnu
x86=x86_64-unknown-linux-gnu
manifest=compiler/ailang.toml

"$seed" --package --manifest-path "$manifest" --target "$host" -o "$work/stage1"
"$runner" "$work/stage1" --package --manifest-path "$manifest" -o "$work/stage2"
"$runner" "$work/stage2" --package --manifest-path "$manifest" --target native -o "$work/stage3"
cmp "$work/stage2" "$work/stage3"
sha256sum "$work/stage2" "$work/stage3"

"$runner" "$work/stage3" --require-target runner --target native > "$work/target"
printf '%s\0' "$host" > "$work/expected-target"
cmp "$work/target" "$work/expected-target"
"$runner" "$work/stage3" --safe --check compiler/src/core-operands.ail

example=examples/script/hello.ail
"$runner" "$work/stage3" "$example" -o "$work/hello-host"
"$runner" "$work/stage3" "$example" --target "$x86" -o "$work/hello-x86"
"$seed" "$example" --target "$x86" -o "$work/reference-x86"
cmp "$work/hello-x86" "$work/reference-x86"
"$runner" "$work/hello-host" > "$work/host.stdout"
"$work/hello-x86" > "$work/x86.stdout"
printf '%s\n' 'Привет, AILang!' > "$work/expected"
cmp "$work/host.stdout" "$work/expected"
cmp "$work/x86.stdout" "$work/expected"
printf '%s stage2 and stage3 are identical. Both native and cross output ran successfully.\n' "$architecture"
