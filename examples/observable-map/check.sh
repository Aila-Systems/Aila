#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
require_example_commands observable-map python3
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
compiler=${AILANGC:-target/native/ailangc}

"$compiler" --safe examples/observable-map/emit-trace.ail -o "$work/emit"
"$work/emit" > "$work/input.ailtr"
printf '%s\n' 'A Missing event=0 evaluations=0 changes=0' 'B Missing event=0 evaluations=0 changes=0' \
    'A Yes event=1 evaluations=1 changes=1' 'A Yes event=2 evaluations=2 changes=1' \
    'B No event=3 evaluations=1 changes=1' > "$work/expected"
for profile in debug release; do
    record_example_profile "$profile" START
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path examples/observable-map/ailang.toml --target-dir "$work/build"
    "$work/build/$profile/observable-map" < "$work/input.ailtr" > "$work/actual"
    cmp "$work/expected" "$work/actual"
    record_example_profile "$profile" PASS
done

"$compiler" --safe --transition-report examples/observable-map/src/main.ail -o "$work/instrumented"
for pass in first second; do
    "$work/instrumented" < "$work/input.ailtr" > "$work/$pass.out" 2> "$work/$pass.observations"
    cmp "$work/expected" "$work/$pass.out"
done
cmp "$work/first.observations" "$work/second.observations"
python3 - "$work/first.observations" <<'PY'
import sys
from pathlib import Path

lines = Path(sys.argv[1]).read_text().splitlines()
observations = [row.split('\t') for row in lines if row.startswith('AILOBS\t')]
assert len(observations) == 5, lines
expected_rows = [(0, 'A', 'Missing', 0, 0), (0, 'B', 'Missing', 0, 0),
                 (1, 'A', 'Yes', 1, 1), (2, 'A', 'Yes', 2, 1), (3, 'B', 'No', 1, 1)]
for row, expected in zip(observations, expected_rows, strict=True):
    assert row[4:6] == ['examples.observable-map.observation', '1'], row
    values = dict(field.split('=', 1) for field in row[6][1:-1].split(', '))
    assert int(row[1]) == expected[0], row
    actual = (int(values['serial']), values['participant'], values['answer'],
              int(values['evaluations']), int(values['changes']))
    assert actual == expected, row
PY
printf '%s\n' 'PASS observable-map: key-level reevaluation, closed watch, counts and reproducible AILTR causes'
