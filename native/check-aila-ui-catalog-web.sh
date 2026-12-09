#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
browser=${AILA_CHROMIUM:-chromium-browser}
require_example_commands "Aila UI catalog" "$browser" python3
mkdir -p target/aila-ui-work
work=$(mktemp -d "$PWD/target/aila-ui-work/catalog.XXXXXXXX")
printf 'Aila UI catalog evidence: %s\n' "$work"

native/aila compile examples/aila-ui-demo/src/browser-actions.aila "$work/demo.wasm" --target wasm32-unknown-unknown
native/aila build --manifest-path examples/aila-ui-demo/aila.toml --release --target-dir "$work/build"
program="$work/build/release/aila-ui-demo"
"$program" --check > "$work/headless.log"
"$program" --web "$work/demo.wasm" > "$work/url" 2> "$work/server.err" &
server=$!
trap 'kill "$server" 2>/dev/null || :; wait "$server" 2>/dev/null || :' EXIT
attempt=0
while ! grep -Eq '^http://127\.0\.0\.1:[0-9]+/$' "$work/url"; do
    if ! kill -0 "$server" 2>/dev/null || [ "$attempt" -ge 100 ]; then
        cat "$work/server.err" >&2
        exit 1
    fi
    attempt=$((attempt + 1))
    sleep 0.05
done
python3 -B native/aila-ui-browser/check-browser.py "$browser" "$(cat "$work/url")" "$work" --demo
