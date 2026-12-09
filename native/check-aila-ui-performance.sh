#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands "Aila UI performance" python3
exec python3 -B native/aila-ui-performance/run.py "$@"
