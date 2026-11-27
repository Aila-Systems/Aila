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
