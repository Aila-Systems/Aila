#!/bin/sh
set -eu
if [ "$#" -lt 1 ]; then
    printf 'usage: %s <sqlite|postgres|mysql>\n' "$0" >&2
    exit 2
fi
driver=$1
shift
cd "$(dirname "$0")/../../.."
case "$driver" in
    sqlite)
        if [ "$#" -ne 0 ]; then exit 2; fi
        sh packages/db-native/check.sh
        sh packages/db-sqlite/check.sh
        sh packages/orm/check.sh
        sh packages/orm/check-driver.sh sqlite
        sh examples/sqlite-http/check.sh
        for profile in debug release; do
            sh examples/database/check.sh sqlite "$profile"
        done
        ;;
    postgres|mysql)
        if [ "$#" -ne 0 ]; then exit 2; fi
        sh packages/db-native/contract/check-network.sh "$driver"
        python3 -B packages/db-native/contract/stand.py "$driver" \
            sh packages/db-native/contract/check-server.sh "$driver"
        for profile in debug release; do
            python3 -B packages/db-native/contract/stand.py "$driver" \
                sh examples/database/check.sh "$driver" "$profile"
        done
        ;;
    *) printf 'unknown SQL driver: %s\n' "$driver" >&2; exit 2 ;;
esac
