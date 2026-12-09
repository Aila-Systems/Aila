#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

if [ "${1:-}" = --x11 ]; then
    program=$2
    work=$3
    scale=$4
    layout=${5:-wide}
    mode=--check-window-fields
    if [ "$scale" = 150 ]; then mode=--check-window-fields-150; fi
    width=1300
    if [ "$layout" = narrow ]; then width=460; fi
    resize_width=$((width * scale / 100))
    resize_height=$((880 * scale / 100))

    export GDK_BACKEND=x11 GDK_SCALE=1 LC_ALL=C.UTF-8
    export GTK_IM_MODULE=gtk-im-context-simple XMODIFIERS=@im=none
    printf '<dead_acute> <e> : "é"\n' > "$work/compose"
    export XCOMPOSEFILE="$work/compose"

    timeout 90s "$program" "$mode" > "$work/gtk.out" 2> "$work/gtk.err" &
    app=$!
    trap 'kill "$app" 2>/dev/null || :; wait "$app" 2>/dev/null || :' EXIT
    if ! window=$(timeout 15s xdotool search --sync --onlyvisible --name '^Aila UI$'); then
        cat "$work/gtk.err" >&2
        exit 1
    fi
    xset r off
    xmodmap -e 'keycode 200 = dead_acute' -e 'keycode 201 = Cyrillic_PE Cyrillic_PE' \
        -e 'keycode 202 = Cyrillic_er' -e 'keycode 203 = Cyrillic_i' -e 'keycode 204 = Cyrillic_ve' \
        -e 'keycode 205 = Cyrillic_ie' -e 'keycode 206 = Cyrillic_te' -e 'keycode 207 = Cyrillic_ze' \
        -e 'keycode 208 = Cyrillic_a' -e 'keycode 209 = Cyrillic_pe' \
        -e 'keycode 210 = Cyrillic_o' -e 'keycode 211 = Cyrillic_es'
    xdotool windowsize --sync "$window" "$resize_width" "$resize_height"
    xdotool windowfocus --sync "$window"
    sleep 2
    click() {
        xdotool mousemove --window "$window" "$(($1 * scale / 100))" "$(($2 * scale / 100))" click 1
        sleep 1
    }
    keys() {
        for key in "$@"; do
            xdotool key --delay 30 "$key"
            sleep .65
        done
    }
    mapped_keys() {
        python3 - "$@" <<'PY'
import ctypes
import sys
import time

from ctypes import c_char_p, c_int, c_uint, c_ulong, c_void_p

x11 = ctypes.CDLL('libX11.so.6')
xtest = ctypes.CDLL('libXtst.so.6')
x11.XOpenDisplay.argtypes = [c_char_p]
x11.XOpenDisplay.restype = c_void_p
x11.XFlush.argtypes = [c_void_p]
x11.XCloseDisplay.argtypes = [c_void_p]
xtest.XTestFakeKeyEvent.argtypes = [c_void_p, c_uint, c_int, c_ulong]

display = x11.XOpenDisplay(None)
if not display:
    sys.exit('Could not open the isolated X11 display')
try:
    # Send the keycodes configured above without xdotool's keysym remapping.
    for argument in sys.argv[1:]:
        code = int(argument)
        if not xtest.XTestFakeKeyEvent(display, code, 1, 0) or not xtest.XTestFakeKeyEvent(display, code, 0, 0):
            raise RuntimeError(f'Could not send keycode {code}')
        x11.XFlush(display)
        time.sleep(.65)
finally:
    x11.XCloseDisplay(display)
PY
    }
    if [ "$layout" = narrow ]; then keys Tab Tab; else click 66 264; fi
    keys ctrl+a
    mapped_keys 201 202 203 204 205 206 200
    keys e
    keys ctrl+a ctrl+c
    if [ "$layout" = narrow ]; then keys Tab; else click 65 313; fi
    keys ctrl+v Return
    keys Tab
    sleep 2
    mapped_keys 207 208 209 202 210 211
    keys Tab shift+Tab Tab space Tab Right Tab Right
    sleep 2
    import -window "$window" "$work/fields.png"
    keys Escape
    if ! wait "$app"; then
        cat "$work/gtk.err" >&2
        exit 1
    fi
    trap - EXIT
    grep -Fx 'PASS GTK typed form: Cyrillic, IME composition, clipboard, keyboard and independent cards' "$work/gtk.out"
    exit 0
fi

. native/test-prerequisites.sh
require_example_commands "Aila UI native fields" python3 xdotool xmodmap xset import timeout xvfb-run
mkdir -p target/aila-ui-work
work=$(mktemp -d "$PWD/target/aila-ui-work/native-fields.XXXXXXXX")
printf 'Aila UI native field evidence: %s\n' "$work"
native/aila build --manifest-path examples/aila-ui-demo/aila.toml --release --target-dir "$work/build"
for layout in wide narrow; do
    for scale in 100 150; do
        mkdir "$work/$layout-$scale"
        printf 'GTK %s%% %s\n' "$scale" "$layout"
        native/xvfb-gui.sh -a -s '-screen 0 2200x1500x24' sh "$0" --x11 \
            "$work/build/release/aila-ui-demo" "$work/$layout-$scale" "$scale" "$layout"
    done
done
