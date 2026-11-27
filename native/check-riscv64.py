"""Verify Linux RISC-V ELF generation and execution with an optional runner."""

import json
import os
import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from linux_files import check_linux_files, check_linux_ownership
from linux_process import check_linux_process

compiler = os.environ.get("AILANGC", "target/native/ailangc")
runner = os.environ.get("AILANG_RISCV64_RUNNER")
if runner and "/" in runner:
    runner = os.path.abspath(runner)
target = "riscv64-unknown-linux-gnu"
cli = Path(__file__).resolve().with_name("ailang")


def invoke(*argv, stdin=b"", status=0, cwd=None):
    result = subprocess.run(argv, input=stdin, capture_output=True, timeout=45, cwd=cwd)
    assert result.returncode == status, (argv, result)
    return result


def verify_elf(image):
    elf = image.read_bytes()
    assert elf[:7] == b"\x7fELF\x02\x01\x01"
    assert struct.unpack_from("<HH", elf, 16) == (2, 243)
    assert struct.unpack_from("<I", elf, 48) == (4,)  # double-float ABI
    assert struct.unpack_from("<H", elf, 56) == (3,)
    entry = struct.unpack_from("<Q", elf, 24)[0]
    text = struct.unpack_from("<IIQQQQQQ", elf, 64)
    data = struct.unpack_from("<IIQQQQQQ", elf, 120)
    stack = struct.unpack_from("<II", elf, 176)
    assert text[:2] == (1, 5) and data[:2] == (1, 6)
    assert text[3] <= entry < text[3] + text[6]
    assert text[3] + text[6] <= data[3] and data[5] == 0 < data[6]
    assert text[7] == data[7] == 4096
    assert text[2] % text[7] == text[3] % text[7]
    assert data[2] % data[7] == data[3] % data[7]
    assert stack == (0x6474E551, 6)  # GNU_STACK, writable, non-executable
    return elf


with TemporaryDirectory(prefix="ailang-riscv64-") as directory:
    root = Path(directory)
    source = root / "binary.ail"
    source.write_text("""\
function fib(n) {
    if (n < 2) { return n; }
    return fib(n - 1) + fib(n - 2);
}
const minimum = 2147483648 * 65536 * 65536;
if (fib(10) !== 55 || minimum >= 0 || minimum - 1 <= 0) { fail(); }
if (4294967295 + 1 !== 65536 * 65536) { fail(); }
if (-65537 / 65536 !== -1 || -65537 % 65536 !== -1) { fail(); }
const length = argument(1, 100);
if (length !== 5 || argument(2, 200) !== -1 || memory[105] !== 0) { fail(); }
let index = 0;
while (index < length) { write(memory[100 + index]); index = index + 1; }
let byte = read();
while (byte >= 0) {
    memory[1048575] = byte;
    write(memory[1048575]);
    byte = read();
}
writeError("ok\\n");
""")
    payload = bytes(range(256)) * 1025
    argument = "я rv"
    image = root / "program"
    for profile in ("debug", "release"):
        flags = ("--release",) if profile == "release" else ()
        invoke(compiler, source, "-o", image, "--target", target, *flags)
        verify_elf(image)
        if runner:
            result = invoke(runner, image, argument, stdin=payload)
            assert result.stdout == argument.encode() + payload and result.stderr == b"ok\n", result
        print(f"{target} {profile} BUILT {'RUN PASS' if runner else 'RUN BLOCKED (no runner)'}")

    original = image.read_bytes()
    source.write_text("function worker() { return 42; }\nconst task = spawn worker();\n")
    rejected = invoke(compiler, source, "-o", image, "--target", target, "--diagnostics=json", status=2)
    assert not rejected.stdout and json.loads(rejected.stderr)["code"] == "TARGET006", rejected
    assert image.read_bytes() == original

    for program, reason in (
        ('write("discarded"); fail();', "program rejected its input (fail)"),
        ('let divisor = read(); write(1 / divisor);', "division by zero or overflow"),
        ('write((2147483648 * 65536 * 65536) % -1);', "remainder by zero or overflow"),
        ('write(memory[-1]);', "memory address out of range"),
        ('write(256);', "write expects a byte in 0..256"),
    ):
        source.write_text(program + "\n")
        invoke(compiler, source, "-o", image, "--target", target)
        if runner:
            failed = invoke(runner, image, stdin=b"\0", status=2)
            assert not failed.stdout and failed.stderr == reason.encode() + b"\n", failed

    source.write_text("""\
record Cell { value: i64 }
function inner() { throw -65537; }
function outer(value) {
    try { inner(); } catch (reason) {
        if (reason !== -65537) { fail(); }
        return value;
    }
    return 0;
}
if (outer(42) !== 42) { fail(); }
const zero = read();
try {
    write(12 / zero);
    fail();
} catch (reason) {
    if (reason !== -1005) { fail(); }
}
const initial = Cell { value: 42 };
let index = 0;
while (index < 1024) {
    const other = Cell { value: index };
    if ((initial === other) !== (index === 42)) { fail(); }
    index = index + 1;
}
if (initial.value !== 42 || linuxIo(7, -1, 0, 0) !== -9
    || linuxIo(8, -1, 0, 0) !== -9 || linuxIo(52, 0, 0, 0) <= 0
    || linuxIo(17, 0, 0, 0) !== -38) { fail(); }
throw 2147483648 * 65536 * 65536;
""")
    invoke(compiler, source, "-o", image, "--target", target)
    if runner:
        failed = invoke(runner, image, stdin=b"\0", status=2)
        assert not failed.stdout and failed.stderr == b"uncaught exception: -9223372036854775808\n", failed

    source.write_text("""\
import { appendBytes, bufferLength, freeze } from "std/bytes";
function pass(take buffer: Buffer<Byte>) -> Buffer<Byte> { return give buffer; }
function interrupt(take buffer: Buffer<Byte>) { throw -77; }
const initial = Buffer.bytes(3);
appendBytes(use initial, Bytes("AB"));
const moved = pass(give initial);
try { appendBytes(use moved, Bytes("CD")); fail(); }
catch (reason) { if (reason !== -2101 || bufferLength(use moved) !== 2) { fail(); } }
appendBytes(use moved, Bytes("C"));
if (freeze(give moved) !== Bytes("ABC")) { fail(); }
const discarded = Buffer.bytes(8);
try { interrupt(give discarded); }
catch (reason) { if (reason !== -77) { fail(); } }
write("ownership ok\\n");
""")
    for profile in ("debug", "release"):
        flags = ("--release",) if profile == "release" else ()
        invoke(compiler, source, "-o", image, "--target", target, *flags)
        if runner:
            completed = invoke(runner, image)
            assert completed.stdout == b"ownership ok\n" and not completed.stderr, completed
        print(f"{target} {profile} ownership BUILT {'RUN PASS' if runner else 'RUN BLOCKED (no runner)'}")

    check_linux_files(invoke, compiler, runner, target, root, source, image)

    check_linux_ownership(invoke, compiler, runner, target, root, source, image,
                          cli.parent.parent / "tests/native")

    check_linux_process(invoke, compiler, runner, target, root, source, image)

    bytecode = root / "echo.alc"
    invoke(cli, "core", "compile", cli.parent.parent / "examples/core/echo.ail", bytecode)
    invoke(cli, "core", "link", bytecode, image, "--target", target)
    verify_elf(image)
    if runner:
        result = invoke(runner, image, stdin=bytes(range(256)))
        assert result.stdout == bytes(range(256)) and not result.stderr, result
