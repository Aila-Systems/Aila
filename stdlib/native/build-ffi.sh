#!/bin/sh
set -eu
if [ "$#" -eq 3 ]; then
    case "$3" in
        c) compiler=${CC:-cc}; standard=c11; language=c ;;
        cpp) compiler=${CXX:-c++}; standard=c++17; language=c++ ;;
        *) exit 2 ;;
    esac
    exec "$compiler" "-std=$standard" -x "$language" -O2 -Wall -Wextra -Werror -shared -fPIC \
        -Wl,-z,defs,-z,relro,-z,now "$1" -ldl -o "$2"
fi
if [ "$#" -ne 2 ]; then exit 2; fi
ffi_cflags=$(pkg-config --cflags libffi)
ffi_libs=$(pkg-config --libs libffi)
"${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -shared -fPIC -fvisibility=hidden \
    -Wl,-soname,libailang-ffi.so,-z,relro,-z,now \
    $ffi_cflags "$1" $ffi_libs -ldl -o "$2"
