"""Check positioned reads through the public safe byte adapter on Linux."""

import os
from pathlib import Path
from shutil import copyfile
from subprocess import run
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
COMPILER = Path(os.environ.get("AILANGC", ROOT / "target/native/ailangc")).resolve(strict=True)


with TemporaryDirectory(prefix="ailang-file-ranges-") as directory:
    work = Path(directory)
    manifest = work / "ailang.toml"
    manifest.write_text('[package]\nname = "file-ranges"\nversion = "1.0.0"\n'
                        'mode = "safe"\ntrusted-adapters = ["std/bytes"]\n')
    (work / "src").mkdir()
    copyfile(ROOT / "tests/native/file-ranges.ail", work / "src/main.ail")
    fixture = work / "sparse.bin"
    with fixture.open("wb") as output:
        output.write(b"ab")
        output.seek((1 << 32) + 7)
        output.write(b"XYZ")

    for target, runner in (
        ("x86_64-unknown-linux-gnu", True),
        ("aarch64-unknown-linux-gnu", os.environ.get("AILANG_AARCH64_RUNNER")),
        ("riscv64-unknown-linux-gnu", os.environ.get("AILANG_RISCV64_RUNNER")),
    ):
        binary = work / target
        run([COMPILER, "--target", target, "--package", "--manifest-path", manifest, "-o", binary],
            check=True, timeout=45)
        if runner:
            command = [binary] if runner is True else [runner, binary]
            result = run(command, cwd=work, capture_output=True, check=True, timeout=30)
            assert result.stdout == b"positioned file reads ok\n", (target, result)
        print(f"{target} {'RUN PASS' if runner else 'BUILT (no runner)'}")
