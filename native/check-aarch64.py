"""Verify AArch64 generation and, when configured, execution in Linux user mode."""

import json
import os
import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from linux_files import check_linux_files

compiler = os.environ.get("AILANGC", "target/native/ailangc")
runner = os.environ.get("AILANG_AARCH64_RUNNER")
if runner and "/" in runner:
    runner = os.path.abspath(runner)
target = "aarch64-unknown-linux-gnu"


def invoke(*argv, stdin=b"", status=0, cwd=None):
    result = subprocess.run(argv, input=stdin, capture_output=True, timeout=45, cwd=cwd)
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
if (linuxIo(52, 0, 0, 0) < 1 || linuxIo(22, 0, 0, 0) !== -38) { fail(); }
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
    rejected = invoke(cli, "core", "link", bytecode, image, "--target", "aarch64-apple-darwin", status=2)
    assert b"TARGET002" in rejected.stderr and image.read_bytes() == elf

    check_linux_files(invoke, compiler, runner, target, root, source, image)

    ownership = cli.parent.parent / "tests/native"
    (root / "packet.bin").write_bytes(b"007:042:120:055\n\0")
    (root / "empty.bin").touch()
    source.write_text("""\
import { close, openAppend, openCreate, writeBytes } from "std/bytes";
const first = openCreate(Bytes("двоичная запись"));
const original = Bytes("A\\0");
if (writeBytes(use first, original, 0, 2) !== 2 || close(give first) !== 0) { fail(); }
const second = openAppend(Bytes("двоичная запись"));
const appended = Bytes("B");
if (writeBytes(use second, appended, 0, 1) !== 1 || close(give second) !== 0) { fail(); }
""")
    for profile in ("debug", "release"):
        flags = ("--release",) if profile == "release" else ()
        for fixture, expected in (
            (ownership / "owned-bytes.ail", b"bounded packet ok\n"),
            (ownership / "ownership.ail", b"ownership flow ok\n"),
            (source, b""),
        ):
            invoke(compiler, fixture, "-o", image, "--target", target, *flags)
            if runner:
                completed = invoke(runner, image, cwd=root)
                assert completed.stdout == expected and not completed.stderr, completed
        if runner:
            written = root / "двоичная запись"
            assert written.read_bytes() == b"A\0B"
            written.unlink()
        print(f"{target} {profile} ownership BUILT {'RUN PASS' if runner else 'RUN BLOCKED (no runner)'}")

    source.write_text("""\
import { byteAt, byteLength, bytesFromCells } from "std/bytes";
import { processAddArgument, processCapture, processExitStatus, processInit,
    processSpawnGroup, processStopGroup, processWait, processWaitFor } from "std/process";

const command = 10000;
function add(context, text: Bytes) {
    let index = 0;
    while (index < byteLength(text)) {
        memory[60000 + index] = byteAt(text, index);
        index = index + 1;
    }
    if (processAddArgument(context, 60000, index) !== 0) { fail(); }
}

if (processInit(command) !== 0) { fail(); }
add(command, Bytes("/bin/sh"));
add(command, Bytes("-c"));
add(command, Bytes("printf '%s' \\"$1\\"; exit 7"));
add(command, Bytes("sh"));
add(command, Bytes("раз два"));
const output = 70000;
const count = processCapture(command, output, 4096);
if (count !== 13 || processExitStatus(command) !== 7
    || bytesFromCells(output, count) !== Bytes("раз два")) { fail(); }

if (processInit(command) !== 0) { fail(); }
add(command, Bytes("/bin/sh"));
add(command, Bytes("-c"));
add(command, Bytes("exec /usr/bin/sleep 60"));
const child = processSpawnGroup(command, -1);
if (child <= 0) { fail(); }
const waiting = processWaitFor(child, 10);
const stopped = processStopGroup(child);
const ended = processWait(child);
if (waiting !== -110 || stopped < 0 || ended !== 137) { fail(); }
""")
    for profile in ("debug", "release"):
        flags = ("--release",) if profile == "release" else ()
        invoke(compiler, source, "-o", image, "--target", target, *flags)
        if runner:
            completed = invoke(runner, image)
            assert not completed.stdout and not completed.stderr, completed
        print(f"{target} {profile} process API BUILT {'RUN PASS' if runner else 'RUN BLOCKED (no runner)'}")
