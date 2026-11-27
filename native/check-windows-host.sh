#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ "$#" -ne 2 ]; then
    printf '%s\n' 'usage: sh native/check-windows-host.sh AILANGC WINE64' >&2
    exit 2
fi
seed=$(realpath -e -- "$1")
runner=$(realpath -e -- "$(command -v "$2")")
work=$(mktemp -d "${TMPDIR:-/tmp}/ailang Windows.XXXXXX")
trap 'rm -rf -- "$work"' EXIT
ln -s "$(pwd -P)/stdlib" "$work/stdlib"
windows=x86_64-pc-windows-msvc
linux=x86_64-unknown-linux-gnu
manifest=compiler/ailang.toml

"$seed" --package --manifest-path "$manifest" --target "$windows" -o "$work/stage1.exe"
"$runner" "$work/stage1.exe" --package --manifest-path "$manifest" -o "$work/stage2.exe"
"$runner" "$work/stage2.exe" --package --manifest-path "$manifest" --target native -o "$work/stage3.exe"
cmp "$work/stage2.exe" "$work/stage3.exe"
sha256sum "$work/stage2.exe" "$work/stage3.exe"

"$runner" "$work/stage3.exe" --require-target runner --target native > "$work/target"
printf '%s\0' "$windows" > "$work/expected-target"
cmp "$work/target" "$work/expected-target"
"$runner" "$work/stage3.exe" --safe --check compiler/src/core-operands.ail

example=examples/script/hello.ail
"$runner" "$work/stage3.exe" "$example" -o "$work/привет Windows.exe"
"$runner" "$work/stage3.exe" "$example" --target "$linux" -o "$work/hello-linux"
"$seed" "$example" --target "$linux" -o "$work/reference-linux"
cmp "$work/hello-linux" "$work/reference-linux"
chmod +x "$work/hello-linux"
"$runner" "$work/привет Windows.exe" > "$work/windows.stdout"
"$work/hello-linux" > "$work/linux.stdout"
printf '%s\n' 'Привет, AILang!' > "$work/expected"
cmp "$work/windows.stdout" "$work/expected"
cmp "$work/linux.stdout" "$work/expected"
printf '%s\n' 'Windows stage2 and stage3 are identical. Both Windows and Linux output ran successfully.'
