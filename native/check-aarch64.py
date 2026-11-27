"""Verify AArch64 generation and, when configured, execution in Linux user mode."""

import json
import os
import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

compiler = os.environ.get("AILANGC", "target/native/ailangc")
runner = os.environ.get("AILANG_AARCH64_RUNNER")
target = "aarch64-unknown-linux-gnu"


def invoke(*argv, stdin=b"", status=0):
    result = subprocess.run(argv, input=stdin, capture_output=True, timeout=45)
    assert result.returncode == status, (argv, result)
    return result


with TemporaryDirectory(prefix="ailang-aarch64-") as directory:
    root = Path(directory)
    source = root / "binary.ail"
    source.write_text("""\
function fib(n) {
    if (n < 2) { return n; }
    return fib(n - 1) + fib(n - 2);
}
const minimum = 2147483648 * 65536 * 65536;
if (fib(10) !== 55 || minimum >= 0 || minimum - 1 <= 0) { fail(); }
if (-65537 / 65536 !== -1 || -65537 % 65536 !== -1) { fail(); }
let byte = read();
while (byte >= 0) {
    memory[1048575] = byte;
    write(memory[1048575]);
    byte = read();
}
writeError("ok\\n");
""")
    payload = bytes(range(256)) * 1025
    image = root / "program"
    for profile in ("debug", "release"):
        flags = ("--release",) if profile == "release" else ()
        invoke(compiler, source, "-o", image, "--target", target, *flags)
        elf = image.read_bytes()
        assert elf[:7] == b"\x7fELF\x02\x01\x01"
        assert struct.unpack_from("<HH", elf, 16) == (2, 183)
        for offset, flags in ((64, 5), (120, 6)):
            kind, protection, file_offset, address, _, _, _, alignment = struct.unpack_from(
                "<IIQQQQQQ", elf, offset
            )
            assert (kind, protection, alignment) == (1, flags, 65536)
            assert file_offset % alignment == address % alignment
        if runner:
            executed = invoke(runner, image, stdin=payload)
            assert executed.stdout == payload and executed.stderr == b"ok\n", executed.stderr
        print(f"{target} {profile} BUILT {'RUN PASS' if runner else 'RUN BLOCKED (no runner)'}")

    original = image.read_bytes()
    source.write_text("function worker() { return 42; }\nconst task = spawn worker();\n")
    rejected = invoke(compiler, source, "-o", image, "--target", target, "--diagnostics=json", status=2)
    assert not rejected.stdout and json.loads(rejected.stderr)["code"] == "TARGET006", rejected
    assert image.read_bytes() == original

    for program, reason in (
        ('write("discarded"); fail();', "program rejected its input (fail)"),
        ('let divisor = read(); write(1 / divisor);', "division by zero or overflow"),
        ('write(memory[-1]);', "memory address out of range"),
    ):
        source.write_text(program + "\n")
        invoke(compiler, source, "-o", image, "--target", target)
        if runner:
            failed = invoke(runner, image, stdin=b"\0", status=2)
            assert not failed.stdout and failed.stderr == reason.encode() + b"\n", failed

    source.write_text("""\
function inner() { throw -65537; }
function outer(value) {
    try { inner(); } catch (reason) {
        if (reason !== -65537) { fail(); }
        return value;
    }
    return 0;
}
if (outer(42) !== 42) { fail(); }
let zero = read();
try {
    const quotient = 12 / zero;
    write(quotient);
    fail();
} catch (reason) {
    if (reason !== -1005) { fail(); }
}
if (linuxIo(7, -1, 0, 0) !== -9 || linuxIo(8, -1, 0, 0) !== -9) { fail(); }
if (linuxIo(52, 0, 0, 0) < 1 || linuxIo(1, 0, 0, 0) !== -38) { fail(); }
const minimum = 2147483648 * 65536 * 65536;
throw minimum;
""")
    invoke(compiler, source, "-o", image, "--target", target)
    if runner:
        failed = invoke(runner, image, stdin=b"\0", status=2)
        assert not failed.stdout and failed.stderr == b"uncaught exception: -9223372036854775808\n", failed

    # The standalone linker receives the same validated Core records.
    cli = Path(__file__).resolve().with_name("ailang")
    core_source = cli.parent.parent / "examples/core/echo.ail"
    bytecode = root / "echo.alc"
    invoke(cli, "core", "compile", core_source, bytecode)
    invoke(cli, "core", "link", bytecode, image, "--target", target)
    elf = image.read_bytes()
    assert struct.unpack_from("<HH", elf, 16) == (2, 183)
    if runner:
        executed = invoke(runner, image, stdin=bytes(range(256)))
        assert executed.stdout == bytes(range(256)) and not executed.stderr, executed
    rejected = invoke(cli, "core", "link", bytecode, image, "--target", "x86_64-pc-windows-msvc", status=2)
    assert b"TARGET002" in rejected.stderr and image.read_bytes() == elf

    source.write_text("""\
if (argument(1, 10000) <= 0 || argument(2, 15000) <= 0) { fail(); }
inputFrom(10000);
outputTo(15000);
let byte = read();
while (byte >= 0) { write(byte); byte = read(); }
if (argument(3, 20000) >= 0) { fail(); }
""")
    invoke(compiler, source, "-o", image, "--target", target)
    if runner:
        source_file = root / "вход binary"
        output_file = root / "выход binary"
        source_file.write_bytes(bytes(range(256)) * 32)
        completed = invoke(runner, image, source_file, output_file)
        assert not completed.stdout and not completed.stderr
        assert output_file.read_bytes() == source_file.read_bytes()
        source_file.write_bytes(b"changed")
        interrupted = invoke(runner, image, source_file, output_file, "reject", status=2)
        assert not interrupted.stdout and output_file.read_bytes() != b"changed"
        missing = invoke(runner, image, root / "missing", output_file, status=2)
        assert missing.stderr == b"cannot open file\n", missing
        assert output_file.read_bytes() == bytes(range(256)) * 32
