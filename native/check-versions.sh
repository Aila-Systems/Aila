#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
export AILANGC=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

python3 - "$PWD/native/ailang" "$work" <<'PY'
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from shutil import copy2, copytree

cli, work = map(Path, sys.argv[1:])
compiler = Path(os.environ["AILANGC"])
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

def lock_failure(code, *args, cwd=app):
    result = run(*args, "--diagnostics=json", cwd=cwd, status=2)
    assert not result.stdout
    diagnostic = json.loads(result.stderr)
    assert diagnostic["code"] == code and diagnostic["severity"] == "error", diagnostic
    return diagnostic

def compile(*args, status=0):
    result = subprocess.run([compiler, *args], cwd=app, capture_output=True)
    assert result.returncode == status, (args, result.stdout, result.stderr)
    return result

def lock_plan(*args):
    data = compile("--lock-plan", *args).stdout
    fields = data.split(b"\0")
    assert fields[0] == b"AILANG-LOCK-PLAN-1" and fields[-1] == b""
    roots, bindings = [], []
    index = 3
    while index < len(fields) - 1:
        if fields[index] == b"root":
            roots.append(fields[index + 1:index + 4])
            index += 4
        else:
            assert fields[index] == b"binding"
            record = dict(zip(("owner", "alias", "kind", "source", "directory", "requirement", "name", "version",
                               "manifest"), fields[index + 1:index + 10], strict=True))
            bindings.append(record)
            index += 10
    return data, fields[1:3], roots, bindings

def write_pins(path, bindings):
    records = [b"AILANG-PINS-1"]
    for binding in bindings:
        if binding["kind"] == b"catalog":
            records.extend(binding[key] for key in ("owner", "alias", "directory", "name", "version"))
    path.write_bytes(b"\0".join(records) + b"\0")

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

lock = app / "ailang.lock"
lock_failure("LOCK003", "build", "--locked")
assert not lock.exists() and not (app / "target").exists()
run("tree", "--offline")
assert not lock.exists()
assert run("run").stdout == "versions ok\n"
locked_bytes = lock.read_bytes()
assert locked_bytes.startswith(b"AILANG-LOCK-1\nscope\tpackage\tailang.toml\n")
assert b"root\tailang.toml\tversion-app\t0.1.0\n" in locked_bytes
assert re.search(rb"^binding\tailang.toml\tstable\tcatalog\t\.\./release catalog\t"
                 rb"\.\./release catalog\t1\.2\tseries\t1\.10\.0\t"
                 rb"\.\./release catalog/series/1\.10\.0/ailang\.toml\t[0-9a-f]{64}$", locked_bytes, re.M)
assert os.fsencode(work) not in locked_bytes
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
workspace_lock = work / "ailang.lock"
workspace_bytes = workspace_lock.read_bytes()
assert workspace_bytes.startswith(b"AILANG-LOCK-1\nscope\tworkspace\tailang.toml\n")
assert b"root\tapp/ailang.toml\tversion-app\t0.1.0\n" in workspace_bytes
assert b"root\tlocal/ailang.toml\tlocal\twork\n" in workspace_bytes

plan, scope, roots, bindings = lock_plan("--manifest-path", manifest)
assert scope == [b"package", os.fsencode(manifest)] and len(roots) == 1
assert len(bindings) == 11 and bindings[-1]["alias"] == b"series", bindings
local_binding = next(binding for binding in bindings if binding["kind"] == b"path")
assert local_binding["source"] == b"../local" and local_binding["requirement"] == b""
pins = work / "pins"
write_pins(pins, bindings)
pin_options = ("--pin-file", pins, "--require-pins")
workspace_plan, scope, roots, _ = lock_plan("--workspace", "--manifest-path", work / "ailang.toml", *pin_options)
assert scope == [b"workspace", os.fsencode(work / "ailang.toml")] and len(roots) == 2
release("series", "1.11.0", 1110)
assert run("run", "--locked", "--offline", "--target-dir", "strict target").stdout == "versions ok\n"
assert run("run", "--offline").stdout == "versions ok\n"
assert run("run", "-p", "version-app", "--locked", "--offline", cwd=work).stdout == "versions ok\n"
assert json.loads(run("tree", "--json", "--locked", "--offline").stdout) == graph
assert lock.read_bytes() == locked_bytes and workspace_lock.read_bytes() == workspace_bytes

relocated = work / "relocated"
for path in ("app", "local", "release catalog"):
    copytree(work / path, relocated / path, symlinks=True, ignore=lambda _path, names: {"target"} & set(names))
os.utime(relocated / "release catalog/series/1.10.0/src/lib.ail", (0, 0))
assert run("run", "--locked", "--offline", cwd=relocated / "app").stdout == "versions ok\n"
assert (relocated / "app/ailang.lock").read_bytes() == locked_bytes

artifact = app / "strict target/debug/version-app"
image = artifact.read_bytes()
assert (relocated / "app/target/debug/version-app").read_bytes() == image
selected_source = catalog / "series/1.10.0/src/lib.ail"
original_source = selected_source.read_text()
selected_source.write_text(original_source + "// changed published source\n")
diagnostic = lock_failure("LOCK005", "build", "--locked", "--target-dir", "strict target")
assert diagnostic["path"] == str(catalog / "series/1.10.0/ailang.toml"), diagnostic
lock_failure("LOCK005", "build", "--target-dir", "strict target")
assert artifact.read_bytes() == image and lock.read_bytes() == locked_bytes
selected_source.write_text(original_source)
local_manifest = work / "local/ailang.toml"
original_local = local_manifest.read_text()
local_manifest.write_text(original_local.replace('"work"', '"revised"'))
lock_failure("LOCK004", "check", "--locked")
assert lock.read_bytes() == locked_bytes
lock.chmod(0o640)
run("check", "--offline")
assert lock.stat().st_mode & 0o777 == 0o640 and lock.read_bytes() != locked_bytes
run("check", "--offline", "--locked")
local_manifest.write_text(original_local)
run("check", "--offline")
assert lock.read_bytes() == locked_bytes
lock.write_bytes(locked_bytes[:-1])
lock_failure("LOCK002", "check", "--locked")
assert lock.read_bytes() == locked_bytes[:-1]
lock.write_bytes(locked_bytes)

parallel = work / "parallel"
package(parallel, "parallel", "0.1.0", 'import { value } from "series"; write(value() % 256);',
        '[dependencies]\nseries = { version = "2", source = "../release catalog" }\n', "main")
children = [subprocess.Popen([cli, "check", "--offline"], cwd=parallel, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            for _ in range(2)]
for child in children:
    output, error = child.communicate()
    assert child.returncode == 0 and not output, (output, error)
run("check", "--offline", "--locked", cwd=parallel)
assert not list(parallel.glob(".ailang-lock-*"))

fresh_plan, _, _, selected = lock_plan("--manifest-path", manifest)
assert fresh_plan != plan
assert next(binding for binding in selected if binding["alias"] == b"stable")["version"] == b"1.11.0"
assert lock_plan("--manifest-path", manifest, *pin_options)[0] == plan
assert lock_plan("--workspace", "--manifest-path", work / "ailang.toml", *pin_options)[0] == workspace_plan
program = work / "pinned"
compile("--package", "--manifest-path", manifest, "-o", program, *pin_options)
assert subprocess.check_output([program]) == b"versions ok\n"
assert run("run", "--pin-file", "../pins", "--require-pins", "--target-dir", "pinned target").stdout == "versions ok\n"
assert run("run", "-p", "version-app", *pin_options, cwd=work).stdout == "versions ok\n"

def reject_pins(code):
    report = compile("--lock-plan", "--diagnostics=json", "--manifest-path", manifest, *pin_options, status=2)
    assert not report.stdout
    assert json.loads(report.stderr)["code"] == code, report.stderr

saved = pins.read_bytes()
pins.write_bytes(b"AILANG-PINS-1\0")
reject_pins("PKG040")
pins.write_bytes(saved[:-1])
reject_pins("PKG039")
pins.write_bytes(saved + b"\0".join(saved.split(b"\0")[1:6]) + b"\0")
reject_pins("PKG039")
pins.write_bytes(saved)
release_path = catalog / "series/1.10.0"
withdrawn = catalog / "series/withdrawn"
release_path.rename(withdrawn)
reject_pins("PKG041")
withdrawn.rename(release_path)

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
packet_lock = (packet / "ailang.lock").read_bytes()

_, _, _, packet_bindings = lock_plan("--manifest-path", packet / "ailang.toml")
packet_pins = work / "actual" / "pins"
write_pins(packet_pins, packet_bindings)
for name in ("rule-text", "packet-compile"):
    package(real_catalog / name / "0.1.1", name, "0.1.1", "export function newerRelease() {}")
packet_options = ("--pin-file", "../pins", "--require-pins", "--target-dir", "fresh pinned target")
assert "PASS predicates.ail" in run("test", *packet_options, cwd=packet).stderr
replay = run("run", *packet_options, "--", "late-packet.trace", "position.ail", "position-regression.ail", cwd=packet)
assert replay.stdout == report.stdout
offline = subprocess.run(["unshare", "--user", "--map-root-user", "--net", cli, "run", "--offline", "--locked",
                          "--target-dir", "offline target", "--", "late-packet.trace", "position.ail",
                          "position-regression.ail"], cwd=packet, capture_output=True, text=True)
assert offline.returncode == 0 and offline.stdout == report.stdout, offline
assert (packet / "ailang.lock").read_bytes() == packet_lock

print("Catalog versions, lock portability, SHA-256 validation and offline Packet replay verified.")
PY
