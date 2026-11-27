#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=$PWD
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export AILANGC="$compiler"
native/ailang build --manifest-path tools/build/ailang.toml --target-dir "$work/builder"
export AILANGBUILD="$work/builder/debug/ailang-build"

workspace=$work'/work with "quotes"'
mkdir -p "$workspace/apps/client/src" "$workspace/apps/client/tests" \
    "$workspace/apps/extra/src" "$workspace/shared/src" "$workspace/apps/client/nested"
manifest=$workspace/ailang.toml
cat > "$manifest" <<'TOML'
# Member paths are relative to this file.
[workspace]
members = [
    "apps/client", # principal executable
    'apps/extra',
    "shared",
]
target-dir = "build output/shared"
TOML

cat > "$workspace/apps/client/ailang.toml" <<'TOML'
[package]
name = "client"
version = "0.1.0"

[dependencies]
common = { path = "../../shared" }
TOML
cat > "$workspace/apps/client/src/main.ail" <<'AILANG'
import { value } from "common";
if (value() !== 17 || argument(1, 4000) !== 3 || memory[4000] !== 97) { fail(); }
write("client ok\n");
AILANG
cat > "$workspace/apps/client/tests/value.ail" <<'AILANG'
import { value } from "common";
if (value() !== 17) { fail(); }
AILANG
cat > "$workspace/apps/extra/ailang.toml" <<'TOML'
[package]
name = "extra"
version = "0.1.0"
TOML
printf '%s\n' 'write("extra ok\n");' > "$workspace/apps/extra/src/main.ail"
cat > "$workspace/shared/ailang.toml" <<'TOML'
[package]
name = "shared"
version = "0.1.0"

[generate.value]
tool = "src/make-value.ail"
output = "value.ail"
TOML
printf '%s\n' 'export { value } from "generated/value.ail";' > "$workspace/shared/src/lib.ail"
cat > "$workspace/shared/src/make-value.ail" <<'AILANG'
import { fileAppend, fileClose } from "std/fs";
import { fileWriteAll } from "std/io";

copyBytes(2048, "generator-runs\0");
const runs = fileAppend(2048);
if (runs < 0 || fileWriteAll(runs, 4096, copyBytes(4096, "x")) < 0 || fileClose(runs) < 0) { fail(); }
write("export function value() { return 17; }\n");
AILANG

cli() { sh "$project/native/ailang" "$@"; }

output="$workspace/build output/shared"
cli check --workspace --jobs 4 --verify-generator-inputs --manifest-path "$manifest"
[ "$(cat "$workspace/shared/generator-runs")" = x ]
[ ! -e "$output/client/debug/client" ]
(cd "$workspace/apps/client/nested" && cli build -p client) 2> "$work/build"
[ -x "$output/client/debug/client" ]
[ ! -e "$output/extra/debug/extra" ]
[ ! -e "$workspace/apps/client/target" ]
[ -d "$output/.ailang-cache/debug" ]
identity=$(stat -c %i "$output/client/debug/client")

(cd "$workspace" && cli build --workspace) 2> "$work/build"
[ "$(stat -c %i "$output/client/debug/client")" = "$identity" ]
[ "$(cat "$workspace/shared/generator-runs")" = x ]
[ "$("$output/extra/debug/extra")" = 'extra ok' ]
cli test --workspace --manifest-path "$manifest" > "$work/tests" 2>&1
grep -Fxq 'PASS value.ail' "$work/tests"
[ "$(cli run -p client --release --manifest-path "$manifest" -- abc)" = 'client ok' ]
[ -x "$output/client/release/client" ]

mkdir "$work/mirror"
cp -R "$manifest" "$workspace/apps" "$workspace/shared" "$work/mirror/"
cli build --workspace --manifest-path "$work/mirror/ailang.toml" 2> "$work/mirror-build"
cmp "$output/client/debug/client" "$work/mirror/build output/shared/client/debug/client"

(cd "$workspace" && cli tree) > "$work/tree"
grep -Fq 'client v0.1.0 (' "$work/tree"
grep -Fq '  common -> shared v0.1.0 (' "$work/tree"
(cd "$workspace/apps/client/nested" && cli tree --workspace --json) > "$work/graph"
(cd "$workspace/apps/client/nested" && cli tree --json) > "$work/local-graph"
python3 - "$work/graph" "$work/local-graph" "$manifest" "$output" <<'PY'
import json
import sys
from pathlib import Path

whole, local = [json.loads(Path(p).read_text()) for p in sys.argv[1:3]]
manifest, output = sys.argv[3:]
assert whole["workspace"] == {"manifest": manifest, "target_dir": output}
assert whole["roots"] == [1, 2, 3]
assert local["workspace"] is None and local["roots"] == [1]
for graph, names in [(whole, ["client", "extra", "shared"]), (local, ["client", "shared"])]:
    assert [pkg["name"] for pkg in graph["packages"]] == names
    assert graph["packages"][-1]["source"] == {"kind": "path", "directory": str(Path(manifest).parent / "shared")}
    [edge] = graph["dependencies"]
    assert edge["from"] == 1 and edge["to"] == len(names) and edge["alias"] == "common"
    assert edge["declaration"] == {
        "path": str(Path(manifest).parent / "apps/client/ailang.toml"),
        "range": {"start": {"line": 6, "column": 1}, "end": {"line": 6, "column": 7}},
    }
PY

reject() {
    expected=$1
    shift
    status=0
    cli "$@" > "$work/actual" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    grep -Fq "$expected" "$work/error"
}

reject "WORK006 unknown workspace package 'missing'" build -p missing --manifest-path "$manifest"
reject 'WORK001' build --workspace --manifest-path "$workspace/apps/client/ailang.toml"
printf '%s\n' '[workspace]' 'members = ["shared", "./shared"]' > "$workspace/duplicate.toml"
reject 'WORK004 duplicate workspace member' build --workspace --manifest-path "$workspace/duplicate.toml"
cp -R "$workspace/apps/extra" "$workspace/another"
printf '%s\n' '[workspace]' 'members = ["apps/extra", "another"]' > "$workspace/same-name.toml"
reject "WORK004 duplicate workspace member or package name 'extra'" tree --json --manifest-path "$workspace/same-name.toml"
printf '%s\n' '[workspace]' 'members = []' > "$workspace/empty.toml"
reject 'WORK002' build --workspace --manifest-path "$workspace/empty.toml"
cp -R "$workspace/apps/extra" "$work/external"
ln -s "$work/external" "$workspace/elsewhere"
printf '%s\n' '[workspace]' 'members = ["elsewhere"]' > "$workspace/external.toml"
reject 'WORK003' build --workspace --manifest-path "$workspace/external.toml"

printf '%s\n' 'Workspace discovery, shared builds, package selection and dependency graphs verified.'
