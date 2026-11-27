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
    source.write_text('throw -42;\n')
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
