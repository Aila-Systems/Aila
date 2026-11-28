"""Exercise typed IEEE 754 values through the native compiler and backends."""

import ctypes
import os
from pathlib import Path
from random import Random
import struct
from subprocess import run
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
COMPILER = Path(os.environ.get("AILANGC", ROOT / "target/native/ailangc")).resolve(strict=True)
SAMPLE = ROOT / "tests/native/floats.ail"


def invoke(*args, status=0):
    result = run(args, capture_output=True, timeout=45)
    assert result.returncode == status, (args, result)
    return result


def check_backend(work, target, runner):
    suffix = ".exe" if "windows" in target else ""
    binary = work / (target + suffix)
    invoke(COMPILER, "--safe", "--target", target, SAMPLE, "-o", binary)
    if runner:
        command = [binary] if runner is True else [runner, binary]
        assert invoke(*command).stdout == b"float ok\n"
    print(f"{target}: {'RUN PASS' if runner else 'BUILT (no runner)'}")


def as_integer_literal(bits):
    hi, lo = divmod(bits, 1 << 32)
    return f"({hi} * (0xffffffff + 1) + {lo})"


def check_literal_rounding(work):
    c = ctypes.CDLL(None)
    c.strtof.argtypes = [ctypes.c_char_p, ctypes.c_void_p]
    c.strtof.restype = ctypes.c_float
    rng = Random(745)
    source = ["function check(expected: i64, actual: i64) { if (expected !== actual) { fail(); } }"]
    for _ in range(96):
        length = rng.randint(1, 70)
        digits = str(rng.randrange(1, 10)) + "".join(str(rng.randrange(10)) for _ in range(length - 1))
        exponent = rng.randint(-360, 330) - length
        token = f"{digits}e{exponent}"
        oracle32 = struct.unpack("<I", struct.pack("<f", c.strtof(token.encode("ascii"), None)))[0]
        oracle64 = struct.unpack("<Q", struct.pack("<d", float(token)))[0]
        source.append(f"check({oracle32}, f32Bits({token}f32));")
        source.append(f"check({as_integer_literal(oracle64)}, f64Bits({token}));")
    path = work / "literal-rounding.ail"
    path.write_text("\n".join(source) + "\n")
    binary = work / "literal-rounding"
    invoke(COMPILER, "--safe", path, "-o", binary)
    invoke(binary)
    print("192 decimal literals agree bit-for-bit with independent conversions")


def check_diagnostics(work):
    for name, (source, diagnostic) in {
        "width": ("const a = 1.0f32 + 1.0;", b"TYPE001"),
        "integer": ("const a = 1.0 + 1;", b"TYPE001"),
        "truth": ("if (1.0f32) { fail(); }", b"TYPE001"),
        "bits": ("const a = 1.0 as i64;", b"TYPE002"),
        "exponent": ("const a = 1.0e+;", b"invalid token"),
        "rem": ("const a = 1.0 % 1.0;", b"FLOAT001"),
        "forward-rem": (
            "const a = later() % later(); function later() -> f64 { return 1.0; }",
            b"FLOAT001",
        ),
    }.items():
        path = work / (name + ".ail")
        path.write_text(source + "\n")
        result = invoke(COMPILER, "--safe", "--check", path, status=2)
        assert diagnostic in result.stderr, (name, result)
    print("Mixed widths, integer operations, condition, bit cast and malformed literals diagnosed")


with TemporaryDirectory(prefix="ailang-floats-") as directory:
    work = Path(directory)
    check_backend(work, "native", True)
    check_backend(work, "aarch64-unknown-linux-gnu", os.environ.get("AILANG_AARCH64_RUNNER"))
    check_backend(work, "riscv64-unknown-linux-gnu", os.environ.get("AILANG_RISCV64_RUNNER"))
    check_backend(work, "x86_64-pc-windows-msvc", os.environ.get("AILANG_WINDOWS_RUNNER"))
    invoke(COMPILER, "--safe", "--target", "aarch64-apple-darwin", "--emit-object",
           SAMPLE, "-o", work / "arm64.o")
    print("aarch64-apple-darwin: OBJECT BUILT")
    check_literal_rounding(work)
    check_diagnostics(work)
