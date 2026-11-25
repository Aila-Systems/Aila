#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

"${CXX:-c++}" -std=c++17 -O2 -Wall -Wextra -Werror -shared -fPIC \
    tests/native/ffi_fixture.cpp -o "$work/libfixture.so"
native/ailang ffi compile tests/native/ffi.ail "$work/program"
readelf -lW "$work/program" > "$work/headers"
readelf -dW "$work/program" > "$work/dynamic"
grep -Fq 'Requesting program interpreter:' "$work/headers"
grep -Fq '[libailang-ffi.so]' "$work/dynamic"
"$work/program" "$work/libfixture.so" > "$work/actual"
LC_ALL=C awk 'BEGIN { for (byte = 0; byte < 22000; byte++) printf "%c", 65 + byte % 26 }' > "$work/expected"
printf '%s\n' 'C++ finalizer' >> "$work/expected"
cmp "$work/expected" "$work/actual"

printf '%s\n' 'if (linuxIo(39, 0) !== -38) { fail(); }' > "$work/static.ail"
native/ailang compile "$work/static.ail" "$work/static"
"$work/static"
readelf -lW "$work/static" > "$work/headers"
if grep -q INTERP "$work/headers"; then exit 1; fi
printf '%s\n' 'C and C++ FFI, mixed types, buffers, invalid inputs and static isolation verified.'
