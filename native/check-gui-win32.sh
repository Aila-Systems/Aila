#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands 'GUI Win32' "${MINGW_CC:-x86_64-w64-mingw32-gcc}" wine64 wineserver xvfb-run dbus-run-session xdotool timeout realpath
sysroot=${AILA_MINGW_SYSROOT:-/usr/x86_64-w64-mingw32/sys-root/mingw}
[ -r "$sysroot/include/ffi.h" ] && [ -r "$sysroot/lib/libffi.a" ] ||
    skip_example_check 'GUI Win32' 'set AILA_MINGW_SYSROOT to the MinGW-w64 libffi installation'
export AILA_MINGW_SYSROOT="$sysroot"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
package="$work/package"
mkdir -p "$package/src/gui" "$package/native"
cp -R packages/gui/src/. "$package/src/gui/"
cp native/fixtures/gui-win32/window.aila "$package/src/main.aila"
cp packages/gui/native/pixel-window.c packages/gui/native/pixel-window-win32.c \
    packages/gui/native/window-wire.h packages/gui/native/window-timers.h packages/gui/native/window-ime-win32.h "$package/native/"
"${MINGW_CC:-x86_64-w64-mingw32-gcc}" -std=c11 -O2 -Wall -Wextra -Werror \
    native/fixtures/gui-win32/ime.c -o "$work/ime.exe"
"${MINGW_CC:-x86_64-w64-mingw32-gcc}" -std=c11 -O2 -Wall -Wextra -Werror \
    native/fixtures/gui-win32/dpi.c -o "$work/dpi.exe"
# Both targets use the same Aila PixelWindow and adapter name.
cat > "$package/aila.toml" <<'TOML'
[package]
name = "win-window"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes", "std/bytes"]

[ffi]
bridge = "toolchain"

[ffi.adapters]
pixel-window = { source = "native/pixel-window.c", library = "libpixel-window.so" }

[ffi.adapters.windows]
pixel-window = { source = "native/pixel-window-win32.c", library = "libpixel-window.dll" }
TOML
target=x86_64-pc-windows-msvc
native/aila build --manifest-path "$package/aila.toml" --target "$target" --release
binary=$(realpath "$package/target/$target/release/win-window.exe")
test -f "${binary%/*}/libpixel-window.dll"
test ! -e "${binary%/*}/libpixel-window.so"
if ! timeout 100s native/xvfb-gui.sh -a -s '-screen 0 1280x900x24' sh -c '
    set -eu
    export WINEPREFIX="$1/wine" WINEDEBUG=-all WINEDLLOVERRIDES="winemenubuilder.exe=d;mscoree,mshtml="
    run=$1
    binary=$2
    process=
    finish() {
        if [ -n "$process" ]; then kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :; fi
        wineserver -k
    }
    trap finish EXIT
    cd "${binary%/*}"
    wine64 "./${binary##*/}" > "$run/frame.out" 2> "$run/frame.err"
    grep -Fxq "WIN32 PIXEL WINDOW PASS" "$run/frame.out"
    wine64 "$run/ime.exe" > "$run/ime.out" 2> "$run/ime.err"
    grep -Fq "PASS Win32 IME messages" "$run/ime.out"
    wine64 "$run/dpi.exe" > "$run/dpi.out" 2> "$run/dpi.err"
    grep -Fq "PASS Win32 DPI messages" "$run/dpi.out"
    wine64 "./${binary##*/}" input > "$run/input.out" 2> "$run/input.err" &
    process=$!
    window=$(timeout 12s xdotool search --sync --onlyvisible --name "^Aila Win32 input$")
    xdotool windowfocus --sync "$window"
    xdotool mousemove --window "$window" 45 30 click 1
    xdotool click 5
    xdotool key ctrl+a e Escape
    wait "$process"
    process=
    grep -Fxq "WIN32 PIXEL INPUT PASS" "$run/input.out"
    wine64 reg add "HKCU\Control Panel\Desktop" /v LogPixels /t REG_DWORD /d 144 /f > "$run/system-dpi-reg.log" 2>&1
    wineserver -k
    wineserver -w
    wine64 "./${binary##*/}" system-dpi > "$run/system-dpi.out" 2> "$run/system-dpi.err"
    grep -Fxq "WIN32 SYSTEM DPI PASS" "$run/system-dpi.out"
' sh "$work" "$binary" > "$work/session.out" 2> "$work/session.err"; then
    for log in frame.out frame.err input.out input.err ime.out ime.err dpi.out dpi.err \
        system-dpi-reg.log system-dpi.out system-dpi.err session.out session.err; do
        if [ -f "$work/$log" ]; then cat "$work/$log"; fi
    done >&2
    exit 1
fi
printf '%s\n' 'PASS Win32 PixelWindow under Wine: capture at 100% and 150%, resize, timers, window actions and reopen'
printf '%s\n' 'PASS Win32 PixelWindow under Wine: scaled pointer, wheel, keyboard, text commit and Unicode clipboard'
printf '%s\n' 'PASS Win32 IME messages under Wine: Unicode preedit and commit, cancel, caret and candidate placement through a test provider'
printf '%s\n' 'PASS Win32 WM_DPICHANGED under Wine: exact viewport, same-size scale transition and pointer coordinates'
printf '%s\n' 'PASS Win32 system DPI under Wine: 144 DPI at app zoom 100% and 150%, capture matches the frame'
