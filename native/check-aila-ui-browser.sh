#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
browser=${AILA_CHROMIUM:-chromium-browser}
require_example_commands "Aila UI browser" "$browser" python3 xdotool xvfb-run timeout
mkdir -p target/aila-ui-work
work=$(mktemp -d "$PWD/target/aila-ui-work/browser.XXXXXXXX")
source="$PWD/native/aila-ui-browser"
compiler=${AILAC:-"$PWD/target/native/ailac"}
printf 'Aila UI browser evidence: %s\n' "$work"

mkdir -p "$work/server/src" "$work/gtk/src"
cat > "$work/server/aila.toml" <<TOML
[package]
name = "aila-browser-server-probe"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/socket", "std/bytes"]
[dependencies]
webui = { path = "$PWD/packages/webui" }
TOML
cat > "$work/gtk/aila.toml" <<TOML
[package]
name = "aila-browser-gtk-probe"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes", "std/bytes"]
[dependencies]
gui = { path = "$PWD/packages/gui" }
graphics = { path = "$PWD/packages/graphics" }
TOML
cp "$source/server.aila" "$work/server/src/main.aila"
cp "$source/gtk.aila" "$work/gtk/src/main.aila"
cp "$source/drag.aila" "$work/gtk/src/drag.aila"
native/aila build --manifest-path "$work/server/aila.toml" --target-dir "$work/server-build"
native/aila build --manifest-path "$work/gtk/aila.toml" --target-dir "$work/gtk-build"
"$compiler" "$source/drag.aila" --target wasm32-unknown-unknown -o "$work/drag.wasm"

"$work/server-build/debug/aila-browser-server-probe" "$source/index.html" \
    "$PWD/packages/webui/assets/aila-browser.mjs" "$source/probe.mjs" "$work/drag.wasm" \
    > "$work/server-port" 2> "$work/server.err" &
server=$!
trap 'kill "$server" 2>/dev/null || :; wait "$server" 2>/dev/null || :' EXIT
attempt=0
while ! grep -Eq '^[0-9]+$' "$work/server-port"; do
    if ! kill -0 "$server" 2>/dev/null || [ "$attempt" -ge 100 ]; then
        cat "$work/server.err" >&2
        exit 1
    fi
    attempt=$((attempt + 1))
    sleep 0.05
done
port=$(cat "$work/server-port")
python3 -B "$source/check-browser.py" "$browser" "http://127.0.0.1:$port/" "$work" > "$work/browser.trace"

env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 timeout 20s native/xvfb-gui.sh -a sh -c '
    set -eu
    "$1" > "$2/gtk.trace" 2> "$2/gtk.err" &
    app=$!
    trap '\''kill "$app" 2>/dev/null || :; wait "$app" 2>/dev/null || :'\'' EXIT
    window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila drag parity$")
    xdotool windowfocus --sync "$window"
    xdotool mousemove --sync --window "$window" 35 31 mousedown 1
    xdotool mousemove --sync --window "$window" 60 48
    xdotool mousemove --sync --window "$window" 128 82 mouseup 1
    xdotool mousemove --sync --window "$window" 95 68 mousedown 1
    xdotool mousemove --sync --window "$window" 117 92
    xdotool key Escape
    xdotool mousemove --sync --window "$window" 190 150 mouseup 1
    xdotool key Return
    wait "$app"
    trap - EXIT
' sh "$work/gtk-build/debug/aila-browser-gtk-probe" "$work"
[ ! -s "$work/gtk.err" ]
cmp "$work/browser.trace" "$work/gtk.trace"
printf 'PASS Aila drag capture, release and cancellation in offline Chromium and GTK\n'
