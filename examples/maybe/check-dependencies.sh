#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
compiler=$(realpath "${1:-target/native/ailangc}")
example=$(realpath "${2:-examples/maybe}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

"$compiler" --state-reads --manifest-path "$example/ailang.toml" > "$work/reads.jsonl"
"$compiler" --manifest-path "$example/ailang.toml" "$example/report-routes.ail" -o "$work/report-routes"
"$work/report-routes" > "$work/routes"
python3 - "$work" <<'PY'
import json
from pathlib import Path
import sys

work = Path(sys.argv[1])
routes = {}
for line in (work / "routes").read_text().splitlines():
    rule, *states = line.split("\t")
    if rule in routes:
        sys.exit(f"Duplicate forecast route for {rule}")
    routes[rule] = set(states)

missing = False
seen = set()
for line in (work / "reads.jsonl").read_text().splitlines():
    read = json.loads(line)
    rule = read["rule"]
    if read["unit"] != "offers.ail" or rule not in routes:
        continue
    seen.add(rule)
    if read["state"] is None:
        continue
    if (read["state_unit"] == "offers.ail" and read["key"] == "$1.person"
            and read["state"] in routes[rule]):
        continue
    print(f'{read["path"]}:{read["line"]}:{read["column"]}: DEP001 {rule} reads '
          f'{read["state"]}[{read["key"]}] without a forecast route', file=sys.stderr)
    missing = True
if not routes or routes.keys() - seen:
    print("Unknown forecast rules: " + ", ".join(sorted(routes.keys() - seen)), file=sys.stderr)
    missing = True
if missing:
    sys.exit(2)
print("Forecast routes cover the compiler's state-read report.")
PY
