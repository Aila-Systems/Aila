#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ "$#" -ne 3 ]; then
    printf '%s\n' 'usage: CC=CROSS_CC CXX=CROSS_CXX sh native/check-linux-ffi-target.sh TARGET QEMU SYSROOT' >&2
    exit 2
fi
target=$1
runner=$(realpath -e -- "$(command -v "$2")")
sysroot=$(realpath -e -- "$3")
case "$target" in
    aarch64-unknown-linux-gnu) interpreter=/lib/ld-linux-aarch64.so.1; triplet=aarch64-linux-gnu ;;
    riscv64-unknown-linux-gnu) interpreter=/lib/ld-linux-riscv64-lp64d.so.1; triplet=riscv64-linux-gnu ;;
    *) exit 2 ;;
esac
compiler=$(realpath -e -- "${AILANGC:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
ulimit -c 0
ln -s "$sysroot" "$work/целевой sysroot"
case "$target" in
    aarch64-*)
        export AILANG_AARCH64_SYSROOT="$work/целевой sysroot"
        export AARCH64_CC="${CC:-$triplet-gcc}" AARCH64_CXX="${CXX:-$triplet-g++}"
        flag=--aarch64
        ;;
    riscv64-*)
        export AILANG_RISCV64_SYSROOT="$work/целевой sysroot"
        export RISCV64_CC="${CC:-$triplet-gcc}" RISCV64_CXX="${CXX:-$triplet-g++}"
        flag=--riscv64
        ;;
esac

sh stdlib/native/build-ffi.sh "$flag" stdlib/native/ffi.c "$work/libailang-ffi.so"
sh stdlib/native/build-ffi.sh "$flag" tests/native/ffi_fixture.cpp "$work/libfixture.so" cpp
LC_ALL=C awk 'BEGIN { for (byte = 0; byte < 22000; byte++) printf "%c", 65 + byte % 26 }' > "$work/expected"
printf '%s\n' 'C++ finalizer' >> "$work/expected"

app="$work/типизированный пакет"
mkdir -p "$app/src"
cat > "$app/ailang.toml" <<'TOML'
[package]
name = "checked-ffi"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes"]
[ffi]
bridge = "toolchain"
[ffi.adapters]
upper = "libupper.so"
TOML
cat > "$work/upper.c" <<'C'
#include <stddef.h>
#include <stdint.h>

int64_t ailang_bytes_v1(const uint8_t *input, size_t size, uint8_t *output, size_t capacity)
{
    if (size > capacity) return -28;
    for (size_t index = 0; index < size; index++)
        output[index] = (uint8_t)(input[index] - 'a' + 'A');
    return (int64_t)size;
}
C
sh stdlib/native/build-ffi.sh "$flag" "$work/upper.c" "$app/libupper.so" c
cp "$work/libailang-ffi.so" "$app/"
cat > "$app/src/main.ail" <<'AILANG'
import { bufferLength, freeze } from "std/bytes";
import { callBytes } from "std/ffi-bytes";
const input = Bytes("abc");
const output = Buffer.bytes(3);
try { callBytes(Bytes("upper"), input, 2, 2, use output, 2); fail(); }
catch (error) { if (error !== -2101 || bufferLength(use output) !== 0) { fail(); } }
try { callBytes(Bytes("absent"), input, 0, 1, use output, 1); fail(); }
catch (error) { if (error !== -2 || bufferLength(use output) !== 0) { fail(); } }
if (callBytes(Bytes("upper"), input, 0, 3, use output, 3) !== 3
    || freeze(give output) !== Bytes("ABC")) { fail(); }
write("checked adapter ok\n");
AILANG
printf '%s\n' 'checked adapter ok' > "$work/expected-adapter"

for profile in debug release; do
    set --
    if [ "$profile" = release ]; then set -- --release; fi
    "$compiler" --ffi --target "$target" tests/native/ffi.ail -o "$work/program" "$@"
    readelf -lW "$work/program" > "$work/elf"
    grep -Fq "$interpreter" "$work/elf"
    "$runner" -L "$sysroot" "$work/program" "$work/libfixture.so" > "$work/actual"
    cmp "$work/expected" "$work/actual"
    "$compiler" --package --manifest-path "$app/ailang.toml" --ffi --target "$target" -o "$app/adapter" "$@"
    "$runner" -L "$sysroot" "$app/adapter" > "$work/actual"
    cmp "$work/expected-adapter" "$work/actual"
    printf '%s C, C++ and checked byte adapters passed in %s.\n' "$target" "$profile"
done

export AILANGC="$compiler" AILANG_FFI_QEMU="$runner" AILANG_FFI_SYSROOT="$sysroot"
cat > "$work/run-target" <<'SH'
#!/bin/sh
exec "$AILANG_FFI_QEMU" -L "$AILANG_FFI_SYSROOT" "$@"
SH
chmod +x "$work/run-target"
mkdir "$app/native code" "$app/tests"
cp "$work/upper.c" "$app/native code/upper.c"
cat > "$app/native code/suffix.cpp" <<'CPP'
#include <cstddef>
#include <cstdint>
#include "suffix.hpp"

extern "C" std::int64_t ailang_bytes_v1(
    const std::uint8_t *, std::size_t, std::uint8_t *output, std::size_t capacity)
{
    if (capacity == 0) return -28;
    output[0] = suffix;
    return 1;
}
CPP
printf '%s\n' "constexpr char suffix = '!';" > "$app/native code/suffix.hpp"
manifest=$app/ailang.toml
sed -i 's/upper = "libupper.so"/upper = { source = "native code\/upper.c", library = "libupper.so" }/' "$manifest"
printf '%s\n' 'suffix = { source = "native code/suffix.cpp", library = "libsuffix.so" }' >> "$manifest"
sed -i -e 's/Buffer.bytes(3)/Buffer.bytes(4)/' \
    -e '/|| freeze/i\    || callBytes(Bytes("suffix"), input, 0, 1, use output, 1) !== 1' \
    -e 's/Bytes("ABC")/Bytes("ABC!")/' "$app/src/main.ail"
cp "$app/src/main.ail" "$app/tests/call.ail"

for profile in debug release; do
    set --
    if [ "$profile" = release ]; then set -- --release; fi
    native/ailang run --manifest-path "$manifest" --target "$target" --runner "$work/run-target" "$@" > "$work/actual"
    cmp "$work/expected-adapter" "$work/actual"
    artifact="$app/target/$target/$profile/checked-ffi"
    bundle=$(dirname -- "$(realpath -e -- "$artifact")")
    for library in libailang-ffi.so libupper.so libsuffix.so; do
        test -f "$bundle/$library"
    done
    native/ailang build --manifest-path "$manifest" --target "$target" "$@"
    test "$(dirname -- "$(realpath -e -- "$artifact")")" = "$bundle"
    native/ailang test --manifest-path "$manifest" --target "$target" --runner "$work/run-target" "$@" > "$work/test" 2>&1
    grep -Fxq '1 passed, 0 failed' "$work/test"
    printf '%s package C and C++ adapters passed in %s.\n' "$target" "$profile"
done

sed -i 's/^upper = .*/upper = "libupper.so"/' "$manifest"
python3 - "$app/libupper.so" "$target" <<'PY'
import sys
from pathlib import Path

library = Path(sys.argv[1])
image = bytearray(library.read_bytes())
if sys.argv[2].startswith("riscv64"):
    image[48] &= ~4  # Remove EF_RISCV_FLOAT_ABI_DOUBLE.
else:
    image[18:20] = (62).to_bytes(2, "little")  # EM_X86_64
library.write_bytes(image)
PY
status=0
native/ailang build --manifest-path "$manifest" --target "$target" --release --diagnostics=json > "$work/out" 2> "$work/rejected" || status=$?
test "$status" = 2
grep -Fq '"code":"TARGET006"' "$work/rejected"
grep -Fq 'ELF64 shared library' "$work/rejected"
test "$(dirname -- "$(realpath -e -- "$artifact")")" = "$bundle"
printf '%s rejected the incompatible adapter and preserved the published package.\n' "$target"
