#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run dbus-run-session xdotool import magick timeout cc
mkdir -p target
work=$(mktemp -d "$PWD/target/check-gui-layers.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path examples/gui-form/aila.toml --target-dir "$work/build"
program="$work/build/debug/gui-form"
cat > "$work/close-window.c" <<'C'
#include <X11/Xlib.h>
#include <stdlib.h>

int main(int argc, char **argv)
{
    if (argc != 2) return 1;
    Display *display = XOpenDisplay(NULL);
    if (!display) return 1;
    const Window window = strtoul(argv[1], NULL, 0);
    XEvent event = { 0 };
    event.xclient.type = ClientMessage;
    event.xclient.window = window;
    event.xclient.message_type = XInternAtom(display, "WM_PROTOCOLS", False);
    event.xclient.format = 32;
    event.xclient.data.l[0] = XInternAtom(display, "WM_DELETE_WINDOW", False);
    event.xclient.data.l[1] = CurrentTime;
    const int sent = XSendEvent(display, window, False, NoEventMask, &event);
    XCloseDisplay(display);
    return sent ? 0 : 1;
}
C
cc "$work/close-window.c" -o "$work/close-window" -lX11
for scale in 100 150; do
    directory="$work/$scale"
    mkdir "$directory"
    suffix=
    if [ "$scale" = 150 ]; then suffix=-150; fi
    for form in narrow popup dialog; do
        "$program" "$directory/$form.png" "--form-$form$suffix"
        magick "$directory/$form.png" -depth 8 rgba:- > "$directory/$form.rgba"
    done

    env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
    timeout 50s native/xvfb-gui.sh -a -s '-screen 0 1280x800x24' sh -c '
    set -eu
    work=$1
    scale=$3
    "$2" "--form-window$4" > "$work/output" 2> "$work/error" &
    app=$!
    trap '\''kill "$app" 2>/dev/null || :; wait "$app" 2>/dev/null || :'\'' EXIT

    capture() {
        import -window "$window" "$work/live.png"
    }

    wait_frame() {
        attempt=0
        while [ "$attempt" -lt 30 ]; do
            capture
            magick "$work/live.png" -depth 8 rgba:- > "$work/live.rgba"
            if cmp -s "$work/$1.rgba" "$work/live.rgba"; then return; fi
            attempt=$((attempt + 1))
            sleep 0.1
        done
        echo "Expected the $1 frame" >&2
        cat "$work/error" >&2
        exit 1
    }

    wait_color() {
        x=$(($1 * scale / 100))
        y=$(($2 * scale / 100))
        attempt=0
        while [ "$attempt" -lt 30 ]; do
            capture
            actual=$(magick "$work/live.png" -alpha off -format "%[pixel:p{$x,$y}]" info:)
            if [ "$actual" = "$3" ]; then
                return
            fi
            attempt=$((attempt + 1))
            sleep 0.1
        done
        echo "Expected $3 at $x,$y, got $actual" >&2
        cat "$work/error" >&2
        exit 1
    }

    click_at() {
        xdotool mousemove --window "$window" "$(($1 * scale / 100))" "$(($2 * scale / 100))" click 1
    }

    window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila form$")
    xdotool windowsize "$window" "$((400 * scale / 100))" "$((360 * scale / 100))"
    wait_frame narrow
    xdotool windowfocus --sync "$window" key --delay 100 Tab Tab Tab Return
    wait_frame popup
    xdotool key Escape
    wait_color 350 60 "srgb(32,111,183)"
    xdotool key Return
    wait_frame popup
    click_at 60 75
    wait_color 350 60 "srgb(32,111,183)"
    xdotool key Return
    wait_frame popup

    xdotool key Return
    dim=$(magick "$work/dialog.png" -alpha off -format "%[pixel:p{0,0}]" info:)
    wait_color 0 0 "$dim"
    click_at 60 75
    wait_color 0 0 "$dim"
    xdotool key Escape
    wait_frame popup
    xdotool key Return
    wait_color 0 0 "$dim"
    xdotool key Return
    wait_frame popup
    if [ -s "$work/output" ]; then cat "$work/output" >&2; exit 1; fi
    xdotool key --delay 150 Return Tab Return
    wait_color 350 60 "srgb(32,111,183)"

    xdotool key --delay 150 shift+Tab Return
    wait_frame dialog
    xdotool key --delay 150 Tab Return
    wait_color 180 60 "srgb(32,111,183)"
    xdotool key Return
    wait_frame dialog
    "$5" "$window"
    wait "$app"
    trap - EXIT
' sh "$directory" "$program" "$scale" "$suffix" "$work/close-window"
    [ ! -s "$directory/error" ]
    printf 'SEND CONFIRMED\nPRINT CONFIRMED\nFORM CLOSED\n' > "$directory/expected"
    cmp "$directory/expected" "$directory/output"
    printf 'PASS layers %s%%: common scene, restored focus, modal input, cancel, confirm and window close\n' "$scale"
done
