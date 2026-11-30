"""Exercise the new Core checker with reference output and damaged input."""

import os
import shutil
import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
REFERENCE = Path(os.environ.get("AILA_REFERENCE_ROOT", ROOT.parent)).resolve()


def run(*arguments, **kwargs):
    return subprocess.run(arguments, cwd=ROOT, capture_output=True, timeout=90, **kwargs)


def expect(result, status, message=b""):
    assert result.returncode == status, (result.args, result.returncode, result.stderr)
    assert not result.stdout, (result.args, result.stdout)
    if message:
        assert result.stderr.splitlines()[:1] == [message], (result.args, result.stderr)
    else:
        assert not result.stderr, (result.args, result.stderr)


def reference_program(work):
    seed = work / "seed"
    shutil.copy2(REFERENCE / "bootstrap/seed/ailac-linux-x86_64", seed)
    (work / "stdlib").symlink_to(REFERENCE / "stdlib", target_is_directory=True)
    assembler = work / "core-assembler"
    manifest = REFERENCE / "tools/core-assembler/aila.toml"
    build = run(seed, "--package", "--manifest-path", manifest, "-o", assembler)
    assert build.returncode == 0, (build.args, build.stderr)
    bytecode = work / "program.alc"
    result = run(assembler, input=b"lit 63 4294967295\nlit 0 65\nwrite 0\nhalt\n")
    assert result.returncode == 0, (result.args, result.stderr)
    bytecode.write_bytes(result.stdout)
    return bytecode


def check_profile(profile, work, reference):
    build = run("sh", ROOT / "bootstrap/build.sh", profile)
    assert build.returncode == 0, (build.args, build.stderr)
    compiler = ROOT / "target" / profile / "ailac"
    expect(run(compiler, "core", "check", reference), 0)
    data = reference.read_bytes()
    header = data[:8]
    fixture = work / "invalid.alc"
    cases = (
        (b"", b"AILCORE: truncated header"),
        (b"BADCORE" + data[7:], b"AILCORE: invalid signature"),
        (data[:7] + b"\x02" + data[8:], b"AILCORE: unsupported version"),
        (data[:-1], b"AILCORE instruction 3: truncated instruction"),
        (header + struct.pack("<IIII", 2, 64, 65, 0), b"AILCORE instruction 0: invalid operands"),
        (data + struct.pack("<IIII", 16, 0, 1, 0), b"AILCORE instruction 4: invalid operands"),
        (header + struct.pack("<IIII", 3, 0, 1, 0), b"AILCORE instruction 0: opcode outside the implemented subset"),
    )
    for contents, message in cases:
        fixture.write_bytes(contents)
        expect(run(compiler, "core", "check", fixture), 2, message)
    expect(run(compiler, "core", "check", work / "absent.alc"), 2, b"ailac: cannot read the AILCORE input")
    expect(run(compiler, "core", "check", reference, "extra"), 2, b"usage: ailac core check FILE.alc")
    print(f"{profile}: reference AILCORE and {len(cases) + 2} negative checks PASS", flush=True)


if __name__ == "__main__":
    with TemporaryDirectory(prefix="ailac-core-check-") as directory:
        work = Path(directory)
        reference = reference_program(work)
        for profile in ("debug", "release"):
            check_profile(profile, work, reference)
