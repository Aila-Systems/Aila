#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ "$#" -ne 2 ]; then
    printf '%s\n' 'usage: sh native/check-windows-ffi.sh MINGW64_SYSROOT WINE64' >&2
    exit 2
fi
sysroot=$(realpath -e -- "$1")
runner=$(realpath -e -- "$(command -v "$2")")
compiler=$(realpath -e -- "${AILANGC:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
target=x86_64-pc-windows-msvc
bridge=$work/libailang-ffi.dll
fixture='библиотека с пробелом.dll'

"${MINGW_CC:-x86_64-w64-mingw32-gcc}" -std=c11 -O2 -Wall -Wextra -Werror \
    -shared -DFFI_STATIC_BUILD -I"$sysroot/include" stdlib/native/ffi.c "$sysroot/lib/libffi.a" -o "$bridge"
"${MINGW_CXX:-x86_64-w64-mingw32-g++}" -std=c++17 -O2 -Wall -Wextra -Werror \
    -shared -static-libgcc -static-libstdc++ tests/native/ffi_fixture.cpp -o "$work/$fixture"
if [ -f "$sysroot/bin/libwinpthread-1.dll" ]; then
    cp -- "$sysroot/bin/libwinpthread-1.dll" "$work"
fi
LC_ALL=C awk 'BEGIN { for (byte = 0; byte < 22000; byte++) printf "%c", 65 + byte % 26 }' > "$work/expected"
printf '%s\r\n' 'C++ finalizer' >> "$work/expected"

for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    "$compiler" --ffi --target "$target" tests/native/ffi.ail -o "$work/program.exe" ${flag:+"$flag"}
    (cd "$work" && "$runner" ./program.exe "./$fixture") > "$work/actual"
    cmp "$work/expected" "$work/actual"
    printf '%s\n' "Windows C and C++ FFI passed in $profile."
done

package="$work/пакет FFI"
mkdir -p "$package/src" "$package/tests" "$package/native files"
cp tests/native/ffi.ail "$package/src/main.ail"
cp -- "$bridge" "$package/native files/win-bridge.dll"
cp -- "$work/$fixture" "$package/native files/libfixture.dll"
libraries='"native files/libfixture.dll"'
if [ -f "$work/libwinpthread-1.dll" ]; then
    cp -- "$work/libwinpthread-1.dll" "$package/native files/"
    libraries="$libraries, \"native files/libwinpthread-1.dll\""
fi
cat > "$package/ailang.toml" <<TOML
[package]
name = "win-ffi"
version = "0.1.0"
mode = "raw"

[ffi]
bridge = "native files/win-bridge.dll"
libraries = [$libraries]
TOML
cat > "$package/tests/load.ail" <<'AILANG'
import { ffiClose, ffiOpen } from "std/ffi";
copyBytes(500, "libfixture.dll\0");
const library = ffiOpen(500);
if (library < 0 || ffiClose(library) !== 0) { fail(); }
AILANG

export AILANGC="$compiler"
manifest="$package/ailang.toml"
native/ailang plan --manifest-path "$manifest" --target "$target" > "$work/plan"
grep -Fq '"libailang-ffi.dll"' "$work/plan"
native/ailang build --manifest-path "$manifest" --target "$target" --release
artifact="$package/target/$target/release/win-ffi.exe"
bundle=$(dirname -- "$(realpath -e -- "$artifact")")
test -f "$bundle/libailang-ffi.dll"
test -f "$bundle/libfixture.dll"
test ! -e "$bundle/libailang-ffi.so"
native/ailang run --manifest-path "$manifest" --target "$target" --runner "$runner" --release -- libfixture.dll > "$work/actual"
cmp "$work/expected" "$work/actual"
test "$(dirname -- "$(realpath -e -- "$artifact")")" = "$bundle"
native/ailang test --manifest-path "$manifest" --target "$target" --runner "$runner" --release > "$work/test" 2>&1
grep -Fxq '1 passed, 0 failed' "$work/test"
printf '%s\n' 'damaged bridge' > "$package/native files/win-bridge.dll"
status=0
native/ailang build --manifest-path "$manifest" --target "$target" --release --diagnostics=json > "$work/out" 2> "$work/rejected" || status=$?
test "$status" = 2
grep -Fq '"code":"TARGET006"' "$work/rejected"
grep -Fq 'AMD64 PE32+ DLL' "$work/rejected"
test "$(dirname -- "$(realpath -e -- "$artifact")")" = "$bundle"
cmp "$bridge" "$bundle/libailang-ffi.dll"
printf '%s\n' 'The package retained and executed its published Win64 DLL bundle.'
