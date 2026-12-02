#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ "$#" -ne 2 ]; then
    printf '%s\n' 'usage: sh native/check-windows-ffi.sh MINGW64_SYSROOT WINE64' >&2
    exit 2
fi
sysroot=$(realpath -e -- "$1")
runner=$(realpath -e -- "$(command -v "$2")")
compiler=$(realpath -e -- "${AILAC:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
target=x86_64-pc-windows-msvc
bridge=$work/libaila-ffi.dll
fixture='библиотека с пробелом.dll'

"${MINGW_CC:-x86_64-w64-mingw32-gcc}" -std=c11 -O2 -Wall -Wextra -Werror \
    -shared -DFFI_STATIC_BUILD -I"$sysroot/include" stdlib/native/ffi.c stdlib/native/process-win64.c \
    stdlib/native/fs-win64.c "$sysroot/lib/libffi.a" -o "$bridge"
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
    "$compiler" --ffi --target "$target" tests/native/ffi.aila -o "$work/program.exe" ${flag:+"$flag"}
    (cd "$work" && "$runner" ./program.exe "./$fixture") > "$work/actual"
    cmp "$work/expected" "$work/actual"
    printf '%s\n' "Windows C and C++ FFI passed in $profile."
done

package="$work/пакет FFI"
mkdir -p "$package/src" "$package/tests" "$package/native files"
cp tests/native/ffi.aila "$package/src/main.aila"
cp -- "$bridge" "$package/native files/win-bridge.dll"
cp -- "$work/$fixture" "$package/native files/libfixture.dll"
libraries='"native files/libfixture.dll"'
if [ -f "$work/libwinpthread-1.dll" ]; then
    cp -- "$work/libwinpthread-1.dll" "$package/native files/"
    libraries="$libraries, \"native files/libwinpthread-1.dll\""
fi
cat > "$package/aila.toml" <<TOML
[package]
name = "win-ffi"
version = "0.1.0"
mode = "raw"

[ffi]
bridge = "native files/win-bridge.dll"
libraries = [$libraries]
TOML
cat > "$package/tests/load.aila" <<'AILA'
import { ffiClose, ffiOpen } from "std/ffi";
copyBytes(500, "$ORIGIN/libfixture.dll\0");
const library = ffiOpen(500);
if (library < 0 || ffiClose(library) !== 0) { fail(); }
AILA

export AILAC="$compiler"
manifest="$package/aila.toml"
native/aila plan --manifest-path "$manifest" --target "$target" > "$work/plan"
grep -Fq '"libaila-ffi.dll"' "$work/plan"
native/aila build --manifest-path "$manifest" --target "$target" --release
artifact="$package/target/$target/release/win-ffi.exe"
bundle=$(dirname -- "$(realpath -e -- "$artifact")")
test -f "$bundle/libaila-ffi.dll"
test -f "$bundle/libfixture.dll"
test ! -e "$bundle/libaila-ffi.so"
native/aila run --manifest-path "$manifest" --target "$target" --runner "$runner" --release -- libfixture.dll > "$work/actual"
cmp "$work/expected" "$work/actual"
test "$(dirname -- "$(realpath -e -- "$artifact")")" = "$bundle"
native/aila test --manifest-path "$manifest" --target "$target" --runner "$runner" --release > "$work/test" 2>&1
grep -Fxq '1 passed, 0 failed' "$work/test"
printf '%s\n' 'damaged bridge' > "$package/native files/win-bridge.dll"
status=0
native/aila build --manifest-path "$manifest" --target "$target" --release --diagnostics=json > "$work/out" 2> "$work/rejected" || status=$?
test "$status" = 2
grep -Fq '"code":"TARGET006"' "$work/rejected"
grep -Fq 'AMD64 PE32+ DLL' "$work/rejected"
test "$(dirname -- "$(realpath -e -- "$artifact")")" = "$bundle"
cmp "$bridge" "$bundle/libaila-ffi.dll"
printf '%s\n' 'The package retained and executed its published Win64 DLL bundle.'

safe="$work/проверенные адаптеры"
mkdir -p "$safe/src" "$safe/tests" "$safe/native code"
cat > "$safe/aila.toml" <<'TOML'
[package]
name = "win-safe-ffi"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes"]
[ffi]
bridge = "toolchain"
[ffi.adapters]
upper = { source = "native code/upper.c", library = "libupper.dll" }
suffix = { source = "native code/suffix.cpp", library = "libsuffix.dll" }
TOML
cat > "$safe/native code/upper.c" <<'C'
#include <stddef.h>
#include <stdint.h>

__declspec(dllexport) int64_t aila_bytes_v1(
    const uint8_t *input, size_t size, uint8_t *output, size_t capacity)
{
    if (size > 0 && input[0] == '!') {
        if (capacity > 0) output[0] = 'X';
        return (int64_t)capacity + 1;
    }
    if (size > capacity) return -28;
    for (size_t index = 0; index < size; index++)
        output[index] = (uint8_t)(input[index] - 'a' + 'A');
    return (int64_t)size;
}
C
cat > "$safe/native code/suffix.cpp" <<'CPP'
#include <cstddef>
#include <cstdint>
#include "suffix.hpp"

extern "C" __declspec(dllexport) std::int64_t aila_bytes_v1(
    const std::uint8_t *, std::size_t, std::uint8_t *output, std::size_t capacity)
{
    if (capacity == 0) return -28;
    output[0] = SUFFIX;
    return 1;
}
CPP
printf '%s\n' "#define SUFFIX '!'" > "$safe/native code/suffix.hpp"
cat > "$safe/src/main.aila" <<'AILA'
import { bufferLength, freeze } from "std/bytes";
import { callBytes } from "std/ffi-bytes";
const source = Bytes("abc");
const output = Buffer.bytes(4);
try { callBytes(Bytes("upper"), source, 2, 2, use output, 2); fail(); }
catch (error) { if (error !== -2101 || bufferLength(use output) !== 0) { fail(); } }
try { callBytes(Bytes("unknown"), source, 0, 1, use output, 1); fail(); }
catch (error) { if (error !== -2 || bufferLength(use output) !== 0) { fail(); } }
try { callBytes(Bytes("upper"), Bytes("!"), 0, 1, use output, 1); fail(); }
catch (error) { if (error !== -75 || bufferLength(use output) !== 0) { throw error; } }
if (callBytes(Bytes("upper"), source, 0, 3, use output, 3) !== 3
    || callBytes(Bytes("suffix"), source, 0, 1, use output, 1) !== 1) { fail(); }
const result = freeze(give output);
if (result === Bytes("ABC!")) { write("ABC!\n"); }
else if (result === Bytes("ABC?")) { write("ABC?\n"); }
else { fail(); }
AILA
cp "$safe/src/main.aila" "$safe/tests/cardinal.aila"
export AILA_MINGW_SYSROOT="$sysroot"
manifest="$safe/aila.toml"
native/aila plan --manifest-path "$manifest" --target "$target" > "$work/safe-plan"
grep -Fq '"libupper.dll"' "$work/safe-plan"
grep -Fq '"libsuffix.dll"' "$work/safe-plan"
printf '%s\n' 'ABC!' > "$work/safe-expected"
for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/aila run --manifest-path "$manifest" --target "$target" --runner "$runner" ${flag:+"$flag"} > "$work/actual"
    cmp "$work/safe-expected" "$work/actual"
    artifact="$safe/target/$target/$profile/win-safe-ffi.exe"
    bundle=$(dirname -- "$(realpath -e -- "$artifact")")
    test -f "$bundle/libaila-ffi.dll" && test -f "$bundle/libupper.dll" && test -f "$bundle/libsuffix.dll"
    native/aila test --manifest-path "$manifest" --target "$target" --runner "$runner" ${flag:+"$flag"} > "$work/test" 2>&1
    grep -Fxq '1 passed, 0 failed' "$work/test"
    printf 'Windows checked C and C++ adapters built and ran in %s.\n' "$profile"
done
native/aila build --manifest-path "$manifest" --target "$target" --release
test "$(dirname -- "$(realpath -e -- "$artifact")")" = "$bundle"
printf '%s\n' "#define SUFFIX '?'" > "$safe/native code/suffix.hpp"
printf '%s\n' 'ABC?' > "$work/safe-expected"
native/aila run --manifest-path "$manifest" --target "$target" --runner "$runner" --release > "$work/actual"
cmp "$work/safe-expected" "$work/actual"
test "$(dirname -- "$(realpath -e -- "$artifact")")" != "$bundle"
