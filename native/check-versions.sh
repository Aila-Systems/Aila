#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
export AILANGC=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

python3 - "$PWD/native/ailang" "$work" <<'PY'
import json
import subprocess
import sys
from pathlib import Path
from shutil import copy2, copytree

cli, work = map(Path, sys.argv[1:])
catalog = work / "release catalog"
app = work / "app"

def package(path, name, version, source, extra="", unit="lib"):
    (path / "src").mkdir(parents=True)
    manifest = path / "ailang.toml"
    manifest.write_text(f'[package]\nname = "{name}"\nversion = "{version}"\n{extra}')
    (path / f"src/{unit}.ail").write_text(source + "\n")
    return manifest

def release(name, version, value):
    return package(catalog / name / version, name, version,
                   f"export function value() {{ return {value}; }}")

def run(*args, cwd=app, status=0):
    result = subprocess.run([cli, *args], cwd=cwd, capture_output=True, text=True)
    assert result.returncode == status, (args, result.stdout, result.stderr)
    return result

for version, value in (("1.10.0", 1100), ("1.2.9", 129), ("2.0.0", 200), ("1.9.0", 190),
                       ("1.2.0", 120), ("1.99.0-rc.1", 1990), ("1.099.0", 990),
                       ("0.2.9", 29), ("0.3.0", 30), ("0.2.3", 23), ("0.0.4", 4), ("0.0.5", 5)):
    release("series", version, value)
(catalog / "series/99.0.0").symlink_to("1.10.0", target_is_directory=True)
(catalog / "series/100.0.0").mkdir()
release("long", "9223372036854775809.2.0", 92)
release("long", "9223372036854775808.99.0", 91)

package(catalog / "compute/1.0.0", "compute", "1.0.0",
        'import { value } from "series"; export function result() { return value() + 3; }',
        '[dependencies]\nseries = { version = "^1.2", source = "../.." }\n')
package(work / "local", "local", "work", "export function marker() { return 7; }")
requirements = {"stable": "1.2", "exact": "=1.10.0", "minor": "~1.2", "early": "^0.2.3",
                "patch": "0.0.4", "preOne": "0.0", "any": "*"}
dependencies = "[dependencies]\n" + "".join(
    f'{alias} = {{ source = "../release catalog", package = "series", version = "{req}" }}\n'
    for alias, req in requirements.items()
)
dependencies += ('compute = { version = "1", source = "../release catalog" }\n'
                 'long = { version = "*", source = "../release catalog" }\n'
                 'local = { path = "../local" }\n')
imports = "".join(f'import {{ value as {alias} }} from "{alias}";\n' for alias in requirements)
checks = " && ".join(f"{alias}() === {value}" for alias, value in
                     zip(requirements, (1100, 1100, 129, 29, 4, 5, 200), strict=True))
manifest = package(app, "version-app", "0.1.0", imports + '''
import { result } from "compute";
import { marker } from "local";
import { value as longVersion } from "long";
''' + f'if (!({checks}) || result() !== 1103 || marker() !== 7 || longVersion() !== 92) {{ fail(); }}\n'
        + 'write("versions ok\\n");', dependencies, "main")

assert run("run").stdout == "versions ok\n"
graph = json.loads(run("tree", "--json").stdout)
packages = {package["id"]: package for package in graph["packages"]}
edges = {edge["alias"]: edge for edge in graph["dependencies"]}
assert edges["stable"]["to"] == edges["exact"]["to"] == edges["series"]["to"]
assert packages[edges["stable"]["to"]]["version"] == "1.10.0"
assert edges["stable"]["source"] == {"kind": "catalog", "directory": str(catalog),
                                    "declared": "../release catalog"}
assert edges["stable"]["requirement"] == "1.2"
assert "source" not in edges["local"]
(work / "ailang.toml").write_text('[workspace]\nmembers = ["app", "local"]\n')
assert run("run", "-p", "version-app", cwd=work).stdout == "versions ok\n"

original = manifest.read_text()
def reject(declaration, code, expected_name=None):
    manifest.write_text(original.split("[dependencies]")[0] + "[dependencies]\n" + declaration + "\n")
    report = run("check", "--diagnostics=json", status=2)
    diagnostic = json.loads(report.stderr)
    assert diagnostic["code"] == code and diagnostic["path"] == str(manifest), diagnostic
    if expected_name is not None:
        assert expected_name in diagnostic["message"], diagnostic

reject('series = { version = "01.2.0", source = "../release catalog" }', "PKG035")
reject('series = { version = "=1.2", source = "../release catalog" }', "PKG035")
reject('series = { version = "3", source = "../release catalog" }', "PKG037", "3")
reject('series = { version = "1", source = "../missing" }', "PKG036")
reject('series = { path = "../local", version = "1", source = "../release catalog" }', "PKG007")
reject('series = { version = "1", version = "2", source = "../release catalog" }', "PKG003")
package(catalog / "broken/1.0.0", "broken", "1.1.0", "export function value() { return 0; }")
reject('broken = { version = "1", source = "../release catalog" }', "PKG038", "broken")

repo = cli.parent.parent
real_catalog = work / "actual" / "catalog"
for tool, name in (("rule-text", "rule-text"), ("packet", "packet-compile")):
    source = repo / "tools" / tool
    release_path = real_catalog / name / "0.1.0"
    copytree(source / "src", release_path / "src")
    contents = (source / "ailang.toml").read_text().replace(
        '{ path = "../rule-text" }', '{ version = "=0.1.0", source = "../..", package = "rule-text" }')
    (release_path / "ailang.toml").write_text(contents)

source = repo / "examples/packet"
packet = work / "actual" / "packet"
copytree(source / "src", packet / "src")
copytree(source / "tests", packet / "tests")
for name in ("position.ail", "position-regression.ail", "late-packet.trace"):
    copy2(source / name, packet)
contents = (source / "ailang.toml").read_text()
for tool, name in (("rule-text", "rule-text"), ("packet", "packet-compile")):
    contents = contents.replace(f'{{ path = "../../tools/{tool}" }}',
                                f'{{ version = "0.1", source = "../catalog", package = "{name}" }}')
(packet / "ailang.toml").write_text(contents)
assert "PASS predicates.ail" in run("test", cwd=packet).stderr
graph = json.loads(run("tree", "--json", cwd=packet).stdout)
assert sorted(package["name"] for package in graph["packages"]) == ["packet-compile", "packet-replay", "rule-text"]
report = run("run", "--", "late-packet.trace", "position.ail", "position-regression.ail", cwd=packet)
assert "First behavioral difference at event 2" in report.stdout, report.stdout

print("Catalog versions, numeric ordering, source diagnostics and Packet replay from versioned libraries verified.")
PY
