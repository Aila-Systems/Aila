#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=$PWD
compiler=$(realpath "${1:-target/native/ailac}")
builder=$(realpath "${AILABUILD:-target/native/aila-build}")
mkdir -p target
work=$(mktemp -d "$PWD/target/check-package-ffi.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/provider/src" "$work/provider/native" \
    "$work/first/src" "$work/second/src"

cat > "$work/provider/aila.toml" <<'TOML'
[package]
name = "provider"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes"]
[ffi]
bridge = "toolchain"
[ffi.adapters]
upper = { source = "native/upper.c", library = "libupper.so" }
TOML
cat > "$work/provider/native/upper.h" <<'C'
#define LETTER 'A'
C
cat > "$work/provider/native/upper.c" <<'C'
#include <stddef.h>
#include <stdint.h>
#include "upper.h"
int64_t aila_bytes_v1(const uint8_t *input, size_t count, uint8_t *output, size_t capacity)
{
    (void)input;
    (void)count;
    if (capacity < 1) return -28;
    output[0] = LETTER;
    return 1;
}
C
cat > "$work/provider/src/lib.aila" <<'AILA'
import { callBytes } from "std/ffi-bytes";
import { freeze } from "std/bytes";
export function letter() -> Bytes {
    const output = Buffer.bytes(1);
    if (callBytes(Bytes("upper"), Bytes(""), 0, 0, use output, 1) !== 1) { fail(); }
    return freeze(give output);
}
AILA

for app in first second; do
    cat > "$work/$app/aila.toml" <<TOML
[package]
name = "$app"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes"]
[dependencies]
provider = { path = "../provider" }
TOML
    cat > "$work/$app/src/main.aila" <<'AILA'
import { byteAt } from "std/bytes";
import { letter } from "provider";
write(byteAt(letter(), 0));
AILA
    AILAC="$compiler" AILABUILD="$builder" native/aila check --manifest-path "$work/$app/aila.toml"
    AILAC="$compiler" AILABUILD="$builder" native/aila build --manifest-path "$work/$app/aila.toml"
    [ "$("$work/$app/target/debug/$app")" = A ]
    "$compiler" --adapters --package --manifest-path "$work/$app/aila.toml" > "$work/$app/adapters"
    grep -Fxq 'ffi upper libupper.so' "$work/$app/adapters"
    [ "$(AILAC="$compiler" AILABUILD="$builder" native/aila run --manifest-path "$work/$app/aila.toml")" = A ]
    test ! -d "$work/$app/native"
done

# Target selection precedes path validation, including during lock and plan resolution.
provider="$work/provider/aila.toml"
app="$work/first/aila.toml"
windows=x86_64-pc-windows-msvc
cp "$provider" "$work/provider/default.toml"
cp "$work/provider/native/upper.c" "$work/provider/native/upper-win.c"
cat >> "$provider" <<'TOML'

[ffi.adapters.windows]
upper = { source = "native/upper-win.c", library = "libupper.dll" }
TOML
cp "$provider" "$work/provider/platforms.toml"
sed -i 's@"native/upper.c"@"native/inactive.c"@' "$provider"
"$compiler" --adapters --package --manifest-path "$app" --target "$windows" > "$work/platform-adapters"
grep -Fxq 'ffi upper libupper.dll' "$work/platform-adapters"
if grep -Fq 'libupper.so' "$work/platform-adapters"; then exit 1; fi
AILAC="$compiler" AILABUILD="$builder" native/aila plan --manifest-path "$app" --target "$windows" > "$work/platform-plan"
grep -Fq 'native/upper-win.c' "$work/platform-plan"
if grep -Eq 'native/inactive\.c|libupper\.so' "$work/platform-plan"; then exit 1; fi
if "$compiler" --package-info --manifest-path "$app" --diagnostics=json > "$work/platform.out" 2> "$work/platform.err"; then
    exit 1
fi
grep -Fq '"code":"PKG022"' "$work/platform.err"
cp "$work/provider/platforms.toml" "$provider"
printf '%s\n' 'upper = "native/libduplicate.dll"' >> "$provider"
if "$compiler" --package-info --manifest-path "$app" --diagnostics=json > "$work/platform.out" 2> "$work/platform.err"; then
    exit 1
fi
grep -Fq '"code":"PKG003"' "$work/platform.err"

# A declared but inactive adapter contributes no bridge or trust requirement.
sed -e 's/^\[ffi.adapters\]$/[ffi.adapters.windows]/' -e 's/libupper\.so/libupper.dll/' \
    "$work/provider/default.toml" > "$provider"
cp "$app" "$work/first/trusted.toml"
sed -i '/trusted-adapters = /d' "$app"
"$compiler" --package-info --manifest-path "$app" > "$work/platform.out"
if tr '\000' '\n' < "$work/platform.out" | grep -Fxq 'libupper.dll'; then exit 1; fi
if "$compiler" --package-info --manifest-path "$app" --target "$windows" --diagnostics=json \
    > "$work/platform.out" 2> "$work/platform.err"; then
    exit 1
fi
grep -Fq '"code":"SAFE003"' "$work/platform.err"
cp "$work/first/trusted.toml" "$app"
cp "$work/provider/default.toml" "$provider"

artifact=$work/first/target/debug/first
original=$(readlink -- "$artifact")
AILAC="$compiler" AILABUILD="$builder" native/aila build --manifest-path "$work/first/aila.toml"
[ "$(readlink -- "$artifact")" = "$original" ]
printf '%s\n' "#define LETTER 'B'" > "$work/provider/native/upper.h"
AILAC="$compiler" AILABUILD="$builder" native/aila build --manifest-path "$work/first/aila.toml"
[ "$("$artifact")" = B ]
[ "$(readlink -- "$artifact")" != "$original" ]
updated=$(readlink -- "$artifact")
printf '%s\n' '#error rejected header' > "$work/provider/native/upper.h"
status=0
AILAC="$compiler" AILABUILD="$builder" native/aila build --manifest-path "$work/first/aila.toml" \
    > "$work/native-build.out" 2> "$work/native-build.err" || status=$?
[ "$status" = 2 ]
grep -Fq 'build FFI adapter failed:' "$work/native-build.err"
[ "$(readlink -- "$artifact")" = "$updated" ]
[ "$("$artifact")" = B ]
printf '%s\n' "#define LETTER 'B'" > "$work/provider/native/upper.h"

reject_check() {
    expected=$1
    status=0
    AILAC="$compiler" AILABUILD="$builder" native/aila check --manifest-path "$work/first/aila.toml" \
        > "$work/diagnostic.out" 2> "$work/diagnostic.err" || status=$?
    [ "$status" = 2 ]
    grep -Fq "$expected" "$work/diagnostic.err" || {
        cat "$work/diagnostic.err" >&2
        return 1
    }
}
sed -i '/trusted-adapters = /d' "$work/first/aila.toml"
reject_check 'SAFE003 root package must trust the dependency'
sed -i '/mode = "safe"/a trusted-adapters = ["std/ffi-bytes"]' "$work/first/aila.toml"
cp "$work/provider/aila.toml" "$work/provider/valid.toml"
sed -i 's@native/upper.c@../outside.c@' "$work/provider/aila.toml"
reject_check 'PKG022 FFI library must be a regular file inside the package'
cp "$work/provider/valid.toml" "$work/provider/aila.toml"
cp "$work/provider/native/upper.c" "$work/outside.c"
ln -s "$work/outside.c" "$work/provider/native/escape.c"
sed -i 's@native/upper.c@native/escape.c@' "$work/provider/aila.toml"
reject_check 'PKG022 FFI library must be a regular file inside the package'
cp "$work/provider/valid.toml" "$work/provider/aila.toml"
mkdir -p "$work/other/src" "$work/other/native"
cp "$work/provider/native/upper.c" "$work/other/native/upper.c"
cp "$work/provider/native/upper.h" "$work/other/native/upper.h"
sed 's/name = "provider"/name = "other"/' "$work/provider/aila.toml" > "$work/other/aila.toml"
cp "$work/provider/src/lib.aila" "$work/other/src/lib.aila"
cat >> "$work/first/aila.toml" <<'TOML'
other = { path = "../other" }
TOML
reject_check 'PKG043 FFI adapter alias or library filename conflicts across packages'
sed -i 's/^upper = /another = /' "$work/other/aila.toml"
reject_check 'PKG043 FFI adapter alias or library filename conflicts across packages'
sed -i 's@libupper.so@libother.so@' "$work/other/aila.toml"
sed -i 's/^another = /upper = /' "$work/other/aila.toml"
reject_check 'PKG043 FFI adapter alias or library filename conflicts across packages'
sed -i 's/mode = "safe"/mode = "raw"/' "$work/first/aila.toml" "$work/other/aila.toml"
sed -i 's@bridge = "toolchain"@bridge = "native/bridge.so"@' "$work/other/aila.toml"
sed -i '/^\[ffi.adapters\]/,$d' "$work/other/aila.toml"
printf 'bridge probe\n' > "$work/other/native/bridge.so"
reject_check 'FFI bridge modes conflict across packages'
status=0
"$compiler" --check --package --manifest-path "$work/first/aila.toml" --diagnostics=json \
    > "$work/diagnostic.out" 2> "$work/diagnostic.err" || status=$?
[ "$status" = 2 ]
grep -Fq '"code":"PKG042"' "$work/diagnostic.err"
sed -i 's/mode = "raw"/mode = "safe"/' "$work/first/aila.toml"

# Graphics supplies the font adapter, and GUI supplies the window adapter.
for app in first second; do
    sed "s@provider = .*@gui = { path = \"$project/packages/gui\" }@" \
        "$work/$app/aila.toml" | sed '/^other = /d' > "$work/$app/gui.toml"
    sed 's/^trusted-adapters = .*/trusted-adapters = ["std\/ffi-bytes", "std\/bytes"]/' \
        "$work/$app/gui.toml" > "$work/$app/aila.toml"
    printf 'graphics = { path = "%s/packages/graphics" }\n' "$project" >> "$work/$app/aila.toml"
    cat > "$work/$app/src/main.aila" <<'AILA'
import { FontSpec, colorRgba, shapeTextLine } from "graphics";
import { PixelWindow } from "gui";
if (colorRgba(1, 2, 3, 255) !== 16909311) { fail(); }
const window = new PixelWindow();
if (window.id() !== 0) { fail(); }
const font = new FontSpec(Bytes("Sans"), 400, false, 12 * 65536, 16 * 65536);
const metrics = shapeTextLine(view font, Bytes("A"), 0);
if (metrics.width() < 1 || metrics.height() < 1) { fail(); }
write("gui ok\n");
AILA
    AILAC="$compiler" AILABUILD="$builder" native/aila check --manifest-path "$work/$app/aila.toml"
    AILAC="$compiler" AILABUILD="$builder" native/aila build --manifest-path "$work/$app/aila.toml"
    [ "$("$work/$app/target/debug/$app")" = 'gui ok' ]
    [ "$(AILAC="$compiler" AILABUILD="$builder" native/aila run --manifest-path "$work/$app/aila.toml")" = 'gui ok' ]
    runtime=$(realpath "$work/$app/target/debug/$app")
    test -f "${runtime%/*}/libaila-gui-font.so"
    test -f "${runtime%/*}/libaila-gui-pixel-window.so"
    test ! -d "$work/$app/native"
done
printf '%s\n' 'Dependency-owned FFI adapters, trust, source boundaries, conflicts and GUI consumers passed.'
