#!/bin/sh
set -eu
if [ "$#" -ne 6 ]; then
    printf 'usage: %s <host> <port> <dedicated test database> <user> <password file> <CA file>\n' "$0" >&2
    exit 2
fi
host=$1
port=$2
database=$3
user=$4
password=$(realpath -e -- "$5")
certificate=$(realpath -e -- "$6")
cd "$(dirname "$0")/../.."
root=$PWD
mkdir -p target
work=$(mktemp -d "$root/target/db-mysql-check.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
library="$work/libaila-mysql.so"
sh packages/db-mysql/build-native.sh "$library"
PYTHONPATH="$root/packages/db-native/contract" python3 -B packages/db-mysql/fixtures/native.py "$library" \
    "$host" "$port" "$database" "$user" "$password" "$certificate"
sh packages/db-native/contract/check.sh mysql "$library" "$host" "$port" "$database" "$user" "$password" "$certificate"
