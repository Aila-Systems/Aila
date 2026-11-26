#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailangc}")
export AILANGC="$compiler"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

sed -n '/^```ail$/,/^```$/p' tech_doc/BACKLOG-OOP.md | sed '/^```/d' > "$work/example.ail"
"$compiler" --safe "$work/example.ail" -o "$work/original"
"$work/original"
sed -e 's/^    *//' -e 's/ = /  =  /g' "$work/example.ail" > "$work/formatted.ail"
status=0
sh native/ailang fmt --check "$work/formatted.ail" > "$work/style" || status=$?
[ "$status" = 1 ]
sh native/ailang fmt "$work/formatted.ail"
sh native/ailang fmt --check "$work/formatted.ail"
"$compiler" --safe "$work/formatted.ail" -o "$work/formatted"
"$work/formatted"
"$compiler" --safe --object-api "$work/formatted.ail" > "$work/api.jsonl"
"$compiler" --safe --object-api tests/native/object-state.ail > "$work/state-api.jsonl"

python3 - "$work/api.jsonl" "$work/state-api.jsonl" <<'PY'
import json
from pathlib import Path
import sys

def read(filename):
    rows = [json.loads(line) for line in Path(filename).read_text().splitlines()]
    assert all(row["version"] == 1 and row["line"] > 0 and row["column"] > 0 for row in rows)
    return rows

rows = read(sys.argv[1])
classes = {row["name"].rsplit("::", 1)[1]: row for row in rows if row["kind"] == "class"}
assert set(classes) == {"Page", "DoublePage", "LargePage"}
assert classes["DoublePage"]["base"] == classes["Page"]["name"]
assert classes["LargePage"]["base"] == classes["DoublePage"]["name"]
methods = [row for row in rows if row["kind"] == "method"]
method = next(row for row in methods if row["owner"] == classes["DoublePage"]["name"] and row["name"] == "size")
assert method["public"] and method["virtual"] and method["receiver"] == "view"
assert method["parameters"] == [] and method["result"] == "i64"
assert method["overrides"]["owner"] == classes["Page"]["name"]
calls = [row for row in rows if row["kind"] == "call"]
assert any(row["dispatch"] == "super" and row["target"]["name"] == "size"
           and row["target"]["owner"] == classes["Page"]["name"] for row in calls)
nested = next(row for row in calls if row["dispatch"] == "virtual"
              and row["receiver"] == classes["Page"]["name"] and row["target"]["name"] == "unit")
assert any(case["runtime_type"] == classes["LargePage"]["name"]
           and case["target"]["owner"] == classes["LargePage"]["name"] for case in nested["implementations"])
state_rows = read(sys.argv[2])
assert any(row["kind"] == "method" and row["name"] == "present"
           and any(grant["state"] == "Signals" and grant["key"] == "$2" and grant["operation"] == "reads"
                   for grant in row["state"]) for row in state_rows)
PY

mkdir -p "$work/base/src" "$work/client/src"
printf '%s\n' '[package]' 'name = "oop-api-base"' 'version = "0.1.0"' 'mode = "safe"' > "$work/base/ailang.toml"
cat > "$work/base/src/lib.ail" <<'AIL'
export open class Base {
    init() {}
    public virtual method value(view self) -> i64 { return 2; }
}
AIL
cat > "$work/client/ailang.toml" <<'TOML'
[package]
name = "oop-api-client"
version = "0.1.0"
mode = "safe"

[dependencies]
base = { path = "../base" }
TOML
cat > "$work/client/src/main.ail" <<'AIL'
import { Base } from "base";
class Derived extends Base {
    init() { super.init(); }
    public override method value(view self) -> i64 { return 17; }
}
const object: Base = new Derived();
if (object.value() !== 17) { fail(); }
AIL
manifest=$work/client/ailang.toml
sh native/ailang build --manifest-path "$manifest" --target-dir "$work/build"
sh native/ailang build --release --manifest-path "$manifest" --target-dir "$work/build"
"$work/build/debug/oop-api-client"
"$work/build/release/oop-api-client"

sed -i 's/-> i64 { return 2; }/-> Bytes { return Bytes("two"); }/' "$work/base/src/lib.ail"
check_changed_contract() {
    status=0
    sh native/ailang build --manifest-path "$manifest" --target-dir "$work/$1" ${2:+"$2"} \
        > "$work/out" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    grep -Fq 'OOP028 override does not preserve its public signature' "$work/error"
    grep -Fq "$work/base/src/lib.ail:3:" "$work/error"
}
for directory in build fresh; do
    check_changed_contract "$directory"
    check_changed_contract "$directory" --release
done

status=0
"$compiler" --package --manifest-path "$manifest" --object-api --diagnostics=json \
    > "$work/out" 2>"$work/diagnostic" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/out" ]
sed 's/public override method size(view self)/public override method size(use self)/' \
    "$work/formatted.ail" > "$work/wrong-receiver.ail"
status=0
"$compiler" --safe --object-api --diagnostics=json "$work/wrong-receiver.ail" \
    > "$work/out" 2>"$work/same-file-diagnostic" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/out" ]
python3 - "$work/diagnostic" "$work/same-file-diagnostic" <<'PY'
import json
from pathlib import Path
import sys

value = json.loads(Path(sys.argv[1]).read_text())
assert value["code"] == "OOP028"
assert value["path"].endswith("/client/src/main.ail")
assert value["related"][0]["path"].endswith("/base/src/lib.ail")

value = json.loads(Path(sys.argv[2]).read_text())
assert value["code"] == "OOP028"
assert value["path"].endswith("/wrong-receiver.ail")
base = value["related"][0]
assert base["path"] == value["path"]
assert base["range"]["start"]["line"] < value["range"]["start"]["line"]
PY
printf '%s\n' 'Machine-readable object API, formatter and cross-package cache invalidation verified.'
