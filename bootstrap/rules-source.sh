#!/bin/sh
# Adapt the two rule-text units for the legacy Packet launchers until they
# have their own manifests. The unit sources stay shared with the compiler.
set -eu
cd "$(dirname "$0")/.."
awk '
    /^(import |export \{)/ { declaration = 1 }
    declaration { if (/;[[:space:]]*$/) declaration = 0; next }
    { sub(/^export function /, "function "); print }
' tools/rule-text/src/lexer.ail tools/rule-text/src/lib.ail
