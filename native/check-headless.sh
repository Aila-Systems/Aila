#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

run() {
    check=$1
    shift
    "$@"
    printf 'PASS %s\n' "$check"
}

run bootstrap sh bootstrap/install-native.sh target/native/ailac bootstrap/seed/ailac-linux-x86_64
export AILAC="$PWD/target/native/ailac" AILABUILD="$PWD/target/native/aila-build"
run workspace-format native/aila fmt --check --workspace
run compiler-tests native/aila test -p ailac --timeout-ms 120000
run stdlib-tests native/aila test -p stdlib --timeout-ms 120000
run core sh native/check-core.sh "$AILAC"
run compiler-diagnostics sh native/check-compiler-diagnostics.sh "$AILAC"
if command -v gdb >/dev/null; then
    run debug-map python3 native/check-debug-map.py "$AILAC"
else
    printf '%s\n' 'NOT_RUN debug-map (GDB unavailable)'
fi
run compiler-capacity sh native/check-capacity.sh "$AILAC"
run units sh native/check-units.sh "$AILAC"
run asm python3 native/check-asm.py
run core-instructions python3 native/check-core-instructions.py
run compiler-layout python3 native/check-compiler-layout.py
run compiler-compatibility python3 native/check-robustness-baseline.py
run compiler-targets python3 native/check-robustness-matrix.py
run safe sh native/check-safe.sh "$AILAC"
run state-transport sh native/check-state.sh "$AILAC"
run reactive-offers sh native/check-maybe.sh "$AILAC"
run object-storage sh native/check-object-storage.sh "$AILAC"
run object-language sh native/check-objects.sh "$AILAC"
run object-state sh native/check-object-state.sh "$AILAC"
run object-api sh native/check-object-api.sh "$AILAC"
printf '%s\n' 'NOT_RUN isolated bootstrap (bwrap), native FFI, GTK, netlink, live examples and the remaining full-suite checks'
