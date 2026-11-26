#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=$PWD
export AILANGC
AILANGC=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export AILANGBUILD="$work/ailang-build"
"$AILANGC" tools/build/src/main.ail -o "$AILANGBUILD"

workspace="$work/with spaces"
mkdir -p "$workspace/raw/src" "$workspace/safe/src" "$workspace/raw/tests/suite" \
    "$workspace/safe/tests/suite" "$workspace/safe/tests/fixtures"
cat > "$workspace/ailang.toml" <<'TOML'
[workspace]
members = ["raw", "safe"]
target-dir = "target"
TOML
for mode in raw safe; do
    printf '[package]\nname = "%s-tests"\nversion = "0.1.0"\nmode = "%s"\n' "$mode" "$mode" > "$workspace/$mode/ailang.toml"
    printf 'export function one() { return 1; }\n' > "$workspace/$mode/src/lib.ail"
    cat > "$workspace/$mode/tests/suite/passes.ail" <<'AILANG'
import { assertBytesEqual, assertEqual } from "std/test";
assertEqual(42, 6 * 7, Bytes("arithmetic"));
assertBytesEqual(Bytes("тест"), Bytes("тест"), Bytes("UTF-8 bytes"));
write("original stdout\n");
writeError(255); // A byte outside UTF-8 must not corrupt the JSON report.
AILANG
done
cat > "$workspace/safe/tests/suite/assertion.ail" <<'AILANG'
import { assertEqual } from "std/test";
const minimum = 0 - 2147483648 * 4294967295 - 2147483647 - 1;
assertEqual(minimum, 9, Bytes("проверка \"границы\""));
AILANG
cat > "$workspace/safe/tests/suite/skip.ail" <<'AILANG'
import { skip } from "std/test";
skip(Bytes("no Xvfb"));
fail();
AILANG
printf 'absent();\n' > "$workspace/safe/tests/suite/syntax.ail"
printf 'absent();\n' > "$workspace/safe/tests/fixtures/ignored.ail"
ln -s .. "$workspace/safe/tests/suite/loop"
ln -s suite/passes.ail "$workspace/safe/tests/legacy.ail"

cli() { (cd "$workspace" && "$project/native/ailang" "$@"); }

cli test --workspace --list 2> "$work/list"
cat > "$work/expected-list" <<'EOF'
raw-tests/suite/passes.ail
safe-tests/legacy.ail
safe-tests/suite/assertion.ail
safe-tests/suite/passes.ail
safe-tests/suite/skip.ail
safe-tests/suite/syntax.ail
EOF
cmp "$work/expected-list" "$work/list"
[ ! -e "$workspace/target" ]
cli test -p safe-tests --list --filter suite/pass --json 2> "$work/list.jsonl"
cli test --workspace --release --filter suite/pass --json > "$work/stdout" 2> "$work/pass.jsonl"
printf 'original stdout\noriginal stdout\n' > "$work/expected"
cmp "$work/expected" "$work/stdout"
[ -d "$workspace/target/safe-tests/release" ]

cat > "$workspace/raw/tests/suite/hangs.ail" <<'AILANG'
import { processAddArgument, processInit, processSpawn } from "std/process";
const command = 100000;
processInit(command);
processAddArgument(command, 2000, copyBytes(2000, "/bin/sh"));
processAddArgument(command, 2000, copyBytes(2000, "-c"));
processAddArgument(command, 2000, copyBytes(2000, ": > child-started; sleep 2; : > child-survived"));
if (processSpawn(command, -1) < 0) { fail(); }
while (true) {}
AILANG

status=0
cli test -p raw-tests --filter suite/hangs --timeout-ms 750 --json 2> "$work/timeout.jsonl" || status=$?
[ "$status" -eq 2 ]
[ -f "$workspace/raw/child-started" ]

status=0
cli test -p safe-tests --diagnostics=json --json 2> "$work/mixed.jsonl" || status=$?
[ "$status" -eq 2 ]
cli test -p safe-tests --filter suite/skip --json --diagnostics=json 2> "$work/skip.jsonl"

python3 - "$work" <<'PY'
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])


def records(name, kind="test"):
    return [record for line in (root / (name + ".jsonl")).read_text().splitlines()
            if (record := json.loads(line)).get("type") == kind]


listing, = records("list")
assert (listing["package"], listing["name"], listing["status"]) == (
    "safe-tests", "suite/passes.ail", "listed")
assert listing["phase"] is None
passed = records("pass")
assert [record["package"] for record in passed] == ["raw-tests", "safe-tests"]
assert all(record["status"] == "passed" and "\ufffd" in record["detail"] for record in passed)
timeout, = records("timeout")
assert timeout["status"] == "timed_out" and timeout["phase"] == "run" and timeout["exit_code"] is None
cases = {record["name"]: record for record in records("mixed")}
failure = cases["suite/assertion.ail"]
assert failure["status"] == "failed" and failure["phase"] == "run" and failure["exit_code"] == 2
assert failure["path"].endswith("/safe/tests/suite/assertion.ail")
assert 'проверка "границы"' in failure["detail"]
assert "expected: -9223372036854775808" in failure["detail"] and "actual:   9" in failure["detail"]
invalid = cases["suite/syntax.ail"]
assert invalid["status"] == "failed" and invalid["phase"] == "compile"
diagnostic = json.loads(invalid["detail"].splitlines()[0])
assert diagnostic["path"] == invalid["path"] and diagnostic["range"]
skipped, = records("skip")
assert skipped["status"] == "skipped" and "no Xvfb" in skipped["detail"]
summary, = records("mixed", "test_summary")
assert (summary["passed"], summary["failed"], summary["timed_out"], summary["skipped"]) == (2, 2, 0, 1)
PY

sleep 2
[ ! -e "$workspace/raw/child-survived" ]
if find "$workspace/target" -name '.ailang-*' ! -name '.ailang-lock' -print | grep -q .; then exit 1; fi
printf '%s\n' 'Test discovery, package selection, release, assertions, reports, skips and process-group timeout verified.'
