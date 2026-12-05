#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run xdotool xmodmap import magick timeout python3
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path packages/gui/aila.toml
printf '<dead_acute> <e> : "é"\n' > "$work/compose"

env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 GTK_IM_MODULE=gtk-im-context-simple \
    LC_ALL=C.UTF-8 XCOMPOSEFILE="$work/compose" timeout 35s xvfb-run -a sh -c '
    set -eu
    work=$1
    packages/gui/target/debug/gui --form-window > "$work/form.out" 2> "$work/form.err" &
    app=$!
    supplier=
    finish() {
        kill "$app" 2>/dev/null || :
        wait "$app" 2>/dev/null || :
        if [ -n "$supplier" ]; then
            kill "$supplier" 2>/dev/null || :
            wait "$supplier" 2>/dev/null || :
        fi
    }
    trap finish EXIT

    expect_clipboard() {
        attempt=0
        until python3 native/check-gui-clipboard.py "$1" > "$work/clipboard.out" 2> "$work/clipboard.err"; do
            attempt=$((attempt + 1))
            if [ "$attempt" -ge 15 ]; then
                cat "$work/form.err" "$work/clipboard.err" >&2
                exit 1
            fi
            sleep 0.1
        done
    }

    provide_clipboard() {
        if [ -n "$supplier" ]; then
            kill "$supplier" 2>/dev/null || :
            wait "$supplier" 2>/dev/null || :
        fi
        python3 native/check-gui-clipboard.py --own "$1" > "$work/owner.out" 2> "$work/owner.err" &
        supplier=$!
        attempt=0
        until grep -Fxq READY "$work/owner.out"; do
            attempt=$((attempt + 1))
            [ "$attempt" -lt 30 ] || exit 1
            sleep 0.1
        done
    }

    window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila form$")
    xmodmap -e "keycode 200 = dead_acute"
    xdotool windowfocus --sync "$window" key --delay 100 Tab Tab Tab Tab ctrl+a ctrl+c
    expect_clipboard "ООО Ромашка"
    xdotool key --delay 100 ctrl+a BackSpace
    attempt=0
    while :; do
        import -window "$window" "$work/caret.png"
        caret=$(magick "$work/caret.png" -format "%[pixel:p{180,128}]" info:)
        if [ "$caret" = "srgb(29,43,36)" ]; then break; fi
        attempt=$((attempt + 1))
        if [ "$attempt" -ge 15 ]; then
            echo "Caret in the empty supplier field did not appear: $caret" >&2
            cat "$work/form.err" >&2
            exit 1
        fi
        sleep 0.1
    done

    provide_clipboard "е́🙂"
    xdotool key --delay 150 ctrl+v BackSpace shift+Left ctrl+c
    expect_clipboard "е́"
    import -window "$window" "$work/selected.png"
    magick "$work/selected.png" -format %c histogram:info: > "$work/colors"
    grep -Eq "#C2DDF6([[:space:]]|FF[[:space:]])" "$work/colors"

    xdotool mousemove --window "$window" 180 128 click 1
    xdotool key --delay 150 x ctrl+a ctrl+c
    expect_clipboard "xе́"
    xdotool mousemove --window "$window" 180 128 click 1
    xdotool key Delete
    xdotool mousemove --window "$window" 180 128 mousedown 1
    sleep 0.1
    xdotool mousemove --window "$window" 400 80
    sleep 0.1
    xdotool mouseup 1 key ctrl+c
    expect_clipboard "е́"
    xdotool mousemove --window "$window" 400 128 click 1
    xdotool keydown Shift mousemove --window "$window" 180 128 click 1 keyup Shift
    xdotool key ctrl+c
    expect_clipboard "е́"

    xdotool key --delay 150 dead_acute e ctrl+a ctrl+c
    expect_clipboard "é"
    xdotool key --delay 150 End dead_acute BackSpace ctrl+a ctrl+c
    expect_clipboard "é"
    xdotool key --delay 150 End dead_acute
    xdotool mousemove --window "$window" 400 176 click 1
    xdotool key --delay 150 e ctrl+a ctrl+c
    expect_clipboard "ПН-001e"
    xdotool key --delay 150 shift+Tab ctrl+a ctrl+c
    expect_clipboard "é"

    long_text=$(python3 -c "print(chr(97) * 120)")
    provide_clipboard "$long_text"
    xdotool key --delay 150 ctrl+v End
    sleep 0.2
    xdotool mousemove --window "$window" 185 128 click 1
    xdotool key --delay 150 x ctrl+a ctrl+c
    attempt=0
    while :; do
        copied=$(python3 native/check-gui-clipboard.py --read 2> "$work/clipboard.err")
        case "$copied" in
            a*xa*) break ;;
        esac
        attempt=$((attempt + 1))
        if [ "$attempt" -ge 15 ]; then
            echo "Click in scrolled text did not insert inside the original value: $copied" >&2
            exit 1
        fi
        sleep 0.1
    done
    prefix=${copied%%x*}
    suffix=${copied#*x}
    [ "$prefix$suffix" = "$long_text" ]
    xdotool key Escape
    wait "$app"
    ' sh "$work"
[ ! -s "$work/form.err" ]
grep -Fxq 'FORM CLOSED' "$work/form.out"
printf 'PASS text field: GTK clipboard, grapheme deletion, mouse selection, scrolled caret, IME commit and focus switch\n'
