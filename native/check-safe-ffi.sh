#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=$PWD
compiler=$(realpath "${1:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/package/src" "$work/package/native"
pkg=$work/package
manifest=$pkg/aila.toml

cat > "$work/upper.c" <<'C'
#include <errno.h>
#include <stdint.h>
#include <stdio.h>

int64_t aila_bytes_v1(const uint8_t *input, size_t count, uint8_t *output, size_t capacity)
{
    FILE *calls = fopen("calls.log", "a");
    if (calls == NULL) return -errno;
    fputs("upper\n", calls);
    if (fclose(calls) != 0) return -errno;
    if (count > 0 && input[0] == '!') {
        if (capacity > 0) output[0] = 'X';
        return (int64_t)capacity + 1;
    }
    if (count > 0 && input[0] == '?') {
        if (capacity > 0) output[0] = 'Y';
        return -EIO;
    }
    if (count > capacity) return -ENOSPC;
    for (size_t i = 0; i < count; i++) output[i] = input[i] >= 'a' && input[i] <= 'z' ? input[i] - 32 : input[i];
    if (count > 0) ((uint8_t *)input)[0] = 'M'; // modifies the bridge's copy only
    return (int64_t)count;
}
C
cat > "$work/reverse.cpp" <<'CXX'
#include <cerrno>
#include <cstddef>
#include <cstdint>

extern "C" std::int64_t aila_bytes_v1(const std::uint8_t *input, std::size_t count,
                                        std::uint8_t *output, std::size_t capacity)
{
    static unsigned calls = 0;
    if (count >= capacity) return -ENOSPC;
    output[0] = static_cast<std::uint8_t>('0' + ++calls);
    for (std::size_t i = 0; i < count; i++) output[i + 1] = input[count - i - 1];
    return static_cast<std::int64_t>(count + 1);
}
CXX
cat > "$work/missing.c" <<'C'
#include <stdint.h>
#include <stddef.h>

extern int64_t aila_bytes_v1(const uint8_t *, size_t, uint8_t *, size_t);
int64_t indirect(const uint8_t *in, size_t size, uint8_t *out, size_t cap)
{
    return aila_bytes_v1(in, size, out, cap); // this DSO does not define the contract
}
C
"${CC:-cc}" -std=c11 -Wall -Wextra -Werror -shared -fPIC "$work/upper.c" -o "$pkg/native/libupper.so"
"${CXX:-c++}" -std=c++17 -Wall -Wextra -Werror -shared -fPIC "$work/reverse.cpp" -o "$pkg/native/libreverse.so"
"${CC:-cc}" -std=c11 -Wall -Wextra -Werror -shared -fPIC "$work/missing.c" \
    -L"$pkg/native" -lupper '-Wl,-rpath,$ORIGIN' -o "$pkg/native/libmissing.so"

doc=$work/documented
mkdir -p "$doc/src" "$doc/native"
sed -n '/^```toml$/,/^```$/p' tech_doc/FFI.md | sed -n '2,/^```$/{ /^```$/!p; }' > "$doc/aila.toml"
cp "$pkg/native/libupper.so" "$doc/native/libtransform.so"
sed -n '/^<!-- aila-test: ffi-safe -->$/,/^```$/p' tech_doc/FFI.md | sed '1,2d;$d' > "$doc/src/main.aila"
grep -Fq 'const result = freeze' "$doc/src/main.aila"
printf '%s\n' 'if (result !== Bytes("ABC")) { fail(); }' >> "$doc/src/main.aila"
AILAC="$compiler" native/aila build --manifest-path "$doc/aila.toml"
(cd "$doc" && ./target/debug/byte-example)

cat > "$manifest" <<'TOML'
[package]
name = "checked-ffi"
version = "0.1.0"
mode = "safe"

[ffi]
bridge = "toolchain"

[ffi.adapters]
upper = "native/libupper.so"
reverse = "native/libreverse.so"
missing = "native/libmissing.so"
TOML

cat > "$pkg/src/main.aila" <<'AILA'
import { appendBytes, bufferLength, freeze } from "std/bytes";
import { callBytes } from "std/ffi-bytes";

const source = Bytes("[abc]");
const output = Buffer.bytes(16);
appendBytes(use output, Bytes("start:"));
try { callBytes(Bytes("upper"), source, 2, 4, use output, 4); fail(); }
catch (error) { if (error !== -2101) { throw error; } }
try { callBytes(Bytes("upper"), source, 0, 1, use output, 11); fail(); }
catch (error) { if (error !== -2101) { throw error; } }
try { callBytes(Bytes("libc.so.6"), source, 0, 1, use output, 1); fail(); }
catch (error) { if (error !== -2) { throw error; } }
try { callBytes(Bytes("missing"), source, 0, 1, use output, 1); fail(); }
catch (error) { if (error !== -2) { throw error; } }
try { callBytes(Bytes("upper"), Bytes("!"), 0, 1, use output, 1); fail(); }
catch (error) { if (error !== -75) { throw error; } }
try { callBytes(Bytes("upper"), Bytes("?"), 0, 1, use output, 1); fail(); }
catch (error) { if (error !== -5) { throw error; } }
if (bufferLength(use output) !== 6) { fail(); }
if (callBytes(Bytes("upper"), source, 1, 3, use output, 3) !== 3 || source !== Bytes("[abc]")) { fail(); }
if (callBytes(Bytes("reverse"), Bytes("ab"), 0, 2, use output, 3) !== 3) { fail(); }
if (callBytes(Bytes("reverse"), Bytes(""), 0, 0, use output, 1) !== 1) { fail(); }
if (freeze(give output) !== Bytes("start:ABC1ba2")) { fail(); }
write("safe ffi ok\n");
AILA

status=0
"$compiler" --check --manifest-path "$manifest" 2> "$work/error" || status=$?
[ "$status" = 2 ]
grep -Fq "SAFE003 adapter must be named in [package].trusted-adapters 'std/ffi-bytes'" "$work/error"
sed -i '/mode = "safe"/a trusted-adapters = ["std/ffi-bytes"]' "$manifest"
AILAC="$compiler" "$project/native/aila" build --manifest-path "$manifest" 2> "$work/build"
grep -Fxq 'Trusted adapter: std/ffi-bytes' "$work/build"
grep -Fxq 'Trusted native adapter: upper native/libupper.so' "$work/build"
"$compiler" --adapters --manifest-path "$manifest" > "$work/adapters"
cat > "$work/expected" <<'EOF'
std/ffi-bytes
ffi upper native/libupper.so
ffi reverse native/libreverse.so
ffi missing native/libmissing.so
EOF
cmp "$work/expected" "$work/adapters"
[ "$(cd "$pkg" && ./target/debug/checked-ffi)" = 'safe ffi ok' ]
printf '%s\n' upper upper upper > "$work/expected-calls"
cmp "$work/expected-calls" "$pkg/calls.log"

cp "$manifest" "$work/manifest"
cp "$pkg/src/main.aila" "$work/main.aila"
reject() {
    message=$1
    status=0
    "$compiler" --check --manifest-path "$manifest" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    grep -Fq "$message" "$work/error"
}
printf '%s\n' 'import { ffiPointer } from "std/ffi"; ffiPointer();' > "$pkg/src/main.aila"
reject "SAFE002 standard library export has no safe interface 'ffiPointer'"
cp "$work/main.aila" "$pkg/src/main.aila"
sed '/^\[ffi\]/,$d' "$work/manifest" > "$manifest"
reject 'FFI001 byte calls require a named library in [ffi.adapters]'
cp "$work/manifest" "$manifest"
sed -i '/bridge =/a libraries = ["native/libupper.so"]' "$manifest"
reject "duplicate manifest section or key 'libupper.so'"
sed -i 's@libraries = .*@libraries = ["native/libextra.so"]@' "$manifest"
reject 'SAFE004 safe compilation rejects the raw FFI bridge'
cp "$work/manifest" "$manifest"
cp "$pkg/native/libupper.so" "$work/liboutside.so"
sed -i 's@native/libupper.so@../liboutside.so@' "$manifest"
reject "FFI library must be a regular file inside the package '../liboutside.so'"

source_pkg=$work/source-package
mkdir -p "$source_pkg/src" "$source_pkg/native"
cat > "$source_pkg/aila.toml" <<'TOML'
[package]
name = "source-adapter"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes"]
[ffi]
bridge = "toolchain"
[ffi.adapters]
compiled = { library = "libcompiled.so", source = "native/compiled.cpp" }
TOML
cat > "$source_pkg/native/compiled.cpp" <<'CXX'
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include "result.hpp"

extern "C" std::int64_t aila_bytes_v1(const std::uint8_t *, std::size_t,
                                        std::uint8_t *out, std::size_t capacity)
{
    if (capacity == 0) return -ENOSPC;
    out[0] = RESULT;
    return 1;
}
CXX
cat > "$source_pkg/src/main.aila" <<'AILA'
import { bufferByteAt } from "std/bytes";
import { callBytes } from "std/ffi-bytes";
const output = Buffer.bytes(1);
if (callBytes(Bytes("compiled"), Bytes(""), 0, 0, use output, 1) !== 1) { fail(); }
write(bufferByteAt(use output, 0));
AILA
source_build() {
    AILAC="$compiler" "$project/native/aila" build --manifest-path "$source_pkg/aila.toml"
}
printf '%s\n' '#define RESULT 65' > "$source_pkg/native/result.hpp"
source_build 2> "$work/source-build"
grep -Fxq 'Trusted native adapter: compiled native/compiled.cpp -> libcompiled.so' "$work/source-build"
artifact=$source_pkg/target/debug/source-adapter
[ "$("$artifact")" = A ]
original=$(readlink -- "$artifact")
source_build 2> "$work/source-build"
[ "$(readlink -- "$artifact")" = "$original" ]
printf '%s\n' '#define RESULT 66' > "$source_pkg/native/result.hpp"
source_build 2> "$work/source-build"
[ "$("$artifact")" = B ]
updated=$(readlink -- "$artifact")
[ "$updated" != "$original" ]
printf '%s\n' '#error rejected header' > "$source_pkg/native/result.hpp"
status=0
source_build 2> "$work/source-build" || status=$?
[ "$status" = 2 ]
grep -Fq 'build FFI adapter failed:' "$work/source-build"
[ "$(readlink -- "$artifact")" = "$updated" ]
[ "$("$artifact")" = B ]

printf '%s\n' 'Typed C and C++ byte adapters, declared bindings and pre-call bounds verified.'
