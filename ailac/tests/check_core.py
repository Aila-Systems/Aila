"""Exercise the new Core checker with reference output and damaged input."""

import csv
import json
import os
import shutil
import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
REFERENCE = Path(os.environ.get("AILA_REFERENCE_ROOT", ROOT.parent)).resolve()
HEADER = b"AILCORE\x01"
FIELDS = ("first", "second", "third")
VALID_WORDS = {"unused": 0, "slot": 63, "word": 2**32 - 1, "target": 0, "unsigned-width": 64, "signed-width": 32}
INVALID_WORDS = {"unused": 1, "slot": 64, "target": 1, "unsigned-width": 128, "signed-width": 64}


def run(*arguments, **kwargs):
    return subprocess.run(arguments, cwd=ROOT, capture_output=True, timeout=90, **kwargs)


def expect(result, status, message=b"", stdout=b""):
    assert result.returncode == status, (result.args, result.returncode, result.stderr)
    assert result.stdout == stdout, (result.args, result.stdout)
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


def check_profile(profile, work, reference, catalog):
    build = run("sh", ROOT / "bootstrap/build.sh", profile)
    assert build.returncode == 0, (build.args, build.stderr)
    compiler = ROOT / "target" / profile / "ailac"
    expect(run(compiler, "core", "check", reference), 0)
    data = reference.read_bytes()
    expect(run(compiler, "core", "roundtrip", reference), 0, stdout=data)
    fixture = work / "invalid.alc"
    cases = (
        (b"", b"AILCORE: truncated header"),
        (HEADER, b"AILCORE: empty instruction stream"),
        (b"BADCORE" + data[7:], b"AILCORE: invalid signature"),
        (data[:7] + b"\x02" + data[8:], b"AILCORE: unsupported version"),
        (data[:-1], b"AILCORE instruction 3: truncated instruction"),
        (HEADER + struct.pack("<IIII", 2, 64, 65, 0), b"AILCORE instruction 0: invalid operands"),
        (data + struct.pack("<IIII", 16, 0, 1, 0), b"AILCORE instruction 4: invalid operands"),
        (HEADER + struct.pack("<IIII", 35, 0, 0, 0), b"AILCORE instruction 0: unknown or non-serialized opcode"),
        (HEADER + struct.pack("<IIII", 2**32 - 1, 0, 0, 0), b"AILCORE instruction 0: unknown or non-serialized opcode"),
        (HEADER + struct.pack("<IIII", 11, 1, 0, 0), b"AILCORE instruction 0: target outside the instruction stream"),
    )
    for contents, message in cases:
        fixture.write_bytes(contents)
        expect(run(compiler, "core", "check", fixture), 2, message)
        expect(run(compiler, "core", "roundtrip", fixture), 2, message)
    expect(run(compiler, "core", "check", work / "absent.alc"), 2, b"ailac: cannot read the AILCORE input")
    expect(run(compiler, "core", "check", reference, "extra"), 2, b"usage: ailac core check|roundtrip FILE.alc")

    instructions = []
    rejected = 0
    for row in catalog:
        opcode = int(row["opcode"])
        roles = [row[field] for field in FIELDS]
        words = [VALID_WORDS[role] for role in roles]
        instructions.append(struct.pack("<IIII", opcode, *words))
        for index, role in enumerate(roles):
            if role == "word":
                continue
            damaged = words.copy()
            damaged[index] = INVALID_WORDS[role]
            fixture.write_bytes(HEADER + struct.pack("<IIII", opcode, *damaged))
            reason = b"target outside the instruction stream" if role == "target" else b"invalid operands"
            expect(run(compiler, "core", "check", fixture), 2, b"AILCORE instruction 0: " + reason)
            rejected += 1
    corpus = HEADER + b"".join(instructions * 7)
    fixture.write_bytes(corpus)
    expect(run(compiler, "core", "roundtrip", fixture), 0, stdout=corpus)

    snapshot = REFERENCE / "tech_doc/compiler-robustness/v0.1.0.json"
    historical = bytes.fromhex(json.loads(snapshot.read_text())["core/wire-v1"])
    fixture.write_bytes(historical)
    expect(run(compiler, "core", "roundtrip", fixture), 0, stdout=historical)
    print(f"{profile}: {len(catalog)} opcodes, {rejected} operand rejections and byte-identical roundtrips PASS", flush=True)


if __name__ == "__main__":
    with (ROOT / "spec/ailcore.tsv").open(newline="") as source:
        catalog = list(csv.DictReader(source, delimiter="\t"))
    with TemporaryDirectory(prefix="ailac-core-check-") as directory:
        work = Path(directory)
        reference = reference_program(work)
        for profile in ("debug", "release"):
            check_profile(profile, work, reference, catalog)
