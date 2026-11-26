#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

run() {
    check=$1
    shift
    "$@"
    printf 'PASS %s\n' "$check"
}

run bootstrap sh bootstrap/install-native.sh target/native/ailangc bootstrap/seed/ailangc-linux-x86_64
export AILANGC="$PWD/target/native/ailangc" AILANGBUILD="$PWD/target/native/ailang-build"
run workspace-format native/ailang fmt --check --workspace
run compiler-tests native/ailang test -p ailangc
run stdlib-tests native/ailang test -p stdlib
run core sh native/check-core.sh "$AILANGC"
run compiler-diagnostics sh native/check-compiler-diagnostics.sh "$AILANGC"
run safe sh native/check-safe.sh "$AILANGC"
run state-transport sh native/check-state.sh "$AILANGC"
run reactive-offers sh native/check-maybe.sh "$AILANGC"
run object-storage sh native/check-object-storage.sh "$AILANGC"
run object-language sh native/check-objects.sh "$AILANGC"
run object-state sh native/check-object-state.sh "$AILANGC"
run object-api sh native/check-object-api.sh "$AILANGC"
printf '%s\n' 'NOT_RUN isolated bootstrap (bwrap), native FFI, GTK, netlink, live examples and the remaining full-suite checks'
