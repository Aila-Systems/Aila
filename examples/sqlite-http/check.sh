#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
require_example_commands sqlite-http "${CC:-cc}" python3
require_example_pkg_config sqlite-http libffi sqlite3
python3 -c 'import ctypes, sqlite3; ctypes.CDLL("libsqlite3.so.0")' 2>/dev/null ||
    skip_example_check sqlite-http 'SQLite runtime is unavailable'
require_example_loopback sqlite-http
root=$PWD
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
driver="$work/examples/sqlite-http"
mkdir -p "$driver/tests" "$work/packages/db-sqlite" "$work/packages/db-native"
cp -R examples/sqlite-http/aila.toml examples/sqlite-http/native examples/sqlite-http/src "$driver/"
cp -R packages/db-sqlite/native "$work/packages/db-sqlite/"
cp -R packages/db-native/native "$work/packages/db-native/"
cp examples/sqlite-http/fixtures/driver.aila "$driver/tests/"

for profile in debug release; do
    record_example_profile "$profile" START
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    (cd "$work" && "$root/native/aila" test ${flag:+"$flag"} --manifest-path "$driver/aila.toml")
    native/aila build ${flag:+"$flag"} --manifest-path examples/sqlite-http/aila.toml --target-dir "$work/app"
    python3 examples/sqlite-http/check.py "$work/app/$profile/sqlite-http"
    record_example_profile "$profile" PASS
done
