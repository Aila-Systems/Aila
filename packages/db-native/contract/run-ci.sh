#!/bin/sh
set -eu
if [ "$#" -ne 1 ]; then
    printf 'usage: %s <sqlite|postgres|mysql>\n' "$0" >&2
    exit 2
fi
driver=$1
case "$driver" in
    sqlite|postgres|mysql) ;;
    *) printf 'unknown CI driver: %s\n' "$driver" >&2; exit 2 ;;
esac
cd "$(dirname "$0")/../../.."
name="aila-database-ci:$driver"
docker build --target "$driver" --build-arg "AILA_CI_UID=$(id -u)" --build-arg "AILA_CI_GID=$(id -g)" \
    --tag "$name" --file packages/db-native/contract/ci.Containerfile packages/db-native/contract

tmpdir=$(mktemp -d /tmp/aila-sql-ci.XXXXXXXX)
trap 'rmdir -- "$tmpdir"' EXIT
network=host
if [ "$driver" = sqlite ]; then network=none; fi
if [ "$driver" = mysql ]; then
    socket=/var/run/docker.sock
    set -- --volume "$socket:$socket" --group-add "$(stat -c %g "$socket")"
else
    set --
fi
docker run --rm "$@" --network "$network" --volume "$PWD:$PWD" --volume "$tmpdir:$tmpdir" --workdir "$PWD" \
    --env "TMPDIR=$tmpdir" --env AILA_DB_CONTAINER_ENGINE=docker \
    "$name" sh packages/db-native/contract/ci-job.sh "$driver"
