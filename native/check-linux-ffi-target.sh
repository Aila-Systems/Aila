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
export PKG_CONFIG_SYSROOT_DIR="$sysroot"
export PKG_CONFIG_LIBDIR="$sysroot/usr/lib/$triplet/pkgconfig:$sysroot/usr/lib64/pkgconfig:$sysroot/usr/lib/pkgconfig:$sysroot/usr/share/pkgconfig"

sh stdlib/native/build-ffi.sh stdlib/native/ffi.c "$work/libailang-ffi.so"
"${CXX:-c++}" -std=c++17 -O2 -Wall -Wextra -Werror -shared -fPIC tests/native/ffi_fixture.cpp -o "$work/libfixture.so"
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
"${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -shared -fPIC "$work/upper.c" -o "$app/libupper.so"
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
