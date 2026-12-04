#!/bin/sh
set -eu
driver=$1
cd "$(dirname "$0")/../../.."
case "$driver" in
    sqlite)
        if pkg-config --exists libpq || pkg-config --exists mysqlclient || pkg-config --exists libmariadb ||
            ldconfig -p | grep -Eq 'libpq\.so|libmysqlclient\.so|libmariadb\.so'; then
            printf '%s\n' 'The SQLite job requires an environment without server clients.' >&2
            exit 1
        fi
        pkg-config --modversion sqlite3
        ;;
    postgres)
        postgres --version
        pkg-config --modversion libpq
        ;;
    mysql)
        pkg-config --modversion mysqlclient
        ;;
    *) printf 'unknown CI driver: %s\n' "$driver" >&2; exit 2 ;;
esac

location="$PWD/target/db-ci/$driver/sdk"
sh bootstrap/install-native.sh "$location/ailac"
export AILAC="$location/ailac"
if [ "$driver" = sqlite ]; then
    native/aila test --manifest-path packages/db/aila.toml --target-dir "$PWD/target/db-ci/sqlite/core"
    native/aila test --release --manifest-path packages/db/aila.toml --target-dir "$PWD/target/db-ci/sqlite/core"
fi
sh packages/db-native/contract/check-integration.sh "$driver"
printf 'PASS %s database CI job on Linux x86-64\n' "$driver"
