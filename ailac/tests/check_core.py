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
LOWERED_VALUES = {
    **VALID_WORDS,
    "immediate": -4294967296,
    "signed-immediate": -(2**31),
    "and-mask": 2**32 - 1,
    "scope-depth": 3,
    "resource-kind": 5,
    "state-io": 108,
    "record-io": 107,
    "division-shift": 62,
    "result-tag": 1,
}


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


def flow_fixture(catalog, *instructions):
    opcodes = {row["name"]: int(row["opcode"]) for row in catalog}
    records = []
    for instruction in instructions:
        name, *operands = (instruction,) if isinstance(instruction, str) else instruction
        records.append(struct.pack("<IIII", opcodes[name], *operands, *([0] * (3 - len(operands)))))
    return HEADER + b"".join(records)


def check_flow(profile, work, compiler, catalog):
    verifier = work / "verify-handlers"
    flags = ("--release",) if profile == "release" else ()
    build = run(work / "seed", *flags, "--manifest-path", ROOT / "aila.toml",
                ROOT / "tests/verify_handlers.aila", "-o", verifier)
    assert build.returncode == 0, (build.args, build.stderr)

    fixture = work / "flow.alc"
    fixture.write_bytes(flow_fixture(
        catalog, ("try", 8), ("call", 10), ("apply", 12), ("spawn", 14), "endtry", "halt",
        ("jmp", 5), "fail", ("write", 0), "halt", ("lit", 0, 65), "ret", ("jz", 0, 13), "ret", ("throw", 0),
    ))
    output = run(compiler, "core", "graph", fixture)
    expected = (
        "block\t0\t1\tmay-raise\nedge\t0\t8\thandler-entry\nedge\t0\t1\tnext\n"
        "block\t1\t2\tmay-raise\nedge\t1\t10\tcall-shared\nedge\t1\t2\tresume\n"
        "block\t2\t3\tmay-raise\nedge\t2\t12\tcall-framed\nedge\t2\t3\tresume\n"
        "block\t3\t4\tmay-raise\nedge\t3\t14\tspawn\nedge\t3\t4\tnext\n"
        "block\t4\t5\tplain\nedge\t4\t5\tnext\nblock\t5\t6\tplain\n"
        "block\t6\t7\tplain\nedge\t6\t5\tjump\nblock\t7\t8\tmay-raise\n"
        "block\t8\t9\tmay-raise\nedge\t8\t9\tnext\nblock\t9\t10\tplain\n"
        "block\t10\t12\tplain\nblock\t12\t13\tplain\nedge\t12\t13\tbranch\nedge\t12\t13\tnext\n"
        "block\t13\t14\tplain\nblock\t14\t15\tmay-raise\n"
    ).encode()
    expect(output, 0, stdout=expected)
    expect(run(verifier, fixture), 0)

    fixture.write_bytes(flow_fixture(
        catalog, ("try", 10), ("try", 6), ("apply", 12), "endtry", ("jmp", 8), "fail",
        ("throw", 0), "halt", "endtry", "halt", ("write", 0), "halt", ("lit", 0, 65), ("throw", 0),
    ))
    expect(run(verifier, fixture), 0)
    fixture.write_bytes(flow_fixture(catalog, ("jmp", 0)))
    expect(run(verifier, fixture), 0)

    failures = (
        (("endtry", "halt"), (), b"0: endtry has no local handler"),
        ((("try", 4), "ret", "endtry", "halt", "halt"), (), b"1: return leaves a local handler active"),
        ((("jz", 0, 4), ("try", 5), ("jmp", 4), "endtry", "halt", "halt"),
         (), b"2: control paths disagree on active handlers"),
        ((("jz", 0, 3), ("try", 7), ("jmp", 5), ("try", 7), ("jmp", 5), "endtry", "halt", "halt"),
         (), b"2: control paths disagree on active handlers"),
        ((("try", 0),), (), b"0: fallthrough leaves a local handler active"),
        (("halt",), ("3",), b"3: entry outside the block layout"),
        (("halt", ("lit", 0, 1), ("lit", 1, 2), "endtry", "halt"), ("2",), b"3: endtry has no local handler"),
    )
    for instructions, entries, message in failures:
        data = flow_fixture(catalog, *instructions)
        fixture.write_bytes(data)
        expect(run(compiler, "core", "roundtrip", fixture), 0, stdout=data)
        expect(run(verifier, fixture, *entries), 2, b"Core flow instruction " + message)
    print(f"{profile}: block graph and {len(failures)} lowered handler rejections PASS", flush=True)


def lower_arguments(opcodes, *instructions):
    arguments = []
    for instruction in instructions:
        name, *operands = (instruction,) if isinstance(instruction, str) else instruction
        arguments.extend(str(value) for value in (opcodes[name], *operands, *([0] * (3 - len(operands)))))
    return arguments


def check_lowered(profile, work, catalog):
    verifier = work / "verify-lowered"
    flags = ("--release",) if profile == "release" else ()
    build = run(work / "seed", *flags, "--manifest-path", ROOT / "aila.toml",
                ROOT / "tests/verify_lowered.aila", "-o", verifier)
    assert build.returncode == 0, (build.args, build.stderr)

    opcodes = {row["name"]: int(row["opcode"]) for row in catalog}
    rows = [(row["name"], *[LOWERED_VALUES[row[f"lowered-{field}"]] for field in FIELDS]) for row in catalog]
    expect(run(verifier, *lower_arguments(opcodes, "halt", *rows)), 0, stdout=b"attach\ncleanup\ndetach\n")
    signed_operand = ("add_immediate", 0, 1, -(2**31))
    expect(run(verifier, *lower_arguments(opcodes, "halt", signed_operand, *(["halt"] * 2048))), 0)
    expect(run(verifier, *lower_arguments(
        opcodes, ("try", 7, 2), ("track_resource", 5, 2, 3), ("resource_call", 9),
        ("release_resource", 5, 2), ("release_scope", 2), "endtry", "halt", ("release_scope", 2), "halt", "ret",
    )), 0, stdout=b"attach\ndetach\ncleanup\ncleanup\n")

    failures = (
        (("track_resource", 0, 0, 0), b"invalid ownership metadata"),
        (("track_resource", 0, 6, 0), b"invalid ownership metadata"),
        (("track_resource", 0, 1, -1), b"invalid ownership metadata"),
        (("release_scope", -1), b"invalid ownership metadata"),
        (("release_resource", 0, -1), b"invalid ownership metadata"),
        (("try", 0, -1), b"invalid ownership metadata"),
        (("track_resource", -1, 1, 0), b"invalid operands"),
        (("release_resource", 64, 1), b"invalid operands"),
        (("release_scope", 0, 1), b"invalid operands"),
        (("add_immediate", 0, 1, 2**31), b"invalid operands"),
        (("and_immediate", 0, 1, 2**32), b"invalid operands"),
        (("div_power2", 0, 1, 0), b"invalid operands"),
        (("rem_power2", 0, 1, 63), b"invalid operands"),
        (("return_result", 2), b"invalid operands"),
        (("ioargs", 0, 1, 107), b"invalid operands"),
        (("recordio", 0, 1, 108), b"invalid operands"),
        (("resource_call", 2), b"target outside the instruction stream"),
    )
    for instruction, issue in failures:
        expect(run(verifier, *lower_arguments(opcodes, "halt", instruction)), 2, b"lowered Core instruction 1: " + issue)
    expect(run(verifier, "41", "0", "0", "0"), 2, b"lowered Core instruction 0: unknown opcode")
    print(f"{profile}: {len(catalog)} lowered opcodes and {len(failures) + 1} lowered rejections PASS", flush=True)


def check_storage(profile, work):
    image = work / "core-storage"
    flags = ("--release",) if profile == "release" else ()
    build = run(work / "seed", *flags, "--manifest-path", ROOT / "aila.toml",
                ROOT / "tests/core_storage.aila", "-o", image)
    assert build.returncode == 0, (build.args, build.stderr)
    expect(run(image), 0)
    print(f"{profile}: four Core storage segments and exhaustion PASS", flush=True)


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
    expect(run(compiler, "core", "check", reference, "extra"), 2, b"usage: ailac core check|roundtrip|graph FILE.alc")

    instructions = []
    rejected = 0
    serialized = 0
    for row in catalog:
        opcode = int(row["opcode"])
        roles = [row[field] for field in FIELDS]
        if not any(roles):
            fixture.write_bytes(HEADER + struct.pack("<IIII", opcode, 0, 0, 0))
            expect(run(compiler, "core", "check", fixture), 2, b"AILCORE instruction 0: unknown or non-serialized opcode")
            continue
        serialized += 1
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
    records = instructions * 27
    corpus = HEADER + b"".join(records)
    fixture.write_bytes(corpus)
    expect(run(compiler, "core", "roundtrip", fixture), 0, stdout=corpus)

    forward_jump = flow_fixture(catalog, ("jmp", 2048), *(["halt"] * 2048), ("lit", 63, 2**32 - 1), "halt")
    fixture.write_bytes(forward_jump)
    expect(run(compiler, "core", "roundtrip", fixture), 0, stdout=forward_jump)
    fixture.write_bytes(corpus + struct.pack("<IIII", 11, len(records) + 1, 0, 0))
    diagnostic = f"AILCORE instruction {len(records)}: target outside the instruction stream".encode()
    expect(run(compiler, "core", "roundtrip", fixture), 2, diagnostic)

    snapshot = REFERENCE / "tech_doc/compiler-robustness/v0.1.0.json"
    historical = bytes.fromhex(json.loads(snapshot.read_text())["core/wire-v1"])
    fixture.write_bytes(historical)
    expect(run(compiler, "core", "roundtrip", fixture), 0, stdout=historical)
    print(f"{profile}: {serialized} wire opcodes, {rejected} operand rejections and byte-identical roundtrips PASS", flush=True)
    check_flow(profile, work, compiler, catalog)
    check_lowered(profile, work, catalog)
    check_storage(profile, work)


if __name__ == "__main__":
    with (ROOT / "spec/core.tsv").open(newline="") as source:
        catalog = list(csv.DictReader(source, delimiter="\t"))
    with TemporaryDirectory(prefix="ailac-core-check-") as directory:
        work = Path(directory)
        reference = reference_program(work)
        for profile in ("debug", "release"):
            check_profile(profile, work, reference, catalog)
