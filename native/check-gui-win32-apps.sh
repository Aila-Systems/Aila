#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh

require_example_commands 'GUI Win32 apps' "${MINGW_CC:-x86_64-w64-mingw32-gcc}" x86_64-w64-mingw32-objdump \
    wine64 winepath wineserver xvfb-run xdotool timeout realpath import magick cmp fc-match python3 dbus-run-session
sysroot=${AILA_MINGW_SYSROOT:-/usr/x86_64-w64-mingw32/sys-root/mingw}
[ -r "$sysroot/include/ffi.h" ] && [ -r "$sysroot/lib/libffi.a" ] ||
    skip_example_check 'GUI Win32 apps' 'set AILA_MINGW_SYSROOT to the MinGW-w64 libffi installation'
fonts=${AILA_WINDOWS_FONT_ROOT:-}
[ -n "$fonts" ] && [ -r "$fonts/include/harfbuzz/hb.h" ] && [ -r "$fonts/include/fontconfig/fontconfig.h" ] &&
    [ -r "$fonts/bin/libharfbuzz-0.dll" ] && [ -r "$fonts/bin/libfontconfig-1.dll" ] ||
    skip_example_check 'GUI Win32 apps' 'set AILA_WINDOWS_FONT_ROOT to the UCRT64 prefix with HarfBuzz and Fontconfig'
fonts=$(realpath "$fonts")
export AILA_MINGW_SYSROOT="$sysroot" CPATH="$fonts/include${CPATH:+:$CPATH}"

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -m 700 "$work/runtime"
mkdir "$work/config" "$work/fonts" "$work/cache"
for style in 'DejaVu Sans:style=Book' 'DejaVu Sans:style=Bold'; do
    cp "$(fc-match -f '%{file}' "$style")" "$work/fonts/"
done

target=x86_64-pc-windows-msvc
for app in gui-report gui-form-editor; do
    native/aila build --manifest-path "examples/$app/aila.toml" --target "$target" --release --target-dir "$work/$app"
done
report=$(realpath "$work/gui-report/$target/release/gui-report.exe")
editor=$(realpath "$work/gui-form-editor/$target/release/gui-form-editor.exe")

python3 - "$work" "$fonts/bin" "${report%/*}" "${editor%/*}" <<'PY'
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
from xml.sax.saxutils import escape

work, runtime, *bundles = map(Path, sys.argv[1:])
work.joinpath('dbus.conf').write_text(runpy.run_path('native/measure-gui-wheel.py')['PRIVATE_BUS'])
work.joinpath('fonts.conf').write_text(
    '<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd"><fontconfig>'
    f'<dir>Z:{escape(str(work / "fonts"))}</dir><cachedir>Z:{escape(str(work / "cache"))}</cachedir>'
    '</fontconfig>\n', encoding='utf-8')
dlls = {dll.name.lower(): dll for dll in runtime.glob('*.dll')}
staged = set()

def stage(name):
    if name in staged or name not in dlls:
        return
    staged.add(name)
    dll = dlls[name]
    headers = subprocess.check_output(['x86_64-w64-mingw32-objdump', '-p', dll], text=True)
    for imported in re.findall(r'DLL Name: (\S+)', headers):
        stage(imported.lower())
    for bundle in bundles:
        shutil.copy2(dll, bundle / dll.name)

for name in ('libharfbuzz-0.dll', 'libfontconfig-1.dll'):
    stage(name)
for bundle in bundles:
    for name in ('libaila-gui-font', 'libaila-gui-pixel-window'):
        assert (bundle / f'{name}.dll').is_file(), bundle
        assert not (bundle / f'{name}.so').exists(), bundle
PY

if ! env -u DISPLAY -u WAYLAND_DISPLAY -u DBUS_SESSION_BUS_ADDRESS \
    XDG_RUNTIME_DIR="$work/runtime" XDG_CONFIG_HOME="$work/config" GTK_USE_PORTAL=0 \
    WINEPREFIX="$work/wine" WINEDEBUG=-all WINEDLLOVERRIDES='winemenubuilder.exe=d;mscoree,mshtml=' \
    dbus-run-session --config-file="$work/dbus.conf" -- timeout 105s xvfb-run -a -s '-screen 0 1600x1000x24' \
    sh -s -- "$work" "$report" "$editor" "$PWD/native/check-gui-clipboard.py" <<'SH'
set -eu
work=$1
report=$2
editor=$3
clipboard_tool=$4
process=
clipboard_owner=
cleanup() {
    if [ -n "$clipboard_owner" ]; then kill "$clipboard_owner" 2>/dev/null || :; wait "$clipboard_owner" 2>/dev/null || :; fi
    if [ -n "$process" ]; then kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :; fi
    wineserver -k || :
}
trap cleanup EXIT
config=$(winepath -w "$work/fonts.conf")
for bundle in "${report%/*}" "${editor%/*}"; do
    printf '@echo off\r\nset "FONTCONFIG_FILE=%s"\r\n%%*\r\n' "$config" > "$bundle/run-check.cmd"
done

run_bundle() {
    # Set the Windows path only in the child process. Wine's host fontconfig
    # continues to use its normal Linux configuration.
    wine64 cmd /d /c run-check.cmd "$@"
}

await_pixels() {
    for attempt in $(seq 1 50); do
        if import -window "$window" -depth 8 rgba:- > "$work/live.rgba" &&
            cmp -s "$work/headless.rgba" "$work/live.rgba"; then return; fi
        sleep .1
    done
    printf 'Win32 frame differs from headless render of %s\n' "$window" >&2
    return 1
}

for scale in 100 150; do
    suffix=
    if [ "$scale" = 150 ]; then suffix=-150; fi
    cd "${report%/*}"
    rm -f preview.png
    run_bundle "${report##*/}" "--png$suffix" preview.png > "$work/report-png-$scale.log" 2>&1
    grep -Fxq 'REPORT PNG PASS' "$work/report-png-$scale.log"
    magick preview.png -depth 8 rgba:- > "$work/headless.rgba"
    run_bundle "${report##*/}" "--window$suffix" > "$work/report-$scale.log" 2>&1 &
    process=$!
    window=$(timeout 15s xdotool search --sync --onlyvisible --name '^Aila report preview$')
    await_pixels
    xdotool windowfocus "$window" key Right plus Down Escape
    wait "$process"
    process=
    grep -Fxq 'REPORT NEXT PAGE' "$work/report-$scale.log"
    grep -Fxq 'REPORT ZOOM IN' "$work/report-$scale.log"
    grep -Fxq 'REPORT SCROLL DOWN' "$work/report-$scale.log"
    grep -Fxq 'REPORT WINDOW CLOSED' "$work/report-$scale.log"

    cd "${editor%/*}"
    layout="layout-$scale"
    mkdir "$layout"
    rm -f preview.png
    run_bundle "${editor##*/}" "--png$suffix" "$layout" preview.png > "$work/editor-png-$scale.log" 2>&1
    magick preview.png -depth 8 rgba:- > "$work/headless.rgba"
    run_bundle "${editor##*/}" "--window$suffix" "$layout" > "$work/editor-$scale.log" 2>&1 &
    process=$!
    window=$(timeout 15s xdotool search --sync --onlyvisible --name '^Aila · Редактор формы$')
    await_pixels
    xdotool windowfocus "$window" mousemove --window "$window" "$((520 * scale / 100))" "$((162 * scale / 100))" click 1
    xdotool key ctrl+a
    xdotool type --clearmodifiers --delay 40 'Win32 form edit'
    GDK_BACKEND=x11 python3 "$clipboard_tool" --own ' · Кириллица е́ 😀' > "$work/editor-clipboard-$scale.log" 2>&1 &
    clipboard_owner=$!
    for attempt in $(seq 1 50); do
        if grep -Fxq READY "$work/editor-clipboard-$scale.log"; then break; fi
        sleep .1
    done
    grep -Fxq READY "$work/editor-clipboard-$scale.log"
    xdotool key --delay 180 End ctrl+v Tab ctrl+s alt+F4
    wait "$process"
    process=
    grep -Fxq 'FORM EDITOR CLOSED' "$work/editor-$scale.log"
    python3 - "$layout/purchase-form.json" <<'PY'
import json
from pathlib import Path
import sys

saved = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
assert saved['caption'] == 'Win32 form edit · Кириллица е́ 😀', saved
PY
    kill "$clipboard_owner"
    wait "$clipboard_owner" 2>/dev/null || :
    clipboard_owner=
    if grep -Fq 'Fontconfig error:' "$work/report-$scale.log" "$work/report-png-$scale.log" \
        "$work/editor-$scale.log" "$work/editor-png-$scale.log"; then exit 1; fi

    printf 'PASS Win32 GUI under Wine %s%%: pixel parity, keyboard input, Unicode clipboard and saved form layout\n' "$scale"
done
SH
then
    for log in "$work"/report-*.log "$work"/editor-*.log; do
        if [ -f "$log" ]; then cat "$log"; fi
    done >&2
    exit 1
fi
