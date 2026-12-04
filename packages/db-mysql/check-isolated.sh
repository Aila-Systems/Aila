#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
exec python3 -B packages/db-native/contract/stand.py mysql sh packages/db-mysql/check.sh
