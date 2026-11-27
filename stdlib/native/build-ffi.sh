#!/bin/sh
set -eu
if [ "${1:-}" = --macos ]; then
    shift
    native=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
    . "$native/macos-toolchain.sh"
    case "$#:${3:-}" in
        3:c) standard=c11 ;;
        3:cpp) standard=c++17 ;;
        2:)
            sysroot=${AILANG_DARWIN_LIBFFI:?set AILANG_DARWIN_LIBFFI to the arm64 libffi installation}
            macos_compile c -std=c11 -O2 -g0 -Wall -Wextra -Werror -dynamiclib -fvisibility=hidden \
                -Wl,-S,-install_name,@rpath/libailang-ffi.dylib \
                "-I$sysroot/include" "$1" "$sysroot/lib/libffi.a" -o "$2"
            exit
            ;;
        *) exit 2 ;;
    esac
    macos_compile "$3" "-std=$standard" -O2 -g0 -Wall -Wextra -Werror -dynamiclib \
        "-Wl,-S,-install_name,@rpath/${2##*/}" "$1" -o "$2"
    exit
fi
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
compile_c=${CC:-cc}
compile_cxx=${CXX:-c++}
sysroot=
case "${1:-}" in
    --aarch64)
        triplet=aarch64-linux-gnu
        sysroot=${AILANG_AARCH64_SYSROOT:?set AILANG_AARCH64_SYSROOT to the AArch64 FFI sysroot}
        compile_c=${AARCH64_CC:-aarch64-linux-gnu-gcc}
        compile_cxx=${AARCH64_CXX:-aarch64-linux-gnu-g++}
        shift
        ;;
    --riscv64)
        triplet=riscv64-linux-gnu
        sysroot=${AILANG_RISCV64_SYSROOT:?set AILANG_RISCV64_SYSROOT to the RISC-V FFI sysroot}
        compile_c=${RISCV64_CC:-riscv64-linux-gnu-gcc}
        compile_cxx=${RISCV64_CXX:-riscv64-linux-gnu-g++}
        shift
        ;;
esac
if [ -n "$sysroot" ]; then
    export PKG_CONFIG_SYSROOT_DIR="$sysroot"
    export PKG_CONFIG_LIBDIR="$sysroot/usr/lib/$triplet/pkgconfig:$sysroot/usr/lib64/pkgconfig:$sysroot/usr/lib/pkgconfig:$sysroot/usr/share/pkgconfig"
    export PKG_CONFIG_PATH=""
fi
run_compiler() {
    compiler=$1
    shift
    if [ -n "$sysroot" ]; then exec "$compiler" "--sysroot=$sysroot" "$@"; fi
    exec "$compiler" "$@"
}

if [ "$#" -eq 3 ]; then
    case "$3" in
        c) compiler=$compile_c; standard=c11; language=c ;;
        cpp) compiler=$compile_cxx; standard=c++17; language=c++ ;;
        *) exit 2 ;;
    esac
    run_compiler "$compiler" "-std=$standard" -x "$language" -O2 -Wall -Wextra -Werror -shared -fPIC \
        -Wl,-z,defs,-z,relro,-z,now "$1" -ldl -o "$2"
fi
if [ "$#" -ne 2 ]; then exit 2; fi
if [ -n "$sysroot" ]; then
    ffi_include=$(pkg-config --variable=includedir libffi)
    ffi_lib=$(pkg-config --variable=libdir libffi)
    test -n "$ffi_include" && test -n "$ffi_lib"
    # pkgconf applies PKG_CONFIG_SYSROOT_DIR to variables. Other pkg-config
    # implementations can return the original absolute paths.
    case "$ffi_include" in "$sysroot"/*) ;; *) ffi_include=$sysroot$ffi_include ;; esac
    case "$ffi_lib" in "$sysroot"/*) ;; *) ffi_lib=$sysroot$ffi_lib ;; esac
    run_compiler "$compile_c" -std=c11 -O2 -Wall -Wextra -Werror -shared -fPIC -fvisibility=hidden \
        -Wl,-soname,libailang-ffi.so,-z,relro,-z,now \
        "-I$ffi_include" "$1" "-L$ffi_lib" -lffi -ldl -o "$2"
fi
ffi_cflags=$(pkg-config --cflags libffi)
ffi_libs=$(pkg-config --libs libffi)
run_compiler "$compile_c" -std=c11 -O2 -Wall -Wextra -Werror -shared -fPIC -fvisibility=hidden \
    -Wl,-soname,libailang-ffi.so,-z,relro,-z,now \
    $ffi_cflags "$1" $ffi_libs -ldl -o "$2"
