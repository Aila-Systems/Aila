# Shared compiler selection for Mach-O executables and dynamic libraries.
macos_compile() (
    language=$1
    shift
    probe=false
    if [ "$#" -eq 1 ] && [ "$1" = --probe ]; then probe=true; fi
    if [ -n "${DARWIN_ZIG:-}" ]; then
        if "$probe"; then command -v "$DARWIN_ZIG"; exit; fi
        driver=cc
        if [ "$language" = cpp ]; then driver=c++; fi
        exec "$DARWIN_ZIG" "$driver" -target aarch64-macos.11.0 "$@"
    fi
    if [ "$(uname -s)" = Darwin ]; then
        sdk=${SDKROOT:-$(xcrun --sdk macosx --show-sdk-path)}
        if [ "$language" = cpp ]; then
            compiler=${DARWIN_CXX:-$(xcrun --sdk macosx --find clang++)}
        else
            compiler=${DARWIN_CC:-$(xcrun --sdk macosx --find clang)}
        fi
    else
        sdk=${SDKROOT:?set SDKROOT to a macOS SDK or DARWIN_ZIG to a Zig executable}
        if [ "$language" = cpp ]; then compiler=${DARWIN_CXX:-clang++}; else compiler=${DARWIN_CC:-clang}; fi
    fi
    if [ ! -f "$sdk/usr/lib/libSystem.tbd" ]; then
        printf 'macOS SDK is missing usr/lib/libSystem.tbd in %s\n' "$sdk" >&2
        exit 2
    fi
    if "$probe"; then
        if [ -n "${DARWIN_LINKER:-}" ]; then command -v "$DARWIN_LINKER" || exit; fi
        command -v "$compiler"
        exit
    fi
    if [ -n "${DARWIN_LINKER:-}" ]; then set -- "$@" "--ld-path=$DARWIN_LINKER"; fi
    exec "$compiler" --target=arm64-apple-macos11 -isysroot "$sdk" -Wl,-adhoc_codesign "$@"
)
