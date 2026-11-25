#!/bin/sh
set -eu
if [ "$#" -ne 2 ]; then exit 2; fi
ffi_cflags=$(pkg-config --cflags libffi)
ffi_libs=$(pkg-config --libs libffi)
"${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -shared -fPIC -fvisibility=hidden \
    -Wl,-soname,libailang-ffi.so,-z,relro,-z,now \
    $ffi_cflags "$1" $ffi_libs -ldl -o "$2"
