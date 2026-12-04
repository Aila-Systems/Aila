#!/bin/sh
set -eu
driver=$1
profile=$2
shift 2
case "$driver" in
    sqlite)
        if [ "$#" -ne 0 ]; then exit 2; fi
        work=$(mktemp -d)
        trap 'rm -rf -- "$work"' EXIT
        set -- "$work/db.sqlite"
        ;;
    postgres|mysql) ;;
    *) printf 'unknown SQL driver: %s\n' "$driver" >&2; exit 2 ;;
esac
cd "$(dirname "$0")"
sh run.sh "$driver" schema "$profile" "$@"
sh run.sh "$driver" sql "$profile" "$@"
sh run.sh "$driver" orm "$profile" "$@"
