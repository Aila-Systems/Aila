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
mkdir -p "$work/driver/tests"
cp -R examples/sqlite-http/ailang.toml examples/sqlite-http/native examples/sqlite-http/src "$work/driver/"
cp examples/sqlite-http/fixtures/driver.ail "$work/driver/tests/driver.ail"

for profile in debug release; do
    record_example_profile "$profile" START
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    (cd "$work" && "$root/native/ailang" test ${flag:+"$flag"} --manifest-path "$work/driver/ailang.toml")
    native/ailang build ${flag:+"$flag"} --manifest-path examples/sqlite-http/ailang.toml --target-dir "$work/app"
    python3 examples/sqlite-http/check.py "$work/app/$profile/sqlite-http"
    record_example_profile "$profile" PASS
done
