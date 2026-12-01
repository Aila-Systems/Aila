"""Verify the native Linux x86-64 self-hosting cycle with the pinned seed."""

import argparse
import filecmp
import hashlib
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]


def build_with(compiler, source, output, manifest):
    subprocess.run([compiler, "source", "compile", source, output,
                    "--manifest-path", manifest], check=True)


def verify_independent_package(compiler, work):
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
    program = work / "independent-program"
    build_with(compiler, source, program, manifest)
    result = subprocess.run([program], capture_output=True, check=True)
    if result.stdout != b"self-hosted\n" or result.stderr:
        raise RuntimeError(f"independent package output differs: {result.stdout!r} {result.stderr!r}")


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
        build_with(initial, source, rebuilt, manifest)
        build_with(rebuilt, source, repeated, manifest)
        if not filecmp.cmp(rebuilt, repeated, shallow=False):
            raise RuntimeError("rebuilt and repeated compiler images differ")
        verify_independent_package(repeated, work)
        with repeated.open("rb") as image:
            checksum = hashlib.file_digest(image, "sha256").hexdigest()
        print(f"{profile}: stage 2 and stage 3 match ({repeated.stat().st_size} bytes)")
        print(f"sha256 {checksum}")
        print("independent package PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("debug", "release"), nargs="?", default="debug")
    verify(parser.parse_args().profile)
