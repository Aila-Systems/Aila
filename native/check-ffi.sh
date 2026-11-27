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

sed -n '/^<!-- ailang-test: ffi-raw -->$/,/^```$/p' tech_doc/FFI.md | sed '1,2d;$d' > "$work/documented.ail"
grep -Fq 'const strlen' "$work/documented.ail"
native/ailang ffi compile "$work/documented.ail" "$work/documented"
"$work/documented"

mkdir -p "$work/package/src" "$work/package/native" "$work/package/tests"
cp tests/native/ffi.ail "$work/package/src/main.ail"
cp "$work/libfixture.so" "$work/package/native/"
cat > "$work/package/ailang.toml" <<'TOML'
[package]
name = "ffi-demo"
version = "0.1.0"
[ffi]
bridge = "toolchain"
libraries = ["native/libfixture.so"]
TOML
cat > "$work/package/tests/smoke.ail" <<'AILANG'
import { ffiClose, ffiOpen } from "std/ffi";
copyBytes(500, "$ORIGIN/libfixture.so\0");
const library = ffiOpen(500);
if (library < 0 || ffiClose(library) < 0) { fail(); }
AILANG
manifest=$work/package/ailang.toml
artifact=$work/package/target/debug/ffi-demo
CC=false native/ailang check --manifest-path "$manifest"
[ ! -e "$work/package/target" ]
native/ailang build --manifest-path "$manifest"
bundle=$(readlink "$artifact")
native/ailang run --manifest-path "$manifest" -- '$ORIGIN/libfixture.so' > "$work/actual"
cmp "$work/expected" "$work/actual"
[ "$(readlink "$artifact")" = "$bundle" ]
native/ailang test --manifest-path "$manifest" 2> "$work/test-result"
grep -Fxq 'PASS smoke.ail' "$work/test-result"

printf '%s\n' '// rebuild the application' >> "$work/package/src/main.ail"
status=0
CC=false native/ailang build --manifest-path "$manifest" 2> "$work/failed" || status=$?
[ "$status" = 2 ]
grep -Fxq 'build FFI bridge failed' "$work/failed"
[ "$(readlink "$artifact")" = "$bundle" ]
"$artifact" '$ORIGIN/libfixture.so' > "$work/actual"
cmp "$work/expected" "$work/actual"
sed -i '$d' "$work/package/src/main.ail"

test_bridge=$(dirname "$(realpath "$artifact")")/libailang-ffi.so
cp "$test_bridge" "$work/package/native/bridge.so"
printf 'incomplete' > "$test_bridge"
native/ailang build --manifest-path "$manifest" 2> "$work/rebuilt"
grep -Fxq 'rebuild: libailang-ffi.so' "$work/rebuilt"
[ "$(readlink "$artifact")" != "$bundle" ]

cat > "$work/bridge-cc" <<'SH'
#!/bin/sh
exec "$AILANG_TEST_CC" -include "$AILANG_TEST_HEADER" "$@"
SH
chmod +x "$work/bridge-cc"
build_with_header() {
    AILANG_TEST_CC="${CC:-cc}" AILANG_TEST_HEADER="$work/bridge-header.h" CC="$work/bridge-cc" \
        native/ailang build --manifest-path "$manifest"
}
printf '%s\n' '__attribute__((used)) static const char cache_marker[] = "bridge-input-A";' > "$work/bridge-header.h"
build_with_header
bundle_a=$(readlink "$artifact")
grep -aFq 'bridge-input-A' "$(dirname "$(realpath "$artifact")")/libailang-ffi.so"
build_with_header
[ "$(readlink "$artifact")" = "$bundle_a" ]
printf '%s\n' '__attribute__((used)) static const char cache_marker[] = "bridge-input-B";' > "$work/bridge-header.h"
build_with_header 2> "$work/trace"
[ "$(readlink "$artifact")" != "$bundle_a" ]
grep -aFq 'bridge-input-B' "$(dirname "$(realpath "$artifact")")/libailang-ffi.so"

current_bridge() { dirname "$(realpath "$artifact")"; }
cp "$(current_bridge)/libailang-ffi.so" "$work/expected-bridge"
if ! grep -Fq 'FFI toolchain inputs could not be recorded' "$work/trace"; then
    before=$(readlink "$artifact")
    printf '%s\n' '/* header input changed without changing the ELF */' >> "$work/bridge-header.h"
    build_with_header 2> "$work/cache"
    grep -Fxq 'rebuild: FFI toolchain inputs' "$work/cache"
    test "$(readlink "$artifact")" != "$before"
    cmp "$work/expected-bridge" "$(current_bridge)/libailang-ffi.so"

    printf '%s\n' 'int unused_symbol = 1;' > "$work/unused.c"
    compile_unused() {
        "${CC:-cc}" -fPIC -shared "$work/unused.c" -o "$work/libunused.so"
    }
    compile_unused
    cat > "$work/bridge-cc" <<'SH'
#!/bin/sh
exec "$AILANG_TEST_CC" -include "$AILANG_TEST_HEADER" "$@" -Wl,--as-needed "$AILANG_TEST_LIBRARY"
SH
    export AILANG_TEST_LIBRARY="$work/libunused.so"
    build_with_header
    cmp "$work/expected-bridge" "$(current_bridge)/libailang-ffi.so"
    before=$(readlink "$artifact")
    printf '%s\n' 'int unused_symbol = 2;' > "$work/unused.c"
    compile_unused
    build_with_header 2> "$work/cache"
    grep -Fxq 'rebuild: FFI toolchain inputs' "$work/cache"
    test "$(readlink "$artifact")" != "$before"
    cmp "$work/expected-bridge" "$(current_bridge)/libailang-ffi.so"

    before=$(readlink "$artifact")
    printf '%s\n' '# compiler wrapper input changed' >> "$work/bridge-cc"
    build_with_header 2> "$work/cache"
    grep -Fxq 'rebuild: FFI toolchain inputs' "$work/cache"
    test "$(readlink "$artifact")" != "$before"
    cmp "$work/expected-bridge" "$(current_bridge)/libailang-ffi.so"

    sed -i '2i cd "$PWD"' "$work/bridge-cc"
    build_with_header 2> "$work/cache"
    grep -Fq 'FFI toolchain inputs could not be recorded' "$work/cache"
    before=$(readlink "$artifact")
    build_with_header 2> "$work/cache"
    grep -Fq 'FFI toolchain inputs could not be recorded' "$work/cache"
    test "$(readlink "$artifact")" = "$before"
    cmp "$work/expected-bridge" "$(current_bridge)/libailang-ffi.so"
    printf '%s\n' 'The FFI cache tracked headers, linker inputs and compiler tools with identical output.'
else
    printf '%s\n' 'Native input tracing unavailable. FFI reuse checked freshly compiled output.'
fi

sed -i 's|bridge = "toolchain"|bridge = "native/bridge.so"|' "$manifest"
CC=false native/ailang run --manifest-path "$manifest" -- '$ORIGIN/libfixture.so' > "$work/actual"
cmp "$work/expected" "$work/actual"

printf '%s\n' 'if (ffiVoid() !== 0 || fileClose(-1) !== -9) { fail(); }' > "$work/legacy.ail"
native/ailang ffi compile "$work/legacy.ail" "$work/legacy"
"$work/legacy"

printf '%s\n' 'if (linuxIo(39, 0) !== -38) { fail(); }' > "$work/static.ail"
native/ailang compile "$work/static.ail" "$work/static"
"$work/static"
readelf -lW "$work/static" > "$work/headers"
if grep -q INTERP "$work/headers"; then exit 1; fi
printf '%s\n' 'C and C++ FFI, package bundles, cache repair, failed builds and static isolation verified.'
