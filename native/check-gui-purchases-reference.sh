#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run dbus-run-session xdotool import magick timeout cmp python3 stat
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path examples/gui-purchases/aila.toml --target-dir "$work/build"
program="$work/build/debug/gui-purchases"
fixtures=${AILA_GUI_FIXTURE_DIR:-}
if [ -n "$fixtures" ]; then fixtures=$(cd "$fixtures" && pwd); fi

for scale in 100 150; do
    run="$work/$scale"
    mkdir "$run" "$run/data"
    python3 - "$run/data/invoice-1.aila-data" <<'PY'
from pathlib import Path
from struct import pack
import sys

Path(sys.argv[1]).write_bytes(b"AILA-INVOICE" + pack("<qqqqqqq", 1, 1, 2, 1, 101, 1, 59701))
PY
    suffix=
    if [ "$scale" = 150 ]; then suffix=-150; fi
    env -u DISPLAY -u WAYLAND_DISPLAY "$program" "--png$suffix" "$run/start.png"
    magick "$run/start.png" -depth 8 rgba:- > "$run/start.rgba"
    if ! env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
        timeout 120s native/xvfb-gui.sh -a -s '-screen 0 1600x1000x24' sh -c '
        set -eu
        run=$3
        scale=$4
        snapshots=$5
        left=$((146 * $4 / 100))
        top=$(((32 + 36) * $4 / 100))
        width=$((754 * $4 / 100))
        height=$((478 * $4 / 100))
        invoice="$run/data/invoice-1.aila-data"
        process=
        owner=
        finish() {
            if [ -n "$owner" ]; then kill "$owner" 2>/dev/null || :; wait "$owner" 2>/dev/null || :; fi
            if [ -n "$process" ]; then kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :; fi
        }
        trap finish EXIT
        capture() {
            import -window "$window" "$run/live.png"
            magick "$run/live.png" -depth 8 rgba:- > "$run/full.rgba"
            magick "$run/live.png" -crop "$width"x"$height"+"$left"+"$top" +repage -depth 8 rgba:- > "$run/body.rgba"
        }
        await_frame() {
            region=$1
            expected=$2
            equal=$3
            attempt=0
            while [ "$attempt" -lt 50 ]; do
                capture
                match=0
                if cmp -s "$run/$expected.rgba" "$run/$region.rgba"; then match=1; fi
                if [ "$match" -eq "$equal" ]; then return; fi
                attempt=$((attempt + 1))
                sleep .1
            done
            printf "Purchases reference %s failed at %s (equal=%s)\n" "$region" "$expected" "$equal" >&2
            exit 1
        }
        changed() {
            await_frame body "$1" 0
            cp "$run/body.rgba" "$run/$2.rgba"
        }
        clipboard() {
            if [ -n "$owner" ]; then kill "$owner" 2>/dev/null || :; wait "$owner" 2>/dev/null || :; fi
            python3 native/check-gui-clipboard.py --own "$1" > "$run/clipboard.out" 2> "$run/clipboard.err" &
            owner=$!
            attempt=0
            until grep -Fxq READY "$run/clipboard.out"; do
                attempt=$((attempt + 1))
                [ "$attempt" -lt 40 ] || { cat "$run/clipboard.err" >&2; exit 1; }
                sleep .1
            done
            xdotool key ctrl+v
        }
        await_replacement() {
            previous_inode=$1
            attempt=0
            while [ "$(stat -c %i "$invoice")" = "$previous_inode" ]; do
                attempt=$((attempt + 1))
                [ "$attempt" -lt 50 ] || { printf "Save did not replace the invoice\n" >&2; exit 1; }
                sleep .1
            done
        }
        start() {
            xdotool mousemove 1540 920
            "$1" "$2" --data-dir "$run/data" >> "$run/output" 2>> "$run/error" &
            process=$!
            window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila · Закупки$")
            await_frame full start 1
            fixture journal
            xdotool windowfocus --sync "$window"
            cp "$run/body.rgba" "$run/initial.rgba"
            xdotool key ctrl+f
            changed initial search-focus
            xdotool type 1
            changed search-focus search
            xdotool key F2
            changed search filter
            xdotool key Return
            changed filter group
            xdotool key Down
            changed group journal
            xdotool key Return
            changed journal card
            fixture invoice
        }
        fixture() {
            if [ "$scale" = 150 ] && [ -n "$snapshots" ]; then cp "$run/live.png" "$snapshots/$1.png"; fi
        }
        start "$1" "$2"
        xdotool key F5
        changed card supplier
        fixture supplier-picker
        xdotool key F4
        changed supplier browse
        xdotool key Escape
        await_frame body card 1

        xdotool key F10
        changed card menu
        xdotool key --delay 220 Down Return
        await_frame body supplier 1
        clipboard "вос"
        changed supplier filtered
        xdotool key Return
        changed filtered existing

        xdotool key F5
        changed existing new-supplier
        xdotool key F4
        changed new-supplier all-suppliers
        xdotool key ctrl+n
        changed all-suppliers empty-name
        xdotool key Return
        changed empty-name required
        clipboard "Тестовый склад"
        changed required filled-name
        xdotool key Return
        changed filled-name new-card

        xdotool key F4
        changed new-card products
        clipboard "конв"
        changed products product-filtered
        xdotool key Return
        changed product-filtered selected

        xdotool key --delay 240 Right Return ctrl+a
        xdotool type --delay 120 3
        xdotool key Return
        changed selected edited
        xdotool key Left
        # Wait for the product cell to regain focus. A redraw queued by
        # Return can still show the quantity cell and already differ from edited.
        focus_x=$left
        focus_y=$((top + 205 * scale / 100))
        for attempt in $(seq 1 50); do
            capture
            focus_color=$(magick "$run/live.png" -format "%[pixel:p{$focus_x,$focus_y}]" info:)
            if [ "$focus_color" = "srgb(32,111,183)" ] && ! cmp -s "$run/selected.rgba" "$run/body.rgba"; then
                break
            fi
            sleep .1
        done
        [ "$focus_color" = "srgb(32,111,183)" ]
        ! cmp -s "$run/selected.rgba" "$run/body.rgba"
        cp "$run/body.rgba" "$run/final-card.rgba"
        xdotool key F10
        changed final-card save-menu
        xdotool key Return
        await_frame body final-card 1
        [ -s "$invoice" ]
        cp "$invoice" "$run/menu-saved"
        inode=$(stat -c %i "$invoice")
        xdotool key ctrl+s
        await_replacement "$inode"
        xdotool key ctrl+w
        await_frame body journal 1
        cmp "$invoice" "$run/menu-saved"
        xdotool key Escape
        wait "$process"
        process=

        start "$1" "$2"
        await_frame body final-card 1
        inode=$(stat -c %i "$invoice")
        xdotool mousemove --window "$window" "$((735 * $4 / 100))" "$(((32 + 51) * $4 / 100))" click 1
        await_replacement "$inode"
        cmp "$invoice" "$run/menu-saved"
        xdotool key --delay 230 Escape Escape
        wait "$process"
        process=
    ' sh "$program" "--window$suffix" "$run" "$scale" "$fixtures"; then
        cat "$run/error" "$run/output" >&2
        exit 1
    fi
    [ ! -s "$run/error" ]
    python3 - "$run/data/invoice-1.aila-data" <<'PY'
from pathlib import Path
from struct import unpack_from
import sys

data = Path(sys.argv[1]).read_bytes()
magic = b"AILA-INVOICE"
assert data.startswith(magic), "unexpected invoice header"
version, invoice, name_bytes = unpack_from("<qqq", data, len(magic))
assert version == 2 and invoice == 1, (version, invoice)
name_start = len(magic) + 24
lines_start = name_start + name_bytes
name = data[name_start:lines_start].decode()
assert name == "Тестовый склад", repr(name)
next_id, row_id, product, quantity, price = unpack_from("<qqqqq", data, lines_start)
assert (next_id, row_id, product, quantity, price) == (2, 1, 102, 3, 59701), (
    next_id, row_id, product, quantity, price
)
assert len(data) == lines_start + 40
PY
    printf 'PASS purchases reference %s%%: keyboard flow, shared menu, saved lines and original journal view\n' "$scale"
done
