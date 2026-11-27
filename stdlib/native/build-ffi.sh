#!/bin/sh
set -eu
if [ "${1:-}" = --windows ]; then
    shift
    # Use the same preferred base in each staging directory. PE relocation
    # records and dynamic-base support let Windows choose a different base.
    linker_flags=-Wl,--no-insert-timestamp,--image-base,0x180000000
    if [ "$#" -eq 3 ]; then
        case "$3" in
            c) compiler=${MINGW_CC:-x86_64-w64-mingw32-gcc}; standard=c11; language=c ;;
            cpp) compiler=${MINGW_CXX:-x86_64-w64-mingw32-g++}; standard=c++17; language=c++ ;;
            *) exit 2 ;;
        esac
        exec "$compiler" "-std=$standard" -x "$language" -O2 -Wall -Wextra -Werror \
            -shared -static "$linker_flags" "$1" -o "$2"
    fi
    if [ "$#" -ne 2 ]; then exit 2; fi
    sysroot=${AILANG_MINGW_SYSROOT:-/usr/x86_64-w64-mingw32/sys-root/mingw}
    if [ ! -r "$sysroot/include/ffi.h" ] || [ ! -r "$sysroot/lib/libffi.a" ]; then
        printf 'Windows FFI needs MinGW-w64 libffi headers and libffi.a in %s. Set AILANG_MINGW_SYSROOT.\n' "$sysroot" >&2
        exit 2
    fi
    exec "${MINGW_CC:-x86_64-w64-mingw32-gcc}" -std=c11 -O2 -Wall -Wextra -Werror \
        -shared -static "$linker_flags" -DFFI_STATIC_BUILD \
        -I"$sysroot/include" "$1" "${1%/*}/process-win64.c" "${1%/*}/fs-win64.c" \
        "$sysroot/lib/libffi.a" -o "$2"
fi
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
