"""Verify the native Linux x86-64 self-hosting cycle with the pinned seed."""

import argparse
import filecmp
import hashlib
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]


def build_with(compiler, source, output, manifest, flags):
    subprocess.run([compiler, "source", "compile", source, output,
                    "--manifest-path", manifest, *flags], check=True)


def verify_project_scaffold(compiler, work, profile):
    builder = work / "rebuilt-builder"
    manifest = ROOT.parent / "tools/build/aila.toml"
    options = ["--release"] if profile == "release" else []
    subprocess.run([compiler, "--package", "--manifest-path", manifest, "-o", builder, *options], check=True)
    environment = {**os.environ, "AILAC": str(compiler), "AILABUILD": str(builder)}
    cli = ROOT.parent / "native/aila"
    subprocess.run([cli, "new", "scaffold"], env=environment, cwd=work, check=True)
    program = work / "scaffold-program"
    subprocess.run([compiler, "--package", "--manifest-path", work / "scaffold/aila.toml", "-o", program, *options], check=True)
    result = subprocess.run([program], capture_output=True, check=True)
    if result.stdout != b"Hello, Aila!\n" or result.stderr:
        raise RuntimeError(f"scaffolded program output differs: {result.stdout!r} {result.stderr!r}")
    return builder


def verify_independent_package(compiler, builder, work, profile):
    package = work / "independent"
    sources = package / "src"
    sources.mkdir(parents=True)
    manifest = package / "aila.toml"
    manifest.write_text('[package]\nname = "self-host-probe"\nversion = "1.0.0"\nmode = "safe"\n')
    (sources / "value.aila").write_text('export function message() -> Bytes { return Bytes("Aila эхо"); }\n')
    source = sources / "main.aila"
    source.write_text(r'''
import { message } from "./value.aila";
import { Arguments } from "std/cli";
import { utf8ErrorOffset } from "std/string";
const text = message();
if (utf8ErrorOffset(text) !== -1 || text !== Bytes("Aila эхо")) { fail(); }
const args = new Arguments();
const first = args.get(1);
const second = args.get(2);
if (!first.present() || first.bytes() !== Bytes("two words") || !second.present() || second.bytes() !== Bytes("")) { fail(); }
write("self-hosted\n");
''')
    (sources / "lib.aila").write_text('export { message } from "./value.aila";\n')
    tests = package / "tests"
    tests.mkdir()
    (tests / "smoke.aila").write_text('import { message } from "../src/lib.aila";\n'
                                    'if (message() !== Bytes("Aila эхо")) { fail(); }\n')

    environment = {**os.environ, "AILAC": str(compiler), "AILABUILD": str(builder)}
    cli = ROOT.parent / "native/aila"
    output = work / "output"
    target = "x86_64-unknown-linux-gnu"
    options = ["--manifest-path", manifest, "--target-dir", output, "--target", target]
    if profile == "release":
        options.append("--release")
    subprocess.run([cli, "check", *options], env=environment, cwd=package, check=True)
    subprocess.run([cli, "build", *options], env=environment, cwd=package, check=True)
    program = output / target / profile / "self-host-probe"
    inode = program.stat().st_ino
    result = subprocess.run([cli, "run", *options, "--", "two words", ""], env=environment, cwd=package,
                            capture_output=True, check=True)
    if result.stdout != b"self-hosted\n" or result.stderr:
        raise RuntimeError(f"independent package output differs: {result.stdout!r} {result.stderr!r}")
    if program.stat().st_ino != inode:
        raise RuntimeError("repeated package build replaced the executable")
    subprocess.run([cli, "test", *options], env=environment, cwd=package, check=True)
    original = source.read_bytes()
    try:
        source.write_text("const number: i8 = true;\n")
        diagnostic = subprocess.run([cli, "check", "--diagnostics=json", *options],
                                    env=environment, cwd=package, capture_output=True)
        if diagnostic.returncode != 2 or diagnostic.stdout or len(diagnostic.stderr.splitlines()) != 1:
            raise RuntimeError(f"unexpected aila check diagnostic output: {diagnostic!r}")
        report = json.loads(diagnostic.stderr)
        if report["code"] != "TYPE001" or Path(report["path"]) != source:
            raise RuntimeError(f"unexpected aila check diagnostic: {report!r}")
    finally:
        source.write_bytes(original)


def verify_workspace(compiler, builder, work, profile):
    manifest = work / "aila.toml"
    manifest.write_text('[workspace]\nmembers = ["scaffold", "independent"]\ntarget-dir = "shared output"\n')
    scaffold = work / "scaffold"
    package_manifest = scaffold / "aila.toml"
    sources = scaffold / "src"
    configuration = package_manifest.read_text()
    for name, value in (("left", 65), ("right", 66)):
        configuration += (f'\n[generate.{name}]\ntool = "src/{name}.aila"\n'
                          f'inputs = ["{name} value"]\noutput = "{name}.aila"\n')
        (scaffold / f"{name} value").write_text(str(value))
        (sources / f"{name}.aila").write_text(
            'if (argument(1, 1000) < 1) { fail(); }\n'
            'inputFrom(1000);\n'
            f'write("export function {name}() {{ return ");\n'
            'let value = read();\n'
            'while (value >= 0) { write(value); value = read(); }\n'
            'write("; }\\n");\n')
    package_manifest.write_text(configuration)
    (sources / "main.aila").write_text('import { left } from "generated/left.aila";\n'
                                      'import { right } from "generated/right.aila";\n'
                                      'write(left()); write(right());\n')

    environment = {**os.environ, "AILAC": str(compiler), "AILABUILD": str(builder)}
    cli = ROOT.parent / "native/aila"
    target = "x86_64-unknown-linux-gnu"
    options = ["--manifest-path", manifest, "--target", target]
    if profile == "release":
        options.append("--release")
    report = subprocess.run([cli, "tree", "--json", "--manifest-path", manifest], env=environment, cwd=work,
                            capture_output=True, check=True)
    graph = json.loads(report.stdout)
    if report.stderr or graph["roots"] != [1, 2] or [item["name"] for item in graph["packages"]] != ["scaffold", "self-host-probe"]:
        raise RuntimeError(f"workspace graph differs: {report.stdout!r} {report.stderr!r}")
    planned = subprocess.run([cli, "plan", "--workspace", *options], env=environment, cwd=work, capture_output=True, check=True)
    plans = [json.loads(line) for line in planned.stdout.splitlines()]
    output = work / "shared output"
    if (planned.stderr or [plan["manifest"] for plan in plans] != [str(package_manifest), str(work / "independent/aila.toml")]
            or any(plan["profile"] != profile or plan["target"] != target for plan in plans)
            or [step["kind"] for step in plans[0]["steps"]] != ["generator-build", "generator-run"] * 2 + ["compile", "publish"]
            or output.exists() or (work / "aila.lock").exists()):
        raise RuntimeError(f"workspace build plans differ: {planned.stdout!r} {planned.stderr!r}")
    subprocess.run([cli, "check", "-p", "scaffold", "--jobs", "2", *options], env=environment, cwd=work, check=True)
    subprocess.run([cli, "build", "--workspace", "--jobs", "2", *options], env=environment, cwd=work, check=True)
    program = output / "scaffold" / target / profile / "scaffold"
    if subprocess.check_output([program]) != b"AB" or not (output / "self-host-probe" / target / profile / "self-host-probe").is_file():
        raise RuntimeError("parallel workspace build did not publish both expected programs")
    subprocess.run([cli, "test", "--workspace", *options], env=environment, cwd=work, check=True)


def verify(profile):
    built = subprocess.check_output(["sh", ROOT / "bootstrap/build.sh", profile], text=True)
    initial = Path(built.strip())
    with TemporaryDirectory(prefix="self-host-", dir=initial.parent) as name:
        work = Path(name)
        (work / "stdlib").symlink_to(ROOT.parent / "stdlib", target_is_directory=True)
        manifest = ROOT / "aila.toml"
        source = ROOT / "src/main.aila"
        rebuilt = work / "rebuilt"
        repeated = work / "repeated"
        flags = ("--release",) if profile == "release" else ()
        build_with(initial, source, rebuilt, manifest, flags)
        build_with(rebuilt, source, repeated, manifest, flags)
        if not filecmp.cmp(rebuilt, repeated, shallow=False):
            raise RuntimeError("rebuilt and repeated compiler images differ")
        builder = verify_project_scaffold(repeated, work, profile)
        verify_independent_package(repeated, builder, work, profile)
        verify_workspace(repeated, builder, work, profile)
        with repeated.open("rb") as image:
            checksum = hashlib.file_digest(image, "sha256").hexdigest()
        print(f"{profile}: stage 2 and stage 3 match ({repeated.stat().st_size} bytes)")
        print(f"sha256 {checksum}")
        print("rebuilt builder creates a runnable project PASS")
        print("independent package PASS")
        print("workspace graph, plans, parallel builds and generated units PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("debug", "release"), nargs="?", default="debug")
    verify(parser.parse_args().profile)
