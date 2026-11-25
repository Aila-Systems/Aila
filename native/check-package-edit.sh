#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export AILANGC="$compiler"
native/ailang build --manifest-path tools/build/ailang.toml --target-dir "$work/builder"
export AILANGBUILD="$work/builder/debug/ailang-build"

python3 - "$PWD/native/ailang" "$work" <<'PY'
import json
import os
from pathlib import Path
import subprocess
import sys

tool, root = Path(sys.argv[1]), Path(sys.argv[2])

def cli(*args, cwd=root, status=0):
    result = subprocess.run(["sh", tool, *args], cwd=cwd, capture_output=True, text=True)
    assert result.returncode == status, (args, result.stdout, result.stderr)
    return result

def package(directory, name, source=None):
    project = root / directory
    (project / "src").mkdir(parents=True)
    (project / "ailang.toml").write_text(f'[package]\nname = "{name}"\nversion = "1.0.0"\n')
    (project / "src/lib.ail").write_text(source or 'export function value() { return 17; }\n')
    return project

def error(result, code):
    [record] = [json.loads(line) for line in result.stderr.splitlines()]
    assert record["code"] == code and record["severity"] == "error", record
    return record

app = package('app with "quotes"', "app")
first = package('lib with "quotes"', "first")
second = package("second", "second")
manifest = app / "ailang.toml"
source = app / "src/main.ail"
source.write_text('import { value } from "first"; if (value() !== 17) { fail(); }\n')
original = b'# Keep this comment\r\n[package]\r\nname = "app"\r\nversion = "1.0.0"'
manifest.write_bytes(original)
manifest.chmod(0o640)
alias_manifest = root / "selected.toml"
alias_manifest.symlink_to(manifest)
cli("add", "--manifest-path", alias_manifest, "--path", first)
expected = original + b'\r\n\r\n[dependencies]\r\nfirst = { path = "../lib with \\"quotes\\"" }\r\n'
assert manifest.read_bytes() == expected and alias_manifest.is_symlink()
assert manifest.stat().st_mode & 0o777 == 0o640
inode = manifest.stat().st_ino
cli("add", "--path", os.path.relpath(first, app), cwd=app)
assert manifest.stat().st_ino == inode
cli("run", cwd=app)

third = package("third", "third")
processes = [subprocess.Popen(["sh", tool, "add", "--path", path], cwd=app)
             for path in (second, third)]
assert [process.wait() for process in processes] == [0, 0]
added = manifest.read_bytes()
for name in (b"second", b"third"):
    assert added.count(name + b' = { path = "../' + name + b'" }\r\n') == 1
assert added.count(b"[dependencies]") == 1 and added.startswith(original)
assert expected.split(b"[dependencies]\r\n")[1] in added

conflict = package("conflict", "first")
d = error(cli("add", "--diagnostics=json", "--path", conflict, cwd=app, status=2), "ADD001")
assert d["path"] == str(manifest) and "first" in d["message"]
assert d["range"]["end"]["column"] - d["range"]["start"]["column"] == len("first")

loop = package("loop", "loop")
with (loop / "ailang.toml").open("a") as out:
    out.write('[dependencies]\napp = { path = "../app with \\"quotes\\"" }\n')
d = error(cli("add", "--path", loop, "--diagnostics=json", cwd=app, status=2), "PKG011")
assert d["path"] == str(loop / "ailang.toml") and d["range"]["start"] == {"line": 5, "column": 1}
assert manifest.read_bytes() == added and not list(app.glob(".ailang-add-*"))

interleaved = package("interleaved", "interleaved")
interleaved_manifest = interleaved / "ailang.toml"
(interleaved / "src/generate.ail").write_text('write("export function generated() {}\\n");\n')
with interleaved_manifest.open("a") as out:
    out.write('\n[dependencies] # Keep header comment\n# Keep entry comment\n\n'
              '[generate.helper]\ntool = "src/generate.ail"\noutput = "helper.ail"\n')
before = interleaved_manifest.read_bytes()
cli("add", "--path", second, cwd=interleaved)
assert interleaved_manifest.read_bytes() == before.replace(
    b"# Keep entry comment", b'second = { path = "../second" }\n# Keep entry comment')
(interleaved / "src/generate.ail").write_text('unknownGeneratorCall();\n')
result = cli("check", "--diagnostics=json", cwd=interleaved, status=2)
assert [json.loads(line)["code"] for line in result.stderr.splitlines()] == ["AIL011", "BUILD006"]

source.write_text("const earlier = 1;\nwrite(unknownThing());\n")
result = cli("build", "--diagnostics=json", cwd=app, status=2)
d = error(result, "AIL011")
assert d == {
    "severity": "error", "code": "AIL011", "path": str(source),
    "range": {"start": {"line": 2, "column": 7}, "end": {"line": 2, "column": 19}},
    "message": "unknown function 'unknownThing'",
}, d

source.write_text("function twice(first, second) {}\ntwice(1);\n")
d = error(cli("check", "--diagnostics=json", cwd=app, status=2), "AIL012")
assert d["related"][0]["path"] == str(source) and d["related"][0]["range"]["start"]["line"] == 1

source.write_text("id Value;\nconst x: Value = 8;\n")
d = error(cli("check", "--diagnostics=json", cwd=app, status=2), "TYPE001")
assert d["message"] == "expected 'Value', found 'i64'"

source.write_text("transition changeState() { write(1); }\n")
d = error(cli("check", "--diagnostics=json", cwd=app, status=2), "STATE011")
assert d["related"][0]["message"] == "effect 'write' in 'changeState'"

suffix = ' "quote"\\slash\ttab\nline'
compiler_app = package("compiler" + suffix, "compiler-app", "export function broken() { absent(); }\n")
builder_app = package("builder" + suffix, "builder-app")
(builder_app / "src/main.ail").mkdir()
for project, code, path in ((compiler_app, "AIL011", "src/lib.ail"),
                            (builder_app, "BUILD002", "src/main.ail")):
    graph = cli("tree", "--json", cwd=project)
    diagnostic = cli("check", "--diagnostics=json", cwd=project, status=2)
    assert json.loads(graph.stdout)["packages"][0]["manifest"] == str(project / "ailang.toml")
    assert error(diagnostic, code)["path"] == str(project / path)
    for text in (graph.stdout, diagnostic.stderr):
        assert all(escape in text for escape in (r'\"quote\"', r'\\slash', r'\u0009', r'\u000a')), text

workspace = root / "ailang.toml"
workspace.write_text('[workspace]\nmembers = ["second", "third"]\n')
error(cli("check", "-p", "absent", "--diagnostics=json", status=2), "WORK006")
workspace.write_text('[workspace]\nmembers = []\n')
d = error(cli("tree", "--json", "--diagnostics=json", status=2), "WORK002")
assert d["path"] == str(workspace) and not list(app.glob(".ailang-add-*"))

print("Atomic local dependency edits and structured compiler and workspace diagnostics verified.")
PY
