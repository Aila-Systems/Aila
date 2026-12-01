"""Verify the native Linux x86-64 self-hosting cycle with the pinned seed."""

import argparse
import filecmp
import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]


def build_with(compiler, source, output, manifest):
    subprocess.run([compiler, "source", "compile", source, output,
                    "--manifest-path", manifest], check=True)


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


def verify_independent_package(compiler, seed, work, profile):
    package = work / "independent"
    sources = package / "src"
    sources.mkdir(parents=True)
    manifest = package / "aila.toml"
    manifest.write_text('[package]\nname = "self-host-probe"\nversion = "1.0.0"\nmode = "safe"\n')
    (sources / "value.aila").write_text('export function message() -> Bytes { return Bytes("Aila эхо"); }\n')
    source = sources / "main.aila"
    source.write_text(r'''
import { message } from "./value.aila";
import { utf8ErrorOffset } from "std/string";
const text = message();
if (utf8ErrorOffset(text) !== -1 || text !== Bytes("Aila эхо")) { fail(); }
write("self-hosted\n");
''')
    (sources / "lib.aila").write_text('export { message } from "./value.aila";\n')
    tests = package / "tests"
    tests.mkdir()
    (tests / "smoke.aila").write_text('import { message } from "../src/lib.aila";\n'
                                    'if (message() !== Bytes("Aila эхо")) { fail(); }\n')

    builder = work / "aila-build"
    subprocess.run([seed, "--package", "--manifest-path", ROOT.parent / "tools/build/aila.toml", "-o", builder], check=True)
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
    result = subprocess.run([cli, "run", *options], env=environment, cwd=package, capture_output=True, check=True)
    if result.stdout != b"self-hosted\n" or result.stderr:
        raise RuntimeError(f"independent package output differs: {result.stdout!r} {result.stderr!r}")
    if program.stat().st_ino != inode:
        raise RuntimeError("repeated package build replaced the executable")
    subprocess.run([cli, "test", *options], env=environment, cwd=package, check=True)


def verify(profile):
    built = subprocess.check_output(["sh", ROOT / "bootstrap/build.sh", profile], text=True)
    initial = Path(built.strip())
    with TemporaryDirectory(prefix="self-host-", dir=initial.parent) as name:
        work = Path(name)
        (work / "stdlib").symlink_to(ROOT.parent / "stdlib", target_is_directory=True)
        bootstrap = os.environ.get("AILA_BOOTSTRAP")
        if bootstrap:
            seed = Path(bootstrap).resolve()
        else:
            reference = Path(os.environ.get("AILA_REFERENCE_ROOT") or ROOT.parent)
            seed = work / "seed"
            shutil.copy2(reference / "bootstrap/seed/ailac-linux-x86_64", seed)
        manifest = ROOT / "aila.toml"
        source = ROOT / "src/main.aila"
        rebuilt = work / "rebuilt"
        repeated = work / "repeated"
        build_with(initial, source, rebuilt, manifest)
        build_with(rebuilt, source, repeated, manifest)
        if not filecmp.cmp(rebuilt, repeated, shallow=False):
            raise RuntimeError("rebuilt and repeated compiler images differ")
        verify_project_scaffold(repeated, work, profile)
        verify_independent_package(repeated, seed, work, profile)
        with repeated.open("rb") as image:
            checksum = hashlib.file_digest(image, "sha256").hexdigest()
        print(f"{profile}: stage 2 and stage 3 match ({repeated.stat().st_size} bytes)")
        print(f"sha256 {checksum}")
        print("rebuilt builder creates a runnable project PASS")
        print("independent package PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("debug", "release"), nargs="?", default="debug")
    verify(parser.parse_args().profile)
