#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=${1:-target/native/ailac}
python3 -B ailac/tests/check_core.py --contracts "$compiler" --group tasks
printf '%s\n' 'Task staging, argument restoration and failed result publication verified.'
