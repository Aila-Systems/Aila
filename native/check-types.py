"""Exercise integer widths, generic values and collections through native code."""

import os
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
COMPILER = Path(os.environ.get("AILANGC", ROOT / "target/native/ailangc")).resolve(strict=True)
SAMPLES = {
    "unsigned": b"unsigned ok\n",
    "signed-widths": b"signed widths ok\n",
    "type-collections": b"collections ok\n",
}


def invoke(*args, status=0):
    result = run(args, capture_output=True, timeout=45)
    assert result.returncode == status, (args, result)
    return result


def check_backend(work, target, runner, profile=()):
    for sample, expected in SAMPLES.items():
        suffix = ".exe" if "windows" in target else ""
        binary = work / (sample + "-" + target + suffix)
        source = ROOT / "tests/native" / (sample + ".ail")
        invoke(COMPILER, "--safe", *profile, "--target", target, source, "-o", binary)
        if runner:
            command = [binary] if runner is True else [runner, binary]
            assert invoke(*command).stdout == expected
    print(f"{target} {' '.join(profile)} {'RUN PASS' if runner else 'BUILT (no runner)'}")


def check_diagnostics(work):
    for case, (source, diagnostic) in {
        "positive-i8": ("const x = 128i8;", b"INT001"),
        "negative-i8": ("const x = -129i8;", b"invalid token"),
        "positive-i64": ("const x = 9223372036854775808i64;", b"INT001"),
        "mixed-integers": ("const x = 1i8 + 1i16;", b"TYPE001"),
        "float-key": ("const a = new HashMap<f64, i64>(3);", b"GEN004"),
        "owned-element": (
            'import { String } from "std/string"; const a = new List<String>(3);',
            b"GEN001",
        ),
        "missing-arm": ("const v = Option<i64>.None; match v { Some(n) {} }", b"ENUM003"),
        "wrong-payload": ("const v = Option<u64>.Some(1);", b"TYPE001"),
        "read-only": (
            "function add(view values: List<i64>) { (use values).append(1); }",
            b"OOP013",
        ),
    }.items():
        path = work / (case + ".ail")
        path.write_text(source + "\n")
        result = invoke(COMPILER, "--safe", "--check", path, status=2)
        assert diagnostic in result.stderr, (case, result)
    print("Integer range, exact types, match exhaustiveness, keys and ownership diagnosed")


with TemporaryDirectory(prefix="ailang-types-") as directory:
    work = Path(directory)
    check_backend(work, "x86_64-unknown-linux-gnu", True)
    check_backend(work, "x86_64-unknown-linux-gnu", True, ("--release",))
    check_backend(work, "aarch64-unknown-linux-gnu", os.environ.get("AILANG_AARCH64_RUNNER"))
    check_backend(work, "riscv64-unknown-linux-gnu", os.environ.get("AILANG_RISCV64_RUNNER"))
    check_backend(work, "x86_64-pc-windows-msvc", os.environ.get("AILANG_WINDOWS_RUNNER"))
    for sample in SAMPLES:
        invoke(COMPILER, "--safe", "--target", "aarch64-apple-darwin", "--emit-object",
               ROOT / "tests/native" / (sample + ".ail"), "-o", work / (sample + ".o"))
    print("aarch64-apple-darwin OBJECT BUILT")
    check_diagnostics(work)
