"""Exercise the new Core checker with reference output and damaged input."""

import argparse
import csv
import json
import os
import random
import shutil
import stat
import struct
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from check_asm import check_asm
from reference import SEED, copy_reference_seed, prepare_reference


ROOT = Path(__file__).resolve().parents[1]
X86_TARGET = "x86_64-unknown-linux-gnu"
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
    "argument-count": 1,
    "invoke-argument-count": 1,
    "task-signature": 0,
    "result-tag": 1,
    "record-layout": 1,
    "buffer-operation": 0,
    "file-operation": 0,
    "socket-operation": 0,
    "sequence-operation": 0,
    "table-operation": 0,
    "bytes-operation": 0,
    "command-operation": 0,
    "shared-cell-operation": 0,
    "state-read-operation": 0,
    "trace-input-operation": 0,
    "record-shape": 8,
    "slot-pair": 62,
}


def run(*arguments, timeout=90, **kwargs):
    kwargs.setdefault("cwd", ROOT)
    return subprocess.run(arguments, capture_output=True, timeout=timeout, **kwargs)


def expect(result, status, message=b"", stdout=b""):
    assert result.returncode == status, (result.args, result.returncode, result.stderr)
    assert result.stdout == stdout, (result.args, result.stdout)
    if message:
        assert result.stderr.splitlines()[:1] == [message], (result.args, result.stderr)
    else:
        assert not result.stderr, (result.args, result.stderr)


def reference_inputs(result):
    return result.stdout.split(b"\0")[1:-1]  # The reference lists its executable first.


def source_target_context(target):
    return f" [target {target[-1]}]".encode() if target else b""


def reference_program(work, reference):
    seed = work / "seed"
    shutil.copy2(reference / SEED, seed)
    (work / "stdlib").symlink_to(reference / "stdlib", target_is_directory=True)
    assembler = work / "core-assembler"
    manifest = reference / "tools/core-assembler/aila.toml"
    build = run(seed, "--package", "--manifest-path", manifest, "-o", assembler)
    assert build.returncode == 0, (build.args, build.stderr)
    bytecode = work / "program.alc"
    result = run(assembler, input=b"lit 63 4294967295\nlit 0 65\nwrite 0\nhalt\n")
    assert result.returncode == 0, (result.args, result.stderr)
    bytecode.write_bytes(result.stdout)
    return bytecode


def reference_linker(work, reference):
    linker = work / "core-linker"
    manifest = reference / "tools/core-linker/aila.toml"
    build = run(work / "seed", "--package", "--manifest-path", manifest, "-o", linker)
    assert build.returncode == 0, (build.args, build.stderr)
    return linker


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
                ROOT / "tests/fixtures/verify_handlers.aila", "-o", verifier)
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


def lower_sections(opcodes, *sections):
    labels = {}
    program = []
    for label, *instructions in sections:
        labels[label] = len(program)
        program.extend(instructions)
    resolved = []
    for instruction in program:
        if isinstance(instruction, str):
            resolved.append(instruction)
        else:
            name, *operands = instruction
            resolved.append((name, *(labels[operand] if isinstance(operand, str) else operand for operand in operands)))
    return labels, lower_arguments(opcodes, *resolved)


def check_lowered_native(profile, work, verifier, opcodes):
    # Hook arguments are emitted on stderr so effects remain visible on an unhandled error.
    attach_hook = ("attach", ("diag", 1), ("diag", 2), ("diag", 4), ("jz", 3, "attach-root"),
                   ("lit", 12, 70), ("diag", 12), "ret")
    attach_root = ("attach-root", ("lit", 12, 82), ("diag", 12), "ret")
    detach_hook = ("detach", ("diag", 1), ("diag", 2), "ret")
    drop_hook = ("drop", ("diag", 3), ("diag", 2), ("jz", 1, "drop-root"), ("lit", 12, 70), ("diag", 12), "ret")
    drop_root = ("drop-root", ("lit", 12, 82), ("diag", 12), "ret")
    hooks = (attach_hook, attach_root, detach_hook, drop_hook, drop_root)
    cases = (
        ("scope and caller slots", (("main", ("lit", 0, 65), ("lit", 1, 66), ("lit", 2, 67), ("lit", 3, 68), ("lit", 4, 69),
                                      ("lit", 12, 70), ("check_resource_stack",), ("resource_stack_available", 63),
                                      ("track_resource", 1, 2, 3), ("release_resource", 2, 2), ("release_scope", 3),
                                      ("write", 0), ("write", 1), ("write", 2), ("write", 3), ("write", 4), ("write", 12),
                                      ("write", 63), "halt"),), hooks,
         (0, b"ABCDEF\x01", b"B\x02\x03RC\x02\x00\x03R")),
        ("unwind framed owner", (("main", ("lit", 5, 65), ("try", "catch", 3), ("apply", "body", 1), "endtry", "halt"),
                                  ("body", ("lit", 5, 66), ("track_resource", 5, 1, 2), ("throw", 5)),
                                  ("catch", ("write", 5), ("write", 0), "halt")), hooks,
         (0, b"AB", b"B\x01\x02F\x01\x03R")),
        ("unwind into retained frame", (("main", ("apply", "body"), ("write", 0), "halt"),
                                        ("body", ("lit", 5, 65), ("try", "catch", 4), ("call", "raise"), "endtry", "ret"),
                                        ("raise", ("throw", 5)), ("catch", "ret")), hooks,
         (0, b"A", b"\x01\x04F")),
        ("uncaught error runs cleanup", (("main", ("lit64", 5, 2**32 - 7, 2**32 - 1), ("throw", 5)),), hooks,
         (2, b"", b"\x01\x01Runcaught exception: -7\n")),
        ("cleanup error preserves primary", (("main", ("try", "catch", 2), ("lit", 5, 65), ("throw", 5)),
                                              ("catch", ("write", 0), "halt")),
         (attach_hook, attach_root, detach_hook, ("drop", ("lit", 5, 99), ("throw", 5))),
         (0, b"A", b"error running resource cleanup\n")),
        ("cleanup still runs at stack exhaustion", (("main", ("try", "catch", 2), ("apply", "recurse"), "endtry", "halt"),
                                                       ("recurse", ("apply", "recurse"), "ret"),
                                                       ("catch", ("lit", 1, 1024), ("add", 0, 0, 1), ("write", 0), "halt")), hooks,
         (0, b"\x15", b"\x01\x02R")),
        ("resource call preserves arguments and caller slots", (("main", ("lit", 0, 65), ("lit", 1, 66), ("lit", 2, 67),
                                                                  ("lit", 3, 68), ("lit", 4, 69), ("resource_call", "relay"),
                                                                  ("write", 0), ("write", 1), ("write", 2), ("write", 3), ("write", 4),
                                                                  "halt"),
                                                                 ("relay", ("resource_call", "sink"), ("lit", 1, 99), "ret"),
                                                                 ("sink", ("diag", 1), ("diag", 2), ("diag", 3), ("diag", 4),
                                                                  ("lit", 0, 99), "ret")), hooks,
         (0, b"ABCDE", b"BCDE")),
        ("resource call propagates error after restoring caller", (("main", ("lit", 1, 66), ("try", "catch", 2),
                                                                      ("resource_call", "raise"), "endtry", "halt"),
                                                                     ("raise", ("lit", 1, 65), ("throw", 1)),
                                                                     ("catch", ("write", 0), ("write", 1), "halt")), hooks,
         (0, b"AB", b"\x01\x02R")),
    )
    image = work / "lowered-image"
    for name, body, callbacks, expected in cases:
        labels, arguments = lower_sections(opcodes, *body, *callbacks)
        entries = [str(labels[key]) for key in ("attach", "detach", "drop")]
        expect(run(verifier, "--link", X86_TARGET, image, *entries, *arguments), 0)
        check_elf(image.read_bytes())
        result = run(image)
        assert (result.returncode, result.stdout, result.stderr) == expected, (name, result)
    previous = image.read_bytes()
    expect(run(verifier, "--link", X86_TARGET, image, "1", "1", "1", *lower_arguments(opcodes, "halt")), 2,
           b"Core flow instruction 1: entry outside the block layout")
    assert image.read_bytes() == previous
    print(f"{profile}: {len(cases)} native lowered resource scenarios and rejected helper entry PASS", flush=True)


def check_native_records(profile, work, verifier, opcodes, *, target=X86_TARGET, runner=()):
    import resource

    image = work / "lowered-records"
    reads = (
        ("main", ("record_allocate", 1, 1), ("lit", 2, 65), ("record_put", 1, 2, 0),
         ("record_allocate", 3, 1100), ("record_get", 2, 1, 0), ("write", 2), "halt"),
    )
    _, arguments = lower_sections(opcodes, *reads)
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image), 0, stdout=b"A")

    # A new object has its concrete tag and a zeroed payload.
    _, arguments = lower_sections(opcodes,
        ("main", ("object_allocate", 1, 1, 2**32 - 1), ("object_class", 2, 1),
         ("lit64", 3, 2**32 - 1, 0), ("eq", 2, 2, 3), ("lit", 3, 64), ("add", 2, 2, 3), ("write", 2),
         ("object_get", 2, 1, 0), ("lit", 3, 66), ("add", 2, 2, 3), ("write", 2), ("lit", 2, 67),
         ("object_put", 1, 2, 0), ("object_get", 3, 1, 0), ("write", 3), "halt"),
    )
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image), 0, stdout=b"ABC")

    # Retiring and reusing a block must keep the original handle invalid, even
    # through a record rewind and when a different size leads the free list.
    _, arguments = lower_sections(opcodes,
        ("main", ("record_mark", 10), ("object_allocate", 1, 1, 65),
         ("lit", 2, 88), ("object_put", 1, 2, 0), ("track_resource", 1, 5, 1), ("release_scope", 1),
         ("try", "retired", 0), ("object_class", 2, 1), "endtry", "fail"),
        ("retired", ("lit", 3, 2102 + 65), ("add", 0, 0, 3), ("write", 0),
         ("object_allocate", 4, 65, 66), ("track_resource", 4, 5, 1), ("release_scope", 1),
         ("record_mark", 11), ("record_rewind", 10), ("object_allocate", 5, 1, 67), ("record_mark", 12),
         ("eq", 2, 11, 12), ("jz", 2, "wrong-reuse"),
         ("object_class", 2, 5), ("write", 2), ("object_get", 2, 5, 0),
         ("jz", 2, "check-old-handle"), "fail"),
        ("check-old-handle", ("try", "reused", 0), ("object_get", 2, 1, 0), "endtry", "fail"),
        ("reused", ("lit", 3, 2102 + 66), ("add", 0, 0, 3), ("write", 0),
         ("try", "track-stale", 0), ("track_resource", 1, 5, 1), "endtry", "fail"),
        ("track-stale", ("lit", 3, 2102 + 68), ("add", 0, 0, 3), ("write", 0), "halt"),
        ("wrong-reuse", "fail"),
    )
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image), 0, stdout=b"ACBD")

    cases = (
        ("unallocated", ("record_get", 3, 2, 0), -22),
        ("misaligned", ("record_get", 3, 2, 0), -22),
        ("wrong record width", ("record_put", 1, 2, 1), -22),
        ("allocation failure", ("record_allocate", 4, 2**31 - 1), -12),
        ("ordinary record as object", ("object_class", 3, 1), -2102),
        ("wrong object width", ("object_put", 4, 2, 1), -2101),
    )
    for name, failing, status in cases:
        setup = [("record_allocate", 1, 1), ("lit", 3, 65), ("record_put", 1, 3, 0)]
        if name == "misaligned":
            setup.extend((("lit", 2, 1), ("add", 2, 1, 2)))
        # A second live record keeps the first record's invalid field within the
        # mapping, so the test specifically checks the per-record width.
        if name == "wrong record width":
            setup.append(("record_allocate", 4, 1))
        if name == "ordinary record as object":
            setup[0] = ("record_allocate", 1, 16)
        if name == "wrong object width":
            setup.append(("object_allocate", 4, 1, 65))
        sections = (
            ("main", *setup, ("try", "catch", 0), failing, "endtry", "fail"),
            ("catch", ("lit", 2, 66 - status), ("add", 0, 0, 2), ("write", 0),
             ("record_get", 3, 1, 0), ("write", 3), "halt"),
        )
        _, arguments = lower_sections(opcodes, *sections)
        expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
        limit = 512 * 1024 * 1024
        expect(run(*runner, image, preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_AS, (limit, limit))), 0, stdout=b"BA")
    print(f"{profile}: native record growth and {len(cases)} checked failure paths PASS", flush=True)


def build_lowered_verifier(work, flags, *, compiler=None):
    verifier = work / "verify-lowered"
    if compiler is None:
        compiler = work / "seed"
    build = run(compiler, *flags, "--manifest-path", ROOT / "aila.toml",
                ROOT / "tests/fixtures/verify_lowered.aila", "-o", verifier)
    assert build.returncode == 0, (build.args, build.stderr)
    return verifier


def native_file_descriptor(handle, descriptor, scratch):
    marker, descriptor_field, generation_field = -2, 7, 8
    generation, handle_shift, handle_tag = 1, 35, 2
    packed_generation = (generation << handle_shift) + handle_tag
    return (
        ("record_allocate", handle, generation_field + 1),
        ("lit", scratch, marker), ("record_put", handle, scratch, 0),
        ("record_put", handle, descriptor, descriptor_field),
        ("lit", scratch, generation), ("record_put", handle, scratch, generation_field),
        ("lit64", scratch, packed_generation & (2**32 - 1), packed_generation >> 32),
        ("add", handle, handle, scratch),
    )


def check_owned_resource_diagnostics(profile, work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    file_kind, write_token = 2, 29
    setup = (("lit", 2, 2**31 - 1), *native_file_descriptor(1, 2, 3), ("file_call", 4, 1, write_token))
    diagnostic = b"error closing an owned file during cleanup\n"
    cases = (
        ((("main", *setup, ("track_resource", 1, file_kind, 1), ("lit", 5, -7), ("throw", 5)),),
         (2, b"", diagnostic + b"uncaught exception: -7\n")),
        ((("main", *setup, ("try", "caught", 2), ("track_resource", 1, file_kind, 2), ("lit", 5, 65), ("throw", 5)),
          ("caught", ("release_scope", 1), ("write", 0), "halt")),
         (0, b"A", diagnostic)),
    )
    image = work / f"owned-resource-diagnostics{suffix}"
    for sections, expected in cases:
        _, arguments = lower_sections(opcodes, *sections)
        expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
        result = run(*runner, image)
        assert (result.returncode, result.stdout, result.stderr) == expected, result
    print(f"{profile}: cleanup errors preserve caught and uncaught exceptions without retrying close PASS", flush=True)
    check_native_file_reuse(profile, work, verifier, opcodes, target=target, runner=runner, suffix=suffix)


def check_native_file_reuse(profile, work, verifier, opcodes, *, target, runner, suffix):
    open_read, length, close = 0, 9, 11
    (work / "file").write_bytes(b"A")
    image = work / f"native-file-reuse{suffix}"
    offset_mask = 2**35 - 8
    _, arguments = lower_sections(opcodes,
        ("main", ("record_allocate", 1, 2), ("lit", 2, 4), ("record_put", 1, 2, 0),
         ("lit", 2, int.from_bytes(b"file", "little")), ("record_put", 1, 2, 1),
         ("file_call", 4, 1, open_read), ("file_call", 0, 4, close), ("file_call", 5, 1, open_read),
         ("eq", 6, 4, 5), ("jz", 6, "different-generation"), "fail"),
        ("different-generation", ("lit64", 7, offset_mask & (2**32 - 1), offset_mask >> 32),
         ("uand", 6, 4, 7), ("uand", 7, 5, 7), ("eq", 6, 6, 7), ("jz", 6, "bad"),
         ("try", "stale"), ("file_call", 0, 4, length), "endtry", "fail"),
        ("stale", ("lit", 6, -2102), ("eq", 6, 0, 6), ("jz", 6, "bad"),
         ("file_call", 0, 5, length), ("lit", 6, 1), ("eq", 6, 0, 6), ("jz", 6, "bad"),
         ("file_call", 0, 5, close), "halt"),
        ("bad", "fail"),
    )
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image, cwd=work), 0)
    print(f"{profile} {target}: file records recycle without reviving stale handles PASS", flush=True)


def check_slot_optimization_cases(work, verifier, opcodes, cases, image, target, runner):
    for instructions, removed, status, args in cases:
        arguments = lower_arguments(opcodes, *instructions)
        expect(run(verifier, "--optimize", *arguments), 0, stdout=removed)
        for action in ("--link", "--link-optimized"):
            expect(run(verifier, action, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image, *args, cwd=work), status)


def check_required_float_effects(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    cases = (
        ((("lit64", 1, 0xC0C00000, 0xDA), ("lit64", 2, 0x40000000, 0xCC), ("f32div", 3, 1, 2),
          ("bits32", 3, 3), ("lit64", 4, 0xC0400000, 0), ("eq", 5, 3, 4), ("process_exit", 5)), b"3\n", 1, ()),
        ((("lit", 1, 0), ("lit64", 2, 0x3F800000, 0), ("f32div", 3, 2, 1), ("process_exit", 0)), b"", 0, ()),
    )
    check_slot_optimization_cases(work, verifier, opcodes, cases, work / f"required-float-effects{suffix}", target, runner)
    print(f"{target}: native float operations preserve required effects and canonical word results PASS", flush=True)


def check_dead_slots(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    cases = (
        ((("lit", 1, 11), ("mov", 2, 1), ("mov", 3, 2), ("lit", 1, 29),
          ("add", 4, 3, 1), ("process_exit", 4)), b"1\n3\n", 40, ()),
        ((("try", 7, 0), ("lit", 2, 42), ("mov", 63, 2), ("lit", 2, 7), ("lit", 1, 0),
          ("div", 5, 2, 1), "halt", ("process_exit", 63)), b"2\n", 42, ()),
        ((("lit", 1, 5), ("lit", 2, 42), ("jmp", 5), ("mov", 3, 1), ("jmp", 5),
          ("lit", 2, 43), ("jz", 3, 3), ("lit", 63, 99), ("process_exit", 2)), b"1\n7\n", 43, ()),
        ((("try", 6, 0), ("lit", 63, 99), ("lit", 1, 7), ("lit", 2, 0),
          ("div", 1, 1, 2), "halt", ("lit", 2, 42), ("process_exit", 63)), b"6\n", 99, ()),
        ((("lit", 63, 40), ("lit", 2, 7), ("call", 4), ("process_exit", 63), ("lit", 63, 42), "ret"), b"", 42, ()),
        ((("lit", 63, 7), ("mov", 2, 63), ("add", 2, 63, 2), ("process_exit", 0)), b"0\n1\n2\n", 0, ()),
        ((("lit", 1, 60), ("add_immediate", 2, 1, 5), ("mov", 3, 2), ("jmp", 4),
          ("process_exit", 3)), b"2\n", 65, ()),
        ((("lit", 1, 32), ("mov", 2, 1), ("lit", 3, 3), ("div", 4, 1, 3),
          ("mov", 5, 2), ("lit", 2, 0), ("add", 6, 5, 1), ("lit", 5, 0), ("process_exit", 6)), b"1\n4\n5\n7\n", 64, ()),
        ((("lit", 1, 64), ("mov", 2, 1), ("lit", 3, 3), ("div", 1, 1, 3),
          ("add", 4, 1, 2), ("process_exit", 4)), b"", 85, ()),
        ((("lit", 1, 64), ("lit", 2, 66), ("lit", 3, 3), ("lit", 4, 0), ("jz", 4, 7),
          ("mov", 2, 1), ("div", 5, 1, 3), ("process_exit", 2)), b"", 66, ()),
        ((("lit", 1, 99), ("lit", 2, 195), ("lit", 3, 3), ("div", 8, 2, 3),
          ("mov", 1, 8), ("lit", 8, 0), ("process_exit", 1)), b"0\n4\n5\n", 65, ()),
        ((("lit", 1, 99), ("lit", 2, 195), ("lit", 3, 0), ("try", 9, 0),
          ("div", 8, 2, 3), ("mov", 1, 8), ("lit", 8, 0), "endtry", ("process_exit", 1),
          ("process_exit", 1)), b"5\n", 99, ()),
        ((("try", 4, 0), ("call", 5), "endtry", "halt", ("process_exit", 63), ("lit", 63, 42)), b"", 42, ()),
        ((("lit", 1, 16777217), ("mov", 2, 1), ("i64f32", 3, 2),
          ("lit", 4, 0), ("process_exit", 4)), b"1\n", 0, ()),
        ((("lit64", 1, 1, 2097152), ("mov", 2, 1), ("i64f64", 3, 2), ("mov", 4, 3),
          ("lit64", 5, 0, 0x43400000), ("eq", 6, 4, 5), ("process_exit", 6)), b"1\n3\n", 1, ()),
        ((("lit", 1, -2), ("i64f32", 2, 1), ("bits32", 2, 2),
          ("lit64", 3, 0xC0000000, 0), ("eq", 4, 2, 3), ("process_exit", 4)), b"2\n", 1, ()),
        ((("lit", 1, -2), ("i64f32", 2, 1), ("bits32", 4, 2),
          ("lit64", 3, 0xC0000000, 0), ("eq", 5, 4, 3), ("process_exit", 5)), b"2\n", 1, ()),
        ((("lit", 1, -2), ("i64f32", 2, 1), ("lit64", 2, 0xC0000000, 1), ("bits32", 2, 2),
          ("lit64", 3, 0xC0000000, 0), ("eq", 4, 2, 3), ("process_exit", 4)), b"", 1, ()),
        ((("lit", 1, 1), ("lit", 2, 0), ("argv", 3, 1, 2), ("out", 2), ("try", 7, 0),
          ("lit", 63, 42), "halt", ("process_exit", 63)), b"", 42, ("absent/output",)),
    )
    check_slot_optimization_cases(work, verifier, opcodes, cases, work / f"slot-liveness{suffix}", target, runner)
    print(f"{target}: liveness across loop edges, exceptions and calls, and removal of dead chains PASS", flush=True)


def check_compact_call_frames(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    cases = (
        (
            (("main", ("lit", 1, 42), ("lit", 2, 65536), ("try", "recover", 0), ("call", "recur"), "endtry", "halt"),
             ("recover", ("process_exit", 1)),
             ("recur", ("lit", 3, 1), ("sub", 2, 2, 3), ("jz", 2, "arguments"), ("call", "recur"), "ret"),
             ("arguments", ("lit", 4, 99)),
             ("invoke", ("invoke", "leaf", 4, 1), "ret"),
             ("leaf", ("mov", 0, 1), "ret")),
            ("recur", "leaf"), 2, 42, b"",
        ),
        (
            (("main", ("lit", 1, 40), ("lit", 62, 5), ("lit", 63, 7)),
             ("invoke", ("invoke", "leaf", 62, 2), ("add", 0, 0, 63), ("add", 0, 0, 1), ("process_exit", 0)),
             ("leaf", ("add", 0, 1, 2), ("lit", 63, 99), "ret")),
            ("leaf",), 2, 59, b"8\n",
        ),
        (
            (("invoke", ("invoke", "leaf", 1, 0), ("process_exit", 0)),
             ("leaf", ("lit", 0, 29), ("lit", 5, 99), "ret")),
            ("leaf",), 0, 29, b"3\n",
        ),
    )
    image = work / f"compact-call-frames{suffix}"
    for sections, entries, mask, status, removed in cases:
        labels, instructions = lower_sections(opcodes, *sections)
        arguments = [*instructions]
        for entry in entries:
            arguments.extend(("--entry", str(labels[entry])))
        expect(run(verifier, "--optimize", *arguments), 0, stdout=f"compact {labels['invoke']} {mask}\n".encode() + removed)
        for action in ("--link", "--link-optimized"):
            expect(run(verifier, action, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image), status)
    print(f"{target}: compact masks preserve high slots, allow an empty frame and respect the depth guard PASS", flush=True)
    check_guarded_call_frames(work, verifier, opcodes, target=target, runner=runner, suffix=suffix)


def check_guarded_call_frames(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    high_slot = -(1 << 63)
    allocate_buffer, append_byte, scalar_at = 0, 5, 22
    text_buffer = (("lit", 5, 1), ("buffer_call", 1, 5, allocate_buffer),
                   ("lit", 2, 65), ("buffer_call", 5, 1, append_byte), ("lit", 63, 41))
    cases = (
        # The outer mask must include writes made by the checked leaf.
        (
            (("main", ("lit", 1, 7), ("lit", 63, 41)),
             ("outer_call", ("invoke", "outer", 1, 1), ("add", 0, 0, 63), ("process_exit", 0)),
             ("outer",), ("first_inner", ("invoke", "leaf", 1, 1)),
             ("second_inner", ("invoke", "leaf", 1, 1)),
             ("last_inner", ("invoke", "leaf", 1, 1), "ret"),
             ("leaf", ("lit", 63, 99), ("ubound", 0, 1, 64), ("add", 0, 0, 63), ("sub", 0, 0, 63), "ret")),
            ("outer", "leaf"),
            (("outer_call", high_slot, high_slot), ("first_inner", high_slot, high_slot),
             ("second_inner", high_slot, high_slot), ("last_inner", 0, high_slot)), 48,
        ),
        # A plain call creates no snapshot between the caller's handler and
        # the guarded Invoke. Its cold path must restore the overwritten slot.
        (
            (("main", ("lit", 1, -1), ("lit", 63, 42), ("try", "recover", 0), ("call", "outer"), "endtry", "fail"),
             ("recover", ("lit", 5, -34), ("eq", 6, 0, 5), ("jz", 6, "bad"), ("process_exit", 63)),
             ("bad", "fail"),
             ("outer",), ("inner_call", ("invoke", "leaf", 1, 1), "ret"),
             ("leaf", ("lit", 63, 99), ("ubound", 0, 1, 64), "ret")),
            ("outer", "leaf"), (("inner_call", high_slot, high_slot),), 42,
        ),
        # A slot discarded on normal return is observable after unwinding a
        # call made under the current function's own handler.
        (
            (("main", ("lit", 1, -1), ("lit", 63, 42), ("try", "recover", 0)),
             ("inner_call", ("invoke", "leaf", 1, 1), ("lit", 63, 99), "endtry", "fail"),
             ("recover", ("lit", 5, -34), ("eq", 6, 0, 5), ("jz", 6, "bad"), ("process_exit", 63)),
             ("bad", "fail"),
             ("leaf", ("lit", 63, 77), ("ubound", 0, 1, 64), ("add", 0, 0, 63), ("sub", 0, 0, 63), "ret")),
            ("leaf",), (("inner_call", 0, high_slot),), 42,
        ),
        # An older sparse frame covers both the direct writes and the writes
        # of its descendant, even though their masks differ.
        (
            (("main", ("lit", 1, -1), ("lit", 62, 19), ("lit", 63, 23), ("try", "recover", 0)),
             ("outer_call", ("invoke", "outer", 1, 1), "endtry", "fail"),
             ("recover", ("lit", 5, -34), ("eq", 6, 0, 5), ("jz", 6, "bad"),
              ("add", 3, 62, 63), ("process_exit", 3)),
             ("bad", "fail"),
             ("outer", ("lit", 63, 99)), ("inner_call", ("invoke", "leaf", 1, 1), "ret"),
             ("leaf", ("lit", 62, 77), ("ubound", 0, 1, 64), ("add", 0, 0, 62), ("sub", 0, 0, 62), "ret")),
            ("outer", "leaf"), (("outer_call", high_slot // 2, high_slot // 2),
                                ("inner_call", 0, 1 << 62)), 42,
        ),
        (
            (("main", *text_buffer, ("lit", 2, 0)),
             ("text_call", ("invoke", "scalar", 1, 2), ("add", 0, 0, 63), ("process_exit", 0)),
             ("scalar", ("lit", 63, 99), ("buffer_call", 0, 1, scalar_at), "ret")),
            ("scalar",), (("text_call", high_slot, high_slot),), 106,
        ),
        (
            (("main", *text_buffer, ("lit", 2, 1), ("try", "recover", 0), ("call", "outer"), "endtry", "fail"),
             ("recover", ("lit", 5, -2101), ("eq", 6, 0, 5), ("jz", 6, "wrong-fault"), ("process_exit", 63)),
             ("wrong-fault", "fail"),
             ("outer",), ("text_call", ("invoke", "scalar", 1, 2), "ret"),
             ("scalar", ("lit", 63, 99), ("buffer_call", 0, 1, scalar_at), "ret")),
            ("outer", "scalar"), (("text_call", high_slot, high_slot),), 41,
        ),
        # A cyclic summary covers both body writes and moved arguments.
        (
            (("main", ("lit", 1, 3), ("lit", 63, 41)),
             ("first_call", ("invoke", "recur", 1, 1), ("add", 0, 0, 63), ("process_exit", 0)),
             ("recur", ("jz", 1, "base"), ("lit", 2, 1), ("sub", 2, 1, 2)),
             ("recursive_call", ("invoke", "recur", 2, 1), "ret"),
             ("base", ("lit", 63, 99), ("add_immediate", 0, 63, -89), "ret")),
            ("recur",), (("first_call", high_slot, high_slot + 6), ("recursive_call", 0, high_slot + 6)), 51,
        ),
        # Unknown effects force a full snapshot for the whole call path.
        (
            (("main", ("lit", 1, 0), ("lit", 63, 42), ("invoke", "outer", 1, 1), ("process_exit", 63)),
             ("outer", ("invoke", "effect", 1, 1), "ret"),
             ("effect", ("lit", 63, 99), ("argv", 0, 1, 1), "ret")),
            ("outer", "effect"), (), 42,
        ),
        # A checked load can unwind after earlier slot and raw-memory writes.
        (
            (("main", ("lit", 1, -1), ("lit", 2, 0), ("lit", 63, 40), ("try", "recover", 0)),
             ("invoke", ("invoke", "memory", 1, 2), ("lit", 63, 99), "endtry", "fail"),
             ("recover", ("lit", 5, -1004), ("eq", 6, 0, 5), ("jz", 6, "wrong-fault"),
              ("load", 5, 2), ("add", 0, 5, 63), ("process_exit", 0)),
             ("wrong-fault", "fail"),
             ("memory", ("lit", 63, 2), ("store", 2, 63), ("load", 0, 1), "ret")),
            ("memory",), (("invoke", 0, high_slot),), 42,
        ),
    )
    image = work / f"guarded-call-frames{suffix}"
    for sections, entries, plans, status in cases:
        labels, arguments = lower_sections(opcodes, *sections)
        for entry in entries:
            arguments.extend(("--entry", str(labels[entry])))
        expected = "".join(f"guarded {labels[site]} {normal} {unwind}\n" for site, normal, unwind in plans).encode()
        expect(run(verifier, "--optimize", *arguments), 0, stdout=expected)
        for action in ("--link", "--link-optimized"):
            expect(run(verifier, action, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image), status)
    print(f"{target}: guarded frames preserve caller slots, recursive clobbers and inherited exceptions PASS", flush=True)

    # Even with an empty slot mask, a callee's scope cleanup needs its own
    # frame identity. The caller's resource belongs to the same lexical depth.
    labels, arguments = lower_sections(
        opcodes,
        ("main", ("lit", 5, 1), ("buffer_call", 1, 5, allocate_buffer), ("track_resource", 1, 1, 1)),
        ("cleanup_call", ("invoke", "cleanup", 1, 0), ("buffer_call", 0, 1, 1), ("lit", 0, 42), ("process_exit", 0)),
        ("cleanup", ("release_scope", 1), "ret"),
    )
    arguments.extend(("--entry", str(labels["cleanup"])))
    expect(run(verifier, "--optimize", *arguments), 0, stdout=f"linked {labels['cleanup_call']} 0 0\n".encode())
    for action in ("--link", "--link-optimized"):
        expect(run(verifier, action, target, image, "-1", "-1", "-1", *arguments), 0)
        expect(run(*runner, image), 42)
    print(f"{target}: linked cleanup keeps the caller's resource with an empty slot mask PASS", flush=True)


def check_scalar_call_continuations(work, verifier, opcodes, *, target=X86_TARGET, runner=()):
    image = work / "scalar-call-continuation"
    for protected, scalar, normal in ((False, True, 4), (True, True, 4), (False, False, 52)):
        setup = (("try", "recover"),) if protected else ()
        exit_handler = ("endtry",) if protected else ()
        recover = (("recover", ("lit", 6, -34), ("eq", 6, 0, 6), ("jz", 6, "wrong"),
                    ("write", 2), ("write", 4), "halt"), ("wrong", "fail")) if protected else ()
        if scalar:
            next_call = (("next", ("ubound", 0, 1, 64), ("add_immediate", 0, 0, 1), "ret"),)
        else:
            next_call = (("next", ("jz", 1, "unused"), ("add_immediate", 0, 4, 1), "ret"),
                         ("unused", ("lit", 0, 0), "ret"))
        labels, arguments = lower_sections(opcodes,
            ("main", ("read", 1), ("lit", 2, 65), ("lit", 4, 66), *setup,
             ("invoke", "outer", 1, 1), *exit_handler, ("write", 0), "halt"),
            *recover,
            ("outer", ("lit", 2, 64), ("lit", 4, 1)),
            ("inner_call", ("invoke", "inner", 1, 1), ("mov", 3, 0), ("invoke", "next", 3, 1),
             ("add", 0, 0, 2), "ret"),
            ("inner", ("lit", 2, 1), ("lit", 3, 2), ("lit", 4, 3), ("jz", 1, "raise"),
             ("add", 0, 2, 3), ("sub", 0, 0, 4), ("add_immediate", 0, 0, 1), "ret"),
            ("raise", ("lit", 5, -34), ("throw", 5)), *next_call,
        )
        for entry in ("outer", "inner", "next"):
            arguments.extend(("--entry", str(labels[entry])))
        plan = run(verifier, "--optimize", *arguments)
        assert plan.returncode == 0, plan
        assert f"guarded {labels['inner_call']} {normal} 60".encode() in plan.stdout.splitlines(), plan
        for mode in ("--link", "--link-optimized"):
            expect(run(verifier, mode, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image, input=b"\x02"), 0, stdout=b"B")
            if protected:
                expect(run(*runner, image, input=b"\x00"), 0, stdout=b"AB")
    print(f"{target}: scalar call continuations shrink the normal mask and preserve unwind slots PASS", flush=True)


def check_shared_cell_runtime(profile, work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    acquire, release, reserve, read, write, revision, notify, wait = range(8)
    steps = []
    for operation, operands, expected in (
        (read, (0,), -22), (reserve, (512,), -22), (acquire, (), 0),
        (acquire, (), -22), (read, (0,), -22), (reserve, (512,), 0),
        (read, (511,), 0), (write, (511, 65), 0), (read, (512,), -22),
        (reserve, (1024,), 0), (read, (511,), 65), (read, (1023,), 0),
        (write, (-1, 0), -22), (release, (), 0), (release, (), -22),
        (read, (511,), -22), (revision, (), 0), (notify, (), 0),
        (revision, (), 1), (wait, (1, -1), -22), (wait, (0, 0), -11),
        (wait, (0, 2**32), -11), (wait, (1, 0), -110),
        (wait, (2**32 + 1, 1), -110),
    ):
        steps.extend(("lit", 1 + index, value) for index, value in enumerate(operands))
        steps.extend((("shared_cell_call", 0, 1, operation), ("lit", 3, expected),
                      ("eq", 0, 0, 3), ("jz", 0, "bad")))
    _, arguments = lower_sections(opcodes, ("main", *steps, "halt"), ("bad", "fail"))
    image = work / f"shared-cells{suffix}"
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image), 0)

    if not runner:
        import resource

        _, pressure = lower_sections(
            opcodes,
            ("main", ("shared_cell_call", 0, 1, acquire), ("lit", 1, 512),
             ("shared_cell_call", 0, 1, reserve), ("jz", 0, "mapped"), "fail"),
            ("mapped", ("lit", 1, 7), ("lit", 2, 65), ("shared_cell_call", 0, 1, write),
             ("lit", 1, 134217728), ("shared_cell_call", 0, 1, reserve), ("lit", 3, -12),
             ("eq", 0, 0, 3), ("jz", 0, "bad"), ("lit", 1, 7),
             ("shared_cell_call", 0, 1, read), ("write", 0),
             ("shared_cell_call", 0, 1, release), "halt"),
            ("bad", "fail"),
        )
        expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *pressure), 0)
        limit = 128 * 1024 * 1024
        expect(run(image, preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_AS, (limit, limit))), 0, stdout=b"A")
    print(f"{profile} {target}: shared cell bounds, lock ownership, growth and revision waits PASS", flush=True)


def check_state_capture(profile, work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    # The verifier provides empty and one-field scalar record shapes.
    scalar_shape = 10
    image = work / f"state-capture{suffix}"
    _, arguments = lower_sections(
        opcodes,
        ("main", ("lit", 1, 7), ("lit", 2, 8), ("state_capture", 4, 1),
         ("uor", 6, 4, 5), ("jz", 6, "absent"), "fail"),
        ("absent", ("record_allocate", 3, 1), ("lit", 6, 65), ("record_put", 3, 6, 0),
         ("state_seed", 0, 1, scalar_shape), ("state_capture", 1, 1),
         ("lit", 6, 1), ("eq", 6, 2, 6), ("jz", 6, "bad"),
         ("record_get", 1, 1, 0), ("write", 1),
         ("shared_cell_call", 0, 0, 0), ("try", "busy", 1),
         ("state_capture", 6, 1), "endtry", "fail"),
        ("busy", ("lit", 3, -22), ("eq", 3, 0, 3), ("jz", 3, "bad"),
         ("shared_cell_call", 0, 0, 1), ("jz", 0, "released"), "fail"),
        ("released", ("lit", 1, 7), ("lit", 2, 8), ("state_capture", 62, 1),
         ("lit", 3, 1), ("eq", 3, 63, 3), ("jz", 3, "bad"),
         ("record_get", 62, 62, 0), ("write", 62), "halt"),
        ("bad", "fail"),
    )
    for link in ("--link", "--link-optimized"):
        expect(run(verifier, link, target, image, "-1", "-1", "-1", *arguments), 0)
        expect(run(*runner, image), 0, stdout=b"AA")
    print(f"{profile} {target}: state capture returns the observed version and snapshot or an absent pair PASS", flush=True)
    if runner:
        return

    import resource
    import select

    # Fill the private arena's first page after seeding the shared state.
    # The capture must fail to grow the private arena and still release the lock.
    _, pressure = lower_sections(
        opcodes,
        ("main", ("lit", 1, 7), ("lit", 2, 8), ("record_allocate", 3, 1),
         ("lit", 6, 65), ("record_put", 3, 6, 0), ("state_seed", 0, 1, scalar_shape),
         ("lit", 6, 254), ("lit", 7, 1)),
        ("fill", ("record_allocate", 3, 1), ("sub", 6, 6, 7), ("jz", 6, "ready"), ("jmp", "fill")),
        ("ready", ("record_allocate", 3, 0), ("lit", 6, 82), ("diag", 6), ("read", 6),
         ("try", "failed", 1), ("state_capture", 4, 1), "endtry", "fail"),
        ("failed", ("lit", 3, -12), ("eq", 3, 0, 3), ("jz", 3, "bad"),
         ("state_read", 4, 1, 1), ("lit", 3, 1), ("eq", 3, 4, 3), ("jz", 3, "bad"), "halt"),
        ("bad", "fail"),
    )
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *pressure), 0)
    with subprocess.Popen([image], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as child:
        try:
            assert select.select([child.stderr], [], [], 5)[0], child.poll()
            assert child.stderr.read(1) == b"R", child.poll()
            pages = int(Path(f"/proc/{child.pid}/statm").read_text().split()[0])
            cap = pages * os.sysconf("SC_PAGE_SIZE")
            resource.prlimit(child.pid, resource.RLIMIT_AS, (cap, cap))
            stdout, stderr = child.communicate(b"+", timeout=8)
            assert (child.returncode, stdout, stderr) == (0, b"", b""), (child.returncode, stdout, stderr)
        finally:
            if child.poll() is None:
                child.kill()
    print(f"{profile} {target}: failed state capture releases the lock and keeps the published version PASS", flush=True)


def state_commit_entry(dest, link, key, version, replacement=None, *, store=7, shape=10):
    fields = (("lit", 48, 0) if link is None else ("mov", 48, link), ("lit", 48, store),
              ("lit", 48, key), ("lit", 48, version),
              ("lit", 48, 0) if replacement is None else ("mov", 48, replacement), ("lit", 48, shape), ("lit", 48, 0),
              ("lit", 48, 0), ("lit", 48, 0))
    return (("record_allocate", dest, len(fields)),
            *(instruction for index, value in enumerate(fields) for instruction in (value, ("record_put", dest, 48, index))))


def state_scalar_record(slot, value):
    return (("record_allocate", slot, 1), ("lit", 48, value), ("record_put", slot, 48, 0))


def state_commit_assert(slot, value):
    return (("lit", 49, value), ("eq", 49, slot, 49), ("jz", 49, "bad"))


def check_record_scope(profile, work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"record-scope{suffix}"
    _, arguments = lower_sections(
        opcodes,
        ("main", *state_scalar_record(2, 65), ("record_mark", 1), *state_scalar_record(3, 90),
         ("record_rewind", 1), ("try", "expired"), ("record_get", 4, 3, 0), "endtry", "fail"),
        ("expired", *state_commit_assert(0, -22), ("record_allocate", 4, 1),
         ("eq", 5, 3, 4), ("jz", 5, "bad"),
         ("record_get", 5, 4, 0), *state_commit_assert(5, 0),
         ("lit", 6, 1), ("add", 6, 1, 6), ("try", "misaligned"), ("record_rewind", 6), "endtry", "fail"),
        ("misaligned", *state_commit_assert(0, -22), ("lit", 6, -8),
         ("try", "out-of-range"), ("record_rewind", 6), "endtry", "fail"),
        ("out-of-range", *state_commit_assert(0, -22),
         ("record_get", 5, 2, 0), ("write", 5), "halt"),
        ("bad", "fail"),
    )
    for link in ("--link", "--link-optimized"):
        expect(run(verifier, link, target, image, "-1", "-1", "-1", *arguments), 0)
        expect(run(*runner, image), 0, stdout=b"A")
    print(f"{profile} {target}: record rewind retains earlier values and clears reused cells PASS", flush=True)


def check_state_commit(profile, work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"state-commit{suffix}"
    scalar_shape = 10
    init = (("lit", 1, 7), ("lit", 2, 8), *state_scalar_record(3, 65), ("state_seed", 0, 1, scalar_shape))
    replacement = (*state_scalar_record(10, 66), *state_commit_entry(20, None, 8, 1, 10))
    _, batch = lower_sections(
        opcodes,
        ("main", *init, ("state_capture", 40, 1), ("state_commit", 6, 0), *state_commit_assert(6, 0),
         *state_commit_entry(20, None, 8, 1), ("state_commit", 6, 20), *state_commit_assert(6, 0),
         *replacement, *state_scalar_record(11, 67), *state_commit_entry(21, 20, 9, 0, 11),
         *state_scalar_record(12, 68), *state_commit_entry(22, 21, 10, 0, 12, store=77),
         *state_commit_entry(23, 22, 90, 0), ("state_commit", 23, 23), *state_commit_assert(23, 3),
         ("state_capture", 6, 1), *state_commit_assert(7, 2), ("record_get", 6, 6, 0), ("write", 6),
         ("lit", 2, 9), ("state_capture", 6, 1), *state_commit_assert(7, 1), ("record_get", 6, 6, 0), ("write", 6),
         ("lit", 1, 77), ("lit", 2, 10), ("state_capture", 6, 1), *state_commit_assert(7, 1),
         ("record_get", 6, 6, 0), ("write", 6),
         *state_commit_entry(24, None, 8, 1), *state_commit_entry(25, 24, 11, 0, 11),
         ("try", "conflict"), ("state_commit", 6, 25), "endtry", "fail"),
        ("conflict", *state_commit_assert(0, -2202), ("lit", 1, 7), ("lit", 2, 11),
         ("state_read", 6, 1, 2), *state_commit_assert(6, 0),
         *state_commit_entry(24, None, 9, 0), ("try", "missing-conflict"), ("state_commit", 6, 24), "endtry", "fail"),
        ("missing-conflict", *state_commit_assert(0, -2202), ("lit", 10, -1),
         *state_commit_entry(24, None, 8, 2, 10), *state_commit_entry(25, 24, 11, 0, 11),
         ("try", "bad-replacement"), ("state_commit", 6, 25), "endtry", "fail"),
        ("bad-replacement", *state_commit_assert(0, -22), ("state_read", 6, 1, 2), *state_commit_assert(6, 0),
         *state_commit_entry(26, 25, 11, 0, 11), ("try", "duplicate"), ("state_commit", 6, 26), "endtry", "fail"),
        ("duplicate", *state_commit_assert(0, -22), ("state_read", 6, 1, 2), *state_commit_assert(6, 0),
         ("record_put", 26, 26, 0), ("try", "cyclic"), ("state_commit", 6, 26), "endtry", "fail"),
        ("cyclic", *state_commit_assert(0, -22),
         *state_commit_entry(26, None, 11, 0, 11, shape=2**31 - 1),
         ("try", "bad-shape"), ("state_commit", 6, 26), "endtry", "fail"),
        ("bad-shape", *state_commit_assert(0, -22),
         ("shared_cell_call", 0, 0, 0), ("try", "busy"), ("state_commit", 6, 0), "endtry", "fail"),
        ("busy", *state_commit_assert(0, -22), ("shared_cell_call", 0, 0, 1), *state_commit_assert(0, 0),
         *state_commit_entry(26, None, 11, 0, 11), ("state_commit", 6, 26), *state_commit_assert(6, 1),
         ("state_capture", 6, 1), *state_commit_assert(7, 1), ("record_get", 6, 6, 0), ("write", 6),
         ("lit", 2, 8), ("state_capture", 6, 1), *state_commit_assert(7, 2),
         ("record_get", 6, 6, 0), ("write", 6),
         *state_commit_assert(41, 1), ("record_get", 6, 40, 0), *state_commit_assert(6, 65), "halt"),
        ("bad", "fail"),
    )
    _, race = lower_sections(
        opcodes,
        ("main", *init, ("spawn", "worker"), ("mov", 30, 0), ("spawn", "worker"), ("mov", 31, 0),
         ("join", 30, 30), ("join", 31, 31), ("add", 6, 30, 31), *state_commit_assert(6, 1),
         ("state_capture", 6, 1), *state_commit_assert(7, 2), ("record_get", 6, 6, 0), ("write", 6), "halt"),
        ("worker", *replacement, ("try", "worker-conflict"), ("state_commit", 0, 20), "endtry", "ret"),
        ("worker-conflict", *state_commit_assert(0, -2202), ("lit", 0, 0), "ret"),
        ("bad", "fail"),
    )
    _, inserts = lower_sections(
        opcodes,
        ("main", ("spawn", "worker"), ("mov", 30, 0), ("spawn", "worker"), ("mov", 31, 0),
         ("join", 30, 30), ("join", 31, 31), ("add", 6, 30, 31), *state_commit_assert(6, 2),
         ("lit", 1, 7), ("lit", 2, 8), ("state_capture", 6, 1), *state_commit_assert(7, 1),
         ("record_get", 6, 6, 0), ("write", 6), "halt"),
        ("worker", *state_scalar_record(10, 65), *state_commit_entry(20, None, 8, 0, 10),
         *state_commit_entry(21, 20, 9, 0, 10), ("try", "duplicate"), ("state_commit", 0, 21), "endtry", "ret"),
        ("duplicate", *state_commit_assert(0, -2202), ("lit", 0, 0), "ret"),
        ("bad", "fail"),
    )
    # Force the private journal and shared state mapping to grow in one
    # commit. The earliest row and the first prepared snapshot must survive.
    _, growth = lower_sections(
        opcodes,
        ("main", *init, *replacement, ("lit", 8, 100), ("lit", 9, 220), ("lit", 11, 1)),
        ("stage", *state_commit_entry(21, 20, 0, 0, 10), ("record_put", 21, 8, 2), ("mov", 20, 21),
         ("add", 8, 8, 11), ("lt", 12, 8, 9), ("jz", 12, "commit"), ("jmp", "stage")),
        ("commit", ("state_commit", 6, 20), *state_commit_assert(6, 121),
         ("state_capture", 6, 1), *state_commit_assert(7, 2), ("record_get", 6, 6, 0), ("write", 6),
         ("lit", 2, 100), ("state_capture", 6, 1), *state_commit_assert(7, 1), ("record_get", 6, 6, 0), ("write", 6),
         ("lit", 2, 219), ("state_capture", 6, 1), *state_commit_assert(7, 1), ("record_get", 6, 6, 0), ("write", 6), "halt"),
        ("bad", "fail"),
    )
    for link in ("--link", "--link-optimized"):
        for arguments, output in ((batch, b"BCDCB"), (race, b"B"), (inserts, b"A"), (growth, b"BBB")):
            expect(run(verifier, link, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image), 0, stdout=output)
    print(f"{profile} {target}: state batches publish atomically, treat read conflicts separately and serialize racing commits PASS", flush=True)
    if not runner:
        check_state_commit_pressure(profile, work, verifier, opcodes)


def check_state_commit_pressure(profile, work, verifier, opcodes):
    import resource
    import select

    image = work / "state-commit-pressure"
    # Forty-one scalar rows allow preparing all three snapshots but leave no
    # space for two new rows. With forty-two rows, the second snapshot fails.
    for seeded_rows in (41, 42):
        if seeded_rows == 41:
            # The journal prepared three blocks. With no room to append, three
            # replacements can succeed only if the failed batch freed all three.
            retry = (("lit", 6, 9), ("record_put", 20, 6, 2), ("lit", 6, 10), ("record_put", 21, 6, 2),
                     ("lit", 6, 1), ("record_put", 20, 6, 3), ("record_put", 21, 6, 3))
            changed = 3
        else:
            retry = (("lit", 6, 0), ("record_put", 22, 6, 0))
            changed = 1
        _, arguments = lower_sections(
            opcodes,
            ("main", ("lit", 1, 7), ("lit", 2, seeded_rows), ("lit", 4, 1), *state_scalar_record(3, 65)),
            ("seed", ("state_seed", 0, 1, 10), ("sub", 2, 2, 4), ("jz", 2, "prepare"), ("jmp", "seed")),
            ("prepare", *state_scalar_record(10, 66), *state_commit_entry(20, None, 101, 0, 10),
             *state_commit_entry(21, 20, 102, 0, 10), *state_commit_entry(22, 21, 8, 1, 10),
             ("lit", 6, 82), ("diag", 6), ("read", 6), ("try", "refused"), ("state_commit", 6, 22), "endtry", "fail"),
            ("refused", *state_commit_assert(0, -12), ("lit", 2, 101), ("state_read", 6, 1, 2), *state_commit_assert(6, 0),
             ("lit", 2, 102), ("state_read", 6, 1, 2), *state_commit_assert(6, 0),
             ("lit", 2, 8), ("state_capture", 6, 1), *state_commit_assert(7, 1), ("record_get", 6, 6, 0),
             *state_commit_assert(6, 65), *retry,
             ("state_commit", 6, 22), *state_commit_assert(6, changed), ("state_capture", 6, 1), *state_commit_assert(7, 2),
             ("record_get", 6, 6, 0), *state_commit_assert(6, 66), "halt"),
            ("bad", "fail"),
        )
        expect(run(verifier, "--link", X86_TARGET, image, "-1", "-1", "-1", *arguments), 0)
        with subprocess.Popen([image], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as child:
            try:
                assert select.select([child.stderr], [], [], 5)[0], child.poll()
                assert child.stderr.read(1) == b"R", child.poll()
                pages = int(Path(f"/proc/{child.pid}/statm").read_text().split()[0])
                cap = pages * os.sysconf("SC_PAGE_SIZE")
                resource.prlimit(child.pid, resource.RLIMIT_AS, (cap, cap))
                stdout, stderr = child.communicate(b"+", timeout=8)
                assert (child.returncode, stdout, stderr) == (0, b"", b""), (seeded_rows, child.returncode, stdout, stderr)
            finally:
                if child.poll() is None:
                    child.kill()
    print(f"{profile} {X86_TARGET}: failed snapshot and row allocations roll back all writes and recycle the prepared blocks PASS", flush=True)


def check_record_inline(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    for fields, output in ((2, b"A"), (1, b"AA")):
        setup = [("record_allocate", 6, fields), ("lit", 7, 20), ("record_put", 6, 7, 0)]
        if fields == 2:
            setup.extend((("lit", 7, 1), ("record_put", 6, 7, 1)))
        labels, arguments = lower_sections(opcodes,
            ("main", ("lit", 4, 65), *setup, ("try", "caught", 0), ("mov", 14, 6), ("lit", 15, 4),
             ("invoke", "formula", 14, 2), "endtry", ("write", 0), "halt"),
            ("caught", ("lit64", 7, 2**32 - 22, 2**32 - 1), ("eq", 7, 0, 7), ("jz", 7, "wrong-fault"),
             ("write", 4), ("write", 4), "halt"),
            ("wrong-fault", "fail"),
            ("formula", ("record_get", 3, 1, 0), ("lit", 4, 3), ("mul", 3, 3, 4),
             ("record_get", 4, 1, 1), ("add", 3, 3, 4), ("add", 0, 3, 2), "ret"))
        for mode in ("--link", "--link-optimized"):
            image = work / f"inline-record{suffix}"
            expect(run(verifier, mode, target, image, "-1", "-1", "-1", *arguments, "--entry", str(labels["formula"])), 0)
            expect(run(*runner, image), 0, stdout=output)
    print(f"{target}: inlined record arithmetic and original bounds unwind PASS", flush=True)


def check_record_loop(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"record-loop{suffix}"
    cases = (
        (2, 3, "countdown", b"BE\x01"),
        (2, 1, "countdown", b"B\x16\x01"),
        (1, 0, "countdown", b"A\0A"),
        (1, 3, "countdown", b"B\0\x03"),
        (2, 3, "mutation", b'B"\x01'),
        (2, 3, "ascending", b"BB\x02"),
    )
    for fields, count, kind, expected in cases:
        ascending = kind == "ascending"
        setup = [("record_allocate", 6, fields), ("lit", 7, 20), ("record_put", 6, 7, 0)]
        if fields == 2:
            setup.extend((("lit", 7, 1), ("record_put", 6, 7, 1)))
        if ascending:
            setup.append(("lit", 17, count))
        mutation = (("record_put", 6, 5, 0),) if kind == "mutation" else ()
        test = ("lt", 11, 5, 17) if ascending else ("lt", 11, 10, 5)
        step = ("add" if ascending else "sub", 5, 5, 12)
        labels, arguments = lower_sections(opcodes,
            ("main", *setup, ("lit", 4, 65), ("lit", 5, 0 if ascending else count), ("lit", 8, 0), ("lit", 16, 65),
             ("try", "caught", 0)),
            ("head", ("lit", 10, 0), test, ("jz", 11, "exit")),
            ("body", ("lit", 4, 66), ("mov", 14, 6), ("mov", 15, 5), ("mov", 16, 5), ("invoke", "formula", 14, 3),
             *mutation, ("add", 8, 8, 0), ("lit", 12, 1), step, ("jmp", "head")),
            ("exit", "endtry", ("write", 4), ("write", 8), ("write", 16), "halt"),
            ("caught", ("lit", 7, -22), ("eq", 7, 0, 7), ("jz", 7, "wrong-fault"),
             ("write", 4), ("write", 8), ("write", 16), "halt"),
            ("wrong-fault", "fail"),
            ("formula", ("record_get", 3, 1, 0), ("record_get", 4, 1, 1), ("add", 3, 3, 4), ("add", 0, 3, 2), "ret"))
        flags = (*arguments, "--entry", str(labels["formula"]))
        plan = run(verifier, "--optimize", *flags)
        assert plan.returncode == 0 and not plan.stderr, plan
        plans = [line for line in plan.stdout.splitlines() if line.startswith(b"record-loop")]
        if kind == "mutation":
            assert not plans, plan.stdout
        else:
            prefix = "record-loop" if ascending else "record-loop-final"
            assert plans == [f'{prefix} {labels["head"]}'.encode()], plan.stdout
        for mode in ("--link", "--link-optimized"):
            expect(run(verifier, mode, target, image, "-1", "-1", "-1", *flags), 0)
            expect(run(*runner, image), 0, stdout=expected)
    print(f"{target}: invariant record loop, empty range, bounds unwind and mutation barrier PASS", flush=True)


def check_scalar_result_entries(work, verifier, opcodes):
    labels, arguments = lower_sections(opcodes,
        ("main", ("lit", 1, 65), ("invoke", "variant", 1, 1), ("mov", 2, 0), ("record_get", 3, 2, 0),
         ("jz", 3, "success"), ("jmp", "failure")),
        ("success", ("record_get", 2, 2, 1), ("write", 2), "halt"),
        ("failure", ("record_get", 2, 2, 1), ("write", 2), "halt"),
        ("variant", ("record_allocate", 4, 2), ("lit", 5, 0), ("record_put", 4, 5, 0),
         ("record_put", 4, 1, 1), ("mov", 0, 4), "ret"),
        ("unused", ("lit", 0, 0), "ret"),
    )
    allocation = str(labels["variant"]).encode()
    image = work / "scalar-result-entries"
    for entries, promoted in ((("variant", "unused"), True), (("unused", "variant"), False)):
        flags = tuple(part for name in entries for part in ("--entry", str(labels[name])))
        optimized = run(verifier, "--optimize", *arguments, *flags)
        assert optimized.returncode == 0, optimized
        assert (allocation in optimized.stdout.splitlines()) == promoted, optimized
        expect(run(verifier, "--link-optimized", X86_TARGET, image, "-1", "-1", "-1", *arguments, *flags), 0)
        expect(run(image), 0, stdout=b"A")


def check_immediate_operands(work, verifier, opcodes, *, target=X86_TARGET, runner=()):
    image = work / "immediate-operands"
    _, arguments = lower_sections(opcodes,
        ("main", ("lit64", 1, 0x80000041, 0x7fffffff), ("lit", 2, -(2**31)),
         ("add", 3, 1, 2), ("lit", 2, 0), ("lit64", 4, 0xffffffff, 0),
         ("uand", 5, 3, 4), ("lit", 4, 0), ("lit", 6, 65),
         ("eq", 7, 5, 6), ("jz", 7, "unexpected"),
         ("lit", 8, 79), ("lit", 9, 7), ("div", 10, 8, 9),
         ("add_immediate", 11, 8, -65537), ("rem", 12, 8, 9),
         ("lit", 13, 2), ("eq", 13, 12, 13), ("jz", 13, "unexpected"),
         ("write", 5), "halt"),
        ("unexpected", "fail"),
    )
    expect(run(verifier, "--optimize", *arguments), 0, stdout=b"1\n4\n")
    for mode in ("--link", "--link-optimized"):
        expect(run(verifier, mode, target, image, "-1", "-1", "-1", *arguments), 0)
        expect(run(*runner, image), 0, stdout=b"A")

    value = 0xff81be53
    checks = []
    for mask in (0, 0xff, 0x7ff, 0x800, 0xffff, 0x80000001, 0xffffffff):
        checks.extend((("lit64", 1, value, 0xffffffff), ("and_immediate", 1, 1, mask),
                       ("lit64", 2, value & mask, 0), ("eq", 3, 1, 2), ("jz", 3, "unexpected")))
    _, arguments = lower_sections(opcodes,
        ("main", *checks, ("lit", 1, 65), ("write", 1), "halt"),
        ("unexpected", "fail"),
    )
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image), 0, stdout=b"A")


def check_inverted_comparisons(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"inverted-comparisons{suffix}"
    cases = (
        ("lt", -(2**31), 0, "dead", True, b"T"),
        ("lt", 0, -1, "dead", True, b"F"),
        ("ult", -1, 0, "dead", True, b"F"),
        ("ult", 0, -1, "dead", True, b"T"),
        ("eq", -1, -1, "dead", True, b"T"),
        ("eq", -1, 0, "dead", True, b"F"),
        ("lt", 0, -1, "boolean", False, b"\x01F"),
        ("lt", -1, 7, "zero", False, b"\0T"),
        ("lt", 0, 7, "entry", False, b"F"),
        ("f32lt", 0x3f800000, 0x40000000, "dead", True, b"T"),
        ("f32le", 0, 0x80000000, "dead", True, b"T"),
        ("f32lt", 0x7f800001, 0x3f800000, "dead", True, b"F"),
        ("f64lt", 0xfff0000000000000, 0, "dead", True, b"T"),
        ("f64le", 0, 0x7ff8000000000001, "dead", True, b"F"),
        ("f64le", 0x7ff8000000000001, 0, "boolean", False, b"\x01F"),
    )
    for opcode, left, right, observed, fused, expected in cases:
        if opcode.startswith("f"):
            initial = (("lit64", 3, left & 0xffffffff, left >> 32),
                       ("lit64", 5, right & 0xffffffff, right >> 32))
        else:
            initial = (("lit", 3, left), ("lit", 5, right))
        entry = (("jmp", "invert"),) if observed == "entry" else ()
        writes = ()
        if observed == "boolean":
            writes = (("write", 3),)
        elif observed == "zero":
            writes = (("lit", 3, 0), ("write", 5))
        labels, arguments = lower_sections(opcodes,
            ("main", *initial, *entry, (opcode, 3, 3, 5)),
            ("invert", ("lit", 5, 0), ("eq", 3, 3, 5)),
            ("branch", ("jz", 3, "true"), ("lit", 8, 70), ("jmp", "join")),
            ("true", ("lit", 8, 84)),
            ("join", *writes, ("lit", 3, 0), ("lit", 5, 0), ("write", 8), "halt"),
        )
        report = f'{labels["branch"]}\n'.encode() if fused else b""
        expect(run(verifier, "--inverted-comparisons", *arguments), 0, stdout=report)
        for mode in ("--link", "--link-optimized"):
            expect(run(verifier, mode, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image), 0, stdout=expected)
    print(f"{target}: inverted comparisons preserve signedness, NaN handling, slots and block entries PASS", flush=True)


def check_conditional_updates(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    def word(slot, value):
        return ("lit64", slot, value % 2**32, value // 2**32 % 2**32)

    image = work / f"conditional-updates{suffix}"
    cases = (
        ("lt", -1, 0, False, False, True, 2**63 - 1, -(2**63)),
        ("lt", 0, -1, False, False, True, -(2**63), 2**63 - 1),
        ("ult", 0, -1, True, False, True, 64, 63),
        ("eq", -1, -1, False, False, True, 64, 65),
        ("eq", -1, 0, True, True, True, 64, 63),
        ("lt", 0, -1, False, False, False, 64, 63),
    )
    for opcode, left, right, invert, swap, fused, base, expected in cases:
        then_operation, else_operation = ("sub", "add") if swap else ("add", "sub")
        inversion = (("lit", 5, 0), ("eq", 3, 3, 5)) if invert else ()
        shared_entry = () if fused else (("outside", ("jmp", "other")),)
        labels, arguments = lower_sections(opcodes,
            ("main", ("lit", 1, left), ("lit", 2, right), word(6, base), ("lit", 7, 1),
             (opcode, 3, 1, 2), *inversion),
            ("branch", ("jz", 3, "other"), (then_operation, 6, 6, 7), ("jmp", "finish")),
            ("other", (else_operation, 6, 6, 7)),
            ("finish", ("lit", 3, 0), ("lit", 5, 0), word(8, expected), ("eq", 9, 6, 8),
             ("jz", 9, "bad"), ("lit", 10, 65), ("write", 10), "halt"),
            ("bad", "fail"), *shared_entry,
        )
        report = f'{labels["branch"]}\n'.encode() if fused else b""
        expect(run(verifier, "--conditional-updates", *arguments), 0, stdout=report)
        for mode in ("--link", "--link-optimized"):
            expect(run(verifier, mode, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image), 0, stdout=b"A")
    print(f"{target}: branchless updates preserve wrap, operand order and shared entries PASS", flush=True)


def check_register_branch_joins(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"register-branch-joins{suffix}"
    for count, enter_join, expected in ((4, False, b"BC"), (0, False, b"@A"), (4, True, b"?B")):
        entry = (("jmp", "outside"),) if enter_join else ()
        outside = (("outside", ("jmp", "join")),) if enter_join else ()
        _, arguments = lower_sections(opcodes,
            ("main", ("lit", 1, count), ("lit", 2, -1), ("lit", 3, 3), ("lit", 4, 2),
             ("lit", 5, 0), ("lit", 6, 0), *entry),
            ("head", ("jz", 1, "finish"), ("lt", 7, 2, 5), ("jz", 7, "decrease"),
             ("add", 2, 2, 3), ("add_immediate", 6, 6, 1), ("jmp", "join")),
            ("decrease", ("sub", 2, 2, 4)),
            ("join", ("add_immediate", 1, 1, -1), ("jmp", "head")),
            ("finish", ("add_immediate", 2, 2, 65), ("write", 2), ("add_immediate", 6, 6, 65), ("write", 6), "halt"),
            *outside,
        )
        for mode in ("--link", "--link-optimized"):
            expect(run(verifier, mode, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image), 0, stdout=expected)
    print(f"{target}: scalar branch joins preserve the result and alternate entries PASS", flush=True)


def check_register_float_loops(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"register-float-loops{suffix}"
    cases = (
        ("i64f32", "<f", -(2**24) - 1, 4, (("add", 8, 8, 7),), 4, True),
        ("i64f64", "<d", -(2**53) - 1, 4, (("add", 8, 8, 7),), 4, True),
        ("i64f64", "<d", -(2**53) - 1, 0, (("add", 8, 8, 7),), 0, True),
        ("i64f32", "<f", -(2**24) - 1, 4, (("rem_power2", 8, 7, 2), ("add", 8, 8, 7)), 2, False),
        ("i64f32", "<f", -(2**24) - 1, 4, (("u32add", 8, 8, 7),), 4, False),
    )
    for operation, fmt, start, count, update, progress, planned in cases:
        words = [int.from_bytes(struct.pack(fmt, start + step), "little") for step in range(count)]
        bits = words[-1] if words else 0
        low_total = sum(word & 255 for word in words)
        labels, arguments = lower_sections(opcodes,
            ("main", ("lit", 1, count), ("lit64", 3, start & 0xFFFFFFFF, (start >> 32) & 0xFFFFFFFF),
             ("lit", 4, 255), ("lit", 5, 0), ("lit", 6, 1), ("lit", 7, 1), ("lit", 8, 0), ("lit", 9, 0)),
            ("head", ("jz", 1, "finish"), (operation, 9, 3), ("uand", 2, 9, 4), ("add", 5, 5, 2),
             ("add", 3, 3, 6), *update, ("add_immediate", 1, 1, -1), ("jmp", "head")),
            ("finish", ("lit", 10, progress), ("eq", 8, 8, 10), ("lit64", 10, bits & 0xFFFFFFFF, bits >> 32),
             ("eq", 9, 9, 10), ("lit", 10, low_total), ("eq", 5, 5, 10), ("uand", 8, 8, 9), ("uand", 8, 8, 5), ("process_exit", 8)),
        )
        report = f"{labels['head']}\n".encode() if planned else b""
        expect(run(verifier, "--register-loops", *arguments), 0, stdout=report)
        for action in ("--link", "--link-optimized"):
            expect(run(verifier, action, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image), 1)
    print(f"{target}: nine-slot float loops preserve rounding, exit values, and scratch register reservations PASS", flush=True)


def check_register_doubling(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"register-doubling{suffix}"
    cases = (
        (7, 5, ("lit", 3, 2), False, True),
        (0, 5, ("lit", 3, 2), False, True),
        (4, (1 << 63) - 1, ("lit", 3, 2), False, True),
        (3, -(1 << 63), ("lit64", 3, 2, 0), False, True),
        (4, 5, ("lit", 3, 3), False, False),
        (4, 5, ("lit64", 3, 2, 1), False, False),
        (4, 5, ("lit", 3, 2), True, False),
    )
    for count, initial, literal, bypass, planned in cases:
        factor = 3 if bypass else literal[2] + (literal[3] << 32 if len(literal) > 3 else 0)
        value = initial
        for _ in range(count):
            value = (value * factor + 6) & ((1 << 64) - 1)
        expected_multiplier = factor if count else 3
        bypass_branch = (("jz", 4, "multiply"),) if bypass else ()
        bias = 8 if bypass else 4
        labels, arguments = lower_sections(opcodes,
            ("main", ("lit", 1, count), ("lit64", 2, initial & 0xFFFFFFFF, (initial >> 32) & 0xFFFFFFFF),
             ("lit", 3, 3), ("lit", 4, 0 if bypass else 7), ("lit", 5, 0), ("lit", 6, 0), ("lit", 8, 7)),
            ("head", ("jz", 1, "finish"), *bypass_branch, literal),
            ("multiply", ("mul", 5, 2, 3), ("add", 5, 5, bias), ("lit", 9, 1), ("sub", 5, 5, 9),
             ("add", 2, 5, 6), ("add_immediate", 1, 1, -1), ("jmp", "head")),
            ("finish", ("lit64", 10, value & 0xFFFFFFFF, (value >> 32) & 0xFFFFFFFF), ("eq", 11, 2, 10),
             ("lit64", 10, expected_multiplier & 0xFFFFFFFF, expected_multiplier >> 32),
             ("eq", 10, 3, 10), ("uand", 11, 11, 10), ("process_exit", 11)),
        )
        head = f"{labels['head']}\n".encode()
        expect(run(verifier, "--loop-offsets", *arguments), 0, stdout=head)
        expect(run(verifier, "--register-loops", *arguments), 0, stdout=head if planned else b"")
        for action in ("--link", "--link-optimized"):
            expect(run(verifier, action, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image), 1)
    print(f"{target}: register doubling preserves wrap, live slots, and alternate multiply entries PASS", flush=True)


def check_register_shifted_products(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"register-shifted-products{suffix}"
    word_mask = (1 << 32) - 1
    cases = (
        (0, 7, ("lit", 3, 17), False, False),
        (4, (1 << 63) - 1, ("lit", 3, 3), False, False),
        (5, -(1 << 63), ("lit", 3, 5), True, False),
        (5, -127, ("lit", 3, 9), False, False),
        (5, -127, ("lit", 3, 17), True, False),
        (7, -127, ("lit64", 3, 17, 0), False, False),
        (7, 9, ("lit64", 3, 17, 1), False, False),
        (5, 23, ("lit", 3, 17), False, True),
    )
    for count, initial, literal, in_place, bypass in cases:
        factor = 13 if bypass else literal[2] + ((literal[3] << 32) if len(literal) > 3 else 0)
        value = initial & ((1 << 64) - 1)
        for _ in range(count):
            value = (value * factor + 11) & ((1 << 64) - 1)
        last_factor = factor if count else 13
        path = (("jz", 4, "multiply"),) if bypass else ()
        destination = 2 if in_place else 5
        copy = () if in_place else (("mov", 2, destination),)
        labels, arguments = lower_sections(opcodes,
            ("main", ("read", 1), ("lit64", 2, initial & word_mask, (initial >> 32) & word_mask),
             ("lit", 3, 13), ("read", 4)),
            ("head", ("jz", 1, "finish"), *path, literal),
            ("multiply", ("mul", destination, 2, 3), ("add_immediate", destination, destination, 11),
             *copy, ("add_immediate", 1, 1, -1), ("jmp", "head")),
            ("finish", ("lit64", 6, value & word_mask, value >> 32), ("eq", 7, 2, 6),
             ("lit64", 6, last_factor & word_mask, last_factor >> 32), ("eq", 6, 3, 6),
             ("uand", 7, 7, 6), ("process_exit", 7)),
        )
        expect(run(verifier, "--register-loops", *arguments), 0, stdout=f"{labels['head']}\n".encode())
        for action in ("--link", "--link-optimized"):
            expect(run(verifier, action, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image, input=bytes([count, 0])), 1)
    print(f"{target}: shifted register products preserve wrapping, live multipliers and alternate entries PASS", flush=True)


def check_fused_buffer_append(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"fused-buffer-append{suffix}"
    allocate, length, at, append = 0, 1, 3, 5
    cases = (
        (1, None, 90, False, None, b"Z\x01Z"),
        (3, 65, 90, False, None, b"A\x02Z"),
        (1, 65, 90, False, -2101, b"ZA"),
        (2, 65, 256, False, -22, b"\x00A"),
        (3, 65, 90, True, None, b"A\x01A"),
    )
    for capacity, existing, value, bypass, fault, expected in cases:
        fill = () if existing is None else (("lit", 2, existing), ("buffer_call", 5, 1, append))
        branch = (("read", 6), ("jz", 6, "prepare_read")) if bypass else ()
        labels, arguments = lower_sections(opcodes,
            ("main", ("lit", 5, capacity), ("buffer_call", 1, 5, allocate), *fill,
             ("try", "recover"), ("lit", 2, value), *branch),
            ("append", ("mov", 5, 2), ("mov", 4, 1), ("buffer_call", 4, 4, append)),
            ("prepare_read", ("lit", 5, 0), ("mov", 4, 1), ("buffer_call", 4, 4, at)),
            ("done", "endtry", ("write", 4), ("buffer_call", 6, 1, length), ("write", 6),
             ("add_immediate", 2, 6, -1), ("buffer_call", 4, 1, at), ("write", 4), "halt"),
            ("recover", ("lit", 6, fault or 0), ("eq", 6, 0, 6), ("jz", 6, "bad"),
             ("and_immediate", 5, 5, 255), ("write", 5), ("lit", 2, 0), ("buffer_call", 4, 1, at), ("write", 4), "halt"),
            ("bad", "fail"),
        )
        plan = run(verifier, "--optimize", *arguments)
        assert plan.returncode == 0, plan
        erased = set(plan.stdout.splitlines())
        for at_offset in (1, 2):
            assert (str(labels["prepare_read"] + at_offset).encode() in erased) == (not bypass), plan
        for action in ("--link", "--link-optimized"):
            expect(run(verifier, action, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image, input=b"\x00"), 0, stdout=expected)
    print(f"{target}: fused buffer append preserves first and tail bytes, faults, and alternate entries PASS", flush=True)


def check_register_call_loops(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"register-call-loops{suffix}"
    word_mask = (1 << 64) - 1
    cases = (
        (0, -1, 17, 1),
        (3, 1, 17, 1),
        (1, (1 << 63) - 1, 17, 1),
        (1, -1, 17, 1),
        (3, 1, 1, -1),
    )
    for count, initial, factor, bias in cases:
        progress = 64
        state = initial
        failed = False
        for _ in range(count):
            progress += 1
            candidate = (state * factor + bias) & word_mask
            if candidate >> 63:
                failed = True
                break
            state = candidate & 31
        expected = bytes((progress, state & 255, 77)) + (b"!" if failed else b"")
        labels, arguments = lower_sections(opcodes,
            ("main", ("read", 1), ("lit", 2, 64), ("lit", 6, 77),
             ("lit64", 4, initial & 0xFFFFFFFF, (initial >> 32) & 0xFFFFFFFF), ("try", "recover")),
            ("head", ("mov", 7, 6), ("jz", 1, "done"), ("add_immediate", 2, 2, 1), ("mov", 5, 4),
             ("invoke", "leaf", 5, 1), ("mov", 4, 0), ("add_immediate", 1, 1, -1), ("jmp", "head")),
            ("done", "endtry", ("write", 2), ("and_immediate", 4, 4, 255), ("write", 4), ("write", 7), "halt"),
            ("recover", ("lit", 6, -34), ("eq", 6, 0, 6), ("jz", 6, "bad"),
             ("write", 2), ("and_immediate", 4, 4, 255), ("write", 4), ("write", 7), ("lit", 6, 33), ("write", 6), "halt"),
            ("bad", "fail"),
            ("leaf", ("lit", 3, factor), ("mul", 2, 1, 3), ("add_immediate", 2, 2, bias),
             ("mov", 4, 2), ("ubound", 2, 2, 64), ("and_immediate", 0, 4, 31), "ret"),
        )
        arguments.extend(("--entry", str(labels["leaf"])))
        expect(run(verifier, "--register-loops", *arguments), 0, stdout=f"{labels['head']}\n".encode())
        for action in ("--link", "--link-optimized"):
            expect(run(verifier, action, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image, input=bytes([count])), 0, stdout=expected)

    labels, arguments = lower_sections(opcodes,
        ("main", ("lit", 1, 65536), ("read", 2), ("try", "overflow"), ("invoke", "descend", 1, 2),
         "endtry", ("write", 0), "halt"),
        ("overflow", ("lit", 6, -1003), ("eq", 6, 0, 6), ("jz", 6, "bad"), ("lit", 6, 33), ("write", 6), "halt"),
        ("bad", "fail"),
        ("descend", ("add_immediate", 1, 1, -1), ("jz", 1, "last"), ("invoke", "descend", 1, 2), "ret"),
        ("last", ("lit", 3, 64), ("lit", 4, 1)),
        ("head", ("jz", 2, "done"), ("add_immediate", 3, 3, 1), ("mov", 5, 4), ("invoke", "leaf", 5, 1),
         ("mov", 4, 0), ("add_immediate", 2, 2, -1), ("jmp", "head")),
        ("done", ("mov", 0, 3), "ret"),
        ("leaf", ("ubound", 2, 1, 64), ("and_immediate", 0, 2, 255), "ret"),
    )
    for entry in ("descend", "leaf"):
        arguments.extend(("--entry", str(labels[entry])))
    expect(run(verifier, "--register-loops", *arguments), 0, stdout=f"{labels['head']}\n".encode())
    expect(run(verifier, "--link-optimized", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image, input=b"\x00"), 0, stdout=b"@")
    expect(run(*runner, image, input=b"\x01"), 0, stdout=b"!")
    print(f"{target}: register leaf loops preserve checked fallback, caller slots and stack limits PASS", flush=True)


def check_unsigned_doubling(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"unsigned-doubling{suffix}"
    wide = 1 << 64
    low_word = (1 << 32) - 1
    cases = (
        (0, (1 << 63), ("lit", 3, 2), False, True),
        (1, (1 << 63) - 1, ("lit", 3, 2), False, True),
        (1, (1 << 63), ("lit", 3, 2), False, True),
        (2, (1 << 63) - 1, ("lit64", 3, 2, 0), False, True),
        (2, 1, ("lit64", 3, 2, 1), False, False),
        (2, 1, ("lit", 3, 2), True, False),
    )
    for count, initial, literal, bypass, planned in cases:
        factor = 3 if bypass else literal[2] + ((literal[3] << 32) if len(literal) > 3 else 0)
        state = initial
        product = 65
        progress = 64
        fault = False
        for _ in range(count):
            progress += 1
            if state * factor >= wide:
                fault = True
                break
            product = state * factor
            state = product
        branch = (("read", 6), ("jz", 6, "multiply")) if bypass else ()
        expected = bytes((progress, 65)) + (b"!" if fault else b"")
        output = (("write", 2), ("lit64", 6, product & low_word, product >> 32),
                  ("eq", 6, 5, 6), ("add_immediate", 6, 6, 64), ("write", 6))
        labels, arguments = lower_sections(opcodes,
            ("main", ("read", 1), ("lit", 2, 64), ("lit", 3, 3), ("lit", 5, 65),
             ("lit64", 4, initial & low_word, initial >> 32), ("try", "recover")),
            ("head", ("jz", 1, "done"), ("add_immediate", 2, 2, 1), *branch, literal),
            ("multiply", ("umul", 5, 4, 3), ("mov", 4, 5), ("add_immediate", 1, 1, -1), ("jmp", "head")),
            ("done", "endtry", *output, "halt"),
            ("recover", ("lit", 6, -34), ("eq", 6, 0, 6), ("jz", 6, "bad"),
             *output, ("lit", 6, 33), ("write", 6), "halt"),
            ("bad", "fail"),
        )
        expected_plan = f"{labels['head']}\n".encode() if planned else b""
        expect(run(verifier, "--register-loops", *arguments), 0, stdout=expected_plan)
        for action in ("--link", "--link-optimized"):
            expect(run(verifier, action, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image, input=bytes([count, 0, 0])), 0, stdout=expected)
    print(f"{target}: unsigned doubling preserves carry, live slots and alternate entries PASS", flush=True)


def check_reciprocal_loops(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"reciprocal-loop{suffix}"
    max_word = (1 << 32) - 1
    cases = (
        ("udiv", max_word, 3, 2, False, False, True),
        ("urem", max_word, max_word - 1, 2, False, False, True),
        ("udiv", max_word, 1, 2, False, False, True),
        ("udiv", max_word, 0, 0, False, False, True),
        ("udiv", max_word, 0, 1, False, False, True),
        ("urem", max_word, 0, 1, False, False, True),
        ("urem", max_word, 3, 2, False, True, True),
        ("udiv", max_word + 1, 2, 1, False, False, False),
        ("udiv", max_word, 3, 2, True, False, False),
    )
    for operation, numerator, divisor, count, mutable, overflow, planned in cases:
        progress = 64
        fault = 0
        result = 65
        current = divisor
        for iteration in range(count):
            progress += 1
            if current == 0:
                fault = -1005 if operation == "udiv" else -1006
                break
            quotient, remainder = divmod(numerator, current)
            result = quotient if operation == "udiv" else remainder
            if overflow and iteration > 0:
                fault = -34
                break
            if mutable:
                current = 1
        extra = (("u32add", 7, 7, 8),) if overflow else ()
        mutate = (("mov", 3, 8),) if mutable else ()
        expected = bytes((progress, 65)) + (b"!" if fault else b"")
        verify_result = (("write", 2), ("lit64", 6, result & max_word, result >> 32),
                         ("eq", 6, 5, 6), ("add_immediate", 6, 6, 64), ("write", 6))
        labels, arguments = lower_sections(opcodes,
            ("main", ("read", 1), ("try", "recover"), ("lit", 2, 64), ("lit64", 3, divisor, 0), ("lit", 5, 65),
             ("lit64", 4, numerator & max_word, numerator >> 32), ("lit64", 7, max_word - 1, 0),
             ("lit", 8, 1)),
            ("head", ("jz", 1, "done"), ("add_immediate", 2, 2, 1),
             (operation, 5, 4, 3), *extra, *mutate, ("add_immediate", 1, 1, -1), ("jmp", "head")),
            ("done", "endtry", *verify_result, "halt"),
            ("recover", ("lit", 6, fault), ("eq", 6, 0, 6), ("jz", 6, "bad"),
             *verify_result, ("lit", 6, 33), ("write", 6), "halt"),
            ("bad", "fail"),
        )
        report = f"{labels['head']}\n".encode() if planned else b""
        expect(run(verifier, "--reciprocal-loops", *arguments), 0, stdout=report)
        for action in ("--link", "--link-optimized"):
            expect(run(verifier, action, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image, input=bytes([count])), 0, stdout=expected)
    print(f"{target}: reciprocal loops preserve range faults, zero divisors and observable slots PASS", flush=True)


def check_register_unsigned_loops(work, verifier, opcodes, *, target=X86_TARGET, runner=()):
    image = work / "register-unsigned-loop"
    max_word = 2**64 - 1
    cases = (
        ("uadd", max_word - 2, 1, 1, 2, b"B\xff"),
        ("uadd", max_word - 1, 1, 1, 2, b"B\xff!"),
        ("usub", 1, 1, -1, 2, b"B\x00!"),
        ("u32add", 2**32 - 2, 1, 1, 2, b"B\xff!"),
        ("u32add", max_word - 1, 2, 1, 2, b"AA!"),
        ("u32sub", max_word - 1, max_word - 66, 1, 2, b"BB"),
        ("u32sub", 2**32 + 1, 1, 1, 2, b"AA!"),
        ("u32sub", 0, 1, 1, 0, b"@A"),
    )
    for operation, left, right, step, count, expected in cases:
        _, arguments = lower_sections(opcodes,
            ("main", ("read", 1), ("lit", 2, 64), ("lit", 3, 65),
             ("lit64", 4, left % 2**32, left // 2**32), ("lit64", 5, right % 2**32, right // 2**32),
             ("try", "caught")),
            ("head", ("jz", 1, "finish"), ("add_immediate", 2, 2, 1), (operation, 3, 4, 5),
             ("add_immediate", 4, 4, step), ("add_immediate", 1, 1, -1), ("jmp", "head")),
            ("finish", "endtry", ("write", 2), ("and_immediate", 3, 3, 255), ("write", 3), "halt"),
            ("caught", ("lit", 6, -34), ("eq", 6, 0, 6), ("jz", 6, "unexpected"),
             ("write", 2), ("and_immediate", 3, 3, 255), ("write", 3), ("lit", 6, 33), ("write", 6), "halt"),
            ("unexpected", "fail"),
        )
        for mode in ("--link", "--link-optimized"):
            expect(run(verifier, mode, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image, input=bytes([count])), 0, stdout=expected)
    print(f"{target}: register loops preserve unsigned overflow, borrow and prior writes PASS", flush=True)


def check_u32_operand_proofs(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"u32-operand-proofs{suffix}"
    maximum = (1 << 32) - 1
    cases = (
        ("u32mul", maximum, 1, True, True, b"D\xff"),
        ("u32mul", maximum, maximum, True, True, b"AA!"),
        ("u32add", maximum - 1, 1, True, True, b"D\xff"),
        ("u32add", maximum, 1, True, True, b"AA!"),
        ("u32sub", maximum, 1, True, True, b"D\xfe"),
        ("u32sub", 0, 1, True, True, b"AA!"),
        ("u32mul", 1 << 63, 2, True, False, b"AA!"),
        ("u32mul", 1 << 31, 2, False, True, b"AA!"),
        ("u32add", maximum, 1, False, True, b"AA!"),
        ("u32sub", 0, 1, False, True, b"AA!"),
        ("u32sub", maximum + 2, maximum + 1, False, False, b"A\x01"),
    )
    output = (("write", 2), ("and_immediate", 3, 3, 255), ("write", 3))
    for operation, left, right, in_loop, bounded, expected in cases:
        pretest = (("jz", 1, "finish"),) if in_loop else ()
        backedge = (("add_immediate", 2, 2, 1), ("add_immediate", 1, 1, -1), ("jmp", "head")) if in_loop else ()
        labels, arguments = lower_sections(opcodes,
            ("main", ("lit", 1, 2), ("lit", 2, 64), ("lit", 3, 65),
             ("try", "caught"), ("lit64", 4, left & maximum, left >> 32), ("lit64", 5, right & maximum, right >> 32)),
            ("head", *pretest, ("add_immediate", 2, 2, 1)),
            ("arithmetic", (operation, 3, 4, 5), *backedge),
            ("finish", "endtry", *output, "halt"),
            ("caught", ("lit", 6, -34), ("eq", 6, 0, 6), ("jz", 6, "unexpected"),
             *output, ("lit", 6, 33), ("write", 6), "halt"),
            ("unexpected", "fail"),
        )
        proof = f"{labels['arithmetic']}\n".encode() if bounded else b""
        expect(run(verifier, "--narrow-unsigned", *arguments), 0, stdout=proof)
        if in_loop:
            plan = f"{labels['head']}\n".encode() if bounded else b""
            expect(run(verifier, "--register-loops", *arguments), 0, stdout=plan)
        for action in ("--link", "--link-optimized"):
            expect(run(verifier, action, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image), 0, stdout=expected)
    print(f"{target}: u32 operand proofs preserve result bounds, raw wide inputs, and handler writes PASS", flush=True)


def check_signed_register_loops(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"signed-register-loops{suffix}"
    word_mask = (1 << 32) - 1
    cases = (
        ("i8add", -128, 0, -128),
        ("i8add", 127, 1, None),
        ("i16sub", -32768, 1, None),
        ("i16mul", -128, 127, -16256),
        ("i32sub", -(1 << 31), 1, None),
        ("i32add", -(1 << 63), -(1 << 63), 0),
        ("i32mul", 1 << 32, 1 << 32, 0),
        ("i32mul", -(1 << 31), -1, None),
    )
    for operation, left, right, result in cases:
        value = result if result is not None else 0
        expected = b"DA" if result is not None else b"AA!"
        labels, arguments = lower_sections(opcodes,
            ("main", ("lit", 1, 2), ("lit", 2, 64), ("lit", 3, 65),
             ("lit64", 4, left & word_mask, (left >> 32) & word_mask),
             ("lit64", 5, right & word_mask, (right >> 32) & word_mask), ("try", "caught")),
            ("head", ("jz", 1, "finish"), ("add_immediate", 2, 2, 1), (operation, 3, 4, 5),
             ("add_immediate", 2, 2, 1), ("add_immediate", 1, 1, -1), ("jmp", "head")),
            ("finish", "endtry", ("write", 2), ("lit64", 6, value & word_mask, (value >> 32) & word_mask),
             ("eq", 6, 3, 6), ("add_immediate", 6, 6, 64), ("write", 6), "halt"),
            ("caught", ("lit", 6, -34), ("eq", 6, 0, 6), ("jz", 6, "unexpected"),
             ("write", 2), ("write", 3), ("lit", 6, 33), ("write", 6), "halt"),
            ("unexpected", "fail"),
        )
        expect(run(verifier, "--register-loops", *arguments), 0, stdout=f"{labels['head']}\n".encode())
        for action in ("--link", "--link-optimized"):
            expect(run(verifier, action, target, image, "-1", "-1", "-1", *arguments), 0)
            expect(run(*runner, image), 0, stdout=expected)
    print(f"{target}: signed register loops preserve result width, wrapping Core arithmetic and faults PASS", flush=True)


def counter_range_cases():
    signed_limit = 2**63
    yield "uadd", 64, (
        # Base, span, seed, step, iterations, alternate entry, changing limit, checks removed, exit status.
        (signed_limit - 80, 16, 61, 1, 21, None, False, True, 51),
        (signed_limit - 80, 16, 63, 1, 0, None, False, True, 0),
        (signed_limit - 80, 16, -1, 1, 21, None, False, True, 91),
        (signed_limit - 2, 4, 0, 1, 4, None, False, False, 91),
        (2**64 - 2, 4, 0, 1, 4, None, False, False, 91),
        (signed_limit - 5, 3, 0, 2, 4, None, False, False, 91),
        (signed_limit - 3, 2, 0, 1, 4, None, True, False, 91),
        (signed_limit - 80, 16, 0, 1, 3, "head", False, False, 91),
        (signed_limit - 80, 16, 0, 1, 3, "advance", False, False, 91),
    )
    span = 32
    count = 65
    for width in (8, 16, 32, 64):
        # The narrow checks accept the largest representable value. At 64
        # bits, the exclusive endpoint itself must still fit in i64.
        limit = (1 << min(width, 63)) - 1
        base = limit - 63 - span
        if width < 64:
            base += 1
        cases = []
        for seed in (-63, 63):
            expected = sum((base + seed + turn % span) & 63 for turn in range(count)) % 128
            cases.append((base, span, seed, 1, count, None, False, True, expected))
        cases.extend((
            (15, span, -63, 1, 2, None, False, False, 91),
            (limit - 63, span, 63, 1, 2, None, False, False, 91),
        ))
        if width == 64:
            cases.extend((
                (limit - 31, span, 63, 1, 2, None, False, False, 91),
                (limit - 3, span, 0, 1, 7, None, False, False, 91),
            ))
        yield "add", width, cases


def check_counter_ranges(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"counter-ranges{suffix}"
    for addition, width, cases in counter_range_cases():
        checked_seed = (("ubound", 1, 1, 64),) if addition == "uadd" else ()
        watched = ("conversion", "step") if addition == "uadd" else ("conversion",)
        for base, span, seed, step, count, entry, changing_limit, optimized, expected in cases:
            alternate = (("lit", 12, 0), ("jz", 12, "outside")) if entry else ()
            outside = (("outside", ("lit64", 3, 0, 2**31), ("lit", 6, 2), ("jmp", entry)),) if entry else ()
            mutation = (("add_immediate", 4, 4, 1),) if changing_limit else ()
            labels, arguments = lower_sections(opcodes,
                ("main", ("try", "caught"), *alternate, ("lit", 1, seed), ("lit", 2, 64), ("rem", 1, 1, 2),
                 *checked_seed, ("lit64", 2, base % 2**32, base // 2**32), (addition, 2, 2, 1),
                 ("mov", 3, 2), ("lit", 4, span), (addition, 4, 2, 4), ("lit", 6, count), ("lit", 7, 0)),
                ("head", ("jz", 6, "finish")),
                ("conversion", ("ubound", 5, 3, width), ("lit", 8, 63), ("uand", 5, 5, 8), ("add", 7, 7, 5)),
                ("step", ("lit", 8, step), (addition, 3, 3, 8), ("eq", 8, 3, 4), ("jz", 8, "advance"), ("mov", 3, 2)),
                ("advance", *mutation, ("add_immediate", 6, 6, -1), ("jmp", "head")),
                ("finish", "endtry", ("and_immediate", 7, 7, 127), ("process_exit", 7)),
                ("caught", ("lit", 8, -34), ("eq", 8, 0, 8), ("jz", 8, "unexpected"),
                 ("lit", 9, 91), ("process_exit", 9)),
                ("unexpected", "fail"), *outside,
            )
            plan = run(verifier, "--optimize", *arguments)
            assert plan.returncode == 0, plan
            erased = set(plan.stdout.splitlines())
            for label in watched:
                assert (str(labels[label]).encode() in erased) == optimized, (width, labels, plan.stdout, base, seed, entry)
            for mode in ("--link", "--link-optimized"):
                expect(run(verifier, mode, target, image, "-1", "-1", "-1", *arguments), 0)
                expect(run(*runner, image), expected)
    print(f"{target}: counter range proof preserves boundary errors, reset and alternate entries PASS", flush=True)


def check_signed_counter_guards(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"signed-counter-guard{suffix}"
    for width in (8, 16, 32):
        bound = 1 << (width - 1)
        # A fault returns 64 plus the number of iterations started. This
        # includes preceding writes in the failing iteration.
        cases = (
            ("lower", -bound, -bound + 4, 9, 12, True),
            ("upper", bound - 4, bound, 9, 120, True),
            ("bad-first", -bound - 1, -bound + 3, 5, 65, True),
            ("late-fault", bound - 2, bound + 2, 5, 67, True),
            ("empty", bound, bound + 1, 0, 0, True),
            ("reverse", 2, 0, 4, 14, True),
            ("observed-reset", -bound, -bound + 4, 4, 7, True),
            ("observed-no-reset", -bound, -bound + 4, 3, 3, True),
            ("changed-limit", -bound, -bound + 4, 3, 3, False),
            ("alternate-entry", -bound, -bound + 4, 3, 65, False),
            ("unrelated-check", -bound, -bound + 4, 3, 65, True),
        )
        for scenario, first, past, repetitions, expected, planned in cases:
            mutation = (("add_immediate", 4, 4, 1),) if scenario == "changed-limit" else ()
            unrelated = (("ibound", 11, 12, 8),) if scenario == "unrelated-check" else ()
            observed = (("add", 7, 7, 8),) if scenario.startswith("observed-") else ()
            alternate = (("lit", 9, 0), ("jz", 9, "outside")) if scenario == "alternate-entry" else ()
            outside = (("outside", ("lit64", 3, 0, 2**31), ("jmp", "head")),) if alternate else ()
            labels, arguments = lower_sections(opcodes,
                ("main", ("try", "caught"), ("lit64", 2, first % 2**32, (first % 2**64) >> 32), ("mov", 3, 2),
                 ("lit64", 4, past % 2**32, (past % 2**64) >> 32),
                 ("lit", 6, repetitions), ("lit", 7, 0), ("lit", 10, 0), ("lit", 12, 1000), *alternate),
                ("head", ("jz", 6, "finish"), ("add_immediate", 10, 10, 1),
                 ("ibound", 5, 3, width), *unrelated, ("and_immediate", 5, 5, 15), ("add", 7, 7, 5),
                 ("add_immediate", 3, 3, 1), ("eq", 8, 3, 4), ("jz", 8, "advance"), ("mov", 3, 2)),
                ("advance", *mutation, ("add_immediate", 6, 6, -1), ("jmp", "head")),
                ("finish", "endtry", *observed, ("process_exit", 7)),
                ("caught", ("lit", 8, -34), ("eq", 8, 0, 8), ("jz", 8, "unexpected"),
                 ("add_immediate", 10, 10, 64), ("process_exit", 10)),
                ("unexpected", "fail"), *outside,
            )
            report = f'{labels["head"]}\n'.encode() if planned else b""
            expect(run(verifier, "--counter-ranges", *arguments), 0, stdout=report)
            for mode in ("--link", "--link-optimized"):
                expect(run(verifier, mode, target, image, "-1", "-1", "-1", *arguments), 0)
                result = run(*runner, image)
                assert result.returncode == expected, (width, scenario, mode, result)
                expect(result, expected)
    print(f"{target}: guarded signed counters preserve empty loops, endpoints and writes before faults PASS", flush=True)


def check_full_raw_sums(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    image = work / f"full-raw-sums{suffix}"
    for mode, completed, expected in (
        ("dead", True, 65), ("overwritten", True, 67), ("live", False, 33),
        ("handler", False, 33), ("shared-branch", False, 33), ("shared-call", False, 33),
        ("header-write", False, 11),
    ):
        header = (("mov", 9, 3), ("lit", 3, 11)) if mode == "header-write" else ()
        accumulation = 9 if mode == "header-write" else 3
        setup = (("try", "caught"),) if mode == "handler" else ()
        if mode == "shared-call":
            call = (("call", "worker"), ("process_exit", 6))
        else:
            call = (("invoke", "worker", 1, 0), ("process_exit", 0))
        extra = ()
        result = (("mov", 0, 3), "ret")
        if mode == "overwritten":
            result = (("lit", 6, 2), ("add", 0, 3, 6), "ret")
        elif mode == "live":
            result = (("mov", 0, 6), "ret")
        elif mode == "handler":
            result = (("lit", 8, -1), ("load", 8, 8), "endtry", "fail")
            extra = (("caught", ("mov", 0, 6), "ret"),)
        elif mode == "shared-branch":
            result = (("jz", 10, "reads-last"), ("lit", 6, 2), ("add", 0, 3, 6), "ret")
            extra = (("reads-last", ("mov", 0, 6), "ret"),)
        labels, arguments = lower_sections(opcodes,
            ("main", ("lit", 1, 0), ("lit", 2, 32), ("store", 1, 2), ("lit", 1, 1), ("lit", 2, 33), ("store", 1, 2),
             *call),
            ("worker", ("lit", 1, 0), ("lit", 2, 2), ("lit", 3, 0), ("lit", 10, 0), *setup),
            ("loop", *header, ("lt", 4, 1, 2), ("jz", 4, "exit"), ("load", 6, 1), ("add", 3, accumulation, 6),
             ("add_immediate", 7, 6, 1), ("store", 1, 7), ("add_immediate", 1, 1, 1), ("jmp", "loop")),
            ("exit", *result), *extra,
        )
        flags = ("--entry", str(labels["worker"]))
        report = f'{labels["loop"]}\n'.encode() if completed else b""
        expect(run(verifier, "--full-sums", *arguments, *flags), 0, stdout=report)
        for link in ("--link", "--link-optimized"):
            expect(run(verifier, link, target, image, "-1", "-1", "-1", *arguments, *flags), 0)
            expect(run(*runner, image), expected)
    print(f"{target}: full raw loops preserve escaped slots, handlers and the last condition PASS", flush=True)


def check_loop_offsets(work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    offset = (("add", 2, 2, 3), ("lit", 4, 1), ("sub", 2, 2, 4))
    repeat = (("add_immediate", 1, 1, -1), ("jmp", "loop"))
    result = (("process_exit", 2),)
    cases = (
        (4, ("lit", 2, 14), offset, (("lit", 4, 19),), (("add", 2, 2, 4), *result), (), True, 57),
        (0, ("lit", 2, 14), offset, (), result, (), True, 14),
        # A visible literal and a wrapping result both have to survive.
        (4, ("lit", 2, 14), offset, (), (("add", 2, 2, 4), *result), (), True, 39),
        (1, ("lit64", 2, 0xFFFFFFFF, 0x7FFFFFFF), offset, (),
         (("lit64", 5, 5, 0x80000000), ("eq", 2, 2, 5), *result), (), True, 1),
        (4, ("lit", 2, 14), offset, (("add_immediate", 3, 3, 1),), result, (), False, 44),
        (4, ("lit", 2, 14), offset, (("i8add", 2, 2, 3),), result, (), False, 66),
        (2, ("lit", 2, 14), (("add", 2, 4, 3), *offset[1:]), (), result, (), False, 7),
        (4, ("lit", 2, 14), offset, (), result, ("update",), False, 38),
        (4, ("lit", 2, 14), offset, (), result, ("loop",), False, 38),
    )
    image = work / f"loop-offsets{suffix}"
    for iterations, initial, expression, body, exit_code, entries, planned, expected in cases:
        labels, arguments = lower_sections(
            opcodes,
            ("main", ("lit", 1, iterations), initial, ("lit", 3, 7), ("lit", 4, 10)),
            ("loop", ("jz", 1, "exit")),
            ("update", *expression, *body, *repeat),
            ("exit", *exit_code),
        )
        flags = tuple(argument for entry in entries for argument in ("--entry", str(labels[entry])))
        report = f"{labels['loop']}\n".encode() if planned else b""
        expect(run(verifier, "--loop-offsets", *arguments, *flags), 0, stdout=report)
        for action in ("--link", "--link-optimized"):
            expect(run(verifier, action, target, image, "-1", "-1", "-1", *arguments, *flags), 0)
            expect(run(*runner, image), expected)
    print(f"{target}: hoisted wrapping offsets preserve loop entries, aliasing and visible slot writes PASS", flush=True)


def check_lowered(profile, work, catalog, compiler):
    flags = ("--release",) if profile == "release" else ()
    verifier = build_lowered_verifier(work, flags, compiler=compiler)
    opcodes = {row["name"]: int(row["opcode"]) for row in catalog}
    check_record_inline(work, verifier, opcodes)
    check_record_loop(work, verifier, opcodes)
    check_immediate_operands(work, verifier, opcodes)
    check_scalar_call_continuations(work, verifier, opcodes)
    check_inverted_comparisons(work, verifier, opcodes)
    check_conditional_updates(work, verifier, opcodes)
    check_register_branch_joins(work, verifier, opcodes)
    check_register_float_loops(work, verifier, opcodes)
    check_register_doubling(work, verifier, opcodes)
    check_register_unsigned_loops(work, verifier, opcodes)
    check_u32_operand_proofs(work, verifier, opcodes)
    check_signed_register_loops(work, verifier, opcodes)
    check_register_shifted_products(work, verifier, opcodes)
    check_fused_buffer_append(work, verifier, opcodes)
    check_register_call_loops(work, verifier, opcodes)
    check_unsigned_doubling(work, verifier, opcodes)
    check_reciprocal_loops(work, verifier, opcodes)
    check_loop_offsets(work, verifier, opcodes)
    check_counter_ranges(work, verifier, opcodes)
    check_signed_counter_guards(work, verifier, opcodes)
    check_full_raw_sums(work, verifier, opcodes)
    check_scalar_result_entries(work, verifier, opcodes)
    wrapper = work / "utf8-wrapper"
    expect(run(compiler, *flags, "--manifest-path", ROOT / "aila.toml",
               ROOT / "tests/fixtures/utf8_wrapper.aila", "-o", wrapper), 0)
    expect(run(wrapper), 0)
    rows = [(row["name"], *[LOWERED_VALUES[row[f"lowered-{field}"]] for field in FIELDS]) for row in catalog]
    windows = {"bytes_call": (61, 0), "raw_host_call": (62, 2), "state_read": (62, 0), "state_seed": (61, 8),
               "trace_input": (0, 0)}
    rows = [(name, first, *windows.get(name, (second, third))) for name, first, second, third in rows]
    expect(run(verifier, *lower_arguments(opcodes, "halt", *rows)), 0, stdout=b"attach\ncleanup\ndetach\n")
    signed_operand = ("add_immediate", 0, 1, -(2**31))
    expect(run(verifier, *lower_arguments(opcodes, "halt", signed_operand, *(["halt"] * 2048))), 0)
    expect(run(verifier, *lower_arguments(opcodes, "halt", ("buffer_call", 0, 58, 25), ("buffer_call", 0, 58, 26))), 0)
    expect(run(verifier, *lower_arguments(opcodes, "halt", ("file_call", 0, 1, 33), ("file_call", 0, 1, 34),
                                         ("file_call", 0, 1, 35), ("socket_call", 0, 1, 27), ("socket_call", 0, 1, 28))), 0)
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
        (("object_allocate", 0, -1, 1), b"invalid operands"),
        (("object_allocate", 0, 1, -1), b"invalid operands"),
        (("object_get", 0, 1, -1), b"invalid operands"),
        (("object_put", 0, 1, 2**31), b"invalid operands"),
        (("object_class", 0, 1, 1), b"invalid operands"),
        (("state_read", 0, 63, 0), b"invalid operands"),
        (("state_read", 0, 1, 3), b"invalid operands"),
        (("state_seed", 0, 62, 8), b"invalid operands"),
        (("state_seed", 0, 1, 9), b"invalid operands"),
        (("state_capture", 63, 1, 0), b"invalid operands"),
        (("state_capture", 0, 63, 0), b"invalid operands"),
        (("state_capture", 0, 1, 1), b"invalid operands"),
        (("state_commit", 0, 1, 1), b"invalid operands"),
        (("record_mark", 64), b"invalid operands"),
        (("record_rewind", 0, 1), b"invalid operands"),
        (("trace_input", 0, 9), b"invalid operands"),
        (("trace_input", 0, 0, 1), b"invalid operands"),
        (("trace_input", 0, 3), b"invalid operands"),
        (("file_call", 0, 1, -1), b"invalid operands"),
        (("file_call", 0, 1, 2**31 - 1), b"invalid operands"),
        (("file_call", 0, 61, 5), b"invalid operands"),
        (("socket_call", 0, 1, -1), b"invalid operands"),
        (("socket_call", 0, 1, 2**31 - 1), b"invalid operands"),
        (("socket_call", 0, 63, 26), b"invalid operands"),
        (("socket_call", 0, 60, 24), b"invalid operands"),
        (("socket_call", 0, 61, 13), b"invalid operands"),
        (("sequence_call", 0, 1, -1), b"invalid operands"),
        (("sequence_call", 0, 1, 2**31 - 1), b"invalid operands"),
        (("sequence_call", 0, 62, 4), b"invalid operands"),
        (("table_call", 0, 1, -1), b"invalid operands"),
        (("table_call", 0, 1, 2**31 - 1), b"invalid operands"),
        (("table_call", 0, 62, 5), b"invalid operands"),
        (("bytes_call", 0, 1, -1), b"invalid operands"),
        (("bytes_call", 0, 1, 4), b"invalid operands"),
        (("bytes_call", 0, 62, 0), b"invalid operands"),
        (("command_call", 0, 1, -1), b"invalid operands"),
        (("command_call", 0, 1, 11), b"invalid operands"),
        (("command_call", 0, 61, 10), b"invalid operands"),
        (("shared_cell_call", 0, 1, -1), b"invalid operands"),
        (("shared_cell_call", 0, 1, 10), b"invalid operands"),
        (("shared_cell_call", 0, 62, 8), b"invalid operands"),
        (("shared_cell_call", 0, 62, 9), b"invalid operands"),
        (("shared_cell_call", 0, 63, 4), b"invalid operands"),
        (("raw_host_call", 0, 1, 3), b"invalid operands"),
        (("raw_host_call", 0, 61, 4), b"invalid operands"),
        (("resource_call", 2), b"target outside the instruction stream"),
        (("invoke", 0, 0, 0), b"invalid operands"),
        (("invoke", 0, 1, -1), b"invalid operands"),
        (("invoke", 0, 1, 10), b"invalid operands"),
        (("invoke", 0, 56, 9), b"invalid operands"),
        (("invoke", 0, 63, 2), b"invalid operands"),
        (("invoke", 2, 1, 1), b"target outside the instruction stream"),
        (("spawn", 0, 0, 1), b"invalid operands"),
        (("spawn", 0, 1, 9), b"invalid operands"),
        (("spawn", 0, 63, 2), b"invalid operands"),
        (("spawn_values", 0, 0, 0), b"invalid operands"),
        (("spawn_values", 0, -1, 0), b"invalid operands"),
        (("spawn_values", 0, 1, -1), b"invalid operands"),
        (("spawn_values", 0, 1, 1), b"invalid operands"),
        (("scope_values", 0, 0, 0), b"invalid operands"),
        (("scope_values", 0, 1, -1), b"invalid operands"),
        (("scope_join", 0, 64), b"invalid operands"),
        (("record_allocate", 0, -1), b"invalid operands"),
        (("record_get", 0, 1, 2**31), b"invalid operands"),
        (("record_put", 0, 64, 0), b"invalid operands"),
        (("bytes_length", 0, 1, 1), b"invalid operands"),
        (("bytes_at", 0, 1, 64), b"invalid operands"),
        (("buffer_call", 0, 1, -1), b"invalid operands"),
        (("buffer_call", 0, 1, 2**31 - 1), b"invalid operands"),
        (("buffer_call", 0, 59, 25), b"invalid operands"),
        (("buffer_call", 0, 59, 26), b"invalid operands"),
        (("buffer_call", 0, 61, 11), b"invalid operands"),
    )
    for instruction, issue in failures:
        expect(run(verifier, *lower_arguments(opcodes, "halt", instruction)), 2, b"lowered Core instruction 1: " + issue)
    expect(run(verifier, "41", "0", "0", "0"), 2, b"lowered Core instruction 0: unknown opcode")
    print(f"{profile}: {len(catalog)} lowered opcodes and {len(failures) + 1} lowered rejections PASS", flush=True)
    _, task = lower_sections(
        opcodes,
        ("main", ("lit", 1, 90), ("lit", 62, 41), ("lit", 63, 24), ("spawn", "worker", 62, 2),
         ("join", 0, 0), ("write", 0), ("write", 1), "halt"),
        ("worker", ("add", 0, 1, 2), "ret"),
    )
    task_image = work / "lowered-task-window"
    expect(run(verifier, "--link", X86_TARGET, task_image, "-1", "-1", "-1", *task), 0)
    expect(run(task_image), 0, stdout=b"AZ")
    check_lowered_native(profile, work, verifier, opcodes)
    check_shared_cell_runtime(profile, work, verifier, opcodes)
    check_state_capture(profile, work, verifier, opcodes)
    check_state_commit(profile, work, verifier, opcodes)
    check_record_scope(profile, work, verifier, opcodes)
    check_native_invocation(profile, work, verifier, opcodes)
    check_native_records(profile, work, verifier, opcodes)
    if profile == "release":
        check_compact_call_frames(work, verifier, opcodes)
        check_dead_slots(work, verifier, opcodes)
        check_required_float_effects(work, verifier, opcodes)
    check_owned_resource_diagnostics(profile, work, verifier, opcodes)
    check_native_bytes(profile, work, verifier, opcodes)
    check_native_buffer(profile, work, verifier, opcodes)
    check_native_utf8_decode(work, verifier, opcodes)
    check_native_command_pipe(profile, work, verifier, opcodes)


def check_native_utf8_decode(work, verifier, opcodes, *, target=X86_TARGET, runner=()):
    allocate, append, clear, read_token, scalar_at = 0, 5, 6, 17, 22
    _, arguments = lower_sections(opcodes,
        ("main", ("lit", 8, 64), ("buffer_call", 1, 8, allocate), ("lit", 9, 0), ("lit", 10, 256)),
        ("read_span", ("read", 5), ("lt", 8, 5, 9), ("jz", 8, "begin"), "halt"),
        ("begin", ("buffer_call", 8, 1, clear), ("read", 4), ("add_immediate", 4, 4, -1)),
        ("read_byte", ("jz", 5, "decode"), ("read", 2), ("buffer_call", 8, 1, append),
         ("add_immediate", 5, 5, -1), ("jmp", "read_byte")),
        ("decode", ("buffer_call", 3, 1, read_token), ("try", "invalid"), ("buffer_call", 7, 3, scalar_at),
         "endtry", ("add_immediate", 7, 7, 1), ("jmp", "emit")),
        ("invalid", ("lit", 8, -2101), ("eq", 8, 0, 8), ("jz", 8, "unexpected"), ("lit", 7, 0)),
        ("emit", ("and_immediate", 8, 7, 255), ("write", 8), ("div", 7, 7, 10),
         ("and_immediate", 8, 7, 255), ("write", 8), ("div", 7, 7, 10), ("write", 7), ("jmp", "read_span")),
        ("unexpected", "fail"),
    )
    spans, _ = utf8_cases()
    payload = bytearray()
    expected = bytearray()
    start = 0
    while start < len(spans):
        count = spans[start]
        data = spans[start + 1:start + 1 + count]
        start += count + 1
        for offset in range(-1, count + 1):
            scalar = 0
            if offset >= 0:
                for width in range(1, min(4, count - offset) + 1):
                    try:
                        decoded = data[offset:offset + width].decode()
                    except UnicodeDecodeError:
                        continue
                    if len(decoded) == 1:
                        scalar = ord(decoded) + 1
                        break
            payload.extend(bytes((count, offset + 1)) + data)
            expected.extend(scalar.to_bytes(3, "little"))
    image = work / "native-utf8-decode"
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image, input=payload), 0, stdout=expected)
    print(f"{target}: native UTF-8 scalar decoding matched {len(expected) // 3} Python results PASS", flush=True)


def check_native_bytes(profile, work, verifier, opcodes, *, target=X86_TARGET, runner=()):
    image = work / "byte-span-image"
    setup = (("record_allocate", 1, 2), ("lit", 2, 1), ("record_put", 1, 2, 0),
             ("lit", 2, 65), ("record_put", 1, 2, 1))
    cases = (
        ((), ("bytes_length", 4, 0), -22),
        ((("lit", 2, 1), ("add", 3, 1, 2)), ("bytes_equal", 4, 1, 3), -22),
        ((("lit", 3, -1),), ("bytes_at", 4, 1, 3), -2101),
        ((("lit", 3, 9), ("record_put", 1, 3, 0), ("record_allocate", 5, 2)),
         ("bytes_length", 4, 1), -22),
    )
    for extra, operation, status in cases:
        sections = (
            ("main", *setup, *extra, ("try", "catch", 0), operation, "endtry", "fail"),
            ("catch", ("lit", 1, 65 - status), ("add", 0, 0, 1), ("write", 0), "halt"),
        )
        _, arguments = lower_sections(opcodes, *sections)
        expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
        expect(run(*runner, image), 0, stdout=b"A")
    print(f"{profile}: {len(cases)} checked byte span failure paths PASS", flush=True)


def check_native_buffer(profile, work, verifier, opcodes, *, target=X86_TARGET, runner=()):
    import resource

    allocate, length, at, append, freeze, grow = 0, 1, 3, 5, 7, 8
    image = work / "native-buffer"
    setup = (("lit", 4, 1), ("buffer_call", 2, 4, allocate), ("lit", 3, 65),
             ("buffer_call", 1, 2, append))
    sections = (
        ("main", *setup, ("buffer_call", 4, 2, freeze),
         ("try", "catch", 0), ("buffer_call", 1, 2, length), "endtry", "fail"),
        ("catch", ("lit", 3, 2168), ("add", 0, 0, 3), ("bytes_length", 1, 4),
         ("lit", 3, 0), ("bytes_at", 1, 4, 3), ("write", 1), ("write", 0), "halt"),
    )
    _, arguments = lower_sections(opcodes, *sections)
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image), 0, stdout=b"AB")
    sections = (
        ("main", ("record_allocate", 2, 2), ("lit", 3, 0),
         ("try", "catch", 0), ("buffer_call", 1, 2, at), "endtry", "fail"),
        ("catch", ("lit", 3, 2167), ("add", 0, 0, 3), ("write", 0), "halt"),
    )
    _, arguments = lower_sections(opcodes, *sections)
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image), 0, stdout=b"A")
    attach = ("track_resource", 2, 1, 1)
    for skip_first in (False, True):
        branch = (("jmp", "second"),) if skip_first else ()
        sections = (
            ("main", *setup, *branch, attach, ("mov", 2, 2)),
            ("second", attach, ("release_scope", 1), ("buffer_call", 7, 4, allocate),
             ("buffer_call", 1, 7, length), ("jz", 1, "empty"), "fail"),
            ("empty", ("try", "stale", 0), ("buffer_call", 1, 2, length), "endtry", "fail"),
            ("stale", ("lit", 3, 2167), ("add", 0, 0, 3), ("write", 0), "halt"),
        )
        labels, arguments = lower_sections(opcodes, *sections)
        erased = b"" if skip_first else f"{labels['second']}\n".encode()
        expect(run(verifier, "--optimize", *arguments), 0, stdout=erased)
        expect(run(verifier, "--link-optimized", target, image, "-1", "-1", "-1", *arguments), 0)
        expect(run(*runner, image), 0, stdout=b"A")
    check_reissued_buffer(work, verifier, opcodes, target=target, runner=runner)
    for capacity, status in ((-1, -2101), (1024**3, -12)):
        sections = (
            ("main", *setup, ("lit", 3, capacity),
             ("try", "catch", 0), ("buffer_call", 5, 2, grow), "endtry", "fail"),
            ("catch", ("lit", 6, 66 - status), ("add", 0, 0, 6), ("lit", 3, 0),
             ("buffer_call", 1, 2, at), ("write", 1), ("write", 0), "halt"),
        )
        _, arguments = lower_sections(opcodes, *sections)
        expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
        limit = 512 * 1024 * 1024
        expect(run(*runner, image, preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_AS, (limit, limit))), 0, stdout=b"AB")
    print(f"{profile}: native buffer checks handles and preserves data on rejected growth PASS", flush=True)

    read_pipe = 31
    arguments = lower_arguments(opcodes, ("lit", 4, 3), ("buffer_call", 2, 4, allocate),
                                ("lit", 3, 65), ("buffer_call", 4, 2, append),
                                ("lit", 1, 0), ("lit", 3, 2), ("file_call", 4, 1, read_pipe),
                                ("buffer_call", 4, 2, freeze),
                                ("lit", 3, 0), ("bytes_at", 1, 4, 3), ("write", 1),
                                ("lit", 3, 1), ("bytes_at", 1, 4, 3), ("write", 1),
                                ("lit", 3, 2), ("bytes_at", 1, 4, 3), ("write", 1), "halt")
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image, input=b"BC"), 0, stdout=b"ABC")
    open_read, close, read_directory = 0, 11, 24
    sections = (
        ("main", ("record_allocate", 1, 2), ("lit", 2, 1), ("record_put", 1, 2, 0),
         ("lit", 2, ord(".")), ("record_put", 1, 2, 1), ("file_call", 1, 1, open_read),
         ("lit", 3, 4096), ("buffer_call", 2, 3, allocate), ("file_call", 4, 1, read_directory),
         ("jz", 4, "failed"), ("buffer_call", 5, 2, length), ("eq", 0, 4, 5), ("jz", 0, "failed"),
         ("file_call", 0, 1, close), ("lit", 0, 65), ("write", 0), "halt"),
        ("failed", "fail"),
    )
    _, arguments = lower_sections(opcodes, *sections)
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image, cwd=work), 0, stdout=b"A")
    print(f"{profile}: buffered pipes and directory reads match expected output PASS", flush=True)
    check_native_file_streams(profile, work, verifier, opcodes, target=target, runner=runner)


def check_reissued_buffer(work, verifier, opcodes, *, target, runner):
    allocate, length, at, append, freeze, grow = 0, 1, 3, 5, 7, 8
    image = work / "reissued-buffer"
    offset_mask = 2**35 - 8
    _, arguments = lower_sections(opcodes,
        ("main", ("record_mark", 10), ("lit", 4, 1), ("buffer_call", 2, 4, allocate),
         ("track_resource", 2, 1, 1), ("release_scope", 1), ("record_rewind", 10),
         ("buffer_call", 7, 4, allocate), ("eq", 6, 2, 7), ("jz", 6, "first-reissue"), "fail"),
        ("first-reissue", ("lit64", 13, offset_mask & (2**32 - 1), offset_mask >> 32),
         ("uand", 6, 7, 13), ("eq", 6, 2, 6), ("jz", 6, "bad"),
         ("try", "stale-first", 0), ("buffer_call", 1, 2, length), "endtry", "fail"),
        ("stale-first", ("lit", 6, -2102), ("eq", 6, 0, 6), ("jz", 6, "bad"),
         ("track_resource", 7, 1, 1), ("lit", 8, 65), ("buffer_call", 1, 7, append),
         ("record_allocate", 1, 2), ("lit", 8, 33), ("buffer_call", 5, 7, grow),
         ("eq", 6, 7, 5), ("jz", 6, "bad"), ("lit", 8, 0),
         ("buffer_call", 1, 7, at), ("write", 1), ("buffer_call", 9, 7, freeze),
         ("release_scope", 1), ("buffer_call", 11, 4, allocate),
         ("eq", 6, 7, 11), ("jz", 6, "second-reissue"), "fail"),
        ("second-reissue", ("uand", 6, 11, 13), ("eq", 6, 2, 6), ("jz", 6, "bad"),
         ("try", "stale-second", 0), ("buffer_call", 1, 7, length), "endtry", "fail"),
        ("stale-second", ("lit", 6, -2102), ("eq", 6, 0, 6), ("jz", 6, "bad"),
         ("lit", 12, 66), ("buffer_call", 1, 11, append), ("lit", 12, 0),
         ("buffer_call", 1, 11, at), ("write", 1), ("lit", 3, 0),
         ("bytes_at", 1, 9, 3), ("write", 1), "halt"),
        ("bad", "fail"),
    )
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image), 0, stdout=b"ABA")


def check_native_file_streams(profile, work, verifier, opcodes, *, target, runner, suffix=""):
    allocate, append, read_stdin, write_stdout = 0, 5, 13, 14
    image = work / f"native-file-streams{suffix}"
    arguments = lower_arguments(opcodes, ("lit", 4, 3), ("buffer_call", 2, 4, allocate),
                                ("lit", 3, 65), ("buffer_call", 0, 2, append),
                                ("lit", 3, 2), ("file_call", 0, 2, read_stdin),
                                ("lit", 3, 0), ("lit", 4, 3), ("file_call", 0, 2, write_stdout), "halt")
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image, input=b"\x00\xff"), 0, stdout=b"A\x00\xff")
    print(f"{profile}: typed standard streams preserve binary bytes PASS", flush=True)


def check_native_command_pipe(profile, work, verifier, opcodes, *, target=X86_TARGET, runner=(), suffix=""):
    pipe, nonblocking, close, poll = 0, 2, 3, 8
    allocate, append, write_buffer, read_pipe, write_stdout = 0, 5, 7, 31, 14
    file_slot, buffer_slot = 10, 11
    image = work / f"native-command-pipe{suffix}"
    _, arguments = lower_sections(opcodes, (
        "main", ("lit", 17, 0),
        ("command_call", 0, 0, pipe), ("lit64", 18, 0, 1),
        ("div", 1, 0, 18), ("rem", 2, 0, 18),
        ("command_call", 14, 1, nonblocking), ("eq", 14, 14, 17), ("jz", 14, "bad"),
        # Adapt the write end to the typed writer at the Core boundary.
        *native_file_descriptor(file_slot, 2, 14),
        ("lit", 16, 1), ("buffer_call", buffer_slot, 16, allocate),
        ("lit", 12, 65), ("buffer_call", 14, buffer_slot, append),
        ("lit", 12, 0), ("lit", 13, 1), ("file_call", 14, file_slot, write_buffer),
        ("lit", 15, 1), ("eq", 14, 14, 15), ("jz", 14, "bad"),
        # The writer remains open, so poll must report available data.
        ("mov", 20, 1), ("lit", 21, -1), ("lit", 22, -1), ("lit", 23, 0),
        ("command_call", 24, 20, poll), ("eq", 24, 24, 15), ("jz", 24, "bad"),
        ("mov", 30, 1), ("buffer_call", 31, 16, allocate), ("lit", 32, 1),
        ("file_call", 14, 30, read_pipe), ("eq", 14, 14, 15), ("jz", 14, "bad"),
        ("command_call", 14, 2, close), ("eq", 14, 14, 17), ("jz", 14, "bad"),
        ("command_call", 14, 1, close), ("eq", 14, 14, 17), ("jz", 14, "bad"),
        ("lit", 32, 0), ("lit", 33, 1), ("file_call", 14, 31, write_stdout), "halt",
    ), ("bad", "fail"))
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image), 0, stdout=b"A")
    print(f"{profile}: poll detects data before writer closes and the pipe preserves it PASS", flush=True)


def check_native_invocation(profile, work, verifier, opcodes):
    cases = (
        (
            ("main", ("lit", 1, 65), ("lit", 2, 66), ("lit", 3, 67), ("lit", 63, 68),
             ("invoke", "body", 2, 2), ("write", 1), ("write", 2), ("write", 63), ("write", 0), "halt"),
            ("body", ("diag", 1), ("diag", 2), ("mov", 0, 2), "ret"),
            (0, b"ABDC", b"BC"),
        ),
        (
            ("main", ("lit", 1, 65), ("lit", 63, 66), ("try", "catch"), ("invoke", "body", 63, 1),
             "endtry", "halt"),
            ("body", ("throw", 1)),
            ("catch", ("write", 1), ("write", 0), "halt"),
            (0, b"AB", b""),
        ),
        (
            ("main", ("lit", 1, 65), ("lit", 55, 66), ("lit", 63, 67), ("try", "catch"),
             ("invoke", "body", 55, 9), "endtry", "fail"),
            ("body", ("diag", 1), ("throw", 9)),
            ("catch", ("write", 1), ("write", 0), "halt"),
            (0, b"AC", b"B"),
        ),
    )
    image = work / "invoke-image"
    for *sections, expected in cases:
        _, arguments = lower_sections(opcodes, *sections)
        expect(run(verifier, "--link", X86_TARGET, image, "-1", "-1", "-1", *arguments), 0)
        result = run(image)
        assert (result.returncode, result.stdout, result.stderr) == expected, result
    print(f"{profile}: overlapping Core argument window and framed unwind PASS", flush=True)


def check_storage(profile, work, compiler):
    image = work / "core-storage"
    flags = ("--release",) if profile == "release" else ()
    build = run(work / "seed", *flags, "--manifest-path", ROOT / "aila.toml",
                ROOT / "tests/core_storage.aila", "-o", image)
    assert build.returncode == 0, (build.args, build.stderr)
    expect(run(image), 0)
    expect(run(compiler, "source", "compile", ROOT / "tests/core_storage.aila", image,
               "--manifest-path", ROOT / "aila.toml"), 0)
    expect(run(image), 0)
    print(f"{profile}: four Core storage segments and exhaustion with both compilers PASS", flush=True)


def check_elf(image):
    assert image[:7] == b"\x7fELF\x02\x01\x01"
    assert struct.unpack_from("<HHI", image, 16) == (2, 62, 1)
    entry, table = struct.unpack_from("<QQ", image, 24)
    header_bytes, program_bytes, segments = struct.unpack_from("<HHH", image, 52)
    assert (header_bytes, program_bytes, segments) == (64, 56, 3)
    rx, rw, stack = [struct.unpack_from("<II6Q", image, table + segment * program_bytes) for segment in range(3)]
    assert rx[:2] == (1, 5) and rw[:2] == (1, 6) and stack[:2] == (0x6474e551, 6)
    assert rx[2] == 0 and rx[3] <= entry < rx[3] + rx[5] and rx[5] == rx[6]
    assert rw[2] == len(image) and rw[3] == rx[3] + rw[2] and rw[5] == 0 and rw[6] > 8 * 1024 * 1024
    assert rw[2] % rw[7] == 0 and rx[5] <= rw[2]
    prologue = entry - rx[3]
    assert image[prologue:prologue + 3] == b"\x4c\x8d\x3d"
    displacement, = struct.unpack_from("<i", image, prologue + 3)
    assert entry + 7 + displacement == rw[3]


def source_json(result):
    assert result.returncode == 2 and not result.stdout, result
    records = result.stderr.splitlines()
    assert len(records) == 1 and result.stderr.endswith(b"\n"), result
    record = json.loads(records[0])
    assert record["severity"] == "error", record
    return record


def check_source_json(work, command, *, seed=None):
    source = work / "исходник 🚀.aila"
    draft = work / "diagnostic-image"
    explicit = ("--target", "x86_64-unknown-linux-gnu")
    json_flag = "--diagnostics=json"

    def report(*arguments):
        return source_json(run(*command, *arguments, json_flag, cwd=work))

    def basename(path):
        return path.replace("\\", "/").rsplit("/", 1)[-1]

    source.write_bytes(b"/* UTF-8 */\r\nfunction f() {\r\n")
    eof = report("source", "check", source.name, *explicit)
    point = {"line": 3, "column": 1}
    assert eof == {
        "severity": "error",
        "code": "AIL002",
        "path": source.name,
        "range": {"start": point, "end": point},
        "message": "unexpected punctuation or end of input",
        "target": explicit[1],
    }, eof
    if seed is not None:
        old = source_json(run(seed, "--check", source, *explicit, json_flag, cwd=work))
        old["path"] = basename(old["path"])
        assert eof == old, (eof, old)

    source.write_bytes('write("ё🚀"); #[if target=linux]\r\n'.encode())
    conditional = report("source", "check", source.name, *explicit)
    assert conditional["code"] == "CFG004" and conditional["target"] == explicit[1], conditional
    assert conditional["range"] == {
        "start": {"line": 1, "column": 14}, "end": {"line": 1, "column": 16},
    }, conditional

    module = work / "diagnostic-module.aila"
    module.write_text("export function f() { return missing; }\n")
    source.write_text('import { f } from "./diagnostic-module.aila";\nf();\n')
    draft.write_bytes(b"previous artifact")
    unresolved = report(source.name, "-o", draft.name, *explicit)
    assert basename(unresolved["path"]) == module.name, unresolved
    assert unresolved["code"] == "AIL007" and unresolved["message"] == "unknown variable 'missing'", unresolved
    assert draft.read_bytes() == b"previous artifact"
    if seed is not None:
        old = source_json(run(seed, "--check", source, *explicit, json_flag, cwd=work))
        old["path"] = basename(old["path"])
        unresolved["path"] = basename(unresolved["path"])
        assert unresolved == old, (unresolved, old)

    source.write_text(
        "class Item {\n"
        "    value: i64;\n"
        "    init(value: i64) { self.value = value; }\n"
        "    public method read(view self) -> i64 { return self.value; }\n"
        "}\n"
        "function consume(take item: Item) { item.read(); }\n"
        "const item = new Item(42);\n"
        "consume(give item);\n"
        "write(item.read());\n")
    ownership = report("--check", source.name)
    assert ownership["code"] == "OWN007" and ownership["message"].endswith("'item'"), ownership
    note, = ownership["related"]
    assert note == {
        "path": ownership["path"], "message": "resource transferred here",
        "range": {"start": {"line": 8, "column": 9}, "end": {"line": 8, "column": 10}},
    }, ownership

    source.write_text("write(65);\n")
    original = source.read_bytes()
    alias = report(source.name, "-o", source.name)
    assert alias["code"] == "CLI002" and source.read_bytes() == original, alias
    expect(run(*command, "--check", source.name, json_flag, cwd=work), 0)

    manifest = work / "diagnostics.toml"
    manifest.write_text('[package]\nname = "fixture"\nversion = "1"\nunknown = "value"\n')
    invalid = report(source.name, "--check", "--manifest-path", manifest.name)
    assert invalid["code"].startswith("PKG") and basename(invalid["path"]) == manifest.name, invalid

    missing = report("source", "check", "missing-input.aila")
    assert missing == {
        "severity": "error", "code": "CLI003", "path": "missing-input.aila", "range": None,
        "message": "ailac: cannot inspect the source file",
    }, missing
    print("source JSON: lexical range, conditional target, imported diagnostic, ownership note, publication and manifest PASS",
          flush=True)


def check_state_snapshots(profile, work, compiler, flags, *, target=(), runner=(), suffix=""):
    source = ROOT / "tests/state_snapshots.aila"
    image = work / f"state-snapshots{suffix}"
    for tool, target_args, prefix in ((work / "seed", (), ()), (compiler, target, runner)):
        expect(run(tool, *flags, *target_args, "--safe", source, "-o", image), 0)
        expect(run(*prefix, image), 0, stdout=b"state snapshots ok\n")

    main = work / "state-main.aila"
    unit = work / "state-unit.aila"
    declaration = "record Fact { value: i64 } state Facts[i64]: Fact;\n"
    unit.write_text(declaration + """
export function save(value: i64) { Facts.seed(1, Fact { value: value }); }
export function load() -> i64 { return Facts[1].value; }
""")
    main.write_text('import { save, load } from "./state-unit.aila";\n' + declaration + """
Facts.seed(1, Fact { value: 30 });
save(35);
write(Facts[1].value + load());
""")
    for tool, target_args, prefix in ((work / "seed", (), ()), (compiler, target, runner)):
        expect(run(tool, *flags, *target_args, "--safe", main, "-o", image), 0)
        expect(run(*prefix, image), 0, stdout=b"A")
    print(f"{profile} {target[-1] if target else X86_TARGET}: shared state, copied snapshots and unit identity PASS", flush=True)


def check_state_transitions(profile, work, compiler, flags, *, target=(), runner=(), suffix=""):
    seed = work / "seed"
    image = work / f"state-transition{suffix}"
    sources = (
        (ROOT / "tests/state_transitions.aila", b"state transitions ok\n", b""),
        (ROOT / "tests/state_helpers.aila", b"state helpers ok\n", b""),
        (ROOT / "tests/state_properties.aila", b"state properties ok\n",
         b"StateProperty: position_stays_fresh\nStateProperty: point_is_bounded\n"
         b"StateProperty: positive_insert\nStateProperty: reject_after_denied_change\n"),
        (ROOT.parent / "tests/native/state-permissions.aila", b"state permissions ok\n", b""),
        (ROOT.parent / "tests/native/state-helpers.aila", b"helper rights ok\n", b""),
        (ROOT.parent / "tests/native/state-read-capture.aila", b"", b""),
    )
    unit = work / "transition-unit.aila"
    unit.write_text("""
record Item { value: i64 }
state Items[i64]: Item;
export function seedItem() { Items.seed(1, Item { value: 64 }); }
export transition increment(key: i64) -> i64
    reads Items[key]
    writes Items[key].value
{
    change Items[key] as draft { draft.value = draft.value + 1; }
    return Items[key].value;
}
property increments_on_return on increment(alias)
    require after.Items[alias].value === before.Items[alias].value + 1;
""")
    main = work / "transition-main.aila"
    main.write_text('import { seedItem, increment } from "./transition-unit.aila";\nseedItem(); write(increment(1));\n')
    standalone = work / "state-intersection.aila"
    standalone.write_text('const empty = Bytes("");\nif (state.intersects(empty, empty)) { fail(); }\nwrite(65);\n')
    for source, output, diagnostic in (*sources, (main, b"A", b""), (standalone, b"A", b"")):
        expect(run(seed, *flags, "--safe", source, "-o", image), 0)
        reference = run(image)
        assert (reference.returncode, reference.stdout, reference.stderr) == (0, output, diagnostic), (source, reference)
        expect(run(compiler, *flags, *target, "--safe", source, "-o", image), 0)
        candidate = run(*runner, image)
        assert (candidate.returncode, candidate.stdout, candidate.stderr) == (0, output, diagnostic), (source, candidate)
    print(f"{profile} {target[-1] if target else X86_TARGET}: transitions, helpers, properties and dependencies match the oracle PASS", flush=True)
    if target:
        return

    prefix = "record Item { count: i64, point: i64 }\nstate Items[i64]: Item;\n"
    cases = (
        ("transition update(key) reads Items[key + 1] {}", "STATE006"),
        ("transition update(key) reads Unknown[key] {}", "STATE007"),
        ("transition update(key) reads Items[key] writes Items[key].count\n"
         "{ change Items[key] as draft { draft.point = 2; } }", "STATE008"),
        ("transition update(key) writes Items[key].count\n"
         "{ Items.insert(key, Item { count: 0, point: 0 }); }", "STATE008"),
        ("transition update(key) reads Items[key] writes Items[key].count\n"
         "{ change Items[key] as draft { const snapshot = draft; } }", "STATE009"),
        ("transition update() { external(); }\nfunction external() { write(65); }", "STATE011"),
        ("transition update() { further(); }\nfunction further() { inner(); }\ntransition inner() {}", "STATE011"),
        ("function inspect(key) reads Items[key] { return Items[key].count; }\ninspect(1);", "STATE013"),
        ("function inspect(key) reads Items[key] { return Items[key].count; }\n"
         "const worker = spawn inspect(1);\njoin(worker);", "STATE013"),
        ("transition update(key) reads Items[key] writes Items[key].count { stage(key); }\n"
         "function stage(key) reads Items[key] writes Items[key].point { change Items[key] as draft { draft.point = 2; } }", "STATE014"),
        ("record Keys { first: i64, second: i64 }\ntransition update(keys: Keys) reads Items[keys.first] { inspect(keys); }\n"
         "function inspect(keys: Keys) reads Items[keys.second] { return Items[keys.second].count; }", "STATE014"),
        ("transition update(key) reads Items[key] { inspect(key + 0); }\n"
         "function inspect(key) reads Items[key] { return Items[key].count; }", "STATE014"),
        ("function inspect(key) reads Items[key] { write(65); }", "STATE011"),
        ("class Reader { init() {} public method inspect(view self, key: i64) reads Items[key] { return Items[key].count; } }\n"
         "const reader = new Reader();\nreader.inspect(1);", "STATE013"),
        ("protocol Reader { method inspect(view self, key: i64); }\n"
         "class RecordReader { init() {} public method inspect(view self, key: i64) reads Items[key] { return Items[key].count; } }\n"
         "impl Reader for RecordReader;", "OOP035"),
        ("property valid on missing(k) require true;", "STATE012"),
        ("function zero(k) {}\nproperty valid on zero(k) require true;", "STATE012"),
        ("property valid on update(k) require true;\ntransition update(key) {}", "STATE012"),
        ("transition update(key) {}\nproperty valid on update() require true;", "AIL003"),
        ("transition update(key) {}\nproperty valid on update(k, extra) require true;", "AIL002"),
        ("transition update(first, second) {}\nproperty valid on update(k, k) require true;", "AIL009"),
        ("transition update(key) {}\nproperty valid on update(k) require true;\n"
         "property valid on update(k) require true;", "AIL010"),
        ("transition update(key) {}\nproperty valid on update(k) require before.Unknown.has(k);", "STATE007"),
        ("transition update(key) {}\nproperty valid on update(k) require before.Items.has(k);", "STATE008"),
        ("transition update(key) reads Items[key] {}\nproperty valid on update(k) require before.Items.version(k) === 0;", "STATE004"),
        ("transition update(key) {}\nproperty valid on update(k) require external();\n"
         "function external() { write(65); return true; }", "STATE011"),
        ("transition update(key) reads Items[key] writes Items[key].count {}\n"
         "function mutate(k) writes Items[k].count { return 1; }\nproperty valid on update(k) require mutate(k);", "STATE014"),
        ("transition update(key) inserts Items[key] {}\n"
         "property valid on update(k) require Items.insert(k, Item { count: 1, point: 1 });", "STATE005"),
        ("state.captureReads();", "STATE005"),
        ("state.finishReads();", "STATE005"),
        ("state.changes();", "STATE005"),
        ("state.captureReads(1);", "AIL002"),
        ('state.intersects();', "AIL004"),
        ('state.intersects(Bytes(""));', "AIL002"),
        ('state.intersects(Bytes(""), Bytes(""), 1);', "AIL002"),
        ('state.intersects(1, Bytes(""));', "TYPE001"),
        ('Items.watches(Bytes(""), Bytes(""));', "TYPE001"),
        ('Items.watches();', "AIL004"),
        ('Items.watches(Bytes(""));', "AIL002"),
        ('Items.watches(Bytes(""), 1, 2);', "AIL002"),
        ('transition update() {}\nproperty invalid on update() require state.changes() === Bytes("");', "STATE005"),
    )
    for body, code in cases:
        main.write_text(prefix + body + "\n")
        messages = []
        for tool in (seed, compiler):
            previous = b"existing program"
            image.write_bytes(previous)
            result = run(tool, *flags, "--diagnostics=json", main, "-o", image)
            assert result.returncode == 2 and not result.stdout and image.read_bytes() == previous, (body, result)
            report = json.loads(result.stderr)
            assert report["code"] == code and report["path"] == str(main), (body, report)
            messages.append((report["range"]["start"], report["message"]))
        assert messages[0] == messages[1], (body, messages)
    print(f"{profile}: {len(cases)} state use diagnostics match the pinned compiler PASS", flush=True)


def check_trace_outputs(profile, work, compiler, flags, *, target=(), runner=(), suffix=""):
    seed = work / "seed"
    image = work / f"trace-output{suffix}"
    typed = work / "trace-scalars.aila"
    (work / "trace-enum.aila").write_text("export enum Status { Ready, Waiting }\n")
    typed.write_text("""
import { Status as Phase } from "./trace-enum.aila";
type Small = distinct u8;
enum Answer { Yes, No }
record Empty schema "trace.empty" version 4 {}
record Sample schema "датчик" version 2 {
    boolean @2: bool, small @1: Small, unsigned @3: u64,
    real @4: f64, fraction @5: f32, negative @6: i64 = -17,
    truth @7: Truth3 = Truth3.Maybe, answer @8: Answer = Answer.No,
    phase @9: Phase, empty @10: Empty
}
trace.write(sample(Truth3.No, Phase.Waiting));
trace.write(sample(Truth3.Maybe, Phase.Ready));
trace.write(sample(Truth3.Yes, Phase.Waiting));
if (trace.observe(observe()) !== 0) { fail(); }

function sample(truth: Truth3, phase: Phase) -> Sample {
    return Sample { boolean: true, small: Small(255u8), unsigned: 18446744073709551615u64,
        real: 1.25, fraction: -0.5f32, negative: 0 - 2147483648 * 4294967295 - 2147483647 - 1,
        truth: truth, answer: Answer.Yes, phase: phase, empty: Empty {} };
}
function observe() -> Sample { write(79); return sample(Truth3.Yes, Phase.Ready); }
""")
    for source in (ROOT.parent / "tests/native/trace-write.aila", typed):
        expect(run(seed, *flags, "--safe", source, "-o", image), 0)
        reference = run(image)
        assert reference.returncode == 0 and not reference.stderr and reference.stdout.startswith(b"AILTR\x01"), reference
        if source == typed:
            assert reference.stdout.endswith(b"O"), reference
        expect(run(compiler, *flags, *target, "--safe", source, "-o", image), 0)
        candidate = run(*runner, image)
        assert (candidate.returncode, candidate.stdout, candidate.stderr) == (0, reference.stdout, b""), (source, candidate)

    print(f"{profile} {target[-1] if target else X86_TARGET}: AILTR writers and ordinary observations match the oracle byte for byte PASS", flush=True)
    if target:
        return

    cases = (
        ("trace.write(1);", "SCHEMA004"),
        ("trace.observe(1);", "SCHEMA004"),
        ("trace.write();", "AIL004"),
        ("trace.observe(1, 2);", "AIL002"),
        ("record Hidden { x:i64 }\ntrace.write(Hidden { x:1 });", "SCHEMA004"),
        ('record Hidden { x:i64 }\nrecord Public schema "child" version 1 { point @1: Hidden }\n'
         'trace.write(Public { point: Hidden { x: 1 } });', "SCHEMA004"),
        ('record Public schema "child" version 1 { content @1: Bytes }\n'
         'trace.write(Public { content: Bytes("a") });', "SCHEMA010"),
        ('record Old schema "field" version 1 { amount @1: i64 }\n'
         'record New schema "field" version 2 { amount @1: u32 }', "SCHEMA002"),
        ('record New schema "field" version 3 { again @1: i64 }\n'
         'record Middle schema "field" version 2 { keep @2: i64 }\n'
         'record Old schema "field" version 1 { amount @1: i64 }', "SCHEMA003"),
        ('enum Family { A, B }\nrecord Public schema "child" version 1 { value @1: Family = 1 }', "ENUM005"),
        ('enum Family { A, B }\nrecord Public schema "child" version 1 { value @1: Family = Family.Z }', "ENUM001"),
        ('enum Family { A, B }\nrecord Public schema "child" version 1 { value @1: i64 = Family.A }', "SCHEMA001"),
        ('record Public schema "child" version 1 { value @1: i64 }\n'
         'transition block() { trace.observe(Public { value: 1 }); }', "STATE011"),
    )
    for program, code in cases:
        typed.write_text(program + "\n")
        results = []
        for tool in (seed, compiler):
            image.write_bytes(b"previous output")
            refused = run(tool, *flags, "--safe", "--diagnostics=json", typed, "-o", image)
            assert refused.returncode == 2 and not refused.stdout and image.read_bytes() == b"previous output", refused
            diagnostic = json.loads(refused.stderr)
            assert diagnostic["code"] == code and diagnostic["path"] == str(typed), (program, diagnostic)
            results.append((diagnostic["range"]["start"], diagnostic["message"]))
        assert results[0] == results[1], (program, results)
    print(f"{profile}: {len(cases)} matching trace schema and output diagnostics PASS", flush=True)


def check_trace_inputs(profile, work, compiler, flags, *, target=(), runner=(), suffix=""):
    seed = work / "seed"
    writer = work / "trace-reference-writer"
    source = work / "trace-input.aila"
    image = work / f"trace-input{suffix}"
    reference = work / "trace-reference-reader"
    expect(run(seed, *flags, "--safe", ROOT.parent / "tests/native/trace-write.aila", "-o", writer), 0)
    original = run(writer)
    assert original.returncode == 0 and not original.stderr, original
    data = original.stdout

    def compare(program, cases, *, arguments=(), safe=True):
        source.write_text(program)
        mode = ("--safe",) if safe else ()
        expect(run(seed, *flags, *mode, source, "-o", reference), 0)
        expect(run(compiler, *flags, *target, *mode, source, "-o", image), 0)
        for payload, output, error in cases:
            expected_error = f"uncaught exception: {error}\n".encode() if error else b""
            for command in ((reference,), (*runner, image)):
                outcome = run(*command, *arguments, input=payload)
                assert (outcome.returncode, outcome.stdout, outcome.stderr) == (2 if error else 0, output, expected_error), (
                    source, len(payload), outcome
                )

    read_source = (ROOT.parent / "tests/native/trace-read.aila").read_text()
    peek = "if (!trace.more() || !trace.more()) { fail(); }\n"
    reader = read_source.replace("const first =", peek + "const first =").replace("const second =", peek + "const second =")
    reader = reader.replace('write("transport trace ok', 'if (trace.more() || trace.more()) { fail(); }\nwrite("transport trace ok')
    compare(reader, ((data, b"transport trace ok\n", 0),))
    compare(reader.replace(peek, "if (!trace.more() || read() !== 90 || !trace.more()) { fail(); }\n", 1),
            ((data[:1] + b"Z" + data[1:], b"transport trace ok\n", 0),))
    compare('if (trace.more() || trace.more()) { fail(); }\nwrite(65);\n', ((b"", b"A", 0),))

    saved_trace = work / "replacement trace"
    saved_trace.write_bytes(data)
    missing = work / "missing trace"
    redirect = """
if (!trace.more() || !trace.more() || argument(1, 1000) <= 0 || argument(2, 6000) <= 0) { fail(); }
try { inputFrom(6000); fail(); } catch (reason) { if (reason !== -1013) { throw reason; } }
"""
    compare(redirect + read_source, ((data, b"transport trace ok\n", 0),),
            arguments=(saved_trace, missing), safe=False)
    compare(redirect + "inputFrom(1000);\n" + read_source, ((b"X", b"transport trace ok\n", 0),),
            arguments=(saved_trace, missing), safe=False)

    name_offset = len(b"AILTR\x01") + 4
    version_offset = name_offset + len(b"transport.position")
    recent = data[:version_offset] + struct.pack("<I", 3)
    renamed = data.replace(b"measured_at", b"measurement", 1)
    child_name = b"transport.point"
    child_prefix = b"AILTR\x01" + struct.pack("<I", len(child_name)) + child_name
    child_revision = data.index(child_prefix) + len(child_prefix)
    wrong_child = data[:child_revision] + struct.pack("<I", 2) + data[child_revision + 4:]
    compare(read_source, (
        (b"", b"", -2001),
        (b"BAD!", b"", -2001),
        (data[:5], b"", -2001),
        (data[:name_offset] + b"X", b"", -2002),
        (recent, b"", -2002),
        (renamed, b"", -2002),
        (wrong_child, b"", -2002),
        (data[:-1], b"", -2001),
    ))
    compare(read_source.replace(" = -7", ""), ((data, b"", -2002),))
    removed_child = read_source.split("const first =", 1)[0] + """
record PositionWithoutPoint schema "transport.position" version 3 { vehicle @1: VehicleId, time @2: MeasuredAt }
const position = trace.read(PositionWithoutPoint);
if ((position.vehicle as i64) !== 12 || (position.time as i64) !== 100) { fail(); }
"""
    compare(removed_child, ((data, b"", 0), (wrong_child, b"", -2002)))

    pair = 'record Pair schema "trace.pair" version 1 { left @1: i64, right @2: i64 }\n'
    source.write_text(pair + "trace.write(Pair { left: 65, right: 66 });\n")
    expect(run(seed, *flags, "--safe", source, "-o", writer), 0)
    ordered = run(writer)
    assert ordered.returncode == 0 and not ordered.stderr, ordered
    header, left, right = ordered.stdout[:-24], ordered.stdout[-24:-12], ordered.stdout[-12:]
    compare(pair + "const pair = trace.read(Pair); write(pair.left); write(pair.right);\n", (
        (header + right + left, b"AB", 0),
        (header + left + left, b"", -2001),
        (header + struct.pack("<I", 3), b"", -2001),
    ))

    choices = 'enum Choice { Yes, No }\nrecord Selected schema "trace.choice" version 1 { answer @1: Choice }\n'
    source.write_text(choices + "trace.write(Selected { answer: Choice.No });\n")
    expect(run(seed, *flags, "--safe", source, "-o", writer), 0)
    selected = run(writer)
    assert selected.returncode == 0 and not selected.stderr, selected
    compare(choices + "if (trace.read(Selected).answer !== Choice.No) { fail(); }\n", (
        (selected.stdout, b"", 0),
        (selected.stdout[:-8] + struct.pack("<q", 3), b"", -2001),
    ))
    print(f"{profile} {target[-1] if target else X86_TARGET}: AILTR lookahead, input switching, schema evolution and bad frames match the oracle PASS", flush=True)

    if target:
        return
    cases = (
        ("trace.read(i64);", "SCHEMA004"),
        ("trace.read();", "AIL003"),
        ("trace.more(1);", "AIL002"),
        ('record Local { value: i64 }\ntrace.read(Local);', "SCHEMA004"),
        ('transition unavailable() { trace.more(); }', "STATE011"),
    )
    for program, code in cases:
        source.write_text(program + "\n")
        observed = []
        for tool in (seed, compiler):
            image.write_bytes(b"previous output")
            refused = run(tool, *flags, "--safe", "--diagnostics=json", source, "-o", image)
            assert refused.returncode == 2 and not refused.stdout and image.read_bytes() == b"previous output", refused
            diagnostic = json.loads(refused.stderr)
            assert diagnostic["code"] == code and diagnostic["path"] == str(source), (program, diagnostic)
            observed.append((diagnostic["range"]["start"], diagnostic["message"]))
        assert observed[0] == observed[1], (program, observed)
    print(f"{profile}: {len(cases)} matching trace input diagnostics PASS", flush=True)


def check_trace_migrations(profile, work, compiler, flags, *, target=(), runner=(), suffix=""):
    seed = work / "seed"
    source = work / "trace-migrations.aila"
    writer = work / "migration-writer"
    reference = work / "migration-reference"
    image = work / f"migration-candidate{suffix}"

    def frame(program, data=b""):
        source.write_text(program)
        expect(run(seed, *flags, "--safe", source, "-o", writer), 0)
        sample = run(writer, input=data)
        assert sample.returncode == 0 and not sample.stderr, sample
        return sample.stdout

    def compare(program, cases):
        source.write_text(program)
        expect(run(seed, *flags, "--safe", source, "-o", reference), 0)
        expect(run(compiler, *flags, *target, "--safe", source, "-o", image), 0)
        for data, status, output, report in cases:
            for command in ((reference,), (*runner, image)):
                outcome = run(*command, input=data)
                assert (outcome.returncode, outcome.stdout, outcome.stderr) == (status, output, report), (
                    command, data, outcome
                )

    old_pair = 'record OldPair schema "trace.pair" version 1 { left @1: i64, right @2: i64 }\n'
    pair = frame(old_pair + "trace.write(OldPair { left: 11, right: 22 });")
    chain = old_pair + """
record PairWithSum schema "trace.pair" version 2 { left @1: i64, right @2: i64, sum @3: i64 }
record Pair schema "trace.pair" version 3 { answer @4: i64 }
migrate PairWithSum -> Pair using finish;
migrate OldPair -> PairWithSum using total;
if (trace.read(Pair).answer !== 33) { fail(); }
function total(old: OldPair) -> PairWithSum { return PairWithSum { left: old.left, right: old.right, sum: old.left + old.right }; }
function finish(old: PairWithSum) -> Pair { return Pair { answer: old.sum }; }
"""
    compare(chain, ((pair, 0, b"", b"migration trace.pair@1->2:total\nmigration trace.pair@2->3:finish\n"),))
    compare(chain + """
migrate OldPair -> Pair using direct;
function direct(old: OldPair) -> Pair { return Pair { answer: old.left + old.right }; }
""", ((pair, 0, b"", b"migration trace.pair@1->3:direct\n"),))
    compare(chain.replace("version 3", "version 4") + """
record OtherPair schema "trace.pair" version 3 { other @5: i64 }
migrate OldPair -> OtherPair using alternative;
migrate OtherPair -> Pair using finishAlternative;
function alternative(old: OldPair) -> OtherPair { return OtherPair { other: old.left }; }
function finishAlternative(old: OtherPair) -> Pair { return Pair { answer: old.other }; }
""", ((pair, 0, b"", b"migration trace.pair@1->2:total\nmigration trace.pair@2->4:finish\n"),))
    compare(chain.replace("return Pair { answer: old.sum };", "throw -777;"),
            ((pair, 2, b"", b"uncaught exception: -777\n"),))

    special_name = r"trace@:\t\\pair"
    special_pair = frame(old_pair.replace("trace.pair", special_name) + "trace.write(OldPair { left: 11, right: 22 });")
    escaped_report_name = rb"trace\x40\x3a\x09\x5cpair"
    compare(chain.replace("trace.pair", special_name), ((special_pair, 0, b"", (
        b"migration " + escaped_report_name + b"@1->2:total\n"
        + b"migration " + escaped_report_name + b"@2->3:finish\n"
    )),))

    old_event = """
record OldPoint schema "trace.point" version 1 { x @1: i64 }
record OldSpeed schema "trace.speed" version 1 { value @1: i64 }
record OldEvent schema "trace.event" version 1 { point @1: OldPoint, speed @2: OldSpeed, time @3: i64 }
"""
    event_writer = old_event + """
trace.write(OldEvent { point: OldPoint { x: 65 }, speed: OldSpeed { value: read() }, time: 67 });
"""
    event = frame(event_writer, b"B")
    rejected = run(writer, input=b"A")
    assert rejected.returncode == 0 and not rejected.stderr, rejected
    event_reader = old_event + """
record Point schema "trace.point" version 2 { east @1: i64, zone @2: i64 }
record Speed schema "trace.speed" version 2 { value @1: i64, unit @2: i64 }
record Event schema "trace.event" version 2 { point @1: Point, speed @2: Speed, time @3: i64 }
migrate OldPoint -> Point using addZone;
migrate OldSpeed -> Speed using addUnit;
function addZone(old: OldPoint) -> Point { return Point { east: old.x, zone: 1 }; }
function addUnit(old: OldSpeed) -> Speed {
    if (old.value === 65) { throw -778; }
    return Speed { value: old.value, unit: 1 };
}
function readEvent() {
    const event = trace.read(Event);
    if (event.point.zone !== 1 || event.speed.unit !== 1) { fail(); }
    write(event.point.east); write(event.speed.value); write(event.time);
}
"""
    event_report = b"migration trace.point@1->2:addZone\nmigration trace.speed@1->2:addUnit\n"
    compare(event_reader + "readEvent();", (
        (event, 0, b"ABC", event_report),
        (event[:-1], 2, b"", b"uncaught exception: -2001\n"),
        (rejected.stdout, 2, b"", b"uncaught exception: -778\n"),
    ))
    # A failed final field number consumes that field number. Leave the rest
    # of the stream positioned at the next full frame for the retry.
    broken = event[:-12] + struct.pack("<I", 18)
    compare(event_reader + """
try { readEvent(); fail(); } catch (reason) { if (reason !== -2001) { throw reason; } }
readEvent();
""", ((broken + event, 0, b"ABC", event_report),))
    compare(old_pair + """
record Pair schema "trace.pair" version 2 { answer @4: i64 }
record Snapshot { number: i64 }
state Facts[i64]: Snapshot;
Facts.seed(1, Snapshot { number: 33 });
migrate OldPair -> Pair using upgrade;
function upgrade(old: OldPair) -> Pair reads Facts[1] { return Pair { answer: Facts[1].number }; }
trace.read(Pair);
""", ((pair, 2, b"", b"uncaught exception: -2207\n"),))
    print(f"{profile} {target[-1] if target else X86_TARGET}: AILTR migration routes and atomic frame reports match the oracle PASS", flush=True)

    if target:
        return
    schemas = (old_pair + 'record Pair schema "trace.pair" version 2 { answer @4: i64 }\n')
    migration = "migrate OldPair -> Pair using upgrade;\n"
    effect = work / "migration-effect.aila"
    effect.write_text("export function load() { return read(); }\n")
    cases = (
        (schemas + "migrate Pair -> OldPair using downgrade;", "SCHEMA005"),
        (schemas + "migrate OldPair -> Pair upgrade;", "SCHEMA005"),
        (migration + schemas, "AIL040"),
        (schemas + "migrate Missing -> Pair using upgrade;", "AIL040"),
        (schemas + migration + "migrate OldPair -> Pair using repeat;", "SCHEMA006"),
        (schemas + migration, "SCHEMA008"),
        (schemas + migration + "function upgrade(old: Pair) -> Pair { return old; }", "SCHEMA008"),
        ('import { load } from "./migration-effect.aila";\n' + schemas + migration +
         "function upgrade(old: OldPair) -> Pair { return Pair { answer: indirect() }; }\n"
         "function indirect() { return load(); }", "SCHEMA007"),
        (schemas + migration +
         "function upgrade(old: OldPair) -> Pair { trace.write(old); return Pair { answer: old.left }; }", "SCHEMA007"),
        (schemas + migration +
         "function upgrade(old: OldPair) -> Pair { write(read()); return Pair { answer: old.left }; }", "SCHEMA007"),
        (schemas + migration +
         "function upgrade(old: OldPair) -> Pair { const data = new List<i64>(3); (use data).append(1); "
         "return Pair { answer: data.at(0) }; }", "SCHEMA007"),
        (schemas + migration +
         "transition upgrade(old: OldPair) -> Pair { return Pair { answer: old.left }; }", "SCHEMA007"),
        (schemas + migration +
         "class Counter { initial: i64; init() { self.initial = read(); } "
         "public method value(view self) { return self.initial; } }\n"
         "function upgrade(old: OldPair) -> Pair { const data = new Counter(); return Pair { answer: data.value() }; }",
         "SCHEMA007"),
    )
    for program, code in cases:
        source.write_text(program + "\n")
        observed = []
        for tool in (seed, compiler):
            image.write_bytes(b"previous output")
            refused = run(tool, *flags, "--safe", "--diagnostics=json", source, "-o", image)
            assert refused.returncode == 2 and not refused.stdout and image.read_bytes() == b"previous output", refused
            diagnostic = json.loads(refused.stderr)
            assert diagnostic["code"] == code and diagnostic["path"] == str(source), (program, diagnostic)
            observed.append((diagnostic["range"]["start"], diagnostic["message"], diagnostic.get("related")))
        assert observed[0] == observed[1], (program, observed)
    print(f"{profile}: {len(cases)} matching migration diagnostics PASS", flush=True)


def check_transition_contracts(profile, work, compiler, flags):
    seed = work / "seed"
    source = work / "transition-contracts.aila"
    source.write_text("""
import { first } from "./first-transition.aila";
import { other } from "./other-transition.aila";
record Row { left: i64, right: i64 }
record Key { vehicle: i64 }
state Rows[i64]: Row;
transition update(key: Key, earlier: i64)
    reads Rows[-1], Rows[key.vehicle], Rows[earlier]
    inserts Rows[3]
    writes Rows[key.vehicle].{left,right}
{ return 0; }
property guard on update(fix, previous) require true;
property invariant on update(fix, previous) require true;
first(); other();
""")
    for role in ("first", "other", "leaf"):
        imported = 'import { leaf } from "./leaf-transition.aila";\n' if role == "first" else ""
        (work / f"{role}-transition.aila").write_text(
            imported + "record Row { value: i64 }\nstate Values[i64]: Row;\n"
            f"export transition {role}() reads Values[3] {{ return 0; }}\n"
        )
    expected = b"""update writes Rows[$1.vehicle].right
update writes Rows[$1.vehicle].left
update inserts Rows[3]
update reads Rows[$2]
update reads Rows[$1.vehicle]
update reads Rows[-1]
property update.guard
property update.invariant
first-transition.aila::first reads Values[3]
other-transition.aila::other reads Values[3]
leaf-transition.aila::leaf reads Values[3]
"""
    targets = (
        X86_TARGET, "aarch64-unknown-linux-gnu", "riscv64-unknown-linux-gnu",
        "x86_64-pc-windows-msvc", "aarch64-apple-darwin",
    )
    for target in targets:
        for tool in (seed, compiler):
            expect(run(tool, *flags, "--target", target, "--safe", "--contracts", source), 0, stdout=expected)
    manifest = ROOT.parent / "examples/state-transport/aila.toml"
    options = (*flags, "--contracts", "--package", "--manifest-path", manifest)
    oracle = run(seed, *options)
    assert oracle.returncode == 0 and not oracle.stderr and b"property transport.aila::" in oracle.stdout, oracle
    expect(run(compiler, *options), 0, stdout=oracle.stdout)

    source.write_text(source.read_text().replace("Rows[earlier]", "Rows[earlier + 1]"))
    for tool in (seed, compiler):
        refused = run(tool, *flags, "--diagnostics=json", "--safe", "--contracts", source)
        assert refused.returncode == 2 and not refused.stdout, refused
        assert json.loads(refused.stderr)["code"] == "STATE006", refused
    print(f"{profile}: transition contracts, property names and package output match the oracle on five analysis targets PASS", flush=True)


def check_replay_reports(profile, work, compiler, flags, *, target=(), runner=(), suffix=""):
    seed = work / "seed"
    source = work / "replay-report.aila"
    reference = work / "replay-report-reference"
    image = work / f"replay-report-candidate{suffix}"
    ordinary = work / f"replay-ordinary{suffix}"
    gps = ROOT.parent / "examples/state-transport/src"
    gps_source = gps / "main.aila"

    def compare(path, data, *, require=(), arguments=(), plain=False):
        for tool, target_flags, executable in ((seed, (), reference), (compiler, target, image)):
            expect(run(tool, *flags, *target_flags, "--transition-report", path, "-o", executable), 0)
        expected = run(reference, *arguments, input=data)
        assert all(fragment in expected.stderr for fragment in require), expected
        result = run(*runner, image, *arguments, input=data)
        assert (result.returncode, result.stdout, result.stderr) == (expected.returncode, expected.stdout, expected.stderr), (
            path, result, expected
        )
        if plain:
            expect(run(compiler, *flags, *target, path, "-o", ordinary), 0)
            result = run(*runner, ordinary, *arguments, input=data)
            assert result.returncode == expected.returncode and result.stdout == expected.stdout, (path, result, expected)
            assert b"AILSTATE\t" not in result.stderr and b"AILOBS\t" not in result.stderr, result
        return expected

    expect(run(seed, *flags, gps_source, "-o", reference), 0)
    recorded = run(reference, "--emit")
    assert recorded.returncode == 0 and not recorded.stderr, recorded
    compare(gps_source, recorded.stdout, require=(
        b"AILSTATE\t1\t266\t1\taccept_fix\tresult\t0\tcommitted\tstate-demo.fix\t1\n",
        b"\tdelta\tLatest\tPosition\t0\t7\t1\tpoint\t[0,0]\t[70,1]\n",
    ), plain=True)

    (work / "transport.aila").write_text((gps / "transport.aila").read_text().replace(
        "fix.measured_at > position.measured_at", "fix.measured_at >= position.measured_at"
    ))
    source.write_text(gps_source.read_text())
    compare(source, recorded.stdout, require=(
        b"StateProperty: equal_time_keeps_point\n",
        b"AILSTATE\t2\t532\t2\taccept_fix\tresult\t-2205\taborted\tstate-demo.fix\t1\n",
        b"\tdraft\tLatest\tPosition\t0\t7\t2\tpoint\t[70,1]\t[99,1]\n",
    ), plain=True)

    source.write_text("""
record Detail { z: i64, a: i64 }
record Reading { text: Bytes, value: Detail }
state Latest[i64]: Reading;
transition store(accepted: bool) -> i64
    reads Latest[1]
    writes Latest[1].{text,value}
{
    change Latest[1] as draft {
        draft.text = Bytes("Bc");
        draft.value = Detail { z: 0 - 2147483648 * 65536 * 65536, a: 2 };
    }
    if (!accepted) { throw -778; }
    return 88;
}
Latest.seed(1, Reading { text: Bytes("A"), value: Detail { z: 1, a: 2 } });
try { store(false); fail(); } catch (reason) { if (reason !== -778) { throw reason; } }
write(store(true));
""")
    compare(source, b"", require=(
        b"AILSTATE\t0\t0\t1\tstore\tresult\t-778\taborted\n",
        b"\tdraft\tLatest\tReading\t0\t1\t1\ttext\t[65]\t[66,99]\n",
        b"\tdelta\tLatest\tReading\t0\t1\t1\tvalue\t[2,1]\t[2,-9223372036854775808]\n",
    ), plain=True)
    if not target:
        # Diagnostic failure cannot replace the original abort or the next
        # committed return. Both attempts exercise the report lock.
        with open("/dev/full", "wb") as failing_diagnostics:
            result = subprocess.run([image], input=b"", stdout=subprocess.PIPE, stderr=failing_diagnostics, timeout=10)
        assert result.returncode == 0 and result.stdout == b"X", result

    declarations = """
enum Outcome { Rejected, Accepted }
record Decision schema "input.decision" version 1 { outcome @1: Outcome }
record Incoming schema "input.event" version 1 { late @2: i64, decision @1: Decision }
"""
    source.write_text(declarations + """
trace.write(Incoming { late: -4, decision: Decision { outcome: Outcome.Accepted } });
""")
    expect(run(seed, *flags, source, "-o", reference), 0)
    frame = run(reference).stdout
    assert frame.startswith(b"AILTR"), frame
    report_values = """
record OutcomeView schema "output.event" version 3 { late @2: i64, decision @1: Decision }
const initialObservation = OutcomeView { late: 0, decision: Decision { outcome: Outcome.Rejected } };
"""
    source.write_text(declarations + report_values + """
trace.observe(initialObservation);
if (!trace.more() || !trace.more() || read() !== 90) { fail(); }
const event = trace.read(Incoming);
trace.observe(OutcomeView { late: event.late, decision: event.decision });
write(65);
""")
    compare(source, frame[:1] + b"Z" + frame[1:], require=(
        b"AILOBS\t0\t0\t1\toutput.event\t3\t{decision={outcome=Rejected}, late=0}\n",
        f"AILOBS\t1\t{len(frame) + 1}\t2\toutput.event\t3\t{{decision={{outcome=Accepted}}, late=-4}}\n".encode(),
    ), plain=True)

    source.write_text(declarations + """
const complete = trace.read(Incoming);
trace.observe(complete);
try { trace.read(Incoming); fail(); } catch (reason) { if (reason !== -2001) { throw reason; } }
trace.observe(complete);
""")
    compare(source, frame + frame[:-1], require=(
        f"AILOBS\t1\t{len(frame)}\t1\tinput.event\t1\t".encode(),
        f"AILOBS\t1\t{len(frame)}\t2\tinput.event\t1\t".encode(),
    ), plain=True)

    source.write_text(declarations + """
record Current schema "input.event" version 2 { late @2: i64, decision @1: Decision, quality @3: i64 }
migrate Incoming -> Current using upgrade;
function upgrade(old: Incoming) -> Current {
    return Current { late: old.late, decision: old.decision, quality: 4 };
}
transition consume(current: Current) { if (current.quality !== 4) { throw -779; } }
consume(trace.read(Current));
""")
    compare(source, frame, require=(
        b"migration input.event@1->2:upgrade\n",
        f"AILSTATE\t1\t{len(frame)}\t1\tconsume\tresult\t0\tcommitted\tinput.event\t1\n".encode(),
    ), plain=True)

    # A replacement stream starts at byte zero on every target. The legacy
    # Linux emitter only counted bytes read from descriptor zero.
    saved = work / "redirected replay"
    saved.write_bytes(frame)
    source.write_text(declarations + """
const previous = trace.read(Incoming);
trace.observe(previous);
if (!trace.more() || argument(1, 1000) <= 0) { fail(); }
inputFrom(1000);
trace.observe(previous);
trace.observe(trace.read(Incoming));
""")
    expect(run(compiler, *flags, *target, "--transition-report", source, "-o", image), 0)
    value = b"input.event\t1\t{decision={outcome=Accepted}, late=-4}\n"
    switched = run(*runner, image, saved, input=frame + b"X")
    assert (switched.returncode, switched.stdout, switched.stderr) == (0, b"", (
        f"AILOBS\t1\t{len(frame)}\t1\t".encode() + value
        + b"AILOBS\t0\t0\t2\t" + value
        + f"AILOBS\t1\t{len(frame)}\t3\t".encode() + value
    )), switched
    print(f"{profile} {target[-1] if target else X86_TARGET}: replay observations, commits, aborts and stream positions PASS", flush=True)


def check_property_capture(profile, work, compiler, flags, *, target=(), runner=(), suffix=""):
    import re

    seed = work / "seed"
    source = work / "main.aila"
    transport = work / "transport.aila"
    gps = ROOT.parent / "examples/state-transport/src"
    fixture = gps / "main.aila"
    writer = work / "property-trace-writer"
    oracle = work / "property-reference-checker"
    checker = work / f"property-rewrite-checker{suffix}"
    reference = work / "property-reference-capture"
    image = work / f"property-candidate{suffix}"
    pipe = work / "property-channel"
    saved = work / "property output"
    source.write_text(fixture.read_text())
    original = (gps / "transport.aila").read_text()
    without_property = re.sub(
        r"^property equal_time_keeps_point[^\n]*\n(?:[^\n]*\n)*?^[ \t]+require [^\n]*\n", "", original, flags=re.M
    )
    assert without_property != original
    transport.write_text(without_property.replace("fix.measured_at > position.measured_at",
                                                   "fix.measured_at >= position.measured_at"))
    expect(run(seed, *flags, fixture, "-o", writer), 0)
    recorded = run(writer, "--emit")
    assert recorded.returncode == 0 and not recorded.stderr, recorded
    expect(run(seed, *flags, "--property-oracle", fixture, "-o", oracle), 0)
    expect(run(seed, *flags, "--property-input", source, "-o", reference), 0)

    def invoke_channel(command):
        return run("sh", "-c", 'channel=$1; shift; exec "$@" 3> "$channel"', "capture", pipe,
                   *command, input=recorded.stdout)

    legacy = invoke_channel((reference,))
    content = pipe.read_bytes()
    assert legacy.returncode == 0 and len(content) > 1024, legacy
    verdict = run(oracle, input=content)
    assert verdict.returncode == 0 and b"StateProperty: equal_time_keeps_point\n" in verdict.stderr, verdict
    assert b"AILPROPERTY\t2\t532\tviolated\t-2205\ttransport.aila\taccept_fix\n" in verdict.stderr, verdict
    expect(run(compiler, *flags, *target, "--property-oracle", fixture, "-o", checker), 0)
    checked = run(*runner, checker, input=content)
    assert (checked.returncode, checked.stdout, checked.stderr) == (0, verdict.stdout, verdict.stderr), checked
    unknown = content.replace(b"accept_fix", b"unobserved")
    checked = run(*runner, checker, input=unknown + content)
    assert (checked.returncode, checked.stdout, checked.stderr) == (0, verdict.stdout, verdict.stderr), checked
    if not target:
        check_property_memory(checker, content, verdict.stderr)
    malformed = run(*runner, checker, input=content[:-1])
    assert malformed.returncode != 0 and b"-2250" in malformed.stderr, malformed

    expect(run(compiler, *flags, *target, "--property-input", "--property-output", saved, source, "-o", image), 0)
    capture = run(*runner, image, input=recorded.stdout)
    assert (capture.returncode, capture.stdout, capture.stderr) == (0, legacy.stdout, legacy.stderr), (capture, legacy)
    assert saved.read_bytes() == content, (len(saved.read_bytes()), len(content))
    expect(run(oracle, input=saved.read_bytes()), 0, message=b"AILPROPERTY\t1\t266\tpassed\t0\ttransport.aila\taccept_fix")

    if suffix != ".exe":
        expect(run(compiler, *flags, *target, "--property-input", source, "-o", image), 0)
        capture = invoke_channel((*runner, image))
        assert (capture.returncode, capture.stdout, capture.stderr) == (0, legacy.stdout, legacy.stderr), (capture, legacy)
        assert pipe.read_bytes() == content, (len(pipe.read_bytes()), len(content))

    # The baseline can observe a row that was never read in the candidate's
    # transaction. Verify that projecting that row still succeeds.
    more_reads = original.replace("reads Latest[fix.vehicle]", "reads Latest[fix.vehicle], Latest[VehicleId(8)]", 1)
    more_reads += """
property other_vehicle_keeps_confirmation on accept_fix(fix)
    given fix.vehicle === VehicleId(7)
    require before.Latest[VehicleId(8)].confirmed === after.Latest[VehicleId(8)].confirmed;
"""
    transport.write_text(more_reads)
    expect(run(seed, *flags, "--property-oracle", source, "-o", oracle), 0)
    verdict = run(oracle, input=content)
    assert verdict.returncode == 0 and b"\tunchecked\t" not in verdict.stderr, verdict
    expect(run(compiler, *flags, *target, "--property-oracle", source, "-o", checker), 0)
    checked = run(*runner, checker, input=content)
    assert (checked.returncode, checked.stdout, checked.stderr) == (0, verdict.stdout, verdict.stderr), checked

    if not target:
        # Capture failures are observable while the transition still follows
        # its own return/commit behavior.
        failed = run(image, input=recorded.stdout)
        assert failed.returncode == 0 and failed.stdout == legacy.stdout, failed
        assert failed.stderr.count(b"AILPROPERTY_CAPTURE_FAILED\n") == 4, failed
    (work / "answers.aila").write_text("export enum Answer { Yes, No }\n")
    source.write_text("""
import { Answer } from "./answers.aila";
record Reply schema "offer.reply" version 1 { offer @1: i64, answer @2: Answer }
record Saved { answer: Answer, text: Bytes }
state Latest[i64]: Saved;
transition receive(reply: Reply)
    reads Latest[reply.offer]
    inserts Latest[reply.offer]
{
    Latest.insert(reply.offer, Saved { answer: reply.answer, text: Bytes("ok ✓") });
}
property preserves_answer on receive(reply)
    given !before.Latest.has(reply.offer)
    require after.Latest.has(reply.offer) && after.Latest[reply.offer].answer === reply.answer;
receive(Reply { offer: 7, answer: Answer.No });
""")
    expect(run(seed, *flags, "--property-oracle", source, "-o", oracle), 0)
    expect(run(seed, *flags, "--property-input", source, "-o", reference), 0)
    legacy_insert = run("sh", "-c", 'exec "$1" 3> "$2"', "capture", reference, pipe)
    expected_insert = pipe.read_bytes()
    expect(run(oracle, input=expected_insert), 0, message=b"AILPROPERTY\t0\t0\tpassed\t0\t\treceive")

    typed_output = work / "typed capture"
    expect(run(compiler, *flags, *target, "--property-input", "--property-output", typed_output, source, "-o", image), 0)
    result = run(*runner, image)
    assert (result.returncode, result.stdout, result.stderr) == (0, legacy_insert.stdout, legacy_insert.stderr), (
        result, legacy_insert
    )
    assert typed_output.read_bytes() == expected_insert, (typed_output.read_bytes(), expected_insert)
    expect(run(compiler, *flags, *target, "--property-oracle", source, "-o", checker), 0)
    expect(run(*runner, checker, input=expected_insert), 0, message=b"AILPROPERTY\t0\t0\tpassed\t0\t\treceive")

    source.write_text("""
transition note(option: Option<i64>, result: Result<i64, i64>) {
    let first = 0;
    match option { Some(value) { first = value; } None { first = 45; } }
    match result { Ok(value) { return first + value; } Err(value) { return first - value; } }
}
function correctResult(option: Option<i64>, result: Result<i64, i64>) -> bool {
    match option {
        Some(value) {
            match result { Ok(output) { return value === 65 && output === 66; } Err(error) { return false; } }
        }
        None {
            match result { Ok(output) { return false; } Err(error) { return error === 67; } }
        }
    }
}
property arguments_are_preserved on note(option, result)
    require correctResult(option, result);
const first = note(Option<i64>.Some(65), Result<i64, i64>.Ok(66));
const second = note(Option<i64>.None, Result<i64, i64>.Err(67));
if (first !== 131 || second !== -22) { fail(); }
""")
    def word(value):
        return struct.pack("<q", value)

    def wire_text(value):
        return word(len(value)) + value

    def variant(name, field=b"", payload=0):
        prefix = b"\x02" + wire_text(name) + wire_text(b"")
        if not field:
            return prefix + word(0)
        return prefix + word(1) + word(0) + wire_text(field) + b"\x00" + wire_text(b"i64") + word(0) + word(payload)

    frame = b"\x01" + word(0) + word(0) + wire_text(b"") + wire_text(b"note") + word(2)
    sum_output = work / "sum capture"
    expect(run(compiler, *flags, *target, "--property-input", "--property-output", sum_output, source, "-o", image), 0)
    result = run(*runner, image)
    assert result.returncode == 0 and result.stderr.count(b"AILSTATE\t") == 2, result
    expected_sums = (frame + variant(b"Option<i64>", b"Some", 65) + variant(b"Result<i64,i64>", b"Ok", 66) + b"\x00"
                     + frame + variant(b"Option<i64>") + variant(b"Result<i64,i64>", b"Err", 67) + b"\x00")
    assert sum_output.read_bytes() == expected_sums, (sum_output.read_bytes(), expected_sums)
    expect(run(compiler, *flags, *target, "--property-oracle", source, "-o", checker), 0)
    checked = run(*runner, checker, input=expected_sums)
    assert checked.returncode == 0 and not checked.stdout, checked
    assert checked.stderr == b"AILPROPERTY\t0\t0\tpassed\t0\t\tnote\n" * 2, checked
    print(f"{profile} {target[-1] if target else X86_TARGET}: draft capture and baseline property checking PASS", flush=True)


def check_property_memory(checker, content, expected):
    import resource
    import select

    # Allow two MiB above the first frame's mappings, then read enough further
    # cases to exhaust that space if the checker retains its temporary records.
    with subprocess.Popen([checker], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, bufsize=0) as child:
        try:
            assert child.stdin.write(content) == len(content)
            assert select.select([child.stderr], [], [], 5)[0], child.poll()
            first = child.stderr.readline()
            assert first == expected.splitlines(keepends=True)[0], (first, child.poll())
            pages = int(Path(f"/proc/{child.pid}/statm").read_text().split()[0])
            cap = pages * os.sysconf("SC_PAGE_SIZE") + 2 * 1024 * 1024
            resource.prlimit(child.pid, resource.RLIMIT_AS, (cap, cap))
            repeats = 256
            stdout, stderr = child.communicate(content * (repeats - 1), timeout=30)
            assert (child.returncode, stdout, first + stderr) == (0, b"", expected * repeats)
        finally:
            if child.poll() is None:
                child.kill()


def check_state_pressure(profile, work, compiler, flags):
    import resource
    import select

    source = work / "state-pressure.aila"
    image = work / "state-pressure"
    source.write_text(r"""
import { appendByte, freeze } from "std/bytes";
record Payload { prefix: Bytes; body: Bytes }
state Values[i64]: Payload;
const data = Buffer.bytes(32768);
let at = 0;
while (at < 32768) { appendByte(use data, 65); at = at + 1; }
const large = Payload { prefix: Bytes("small"), body: freeze(give data) };
const small = Payload { prefix: Bytes("a"), body: Bytes("b") };
Values.seed(1, small);
writeError("state ready\n");
if (read() !== 43) { fail(); }
at = 0;
while (at < 512) {
    try { Values.seed(2, large); fail(); }
    catch (error) { if (error !== -12 || Values.has(2)) { throw error; } }
    at = at + 1;
}
Values.seed(2, small);
if (Values[1] !== small || Values[2] !== small || Values.version(2) !== 1) { fail(); }
""")
    expect(run(compiler, *flags, "--safe", source, "-o", image), 0)
    with subprocess.Popen([image], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        try:
            assert select.select([child.stderr], [], [], 5)[0], child.poll()
            assert child.stderr.readline() == b"state ready\n", child.poll()
            pages = int(Path(f"/proc/{child.pid}/statm").read_text().split()[0])
            cap = pages * os.sysconf("SC_PAGE_SIZE")
            resource.prlimit(child.pid, resource.RLIMIT_AS, (cap, cap))
            stdout, stderr = child.communicate(b"+", timeout=8)
            assert (child.returncode, stdout, stderr) == (0, b"", b""), (child.returncode, stdout, stderr)
        finally:
            if child.poll() is None:
                child.kill()
    print(f"{profile}: failed state snapshot allocations preserve published rows and release the lock PASS", flush=True)


def check_state_storage_reuse(profile, work, compiler, flags):
    import resource
    import select

    source = work / "state-storage-reuse.aila"
    image = work / "state-storage-reuse"
    # The packed scalar snapshot and its row consume 96 bytes after the sentinel.
    # The 43rd snapshot fits in the first page, but its row requires growth.
    source.write_text(r"""
record Fact { value: i64 }
state Facts[i64]: Fact;
const fact = Fact { value: 65 };
let key = 1;
while (key <= 42) { Facts.seed(key, fact); key = key + 1; }
writeError("one page\n");
if (read() !== 43) { fail(); }
try { Facts.seed(key, fact); fail(); }
catch (error) { if (error !== -12 || Facts.has(key)) { throw error; } }
writeError("block released\n");
if (read() !== 43) { fail(); }
while (key <= 85) { Facts.seed(key, fact); key = key + 1; }
if (Facts[1] !== fact || Facts[43] !== fact || Facts[85] !== fact || Facts.version(85) !== 1) { fail(); }
""")
    expect(run(compiler, *flags, "--safe", source, "-o", image), 0)
    page = os.sysconf("SC_PAGE_SIZE")
    with subprocess.Popen([image], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        try:
            assert select.select([child.stderr], [], [], 5)[0], child.poll()
            assert child.stderr.readline() == b"one page\n", child.poll()
            pages = int(Path(f"/proc/{child.pid}/statm").read_text().split()[0])
            cap = pages * page
            _, hard = resource.prlimit(child.pid, resource.RLIMIT_AS)
            resource.prlimit(child.pid, resource.RLIMIT_AS, (cap, hard))
            child.stdin.write(b"+")
            child.stdin.flush()
            assert select.select([child.stderr], [], [], 5)[0], child.poll()
            assert child.stderr.readline() == b"block released\n", child.poll()
            resource.prlimit(child.pid, resource.RLIMIT_AS, (cap + page, hard))
            stdout, stderr = child.communicate(b"+", timeout=8)
            assert (child.returncode, stdout, stderr) == (0, b"", b""), (child.returncode, stdout, stderr)
        finally:
            if child.poll() is None:
                child.kill()
    print(f"{profile}: a block prepared before failed row allocation is reused within the next page PASS", flush=True)


def check_state_sources(profile, work, compiler, flags):
    source = work / "state-declarations.aila"
    seed = work / "seed"
    image = work / "state-declarations"
    state = "record Position { x: i64 }\n"
    source.write_text(state + """
id Key;
type Coordinate = distinct i32;
state Latest[Key]: Position;
state Flags[bool]: Position;
state Decimal[f32]: Position;
state Named[Coordinate]: Position;
state i64[u64]: Position;
const state = 1;
const property = 2;
function change(value: i64) -> i64 { return value + 2; }
function transition(value: i64) -> i64 { return value + 1; }
write(58 + state + property + transition(change(1)));
""")
    for tool in (seed, compiler):
        expect(run(tool, *flags, source, "-o", image), 0)
        expect(run(image), 0, stdout=b"A")

    unit = work / "private-state.aila"
    unit.write_text(state + "state Latest[i64]: Position;\nexport function readFlag() { return 65; }\n")
    source.write_text('import { readFlag } from "./private-state.aila";\n' + state +
                      'state Latest[i64]: Position;\nwrite(readFlag());\n')
    for tool in (seed, compiler):
        expect(run(tool, *flags, source, "-o", image), 0)
        expect(run(image), 0, stdout=b"A")
    source.write_text('import { Latest } from "./private-state.aila";')
    for tool in (seed, compiler):
        result = run(tool, *flags, "--check", "--diagnostics=json", source)
        assert result.returncode == 2 and json.loads(result.stderr)["code"] == "AIL029", result

    negative = [
        (state + f"state Latest[{key}]: Position;", "STATE002")
        for key in ("Bytes", "File", "List<i64>", "Option<i64>", "Truth3", "Position")
    ]
    negative.extend((
        ("enum Status { Ready }\n" + state + "state Latest[Status]: Position;", "STATE002"),
        (state + "state Latest[i64]: bool;", "STATE003"),
        (state + "state Latest[i64]: Option<Position>;", "STATE003"),
        (state + "state Latest[i64]: Position;\nstate Latest[i64]: Position;", "STATE001"),
        (state + "state Position[i64]: Position;", "STATE001"),
        (state + "state Latest[i64]: Position;\nconst Latest = 1;", "STATE001"),
        ("const Latest = 1;\n" + state + "state Latest[i64]: Position;", "STATE001"),
        (state + "function Latest() {}\nstate Latest[i64]: Position;", "STATE001"),
        (state + "state Latest[i64]: Position;\nfunction Latest() {}", "STATE001"),
        (state + "state Latest[i64]: Position;\nrecord Latest { x: i64 }", "STATE001"),
        (state + "state Latest[i64]: Position;\nchange Latest[1] as draft { draft.x = 2; }", "STATE005"),
    ))
    typed = "id Key;\n" + state + "record Other { x: i64 }\nstate Latest[Key]: Position;\n"
    negative.extend((
        (typed + "Latest.insert(Key(1), Position { x: 65 });", "STATE005"),
        (typed + "Latest.remove(Key(1));", "STATE004"),
        (typed + "Latest.version(1);", "TYPE001"),
        (typed + "Latest.seed(Key(1), Other { x: 65 });", "TYPE001"),
        (typed + "const present: bool = Latest.has(Key(1));", "TYPE001"),
        (typed + "Latest.has();", "AIL004"),
        (typed + "Latest.seed(Key(1));", "AIL002"),
        (typed + "Latest.version(Key(1)   , Key(2));", "AIL002"),
        (typed + "Latest[Key(1)] = Position { x: 65 };", "AIL014"),
    ))
    previous = b"previous executable"
    for body, code in negative:
        source.write_text(body)
        messages = []
        for tool in (seed, compiler):
            image.write_bytes(previous)
            result = run(tool, *flags, "--diagnostics=json", source, "-o", image)
            assert result.returncode == 2 and not result.stdout and image.read_bytes() == previous, result
            diagnostic = json.loads(result.stderr)
            assert diagnostic["code"] == code and diagnostic["path"] == str(source), (body, diagnostic)
            messages.append((diagnostic["range"]["start"], diagnostic["message"]))
        assert messages[0] == messages[1], (body, messages)

    inputs = (
        ROOT.parent / "tests/native/state-permissions.aila",
        ROOT.parent / "tests/native/state-helpers.aila",
        ROOT.parent / "tests/native/state-read-capture.aila",
        ROOT.parent / "tests/native/object-state.aila",
        ROOT.parent / "tests/native/robustness-repeat-event.aila",
        ROOT.parent / "examples/maybe/src/offers.aila",
        ROOT.parent / "examples/state-transport/src/transport.aila",
        ROOT.parent / "examples/monitor/src/monitor.aila",
        ROOT.parent / "examples/webview/src/model.aila",
    )
    for path in inputs:
        for triple in (X86_TARGET, "aarch64-unknown-linux-gnu", "riscv64-unknown-linux-gnu",
                       "x86_64-pc-windows-msvc", "aarch64-apple-darwin"):
            expect(run(compiler, "source", "check", path, "--target", triple), 0)

    print(f"{profile}: state syntax on five targets, unit visibility and {len(negative)} matching state diagnostics PASS", flush=True)


def check_stdin_source(profile, work, compiler, flags):
    seed = work / "seed"
    program = work / "stdin-program"
    for data in (b"", b"/* " + b"." * 4091 + b"*/", b"/* " + b"." * 16384 + b"*/\nwrite(65);\n"):
        for build in (seed, compiler):
            expect(run(build, *flags, "--check", "-", input=data), 0)
        expect(run(compiler, "source", "check", "-", input=data), 0)
        expect(run(compiler, *flags, "-", "-o", program, input=data), 0)
        expect(run(program), 0, stdout=b"A" if b"write" in data else b"")

    data = b'#[if target=linux]\nwrite("stdin");\n#[endif]\n'
    result = run(compiler, "source", "compile", "-", "-", *flags, input=data)
    assert result.returncode == 0 and not result.stderr and result.stdout.startswith(b"\x7fELF"), result
    program.write_bytes(result.stdout)
    expect(run(program), 0, stdout=b"stdin")

    reports = (
        ("--object-api", b"class A { public method value(view self) -> i64 { return 65; } }\nconst a = new A();\nwrite(a.value());"),
        ("--state-reads", b"record Reading { value: i64 }\nstate Seen[i64]: Reading;\n"
         b"transition observe() reads Seen[0] { if (Seen[0].value > 0) {} }"),
        ("--contracts", b"record Reading { value: i64 }\nstate Seen[i64]: Reading;\n"
         b"transition observe() reads Seen[0] { if (Seen[0].value > 0) {} }"),
    )
    for report, data in reports:
        reference = run(seed, *flags, report, "-", input=data)
        assert reference.returncode == 0 and reference.stdout and not reference.stderr, reference
        expected = reference.stdout
        if report == "--state-reads":
            expected = b"".join(line for line in expected.splitlines(keepends=True) if json.loads(line)["unit"] == "")
        expect(run(compiler, *flags, report, "-", input=data), 0, stdout=expected)

    (work / "other.aila").write_text("export function x() { return 65; }\n")
    for data in (b'import { x } from "./other.aila";', b'export { x } from "./other.aila";',
                 b'import { x } from "std/bytes";', 'import { x } from "./ёж.aila";'.encode(),
                 b'import { x } from "";'):
        command = (*flags, "--check", "-", "--diagnostics=json", "--target", X86_TARGET)
        reference = run(seed, *command, input=data, cwd=work)
        actual = run(compiler, *command, input=data, cwd=work)
        for rejection in (reference, actual):
            assert rejection.returncode == 2 and not rejection.stdout, rejection
        assert json.loads(actual.stderr) == json.loads(reference.stderr), (data, actual.stderr, reference.stderr)

    for data, code in ((b"const x = 1; x = 2;", "AIL008"), (b"#[endif]\n", "CFG003")):
        reference = run(seed, *flags, "--check", "-", input=data)
        actual = run(compiler, *flags, "--check", "-", input=data)
        if code == "CFG003":
            expect(actual, 2, b"1:1: CFG003 conditional directive has no matching if [target " + X86_TARGET.encode() + b"]")
        else:
            expect(actual, 2, reference.stderr.splitlines()[0])
        previous = program.read_bytes()
        actual = run(compiler, *flags, "-", "-o", program, "--diagnostics=json", input=data)
        assert actual.returncode == 2 and not actual.stdout and json.loads(actual.stderr)["path"] is None, actual
        assert json.loads(actual.stderr)["code"] == code, actual
        assert program.read_bytes() == previous

    for options in (("--dependencies",), ("--dependency-plan",), ("--adapters",), ("--package", "-o", program),
                    ("--manifest-path", ROOT / "aila.toml", "--check"), ("--property-input", "-o", program),
                    ("--property-oracle", "-o", program), ("--ffi", "--ffi-prelude", "-o", program)):
        actual = run(compiler, *flags, *options, "-", "--diagnostics=json", input=b"write(65);")
        assert actual.returncode == 2 and not actual.stdout and json.loads(actual.stderr)["code"] == "CLI001", actual
    print(f"{profile}: stdin source, reports and diagnostics match the reference PASS", flush=True)


def check_source(profile, work, compiler):
    helper = work / "source-syntax"
    flags = ("--release",) if profile == "release" else ()
    build = run(work / "seed", *flags, "--manifest-path", ROOT / "aila.toml",
                ROOT / "tests/source_syntax.aila", "-o", helper)
    assert build.returncode == 0, (build.args, build.stderr)
    expect(run(helper), 0)
    source = work / "source.aila"
    positive = (
        b"",
        b"let counter: i64 = 65; while (counter < 67) { write(counter); counter = counter + 1; }",
        b"const x = 2 + 3 * 4 - 1; if (x === 13 && !false) { write(65); } else if (x != 0) { write(66); }",
        b"const low = -9223372036854775808i64; const high = 0xffffffffffffffffu64; const radius = 4.5e+2f32;",
        b"try { try { throw -1; } catch (inner) { throw inner; } } catch (outer) { write(65 - outer); }",
        "/* строка */\nlet\u202fcounter = 66;\r\n// подсказка\r\nwrite('кот\\n');\r\nwrite(counter);".encode(),
        b"/* " + b"." * 4091 + b"*/",
        b"/* " + b"." * 16384 + b"*/\nwrite(65);",
    )
    for data in positive:
        source.write_bytes(data)
        expect(run(compiler, "source", "check", source), 0)
        expect(run(work / "seed", *flags, "--check", source), 0)

    negative = (
        (b"const x = 1 + ^;\n", b"expected expression"),
        (b"const ^= 1;", b"expected identifier"),
        (b"write(65)\n^", b"unexpected punctuation or end of input"),
        (b"write(^0x64u9);", b"invalid token"),
        (b"write(^4294967296);", b"invalid token"),
        (b"write(^1e+);", b"invalid token"),
        (b"write(^'bad\\q');", b"invalid token"),
        (b"\n ^/* missing", b"invalid token"),
        (b"write(1 ^& 2);", b"invalid token"),
        (b"try { write(65); } ^write(66);", b"expected 'catch' after 'try' block"),
        (b"throw ^;", b"expected expression"),
        ("write('кот'); ^@".encode(), b"expected expression"),
    )
    for marked, message in negative:
        before, after = marked.split(b"^", 1)
        source.write_bytes(before + after)
        line = before.count(b"\n") + 1
        column = len(before.rsplit(b"\n", 1)[-1].decode()) + 1
        location = f"{line}:{column}: ".encode() + message
        path_prefix = os.fsencode(source) + b":"
        expect(run(compiler, "source", "check", source), 2, path_prefix + location)
        reference = run(work / "seed", *flags, "--check", source)
        assert reference.returncode == 2 and reference.stdout == b"", reference
        assert reference.stderr.splitlines()[0].removeprefix(path_prefix) == location, (marked, reference.stderr)

    source.write_bytes(b"// letters\nwrite('\xff');")
    expect(run(compiler, "source", "check", source), 2, f"{source}:2:8: invalid UTF-8".encode())
    source.write_bytes(b"!#asm x86_64\nret\n!#asm")
    expect(run(compiler, "source", "check", source), 2,
           f"{source}:2:1: ASM004 unsupported instruction for this asm target".encode())
    print(f"{profile}: {len(positive)} source accepts, {len(negative)} matching diagnostic locations, syntax tree and UTF-8 PASS", flush=True)
    check_asm(profile, work, compiler, work / "seed")
    check_source_json(work, (compiler,), seed=work / "seed")
    check_stdin_source(profile, work, compiler, flags)
    check_source_compilation(profile, work, compiler, flags)
    check_compiled_units(profile, work, compiler, flags)
    check_source_handlers(profile, work, compiler, flags)
    check_source_tasks(profile, work, compiler, flags)
    check_object_task_transport(profile, work, compiler, flags)
    check_integer_sources(profile, work, compiler, flags)
    if profile == "release":
        check_compact_calls(work, compiler)
        check_signed_power_division(work, compiler)
    check_float_sources(profile, work, compiler, flags)
    check_distinct_sources(profile, work, compiler, flags)
    check_enum_sources(profile, work, compiler, flags)
    check_truth_sources(profile, work, compiler, flags)
    check_record_sources(profile, work, compiler, flags)
    check_state_sources(profile, work, compiler, flags)
    check_state_snapshots(profile, work, compiler, flags)
    check_state_transitions(profile, work, compiler, flags)
    check_trace_outputs(profile, work, compiler, flags)
    check_trace_inputs(profile, work, compiler, flags)
    check_trace_migrations(profile, work, compiler, flags)
    check_transition_contracts(profile, work, compiler, flags)
    check_state_read_reports(profile, work, compiler, flags)
    check_replay_reports(profile, work, compiler, flags)
    check_property_capture(profile, work, compiler, flags)
    check_state_pressure(profile, work, compiler, flags)
    check_state_storage_reuse(profile, work, compiler, flags)
    check_sum_sources(profile, work, compiler, flags)
    check_class_sources(profile, work, compiler, flags)
    check_inheritance_sources(profile, work, compiler, flags)
    check_protocol_sources(profile, work, compiler, flags)
    check_object_api_reports(profile, work, compiler, flags)
    check_method_effects(profile, work, compiler, flags)
    check_call_ownership_modes(profile, work, compiler, flags)
    check_object_ownership(profile, work, compiler, flags)
    check_byte_sources(profile, work, compiler, flags)
    check_argument_sources(profile, work, compiler, flags)
    check_immutable_utf8(profile, work, compiler, flags)
    check_text_sources(profile, work, compiler, flags)
    check_buffer_sources(profile, work, compiler, flags)
    check_file_sources(profile, work, compiler, flags)
    check_stream_paths(profile, work, compiler, flags)
    check_raw_files(profile, work, compiler, flags)
    check_raw_memory_copy(profile, work, compiler, flags)
    check_sequential_sums(profile, work, compiler, flags)
    check_raw_process(profile, work, compiler, flags)
    check_raw_arenas(profile, work, compiler, flags)
    check_directory_sources(profile, work, compiler, flags)
    check_command_sources(profile, work, compiler, flags)
    check_socket_sources(profile, work, compiler, flags)
    check_sequence_sources(profile, work, compiler, flags)
    check_borrowed_slice_sources(profile, work, compiler, flags)
    check_table_sources(profile, work, compiler, flags)
    check_ordered_table_sources(profile, work, compiler, flags)
    check_conditionals(profile, work, compiler, flags)
    check_import_syntax(profile, work, compiler, flags)
    check_dependencies(profile, work, compiler, flags)
    check_package_dependencies(profile, work, compiler, flags)
    check_workspace_files(profile, work, compiler)
    check_catalog_dependencies(profile, work, compiler, flags)
    check_generated_dependencies(profile, work, compiler, flags)
    check_sdk_dependencies(profile, work, compiler, flags)
    check_object_syntax(profile, work, compiler, flags)
    check_value_syntax(profile, work, compiler, flags)
    check_self_source_graph(profile, work, compiler, flags)



def check_source_compilation(profile, work, compiler, flags):
    fixture = work / "scalar-script.aila"
    image = work / "scalar-script"
    reference = work / "reference-script"
    cases = (
        ("empty script", "", b"", (0, b"", b"")),
        ("existing hello example", (ROOT.parent / "examples/script/hello.aila").read_text(),
         b"", (0, "Привет, Aila!\n".encode(), b"")),
        ("existing echo example", (ROOT.parent / "examples/script/echo.aila").read_text(),
         b"echo\0\xff\n", (0, b"echo\0\xff\n", b"")),
        ("forward declaration and mutable parameter", """
const bump = 90;
write(bump(64));
export function bump(value: i64) -> i64 {
    value = value + 1;
    { let value = 66; write(value); }
    return value;
}
""", b"", (0, b"BA", b"")),
        ("recursion and mutual recursion", """
function factorial(value) {
    if (value <= 1) { return 1; }
    const previous = factorial(value - 1);
    return value * previous;
}
function even(value: i64) -> bool {
    if (value === 0) { return true; }
    else { return odd(value - 1); }
}
function odd(value: i64) -> bool {
    if (value === 0) { return false; }
    else { return even(value - 1); }
}
write(factorial(5) - 55);
write(65 + i64(even(8)));
write(65 + i64(odd(8)));
""", b"", (0, b"ABA", b"")),
        ("nested call preserves staged arguments and caller locals", """
function shifted(value) { return value + 1; }
function combine(first, second, third) {
    write(first);
    write(second);
    return third;
}
const keep = 68;
write(combine(read(), shifted(read()), read()));
write(keep);
""", b"AAC", (0, b"ABCD", b"")),
        ("eight arguments and default return", """
function inspect(a, b, c, d, e, f, g, h) {
    write(a + b + c + d);
    write(e + f + g + h);
}
function defaultValue(takeEarly: bool) -> i64 {
    if (takeEarly) { return; }
}
inspect(64, 1, 2, 3, 60, 2, 3, 6);
write(65 + defaultValue(true) + defaultValue(false));
""", b"", (0, b"FGA", b"")),
        ("callee failure keeps stderr and discards buffered stdout", """
function rejected(value) { write(value); writeError(value + 1); fail(); }
write(64);
rejected(65);
""", b"", (2, b"", b"Bprogram rejected its input (fail)\n")),
        ("block scopes", """
let value = 65;
{ const value = value + 1; write(value); }
{ let value = 67; value = value + 1; write(value); }
write(value);
""", b"", (0, b"BDA", b"")),
        ("branches and nested loop control", """
let counter = 0;
while (counter < 4) {
    counter = counter + 1;
    if (counter === 2) { continue; }
    let next = 0;
    while (true) {
        next = next + 1;
        if (next >= 2) { break; }
        write(counter + 64);
    }
    if (counter > 2) { break; }
}
if (false) { fail(); } else if (counter <= 3) { write(68); } else { fail(); }
""", b"", (0, b"ACD", b"")),
        ("short-circuit and evaluation order", """
write(65 + i64(false && fail()));
write(65 + i64(9 || fail()));
write(66 + i64(true && -7));
write(68 + i64(false || 0));
write((read() - read()) + 70);
""", b"AC", (0, b"ABCDD", b"")),
        ("boolean storage and casts", """
let permissive = false;
permissive = 65;
write(permissive);
let strict: bool = bool(90);
strict = !strict;
const flag = !strict;
write(i64(flag) + 65);
""", b"", (0, b"AB", b"")),
        ("byte streams and grouped literal", 'write(("кот\\n\\0")); write(writeError("!\\t") + read());',
         b"Z", (0, "кот\n\0Z".encode(), b"!\t")),
        ("signed operations", """
const low = -9223372036854775808i64;
const high = 0x7fffffffffffffffi64;
if (low < high && high !== low && high + 1 === low) { write(65); }
write(67 + -9 % 4);
write(69 + -9 / 4);
""", b"", (0, b"ABC", b"")),
        ("selected target tokens", """
#[if arch=x86_64]
const byte = 65;
#[else]
function unsupported() {}
#[endif]
write(byte);
""", b"", (0, b"A", b"")),
        ("division failure", "write(65); writeError(66); write(10 / (read() - 48));",
         b"0", (2, b"", b"Bdivision by zero or overflow\n")),
        ("write range failure", "write(65); write(256);", b"", (2, b"", b"write expects a byte in 0..256\n")),
        ("fail discards buffered stdout", "write(65); writeError(66); fail();",
         b"", (2, b"", b"Bprogram rejected its input (fail)\n")),
    )
    for name, source, input_data, expected in cases:
        fixture.write_text(source)
        expect(run(compiler, "source", "compile", fixture, image, "--target", "x86_64-unknown-linux-gnu"), 0)
        expect(run(work / "seed", *flags, fixture, "-o", reference), 0)
        assert stat.S_IMODE(image.stat().st_mode) == 0o755
        for executable in (image, reference):
            result = run(executable, input=input_data)
            assert (result.returncode, result.stdout, result.stderr) == expected, (name, result)
    expect(run(compiler, "source", "compile", fixture, "-"), 0, stdout=image.read_bytes())
    previous = image.read_bytes()

    errors = (
        ("write(^missing);", "unknown variable 'missing'"),
        ("{ let scoped = 65; } write(^scoped);", "unknown variable 'scoped'"),
        ("let duplicate = 1; ^let duplicate = 2;", "duplicate variable 'duplicate'"),
        ("const fixed = 1; ^fixed = 2;", "cannot assign to const 'fixed'"),
        ("let flag: bool = ^1;", "TYPE001 expected 'bool', found 'i64'"),
        ("const tooBig = ^9223372036854775808i64;", "INT001 signed literal exceeds its type range"),
        ("^write();", "wrong number of arguments 'write'"),
        ("write(^missing(65));", "unknown function 'missing'"),
        ("function pick() {} function ^pick() {}", "duplicate function 'pick'"),
        ("function f(x, ^x) {}", "duplicate variable 'x'"),
        ("function f(x) { ^let x = 65; return x; }", "duplicate variable 'x'"),
        ("let outer = 65; function f() { return ^outer; }", "unknown variable 'outer'"),
        ("function f(value) {} ^f();", "wrong number of arguments 'f'"),
        ("function pick(x: bool) {} ^pick(1 + 2);", "TYPE001 expected 'bool', found 'i64'"),
        ("function f() -> bool { return ^1; }", "TYPE001 expected 'bool', found 'i64'"),
        ("function f() -> bool { ^return; }", "TYPE003 nominal return needs a value on every normal path"),
        ("function ^f() -> bool { if (true) { return true; } }",
         "TYPE003 nominal return needs a value on every normal path 'f'"),
        ("function f(a,b,c,d,e,f,g,h,^i) {}", "at most 8 arguments or parameters are supported"),
        ("missing(1,2,3,4,5,6,7,8,^9);", "at most 8 arguments or parameters are supported"),
        ("open class Base {} class ^Derived extends Base {}", "OOP023 super.init must be the first action of the constructor 'Derived'"),
    )
    for marked, message in errors:
        before, after = marked.split("^")
        fixture.write_text(before + after)
        location = f"1:{len(before) + 1}: {message}".encode()
        expect(run(compiler, "source", "compile", fixture, image), 2, os.fsencode(fixture) + b":" + location)
        expect(run(work / "seed", *flags, "--check", fixture), 2, location)
        assert image.read_bytes() == previous

    fixture.write_text("write(65);")
    expect(run(compiler, "source", "compile", fixture, image, "--target", "aarch64-apple-darwin"), 2,
           b"TARGET002 compiler backend is unavailable for target 'aarch64-apple-darwin'")
    for count in (80, 120):
        fixture.write_text("{ const x = 1; } " * count + "write(65);")
        expect(run(compiler, "source", "compile", fixture, image), 0)
        expect(run(image), 0, stdout=b"A")
    previous = image.read_bytes()
    fixture.write_text("".join(f"const local{index} = 0;\n" for index in range(65)))
    expect(run(compiler, "source", "compile", fixture, image), 2,
           f"{fixture}:65:17: native Core slot capacity exceeded".encode())
    assert image.read_bytes() == previous
    print(f"{profile}: {len(cases)} differential source compilations, semantics, slot reuse and publication PASS", flush=True)





def check_integer_sources(profile, work, compiler, flags):
    source = work / "integers.aila"
    binary = work / "integers"
    reference = work / "reference-integers"
    seed = work / "seed"
    cases = []
    for kind in ("i8", "i16", "i32", "u8", "u16", "u32", "u64"):
        signed = kind.startswith("i")
        width = int(kind[1:])
        limit = 2 ** (width - 1) if signed else 2**width
        minimum = -limit if signed else 0
        maximum = limit - 1
        left = -60 if signed else 60
        quotient = -8 if signed else 8
        remainder = -4 if signed else 4
        signed_cases = ""
        if signed:
            signed_cases = f"""
if (lo % -1{kind} !== 0{kind}) {{ fail(); }}
try {{ const ignored = lo / -1{kind}; fail(); }} catch (code) {{ if (code !== -34) {{ throw code; }} }}
try {{ const ignored = -lo; fail(); }} catch (code) {{ if (code !== -34) {{ throw code; }} }}
"""
        program = f"""
const lo = {minimum}{kind};
const hi = 0x{maximum:x}{kind};
let value = {left}{kind};
if (!(lo < hi) || !(hi > lo) || hi <= lo || lo >= hi || hi === lo || hi !== hi) {{ fail(); }}
if (value / 7{kind} !== {quotient}{kind} || value % 7{kind} !== {remainder}{kind}) {{ fail(); }}
if (2{kind} * 3{kind} !== 6{kind}) {{ fail(); }}
value = 65{kind} - 1{kind} + 1{kind};
write(i64(value));
try {{ const ignored = hi + 1{kind}; fail(); }} catch (code) {{ if (code !== -34) {{ throw code; }} }}
try {{ const ignored = lo - 1{kind}; fail(); }} catch (code) {{ if (code !== -34) {{ throw code; }} }}
try {{ const ignored = hi * 2{kind}; fail(); }} catch (code) {{ if (code !== -34) {{ throw code; }} }}
try {{ const ignored = hi / 0{kind}; fail(); }} catch (code) {{ if (code !== -1005) {{ throw code; }} }}
try {{ const ignored = hi % 0{kind}; fail(); }} catch (code) {{ if (code !== -1006) {{ throw code; }} }}
{signed_cases}
"""
        cases.append((kind, program, (0, b"A", b"")))
    cases.extend((
        ("checked conversions", """
write(i64(u8(65)));
write(i64(i16(-62i8)) + 128);
write(i64(u32(u16(true))) + 66);
write(i64(i32(68u8)));
try { const bad = u8(256); fail(); } catch (code) { write(code + 103); }
try { const bad = i8(255u8); fail(); } catch (code) { write(code + 104); }
try { const bad = i8(0xffffffffffffffffu64); fail(); } catch (code) { write(code + 105); }
try { const bad = i64(0x8000000000000000u64); fail(); } catch (code) { write(code + 106); }
try { const bad = u64(-1); fail(); } catch (code) { write(code + 107); }
try { const bad = u32(-1i16); fail(); } catch (code) { write(code + 108); }
""", (0, b"ABCDEFGHIJ", b"")),
        ("unsigned high bits, bitwise operations and shifts", """
const high = u64ShiftLeft(1u64, 63);
const maximum = 18446744073709551615u64;
if (high !== 0x8000000000000000u64 || u64Bits(high) !== -9223372036854775808i64) { fail(); }
if (u64FromBits(-1) !== maximum || u64ShiftRight(maximum, 63) !== 1u64) { fail(); }
if (maximum / high !== 1u64 || maximum % high !== 0x7fffffffffffffffu64) { fail(); }
if (u64ShiftLeft(high, 1) !== 0u64) { fail(); }
write(i64(u64And(maximum, 65u64)));
write(i64(u64Or(64u64, 2u64)));
write(i64(u64Xor(64u64, 3u64)));
try { const bad = u64ShiftRight(1u64, 64); fail(); } catch (code) { write(code + 102); }
try { const bad = u64ShiftLeft(1u64, -1); fail(); } catch (code) { write(code + 103); }
""", (0, b"ABCDE", b"")),
        ("uncaught range failure", "const overflow = 255u8 + 1u8;", (2, b"", b"uncaught exception: -34\n")),
        ("uncaught divide by zero", "const invalid = 255u8 / 0u8;", (2, b"", b"division by zero or overflow\n")),
        ("uncaught remainder by zero", "const invalid = 255i16 % 0i16;", (2, b"", b"remainder by zero or overflow\n")),
    ))
    library = work / "integer-lib.aila"
    library.write_text("export function step(value: u16) -> i8 { return i8(value + 1u16); }\n")
    cases.append(("typed signatures across units", 'import { step } from "./integer-lib.aila";\nwrite(i64(step(64u16)));',
                  (0, b"A", b"")))
    for name, program, expected in cases:
        source.write_text(program)
        expect(run(compiler, "source", "compile", source, binary), 0)
        expect(run(seed, *flags, source, "-o", reference), 0)
        for artifact in (binary, reference):
            result = run(artifact)
            assert (result.returncode, result.stdout, result.stderr) == expected, (name, result)

    previous = binary.read_bytes()
    errors = (
        ("const value = ^128i8;", "INT001 signed literal exceeds its type range"),
        ("const value = -^1u8;", "TYPE001 expected 'i64', found 'u8'"),
        ("const value = ^1 + 1i8;", "TYPE001 expected 'i8', found 'i64'"),
        ("const value = 1u8 + ^2i8;", "TYPE001 expected 'u8', found 'i8'"),
        ("const value = 1i8 === ^1u8;", "TYPE001 expected 'i8', found 'u8'"),
        ("const value = 1 + true || ^1u8;", "TYPE001 expected 'i64', found 'u8'"),
        ("let value: i8 = ^65;", "TYPE001 expected 'i8', found 'i64'"),
        ("let value = 65u8; value = ^66;", "TYPE001 expected 'u8', found 'i64'"),
        ("let value: bool = ^1i8;", "TYPE001 expected 'bool', found 'i8'"),
        ("function f(value:i8) {} f(^1u8);", "TYPE001 expected 'i8', found 'u8'"),
        ("function f(value:bool) {} f(^1u8);", "TYPE001 expected 'bool', found 'u8'"),
        ("function f() -> u32 { return ^true; }", "TYPE001 expected 'u32', found 'bool'"),
        ("function ^f() -> i16 {}", "TYPE003 nominal return needs a value on every normal path 'f'"),
        ("function f() -> i8 { ^return; }", "TYPE003 nominal return needs a value on every normal path"),
        ("write(^65i8);", "TYPE001 expected 'i64', found 'i8'"),
        ("throw ^65u8;", "TYPE001 expected 'i64', found 'u8'"),
        ("memory[^1i8] = 65;", "TYPE001 expected 'i64', found 'i8'"),
        ("memory[1] = ^65i8;", "TYPE001 expected 'i64', found 'i8'"),
        ("const value = bool(^1u8);", "TYPE001 expected 'i64', found 'u8'"),
        ("const value = u64And(1u64, ^2);", "TYPE001 expected 'u64', found 'i64'"),
        ("const value = u64ShiftLeft(1u64, ^2u8);", "TYPE001 expected 'i64', found 'u8'"),
    )
    for marked, message in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        location = f"1:{len(before) + 1}: {message}".encode()
        expect(run(compiler, "source", "compile", source, binary), 2, os.fsencode(source) + b":" + location)
        expect(run(seed, *flags, "--check", source), 2, location)
        assert binary.read_bytes() == previous
    print(f"{profile}: {len(cases)} differential integer source programs and {len(errors)} diagnostic locations PASS", flush=True)



def check_compact_calls(work, compiler, *, target=(), runner=(), suffix=""):
    source = work / "compact-calls.aila"
    source.write_text(r'''
function combine(a, b, c, d, e, f, g, h) {
    a = a + 20;
    b = b + 30;
    return a + 2 * b + 3 * c + 4 * d + 5 * e + 6 * f + 7 * g + 8 * h;
}

function iterate(value, count) {
    while (count > 0) {
        value = value * 2 + 3;
        count = count - 1;
    }
    return value;
}

function nested(value) {
    const first = combine(value, 2, 3, 4, 5, 6, 7, 8);
    return first + iterate(value, 3);
}

function dividing(value, divisor) { return value / divisor; }

const marker = read();
const value = read();
const live = value * 23;
const combined = combine(1, 2, 3, 4, 5, 6, 7, 8);
if (combined !== 284 || marker !== 65 || value !== 5 || live !== 115) { fail(); }
if (nested(value) !== 349 || iterate(value, 0) !== 5) { fail(); }
try {
    if (iterate(value, 3) !== 61) { fail(); }
    dividing(50, read());
    fail();
} catch (reason) {
    if (reason !== -1005 || marker !== 65 || value !== 5 || live !== 115 || combined !== 284) { throw reason; }
}
write(65);
''')
    images = []
    for profile, flags in (("debug", ()), ("release", ("--release",))):
        image = work / f"compact-calls-{profile}{suffix}"
        expect(run(compiler, source, "-o", image, *flags, *target), 0)
        expect(run(*runner, image, input=b"A\x05\0"), 0, stdout=b"A")
        images.append(image.read_bytes())
    assert images[0] != images[1]
    print("release: overlapping arguments, leaf branches, live slots and nonleaf unwind PASS", flush=True)
    check_deep_call_frames(work, compiler, target=target, runner=runner, suffix=suffix)


def check_deep_call_frames(work, compiler, *, target=(), runner=(), suffix=""):
    source = ROOT.parent / "tests/native/release-arena-stack.aila"
    image = work / f"deep-call-frames{suffix}"
    expect(run(compiler, "--release", source, "-o", image, *target), 0)
    expect(run(*runner, image), 0, stdout=b"SSSSSSSSSSEEEEEE\n")
    print("release: protected recursion reaches the logical depth guard and unwinds PASS", flush=True)


def check_signed_power_division(work, compiler, *, target=(), runner=(), suffix=""):
    source = work / "power-division.aila"
    debug = work / f"power-debug{suffix}"
    release = work / f"power-release{suffix}"
    explicit = work / f"power-explicit{suffix}"
    minimum = -(1 << 63)
    values = (minimum, minimum + 1, -(1 << 62) - 1, -(1 << 62), -17, -16, -15, -1,
              0, 1, 15, 16, 17, 1 << 62, -minimum - 1)
    shifts = range(1, 63)
    statements = [f"emit(value / {1 << shift}i64); emit(value % {1 << shift}i64);" for shift in shifts]
    invocations = [f"sample(u64Bits({n & ((1 << 64) - 1)}u64));" for n in values]
    source.write_text(r'''
function emit(value) {
    let shift = 0;
    while (shift < 64) {
        write(i64(u64And(u64ShiftRight(u64FromBits(value), shift), 255u64)));
        shift = shift + 8;
    }
}
function sample(value) {
''' + "\n".join(statements) + "}\n" + "\n".join(invocations) + r'''
const minimum = u64Bits(9223372036854775808u64);
const choice = read();
let divisor = 8;
if (choice === 0) { divisor = 3; }
emit(minimum / divisor);
emit(minimum % divisor);
const zero = read();
try { emit(minimum / zero); fail(); } catch (reason) { emit(reason); }
try { emit(minimum % -1); fail(); } catch (reason) { emit(reason); }
if (i8(-128) / 2i8 !== -64i8) { fail(); }
''')
    expect(run(compiler, source, "-o", debug, *target), 0)
    expect(run(compiler, source, "-o", release, "--release", *target), 0)
    expect(run(compiler, "source", "compile", source, explicit, "--release", *target), 0)
    assert release.read_bytes() != debug.read_bytes(), "release emitted no strength reduction"
    assert release.read_bytes() == explicit.read_bytes(), "source compile and the build driver differ"

    def pair(number, divisor):
        quotient = abs(number) // divisor
        if number < 0:
            quotient = -quotient
        return struct.pack("<qq", quotient, number - quotient * divisor)

    shared = b"".join(pair(number, 1 << shift) for number in values for shift in shifts)
    faults = struct.pack("<qq", -1005, -1006)
    for choice, divisor in ((0, 3), (1, 8)):
        for image in (debug, release):
            expect(run(*runner, image, input=bytes((choice, 0))), 0, stdout=shared + pair(minimum, divisor) + faults)
    print(f"release: signed quotient and remainder match for {len(shifts) * len(values)} pairs, joins and faults PASS", flush=True)


def check_float_sources(profile, work, compiler, flags, *, target=(), runner=()):
    import ctypes
    from decimal import Decimal, localcontext
    from random import Random

    seed = work / "seed"
    source = work / "floating.aila"
    binary = work / "floating"
    reference = work / "reference-floating"

    def compile_and_run(path, stdout):
        expect(run(compiler, "source", "compile", path, binary, *target), 0)
        expect(run(seed, *flags, path, "-o", reference), 0)
        expect(run(reference), 0, stdout=stdout)
        expect(run(*runner, binary), 0, stdout=stdout)

    compile_and_run(ROOT.parent / "tests/native/floats.aila", b"float ok\n")
    library = work / "float-library.aila"
    library.write_text("export function scaled(value: f32) -> f64 { return f64(value) * 2.0; }\n")
    source.write_text('import { scaled } from "./float-library.aila";\n'
                      'let value = 0001.50f32; value = value + f32(1u8);\n'
                      'if (scaled(value) !== 5.0 || f64(-20i16) !== -20.0) { fail(); }\n'
                      'if (f32Bits(f32FromBits(true)) !== 1) { fail(); }\n'
                      'if (f64Bits(-0.0) !== -9223372036854775808i64) { fail(); }\n')
    compile_and_run(source, b"")

    c = ctypes.CDLL(None)
    c.strtof.argtypes = [ctypes.c_char_p, ctypes.c_void_p]
    c.strtof.restype = ctypes.c_float
    rng = Random(745)
    decimals = ["0e1000000000000", "1e1000000000000", "-1e-1000000000000",
                "1.000000059604644775390625", "1.000000059604644775390626"]
    with localcontext() as context:
        context.prec = 1300
        for exponent in (150, 1075):
            midpoint = format(Decimal(2) ** -exponent, "f")
            decimals.extend((midpoint, midpoint + "0" * 800 + "1"))
    for _ in range(96):
        length = rng.randint(1, 100)
        digits = str(rng.randrange(1, 10)) + "".join(str(rng.randrange(10)) for _ in range(length - 1))
        decimals.append(f"{digits}e{rng.randint(-360, 330) - length}")

    checks = []
    for token in decimals:
        encoded = token.encode("ascii")
        single, = struct.unpack("<I", struct.pack("<f", c.strtof(encoded, None)))
        double, = struct.unpack("<q", struct.pack("<d", float(token)))
        checks.append(f"if (f32Bits({token}f32) !== {single}) {{ fail(); }}")
        checks.append(f"if (f64Bits({token}f64) !== {double}i64) {{ fail(); }}")
    source.write_text("\n".join(checks) + "\n")
    compile_and_run(source, b"")

    previous = binary.read_bytes()
    errors = (
        ("const value = 1.0f32 + ^1.0;", "TYPE001 expected 'f32', found 'f64'"),
        ("const value = ^1u8 + 1f32;", "TYPE001 expected 'f32', found 'u8'"),
        ("const value = 1.0 + ^1;", "TYPE001 expected 'f64', found 'i64'"),
        ("if (^1.0f32) { fail(); }", "TYPE001 expected 'i64', found 'f32'"),
        ("const value = 1.0 ^as i64;", "TYPE002 cannot expose 'i64' from 'f64'"),
        ("const value = 1.0 ^% 1.0;", "FLOAT001 remainder is unavailable for floating-point values"),
        ("const value = later() ^% later(); function later() -> f64 { return 1.0; }",
         "FLOAT001 remainder is unavailable for floating-point values"),
        ("const value = f32(^1u64);", "FLOAT002 expected i64, f32 or f64 for numeric conversion"),
        ("const value = f64(^true);", "FLOAT002 expected i64, f32 or f64 for numeric conversion"),
        ("const value = i64(^1.0);", "UINT001 expected a signed or unsigned integer, found 'f64'"),
        ("const value = f32Bits(^1.0);", "TYPE001 expected 'f32', found 'f64'"),
        ("const value = f32FromBits(^1u8);", "TYPE001 expected 'i64', found 'u8'"),
        ("const value = ^1.0e+;", "invalid token"),
        ("function f(value:f32) {} f(^1f64);", "TYPE001 expected 'f32', found 'f64'"),
    )
    for marked, message in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        location = f"1:{len(before) + 1}: {message}".encode()
        expect(run(compiler, "source", "compile", source, binary, *target), 2,
               os.fsencode(source) + b":" + location + source_target_context(target))
        expect(run(seed, *flags, "--check", source), 2, location)
        assert binary.read_bytes() == previous
    print(f"{profile}: float programs, {len(checks)} independently rounded literals and {len(errors)} diagnostics PASS", flush=True)


def check_distinct_sources(profile, work, compiler, flags):
    seed = work / "seed"
    source = work / "distinct.aila"
    binary = work / "distinct"
    reference = work / "reference-distinct"
    library = work / "clock.aila"
    facade = work / "clock-facade.aila"
    other = work / "other-clock.aila"
    library.write_text("""id Time;
export function sample() -> Time { return Time(65); }
export function encode(time: Time) -> i64 { return time as i64; }
""")
    facade.write_text('export { sample as nextTime, encode } from "./clock.aila";\n')
    other.write_text('id Time;\nexport function other() -> Time { return Time(66); }\n')

    cases = (
        ("""type Instant = distinct i64;
type SeenAt = distinct Instant;
id Counter;
const first = SeenAt(Instant(65));
let last: SeenAt = pick(first, SeenAt(Instant(64)));
last = pick(last, SeenAt(Instant(66)));
if (!(first < last) || last <= first || first >= last || first === last) { fail(); }
if (last !== pick(first, last)) { fail(); }
write(first as Instant as i64);
write((last as Instant) as i64);
write(Counter(67) as i64);
write(Counter(true) as i64 + 67);
function pick(left: SeenAt, right: SeenAt) -> SeenAt {
    if (left > right) { return left; }
    return right;
}
""", b"ABCD"),
        ("""type Mask = distinct u64;
type Delta = distinct i8;
const wide = Mask(0xffffffffffffffffu64);
if (wide <= Mask(0x8000000000000000u64) || !(wide < Mask(0u64))) { fail(); }
if (!((wide as u64) > 0u64)) { fail(); }
if (u64Bits(wide as u64) !== -1) { fail(); }
if (Delta(-128i8) >= Delta(127i8) || Delta(-1i8) === Delta(1i8)) { fail(); }
write(i64(Delta(65i8) as i8));
""", b"A"),
        ("""id Count;
function recover(valid) -> Count {
    try {
        if (!valid) { throw 65; }
        return Count(66);
    } catch (code) {
        return Count(code);
    }
}
write(recover(false) as i64);
write(recover(true) as i64);
""", b"AB"),
        ("""import { nextTime, encode } from "./clock-facade.aila";
id Time;
let seen = nextTime();
seen = nextTime();
write(encode(seen));
write(Time(66) as i64);
""", b"AB"),
    )
    for program, stdout in cases:
        source.write_text(program)
        expect(run(compiler, "source", "compile", source, binary), 0)
        expect(run(seed, *flags, source, "-o", reference), 0)
        expect(run(binary), 0, stdout=stdout)
        expect(run(reference), 0, stdout=stdout)

    source.write_text("id Count; const value = Count(65); write(value as i64);")
    expect(run(compiler, "source", "compile", source, binary), 0)
    previous = binary.read_bytes()
    source.write_text("const value = 65; write(value);")
    expect(run(compiler, "source", "compile", source, binary), 0)
    assert binary.read_bytes() == previous

    errors = (
        ("id A; id B; let x = A(1); x = ^B(1);", "TYPE001 expected 'A', found 'B'"),
        ("id A; id B; function f(x: A) {} f(^B(1));", "TYPE001 expected 'A', found 'B'"),
        ("id A; id B; function f() -> A { return ^B(1); }", "TYPE001 expected 'A', found 'B'"),
        ("id A; id B; const x = A(1) >= ^B(1);", "TYPE001 expected 'A', found 'B'"),
        ("id A; const x = ^A(1) + A(1);", "TYPE001 expected 'i64', found 'A'"),
        ("id A; const x = 1u8 + ^A(1);", "TYPE001 expected 'u8', found 'A'"),
        ("id A; const x = ^A(1) + 1.0;", "TYPE001 expected 'f64', found 'A'"),
        ("id A; const x = true + ^A(1);", "TYPE001 expected 'i64', found 'A'"),
        ("id A; const x = memory[^A(12)];", "TYPE001 expected 'i64', found 'A'"),
        ("id A; const x = -^A(1);", "TYPE001 expected 'i64', found 'A'"),
        ("id A; const x = u64(^A(1));", "UINT001 expected a signed or unsigned integer, found 'A'"),
        ("id A; const x = f64(^A(1));", "FLOAT002 expected i64, f32 or f64 for numeric conversion"),
        ("id A; id B; const x = A(1) ^as B;", "TYPE002 cannot expose 'B' from 'A'"),
        ("id A; type B = distinct A; const x = B(A(1)) ^as i64;", "TYPE002 cannot expose 'i64' from 'B'"),
        ("id A; type B = distinct A; const x = B(^1);", "TYPE001 expected 'A', found 'i64'"),
        ("type A = distinct u8; const x = A(^1);", "TYPE001 expected 'u8', found 'i64'"),
        ("id A; const x = ^A(1, missing);", "wrong number of arguments 'A'"),
        ('id A; const x = A(^"text");', "string literal requires a byte I/O function"),
        ("type ^A = distinct f64;", "TYPE011 distinct requires a numeric base type 'A'"),
        ("type ^A = distinct Bytes;", "TYPE011 distinct requires a numeric base type 'A'"),
        ("type A = distinct ^B; id B;", "unknown value type 'B'"),
        ("id A; id ^A;", "duplicate value type or callable name 'A'"),
        ("id ^Truth3;", "duplicate value type or callable name 'Truth3'"),
        ("id A; function ^A() {}", "duplicate value type or callable name 'A'"),
        ("const x = ^A(1); id A;", "unknown function 'A'"),
        ("id A; function ^f(valid) -> A { if (valid) { return A(12); } }",
         "TYPE003 nominal return needs a value on every normal path 'f'"),
        ('import { sample, encode } from "./clock.aila"; import { other } from "./other-clock.aila"; encode(^other());',
         "TYPE001 expected 'Time', found 'Time'"),
    )
    for marked, message in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        diagnostic = f"1:{len(before) + 1}: {message}".encode()
        path_prefix = os.fsencode(source) + b":"
        result = run(seed, *flags, "--check", source)
        assert result.returncode == 2 and result.stdout == b"", result
        assert result.stderr.splitlines()[0].removeprefix(path_prefix) == diagnostic, (marked, result.stderr)
        expect(run(compiler, "source", "compile", source, binary), 2, path_prefix + diagnostic)
        assert binary.read_bytes() == previous
    print(f"{profile}: {len(cases)} differential nominal programs and {len(errors)} diagnostics PASS", flush=True)


def check_enum_sources(profile, work, compiler, flags):
    seed = work / "seed"
    source = work / "enums.aila"
    binary = work / "enums"
    reference = work / "reference-enums"
    (work / "choices.aila").write_text("""export enum Choice { First, Second }
enum Hidden { Private }
export function choose(first: bool) -> Choice {
    if (first) { return Choice.First; }
    return Choice.Second;
}
""")
    (work / "choice-facade.aila").write_text('export { Choice as Selection, choose } from "./choices.aila";\n')
    (work / "other-choices.aila").write_text('export enum Choice { First, Second }\n')

    variants = ", ".join(f"Item{index}" for index in range(75))
    arms = " ".join(
        f"Wide.Item{index} {{ {'write(65);' if index == 73 else 'fail();'} }}"
        for index in reversed(range(75))
    )
    cases = (
        ("""enum Answer { Yes, No, Maybe }
function choose() -> Answer { return Answer.Maybe; }
function describe(answer: Answer) -> i8 {
    match answer {
        Answer.No { return 66i8; }
        Answer.Maybe { return 67i8; }
        Answer.Yes { return 65i8; }
    }
}
let selected: Answer = Answer.Yes;
write(i64(describe(selected)));
selected = Answer.No;
if (selected === Answer.No && selected !== Answer.Yes) { write(i64(describe(selected))); }
write(i64(describe(choose())));
""", b"ABC"),
        ("""import { Selection as Pick, choose } from "./choice-facade.aila";
import { Choice as Original } from "./choices.aila";
function chooseAgain(first: bool) -> Pick { return choose(first); }
const inferred = chooseAgain(false);
const original: Original = inferred;
match original {
    Pick.First { fail(); }
    Original.Second { write(65); }
}
if (chooseAgain(true) === Original.First) { write(66); }
""", b"AB"),
        ("""enum Move { Skip, Continue, Stop }
function next() -> Move {
    memory[0] = memory[0] + 1;
    if (memory[0] === 1) { return Move.Skip; }
    if (memory[0] === 2) { return Move.Continue; }
    return Move.Stop;
}
function work() -> i64 {
    while (true) {
        try {
            match next() {
                Move.Stop { break; }
                Move.Skip { continue; }
                Move.Continue { throw 65; }
            }
            fail();
        } catch (reason) { write(reason); }
    }
    return memory[0] + 63;
}
write(work());
""", b"AB"),
        ("""enum Only { Value }
function get() -> Only { write(65); return Only.Value; }
function process() -> Only {
    match get() {
        Only.Value { const inner = 66; write(inner); return Only.Value; }
    }
}
if (process() !== Only.Value) { fail(); }
""", b"AB"),
        (f"enum Wide {{ {variants} }}\nmatch Wide.Item73 {{ {arms} }}", b"A"),
    )
    for program, stdout in cases:
        source.write_text(program)
        expect(run(seed, *flags, source, "-o", reference), 0)
        expect(run(compiler, "source", "compile", source, binary), 0)
        expect(run(reference), 0, stdout=stdout)
        expect(run(binary), 0, stdout=stdout)

    previous = binary.read_bytes()
    errors = (
        ("enum A { X, ^X }", "ENUM002 duplicate enum variant or match arm 'X'"),
        ("enum A { X } enum ^A { Y }", "duplicate value type or callable name 'A'"),
        ("enum A { X } const value = A.^Missing;", "ENUM001 expected a named variant of an enum 'Missing'"),
        ("enum A { X } const value = ^A(1);", "ENUM005 use a named enum variant 'A'"),
        ("enum A { X } const value = A.X ^as i64;", "TYPE002 cannot expose 'i64' from 'A'"),
        ("enum A { X } const value = ^A.X < A.X;", "TYPE010 ordering requires numeric values 'A'"),
        ("enum A { X } const value = ^A.X + A.X;", "TYPE001 expected 'i64', found 'A'"),
        ("enum A { X } enum B { X } const value = A.X === ^B.X;", "TYPE001 expected 'A', found 'B'"),
        ("enum A { X } let value = A.X; value = ^1;", "TYPE001 expected 'A', found 'i64'"),
        ("enum A { X } type ^Tag = distinct A;", "TYPE011 distinct requires a numeric base type 'Tag'"),
        ("enum A { X } if (^A.X) {}", "ENUM006 a condition needs a boolean. Compare with a variant or use match for 'A'"),
        ("enum A { X } const value = !^A.X;", "ENUM006 a condition needs a boolean. Compare with a variant or use match for 'A'"),
        ("enum A { X } const value = true && ^A.X;", "ENUM006 a condition needs a boolean. Compare with a variant or use match for 'A'"),
        ("enum A { X } const value = 0; const result = value^.X;", "TYPE004 expected a record with named fields 'X'"),
        ("enum A { X, Y } match A.X { ^A.X {} }", "ENUM003 missing match arm for variant 'Y'"),
        ("enum A { X, Y } match A.X { A.X {} A^.X {} A.Y {} }", "ENUM002 duplicate enum variant or match arm 'X'"),
        ("enum A { X, Y } match A.X { A.X {} A.^Missing {} }", "ENUM001 expected a named variant of an enum 'Missing'"),
        ("enum A { X, Y } match A.X { ^X {} A.Y {} }", "ENUM001 expected a named variant of an enum 'X'"),
        ("enum A { X, Y } match A.X { A.X^(value) {} A.Y {} }", "unexpected punctuation or end of input"),
        ("enum A { X, Y } enum B { X } match A.X { A.X {} ^B.X {} }", "ENUM004 all match arms must use the same enum 'B'"),
        ("enum A { X, Y } enum B { X } match ^A.X { B.X {} A.Y {} }", "TYPE001 expected 'B', found 'A'"),
        ("enum A { X } function ^next() -> A {}", "TYPE003 nominal return needs a value on every normal path 'next'"),
        ("function f(value: ^A) {} enum A { X }", "unknown value type 'A'"),
        ("const value = ^A.X; enum A { X }", "unknown variable 'A'"),
        ('import { ^Hidden } from "./choices.aila";', "unit does not export 'Hidden'"),
        ('import { Choice as A } from "./choices.aila"; import { Choice as B } from "./other-choices.aila"; const bad = A.First === ^B.First;',
         "TYPE001 expected 'Choice', found 'Choice'"),
    )
    for marked, message in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        diagnostic = f"1:{len(before) + 1}: {message}".encode()
        path_prefix = os.fsencode(source) + b":"
        result = run(seed, *flags, "--check", source)
        assert result.returncode == 2 and result.stdout == b"", result
        assert result.stderr.splitlines()[0].removeprefix(path_prefix) == diagnostic, (marked, result.stderr)
        expect(run(compiler, "source", "compile", source, binary), 2, path_prefix + diagnostic)
        assert binary.read_bytes() == previous
    print(f"{profile}: {len(cases)} differential enum programs and {len(errors)} diagnostics PASS", flush=True)


def check_truth_sources(profile, work, compiler, flags):
    seed = work / "seed"
    source = work / "truth.aila"
    binary = work / "truth"
    reference = work / "reference-truth"
    (work / "truth-lib.aila").write_text("export function uncertain() -> Truth3 { return Truth3.Maybe; }\n")
    values = ("Yes", "No", "Maybe")
    and_table = ("Yes", "No", "Maybe", "No", "No", "No", "Maybe", "No", "Maybe")
    or_table = ("Yes", "Yes", "Yes", "Yes", "No", "Maybe", "Yes", "Maybe", "Maybe")
    checks = [
        f"check(Truth3.{expected}, not Truth3.{value});"
        for value, expected in zip(values, ("No", "Yes", "Maybe"), strict=True)
    ]
    for operator, table in (("and", and_table), ("or", or_table)):
        checks.extend(
            f"check(Truth3.{table[li * len(values) + ri]}, Truth3.{left} {operator} Truth3.{right});"
            for li, left in enumerate(values)
            for ri, right in enumerate(values)
        )
    source.write_text('import { uncertain } from "./truth-lib.aila";\n'
                      'function check(expected: Truth3, actual: Truth3) { if (expected !== actual) { fail(); } }\n'
                      + "\n".join(checks) + """
function other(value: Truth3) -> Truth3 { memory[0] = memory[0] + 1; return value; }
function raises() -> Truth3 { throw 65; }
check(Truth3.No, Truth3.No and raises());
check(Truth3.Yes, Truth3.Yes or raises());
check(Truth3.Maybe, uncertain() and other(Truth3.Yes));
check(Truth3.Maybe, other(Truth3.Maybe) or other(Truth3.No));
if (memory[0] !== 3) { fail(); }
try { const unreachable = Truth3.Maybe and raises(); fail(); } catch (reason) { write(reason); }
try { const unreachable = Truth3.Maybe or raises(); fail(); } catch (reason) { write(reason + 1); }
match not (Truth3.No and Truth3.Maybe or Truth3.No) {
    Truth3.Maybe { fail(); }
    Truth3.Yes { write(67); }
    Truth3.No { fail(); }
}
""")
    expect(run(seed, *flags, source, "-o", reference), 0)
    expect(run(compiler, "source", "compile", source, binary), 0)
    expect(run(reference), 0, stdout=b"ABC")
    expect(run(binary), 0, stdout=b"ABC")

    previous = binary.read_bytes()
    errors = (
        ("const value = not ^true;", "TYPE001 expected 'Truth3', found 'bool'"),
        ("enum A { X } const value = not ^A.X;", "TYPE001 expected 'Truth3', found 'A'"),
        ("const value = Truth3.Yes and ^1;", "TYPE001 expected 'Truth3', found 'i64'"),
        ("const value = ^false or Truth3.No;", "TYPE001 expected 'Truth3', found 'bool'"),
        ("const value = ^Truth3.No || Truth3.Maybe;", "ENUM006 a condition needs a boolean. Compare with a variant or use match for 'Truth3'"),
        ("if (^Truth3.No) {}", "ENUM006 a condition needs a boolean. Compare with a variant or use match for 'Truth3'"),
        ("const value = ^Truth3(3);", "ENUM005 use a named enum variant 'Truth3'"),
        ("const value = Truth3.Maybe ^as i64;", "TYPE002 cannot expose 'i64' from 'Truth3'"),
        ("match Truth3.Yes { ^Truth3.Yes {} Truth3.No {} }", "ENUM003 missing match arm for variant 'Maybe'"),
    )
    for marked, message in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        diagnostic = f"1:{len(before) + 1}: {message}".encode()
        expect(run(seed, *flags, "--check", source), 2, diagnostic)
        expect(run(compiler, "source", "compile", source, binary), 2, os.fsencode(source) + b":" + diagnostic)
        assert binary.read_bytes() == previous
    print(f"{profile}: all {len(checks)} Truth3 cases, short circuits and {len(errors)} diagnostics PASS", flush=True)


def check_record_sources(profile, work, compiler, flags, *, target=(), runner=()):
    seed = work / "seed"
    source = work / "records.aila"
    binary = work / "records"
    reference = work / "reference-records"
    (work / "record-library.aila").write_text("""
record Point { x: i64 }
record Position { point: Point }
export function position(x) -> Position { return Position { point: Point { x: x } }; }
""")
    (work / "record-other.aila").write_text("""
record Point { x: i64 }
record Position { point: Point }
export function other(x) -> Position { return Position { point: Point { x: x } }; }
""")
    cases = (
        ("""id Instant;
enum Flag { Active, Stale }
record Point { x: i64, y: i64 }
record Position schema "transport.position" version 1 {
    time @3: Instant
    point @1: Point
    flag @4: Flag
}
function make(time, x, flag: Flag) -> Position {
    return Position { flag: flag, point: Point { y: x + 1, x: x }, time: Instant(time) };
}
let current = make(1, 65, Flag.Active);
const original = current;
current = make(2, 66, Flag.Stale);
if (original !== make(1, 65, Flag.Active) || current === original || current === make(2, 66, Flag.Active)) {
    fail();
}
if ((current.time as i64) !== 2 || original.point.y !== 66 || current.point.y !== 67) { fail(); }
match current.flag { Flag.Stale { write(original.point.x); } Flag.Active { fail(); } }
write(current.point.x);
""", b"AB"),
        ("""import { position } from "./record-library.aila";
const first = position(65);
if (position(65) !== first || position(66) === first) { fail(); }
write(first.point.x);
""", b"A"),
        ("""record Pair { first: i64, second: i64 }
function observed(value) -> i64 { write(value); return value; }
function rejectField() -> i64 { throw 75; }
let pair = Pair { second: observed(65), first: observed(66) };
const snapshot = pair;
try {
    pair = Pair { first: observed(67), second: rejectField() };
    fail();
} catch (reason) { if (reason !== 75) { fail(); } }
if (pair !== snapshot) { fail(); }
write(pair.second + 3);
""", b"ABCD"),
        ("""record Empty {}
record FloatFields { first: f32, second: f64 }
const a = FloatFields { first: 1.0f32, second: 0.0 };
const b = FloatFields { first: 1.0f32, second: -0.0 };
if (a === b || a !== FloatFields { first: 1.0f32, second: 0.0 }) { fail(); }
if (0.0 !== -0.0) { fail(); }
if (Empty {} !== Empty {}) { fail(); }
write(65);
""", b"A"),
        ("""record Node { value: i64 }
record Pair { left: Node, right: Node }
const first = Pair { left: Node { value: 65 }, right: Node { value: 66 } };
let entry = first;
let index = 0;
while (index < 3000) {
    entry = Pair { left: Node { value: index }, right: Node { value: index + 1 } };
    index = index + 1;
}
if (entry.left.value !== 2999 || entry.right.value !== 3000) { fail(); }
write(first.left.value);
write(first.right.value);
""", b"AB"),
    )
    for program, stdout in cases:
        source.write_text(program)
        expect(run(seed, *flags, source, "-o", reference), 0)
        expect(run(compiler, "source", "compile", source, binary, *target), 0)
        expect(run(reference), 0, stdout=stdout)
        expect(run(*runner, binary), 0, stdout=stdout)

    previous = binary.read_bytes()
    errors = (
        ("record A { n:i64, ^n:i64 }", "TYPE006 duplicate record field or field number 'n'"),
        ('record A schema "a" version 1 { n @1:i64, ^m @0x1:i64 }', "TYPE006 duplicate record field or field number 'm'"),
        ('record A schema "a" version 1 { n @1:i64 } record ^B schema "a" version 0x1 { n @2:i64 }',
         "TYPE008 duplicate schema version 'a'"),
        ("record A { n:^A }", "unknown value type 'A'"),
        ("const value = ^A { n: 1 }; record A { n:i64 }", "TYPE004 expected a record with named fields 'A'"),
        ("record A { n:i64 } const value = A { ^wrong: 2 };", "TYPE005 unknown record field 'wrong'"),
        ("record A { n:i64 } const value = A { n: 2, ^n: 3 };", "TYPE006 duplicate record field or field number 'n'"),
        ("record A { n:i64 } const value = ^A {};", "TYPE007 missing record field 'n'"),
        ("record A { n:i64 } const value = A { n: ^2u64 };", "TYPE001 expected 'i64', found 'u64'"),
        ("record A { n:i64 } const value = (A { n: 2 })^.other;", "TYPE005 unknown record field 'other'"),
        ("record A { n:i64 } let value = A { n: 2 }; value^.n = 3;", "expected a variable or memory cell on the left of '='"),
        ("record A { n:i64 } const value = ^A(2);", "TYPE004 expected a record with named fields 'A'"),
        ("record A { n:i64 } const value = A { n: 2 } ^as i64;", "TYPE002 cannot expose 'i64' from 'A'"),
        ("record A { n:i64 } const value = ^A { n: 2 } < A { n: 3 };", "TYPE010 ordering requires numeric values 'A'"),
        ('import { position } from "./record-library.aila"; import { other } from "./record-other.aila"; const bad = position(1) === ^other(1);',
         "TYPE001 expected 'Position', found 'Position'"),
    )
    for marked, message in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        diagnostic = f"1:{len(before) + 1}: {message}".encode()
        path_prefix = os.fsencode(source) + b":"
        result = run(seed, *flags, "--check", source)
        assert result.returncode == 2 and result.stdout == b"", result
        assert result.stderr.splitlines()[0].removeprefix(path_prefix) == diagnostic, (marked, result.stderr)
        expect(run(compiler, "source", "compile", source, binary, *target), 2,
               path_prefix + diagnostic + source_target_context(target))
        assert binary.read_bytes() == previous
    print(f"{profile}: {len(cases)} differential record programs and {len(errors)} diagnostics PASS", flush=True)


def check_sum_sources(profile, work, compiler, flags):
    seed = work / "seed"
    source = work / "sums.aila"
    binary = work / "sums"
    reference = work / "reference-sums"
    (work / "sum-library.aila").write_text("""
record Position { x: i64 }
id Fault;
export function sample(ok: bool, value: i64) -> Result<Option<Position>, Fault> {
    if (ok) { return Result<Option<Position>, Fault>.Ok(Option<Position>.Some(Position { x: value })); }
    return Result<Option<Position>, Fault>.Err(Fault(value));
}
export function recover(value: Result<Option<Position>, Fault>) -> i64 {
    match value {
        Err(fault) { return fault as i64; }
        Ok(position) {
            match position {
                None { return 0; }
                Some(point) { return point.x; }
            }
        }
    }
}
""")
    (work / "sum-other.aila").write_text("""
id Fault;
export function other() -> Option<Fault> { return Option<Fault>.None; }
""")
    (work / "sum-fault.aila").write_text("""
id Fault;
export function wanted() -> Option<Fault> { return Option<Fault>.None; }
""")

    cases = (
        ("""function select(valid: bool) -> Option<i64> {
    if (valid) { return Option<i64>.Some(65); }
    return Option<i64>.None();
}
match select(true) {
    None { fail(); }
    Some(_) { write(_); }
}
match select(false) {
    Some(value) { fail(); }
    None { write(66); }
}
match select(true) {
    Some(value) { let value = 67; write(value); }
    None { fail(); }
}
""", b"ABC"),
        ("""import { sample, recover } from "./sum-library.aila";
const ok = sample(true, 65);
const failure = sample(false, 66);
if (ok === failure || ok !== sample(true, 65) || failure !== sample(false, 66)) { fail(); }
write(recover(ok));
write(recover(failure));
write(recover(sample(true, 67)));
""", b"ABC"),
        ("""record Box { choice: Option<Result<i64, f64>> }
const a = Box { choice: Option<Result<i64, f64>>.Some(Result<i64, f64>.Err(0.0)) };
const b = Box { choice: Option<Result<i64, f64>>.Some(Result<i64, f64>.Err(-0.0)) };
const c = Box { choice: Option<Result<i64, f64>>.Some(Result<i64, f64>.Ok(0)) };
const empty = Box { choice: Option<Result<i64, f64>>.None };
if (a === b || a === c || a === empty || empty === a || a !== a) { fail(); }
if (empty !== Box { choice: Option<Result<i64, f64>>.None }) { fail(); }
if (c !== Box { choice: Option<Result<i64, f64>>.Some(Result<i64, f64>.Ok(0)) }) { fail(); }
write(65);
""", b"A"),
        ("""function next() -> Result<i64, u64> {
    memory[0] = memory[0] + 1;
    if (memory[0] === 1) { return Result<i64, u64>.Ok(65); }
    if (memory[0] === 2) { return Result<i64, u64>.Err(66u64); }
    return Result<i64, u64>.Ok(0);
}
while (true) {
    try {
        match next() {
            Ok(value) { if (value === 0) { break; } write(value); continue; }
            Err(error) { throw i64(error); }
        }
    } catch (reason) { write(reason); }
}
if (memory[0] !== 3) { fail(); }
""", b"AB"),
        ("""function rejected() -> i64 { write(65); throw 79; }
let current = Option<i64>.Some(66);
try { current = Option<i64>.Some(rejected()); fail(); }
catch (reason) { if (reason !== 79) { fail(); } }
match current {
    Some(value) { write(value); }
    None { fail(); }
}
const present = Option<Option<Truth3>>.Some(Option<Truth3>.None);
if (present === Option<Option<Truth3>>.None) { fail(); }
if (present !== Option<Option<Truth3>>.Some(Option<Truth3>.None)) { fail(); }
match present { Some(value) { match value { Some(judgment) { fail(); } None { write(67); } } } None { fail(); } }
""", b"ABC"),
    )
    for program, stdout in cases:
        source.write_text(program)
        expect(run(seed, *flags, source, "-o", reference), 0)
        expect(run(compiler, "source", "compile", source, binary), 0)
        expect(run(reference), 0, stdout=stdout)
        expect(run(binary), 0, stdout=stdout)

    # The rewrite preserves the inferred payload across this import. The
    # reference needs a visible explicit type to select sum-pattern syntax.
    source.write_text("""import { sample } from "./sum-library.aila";
match sample(true, 65) {
    Ok(maybe) { match maybe { Some(point) { write(point.x); } None { fail(); } } }
    Err(error) { fail(); }
}
""")
    reference_check = run(seed, *flags, "--check", source)
    expect(reference_check, 2, os.fsencode(source) + b":3:5: ENUM001 expected a named variant of an enum 'Ok'")
    expect(run(compiler, "source", "compile", source, binary), 0)
    expect(run(binary), 0, stdout=b"A")

    previous = binary.read_bytes()
    errors = (
        ("const value = Option<u8>.Some(^1);", "TYPE001 expected 'u8', found 'i64'"),
        ("const value = Result<i64, u64>.Err(^1);", "TYPE001 expected 'u64', found 'i64'"),
        ("const value = Option<i64>.^Empty;", "GEN002 unknown variant 'Empty'"),
        ("function f(value: Option<i64>) {} f(^Option<u64>.Some(1u64));", "TYPE001 expected 'Option<i64>', found 'Option<u64>'"),
        ("function f(value: Result<i64, u64>) {} f(^Result<i64, i64>.Err(2));",
         "TYPE001 expected 'Result<i64, u64>', found 'Result<i64, i64>'"),
        ("let value = Option<Option<i64>>.None; value = ^Option<Option<u64>>.None;",
         "TYPE001 expected 'Option<Option<i64>>', found 'Option<Option<u64>>'"),
        ("match Option<i64>.Some(65) { ^Err(value) {} None {} }", "GEN002 unknown variant 'Err'"),
        ("match Option<i64>.Some(65) { Some(value) {} ^Option.None {} }", "GEN002 unknown variant 'Option'"),
        ("match Option<i64>.Some(65) { Some(value) {} None^(value) {} }", "unexpected punctuation or end of input"),
        ("match Option<i64>.Some(65) { Some(value) {} None^() {} }", "unexpected punctuation or end of input"),
        ("match Option<i64>.Some(65) { Some ^{} None {} }", "unexpected punctuation or end of input"),
        ("match Option<i64>.Some(65) ^{ Some(value) {} }", "ENUM003 missing match arm for variant 'None'"),
        ("match Result<i64, i64>.Ok(65) ^{ Err(value) {} }", "ENUM003 missing match arm for variant 'Ok'"),
        ("match Option<i64>.Some(65) { Some(v) {} Some^(a) {} None {} }", "ENUM002 duplicate enum variant or match arm 'Some'"),
        ("match Option<i64>.Some(65) { Some(v) { ^v = 66; } None {} }", "cannot assign to const 'v'"),
        ("match Option<i64>.Some(65) { Some(v) {} None {} } write(^v);", "unknown variable 'v'"),
        ("if (^Option<i64>.None) {}", "TYPE001 expected 'i64', found 'Option<i64>'"),
        ("if (^Option<i64>.None < Option<i64>.Some(65)) {}", "TYPE010 ordering requires numeric values 'Option<i64>'"),
        ("const value = Option<i64>.Some(65) ^as i64;", "TYPE002 cannot expose 'i64' from 'Option<i64>'"),
        ('import { wanted } from "./sum-fault.aila"; import { other } from "./sum-other.aila"; const bad = wanted() === ^other();',
         "TYPE001 expected 'Option<Fault>', found 'Option<Fault>'"),
    )
    for marked, message in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        diagnostic = f"1:{len(before) + 1}: {message}".encode()
        path_prefix = os.fsencode(source) + b":"
        result = run(seed, *flags, "--check", source)
        assert result.returncode == 2 and result.stdout == b"", result
        assert result.stderr.splitlines()[0].removeprefix(path_prefix) == diagnostic, (marked, result.stderr)
        expect(run(compiler, "source", "compile", source, binary), 2, path_prefix + diagnostic)
        assert binary.read_bytes() == previous
    print(f"{profile}: {len(cases)} differential Option/Result programs and {len(errors)} diagnostics PASS", flush=True)


def check_class_sources(profile, work, compiler, flags):
    seed = work / "seed"
    source = work / "classes.aila"
    binary = work / "classes"
    reference = work / "reference-classes"
    counter = """class Counter {
    number: i64;
    init(value: i64) { self.number = value; }
    method advance(use self, delta: i64) { self.number = self.number + delta; }
    public method get(view self) -> i64 { return self.number; }
    public method set(use self, next: i64) { (use self).advance(next - self.number); }
    public method readOther(view self, view other: Counter) -> i64 { return other.number; }
}
"""
    (work / "class-library.aila").write_text("export " + counter + """
export function make(value: i64) -> Counter { return new Counter(value); }
export function advance(use item: Counter) { (use item).set(item.get() + 1); }
""")
    (work / "class-facade.aila").write_text('export { Counter as Gauge, make, advance } from "./class-library.aila";\n')
    (work / "class-other.aila").write_text("export " + counter)

    cases = (
        (counter + """const c = new Counter(65);
write(c.get());
(use c).set(c.get() + 1);
write((view c).get());
function same(view a: Counter, view b: Counter) -> i64 { return a.readOther(view b); }
write(same(view c, view c) + 1);
""", b"ABC"),
        ("""import { Gauge as Meter, make, advance } from "./class-facade.aila";
const a: Meter = new Meter(65);
const b: Meter = make(66);
write(a.get());
write(b.get());
advance(use b);
write(b.get());
""", b"ABC"),
        ("""enum Signal { First, Last }
record Reading { number: i64 }
class Meter {
    reading: Reading;
    init(signal: Signal) {
        match signal {
            Signal.First { self.reading = Reading { number: 65 }; }
            Signal.Last { self.reading = Reading { number: 66 }; }
        }
        return;
    }
    public method read(view self) -> Option<Reading> { return Option<Reading>.Some(self.reading); }
}
const meter = new Meter(Signal.Last);
match meter.read() { None { fail(); } Some(reading) { write(reading.number); } }
""", b"B"),
        ("""class Sensor {
    number: i64;
    init(mode: i64) {
        if (mode === 0) { throw 65; }
        try {
            if (mode === 1) { throw 68; }
            self.number = mode;
        } catch (reason) { self.number = reason - 2; }
    }
    public method sample(view self, times: i64) -> i64 {
        if (times === 0) { return self.number; }
        return self.sample(times - 1);
    }
}
try { const failed = new Sensor(0); fail(); }
catch (reason) { write(reason); }
const a = new Sensor(1);
const b = new Sensor(67);
write(a.sample(2));
write(b.sample(2));
""", b"ABC"),
        ("""class Empty {}
open class Marker {}
const empty = new Empty();
const marker = new Marker();
write(65);
""", b"A"),
    )
    for program, stdout in cases:
        source.write_text(program)
        expect(run(seed, *flags, source, "-o", reference), 0)
        expect(run(compiler, "source", "compile", source, binary), 0)
        expect(run(reference), 0, stdout=stdout)
        expect(run(binary), 0, stdout=stdout)

    previous = binary.read_bytes()
    errors = (
        ("const c = ^new Missing();", "OOP001 expected a class 'Missing'"),
        ("const c = ^new C(); class C {}", "OOP001 expected a class 'C'"),
        ("class ^C { number: i64; }", "OOP006 field requires a constructor 'C'"),
        ("class C { n:i64; ^n:i64; init(){self.n=0;} }", "OOP003 duplicate field 'n'"),
        ("class C { init(){} ^init(value){} }", "OOP017 duplicate method 'init'"),
        ("class C { n:i64; ^init() {} }", "OOP008 field is not initialized on every path 'n'"),
        ("class C { n:i64; ^init(flag) { if(flag) {self.n=0;} } }", "OOP008 field is not initialized on every path 'n'"),
        ("class C { n:i64; init(){^return;} }", "OOP008 field is not initialized on every path 'n'"),
        ("class C { n:i64; init(){^return 65;} }", "OOP007 constructors return the initialized object"),
        ("class C { n:i64; init(){self.n=self^.n+1;} }", "OOP008 field is not initialized on every path 'n'"),
        ("class C { n:i64; init(){self^.unknown=65;} }", "OOP005 unknown object field 'unknown'"),
        ("class C { n:i64; method get(view self)->i64 { return self.n; } init(){self.n=0; ^self.get();} }",
         "OOP010 cannot lend or move the object during initialization 'self'"),
        ("class C { n:i64; init(){self.n=65;} public method set(view self){self^.n=2;} }",
         "OOP013 a view cannot mutate or transfer the object 'n'"),
        (counter + "const c=new Counter(65); write(c^.number);", "OOP004 private object field 'number'"),
        (counter + "const c=new Counter(65); (use c)^.advance(1);", "OOP015 private object method 'advance'"),
        (counter + "const c=new Counter(65); c^.unknown();", "OOP014 unknown object method 'unknown'"),
        (counter + "const c=new Counter(65); c^.set(2);", "OOP019 argument mode must match view, use or take 'set'"),
        (counter + "const c=new Counter(65); (use c)^.get();", "OOP019 argument mode must match view, use or take 'get'"),
        (counter + "const c=new Counter(65); const alias=^c;", "OWN001 a resource needs use or give and an owner for each result 'Counter'"),
        ("class C {} const eq = ^new C() === new C();", "OWN001 a resource needs use or give and an owner for each result 'C'"),
        (counter + "function f(^c:Counter) {} ", "OWN011 resource parameters require use or take 'c'"),
        (counter + "function f(view a:Counter,use b:Counter){} const c=new Counter(65); f(view c,^use c);",
         "OWN005 resource appears twice in this call 'c'"),
    )
    for marked, message in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        line = before.count("\n") + 1
        column = len(before.rsplit("\n", 1)[-1]) + 1
        diagnostic = f"{line}:{column}: {message}".encode()
        path_prefix = os.fsencode(source) + b":"
        result = run(seed, *flags, "--check", source)
        assert result.returncode == 2 and result.stdout == b"", result
        assert result.stderr.splitlines()[0].removeprefix(path_prefix) == diagnostic, (marked, result.stderr)
        expect(run(compiler, "source", "compile", source, binary), 2, path_prefix + diagnostic)
        assert binary.read_bytes() == previous
    print(f"{profile}: {len(cases)} differential class programs and {len(errors)} diagnostics PASS", flush=True)


def check_inheritance_sources(profile, work, compiler, flags, *, target=(), runner=(), suffix="", fixture_compile=None):
    source = work / "inheritance.aila"
    seed = work / "seed"
    binary = work / ("inheritance" + suffix)
    reference = work / "reference-inheritance"
    (work / "base-class.aila").write_text("""export open class Base {
    value: i64;
    init(value: i64) { if (value < 0) { throw 67; } self.value = value; }
    public method read(view self) -> i64 { return self.value; }
    public method finish(take self) -> i64 { return self.value; }
}
""")
    (work / "base-facade.aila").write_text('export { Base as Parent } from "./base-class.aila";\n')
    cases = (
        ("""import { Parent } from "./base-facade.aila";
open class Middle extends Parent {
    middle: i64;
    init(value: i64) { super.init(value); self.middle = value + 1; }
    public method second(view self) -> i64 { return self.middle; }
}
class Leaf extends Middle {
    leaf: i64;
    init(value: i64) { super.init(value); self.leaf = value + 2; }
    public method last(view self) -> i64 { return self.leaf; }
    public method consume(take self) -> i64 { return super.finish(); }
}
function readBase(view item: Parent) -> i64 { return item.read(); }
const a = new Leaf(65);
write(readBase(view a)); write(a.second()); write(a.last());
try { const rejected = new Leaf(-1); fail(); } catch (reason) { write(reason); }
write((give a).consume());
""", b"ABCCA", b""),
        ("""protocol P { method read(view self) -> i64; }
open class Base {
    init() {}
    public virtual method read(view self) -> i64 { return 65; }
}
impl P for Base;
class Child extends Base {
    init() { super.init(); }
    public override method read(view self) -> i64 { return super.read() + 1; }
}
class Other extends Base { init() { super.init(); } }
function asBase(view item: Base) -> i64 { return item.read(); }
function asProtocol(view item: P) -> i64 { return item.read(); }
const a = new Base();
const b = new Child();
const c = new Other();
write(asBase(view a)); write(asBase(view b)); write(asBase(view c));
write(asProtocol(view a)); write(asProtocol(view b)); write(asProtocol(view c));
""", b"ABAABA", b""),
        ("""protocol P { method read(view self, rejected: bool) -> i64; }
open class Base {
    init() {}
    public virtual method read(view self, rejected: bool) -> i64 { return 65; }
}
impl P for Base;
class Child extends Base {
    init() { super.init(); }
    public override method read(view self, rejected: bool) -> i64 {
        if (rejected) { throw 67; }
        return super.read(false) + 1;
    }
}
function exact(view item: P, rejected: bool) -> i64 { return item.read(rejected); }
function dynamicRead(view item: P) -> i64 { return item.read(false); }
function forward(view item: P) -> i64 { return dynamicRead(view item); }
const base = new Base();
const child: Base = (new Child());
write(child.read(false));
write(exact(view child, false));
try { exact(view child, true); fail(); } catch (reason) { write(reason); }
write(dynamicRead(view base));
write(forward(view child));
""", b"BBCAB", b""),
        ((ROOT.parent / "tests/native/object-state.aila").read_text(),
         b"state contracts through virtual calls ok\n", b"StateProperty: positive\n"),
    )
    for program, stdout, stderr in cases:
        source.write_text(program)
        expect(run(seed, *flags, source, "-o", reference), 0)
        if fixture_compile is None:
            expect(run(compiler, *flags, *target, source, "-o", binary), 0)
        else:
            fixture_compile(compiler, source, binary, *flags)
        for result in (run(reference), run(*runner, binary)):
            assert (result.returncode, result.stdout, result.stderr) == (0, stdout, stderr), result
    print(f"{profile} {target[-1] if target else X86_TARGET}: {len(cases)} differential inheritance programs PASS", flush=True)
    if target:
        return

    errors = (
        ("class Child extends Missing { init() { super.init(); } }", "AIL040"),
        ("class Base {} class Child extends Base { init() { super.init(); } }", "OOP021"),
        ("open class A extends B { init() { super.init(); } } open class B extends A { init() { super.init(); } }", "OOP022"),
        ("open class Base {} class Child extends Base {}", "OOP023"),
        ("open class Base {} class Child extends Base { init() { const n = 1; super.init(); } }", "OOP023"),
        ("class Child { init() { super.init(); } }", "OOP024"),
        ("""open class Base { public method finish(take self) -> i64 { return 65; } }
class Child extends Base { init() { super.init(); } public method finishBase(take self) { super.finish(); } }""", "OOP025"),
        ("open class Base {} class Child extends Base { init() { super.init(1); } }", "AIL012"),
        ("""open class Base { value: i64; init() { self.value = 0; } }
class Child extends Base { value: i64; init() { super.init(); self.value = 1; } }""", "OOP003"),
        ("""open class Base { value: i64; init() { self.value = 0; } }
class Child extends Base { init() { super.init(); } public method read(view self) { return self.value; } }""", "OOP004"),
        ("""open class Base { public method run(view self) {} }
class Child extends Base { init() { super.init(); } public method run(view self) {} }""", "OOP026"),
        ("""open class Base { public method run(view self) {} }
class Child extends Base { init() { super.init(); } public override method run(view self) {} }""", "OOP027"),
        ("""open class Base { public virtual method run(view self) {} }
class Child extends Base { init() { super.init(); } public override method run(use self) {} }""", "OOP028"),
        ("""open class Base { public virtual method run(view self) {} }
class Child extends Base { init() { super.init(); } public override method run(view self) io {} }""", "OOP036"),
        ("open class A {} open class B {} class C extends A, B { init() { super.init(); } }", "OOP029"),
    )
    for program, code in errors:
        source.write_text(program + "\n")
        previous = binary.read_bytes()
        results = [run(tool, *flags, "--diagnostics=json", source, "-o", binary) for tool in (seed, compiler)]
        for result in results:
            assert result.returncode == 2 and not result.stdout, result
        expected, actual = (json.loads(result.stderr) for result in results)
        assert expected["code"] == code, expected
        for field in ("path", "code", "message", "related"):
            assert actual.get(field) == expected.get(field), (program, field, actual, expected)
        assert actual["range"]["start"] == expected["range"]["start"], (program, actual, expected)
        assert binary.read_bytes() == previous, binary
    print(f"{profile}: {len(errors)} matching inheritance diagnostics PASS", flush=True)


def check_object_api_reports(profile, work, compiler, flags):
    seed = work / "seed"
    source = work / "object-api.aila"
    base = work / "object-api-base"
    app = work / "object-api-app"
    for package in (base, app):
        (package / "src").mkdir(parents=True, exist_ok=True)
    (base / "aila.toml").write_text('[package]\nname = "api-base"\nversion = "0.1.0"\n')
    (base / "src/lib.aila").write_text("""export protocol Measure {
    method value(view self) -> i64;
}
export open class Base {
    init() {}
    public virtual method value(view self) -> i64 { return 65; }
}
impl Measure for Base;
""")
    manifest = app / "aila.toml"
    manifest.write_text('[package]\nname = "api-client"\nversion = "0.1.0"\n'
                        '[dependencies]\nbase = { path = "../object-api-base" }\n')
    (app / "src/main.aila").write_text("""import { Base as Parent, Measure as Scale } from "base";
class Child extends Parent {
    init() { super.init(); }
    public override method value(view self) -> i64 { return super.value() + 1; }
    public method viewBase(view self, view value: Parent) -> i64 { return value.value(); }
}
function throughProtocol(view value: Scale) -> i64 { return value.value(); }
const a: Child = new Child();
const b: Parent = new Parent();
write(a.viewBase(view b));
write(throughProtocol(view a));
""")
    typed = """id Key;
record Pair { key: Key, cell: i64 }
state Rows[Key]: Pair;
protocol Check {
    method observe(view self, input: Pair, n: i64, v: Result<i64, Bytes>) -> Option<Pair>;
}
open class Empty {}
class Item extends Empty {
    init() { super.init(); }
    method privatePart(view self) -> i64 { return 65; }
    public method check(view self, input: Pair, other: Key) -> i64
        reads Rows[input.key], Rows[other], Rows[Key(-5)] writes Rows[input.key].{key, cell}
    { return Rows.has(other); }
    public method types(view self, use b: Buffer<Byte>, use list: List<i64>, view keys: HashMap<Bytes, i32>) -> Result<i64, Bytes> {
        return Result<i64, Bytes>.Ok(self.privatePart());
    }
    public method report(view self, letter: i64) io { write(letter); }
}
#[if target=windows]
class WindowsProbe { public method value(view self) -> i64 { return 66; } }
#[else]
class PosixProbe { public method value(view self) -> i64 { return 65; } }
#[endif]
"""
    future_base = """class Early extends Later { init() { super.init(); } }
open class Later { public virtual method ping(view self) { return 65; } }
const a = new Early();
write(a.ping());
"""
    targets = (X86_TARGET, "aarch64-unknown-linux-gnu", "riscv64-unknown-linux-gnu",
               "x86_64-pc-windows-msvc", "aarch64-apple-darwin")

    def rows(result):
        assert result.returncode == 0 and not result.stderr, result
        report = [json.loads(line) for line in result.stdout.splitlines()]
        assert all(row["version"] == 1 for row in report), report
        return sorted(json.dumps(row, sort_keys=True) for row in report)

    def compare(arguments, run_targets):
        for target in run_targets:
            command = (*flags, "--target", target, "--object-api", *arguments)
            expected = rows(run(seed, *command))
            actual = rows(run(compiler, *command))
            assert actual == expected, (arguments, target, sorted(set(actual) - set(expected)),
                                        sorted(set(expected) - set(actual)))

    for program in (typed, future_base, "write(65);"):
        source.write_text(program)
        compare((source,), targets)
    compare((ROOT.parent / "tests/native/object-state.aila",), targets)
    compare(("--package", "--manifest-path", manifest), targets)
    print(f"{profile}: object API rows match for five programs and five analysis targets PASS", flush=True)


def check_method_effects(profile, work, compiler, flags):
    source = work / "method-effects.aila"
    seed = work / "seed"
    (work / "effect-helper.aila").write_text(
        "export function relay() { leaf(); }\nfunction leaf() { write(65); }\n"
    )
    protocol = """
protocol P { method probe(view self) io; }
class Pure { public method probe(view self) {} }
impl P for Pure;
"""
    caller = "class Check { public method inspect(view self, view p: P) { p.probe(); } }\n"
    cases = (
        ("class Check { public method inspect(view self) { write(65); } }\n",
         ("external effect 'write'",)),
        ("class Check { public method inspect(view self) { const value = memory[0]; } }\n",
         ("external effect 'memory'",)),
        ("""import { relay as send } from "./effect-helper.aila";
class Check { public method inspect(view self) { send(); } }
""", ("external effect 'write'", "calls 'leaf'", "calls 'send'")),
        ("""class Check { public method inspect(view self) { first(1); } }
function first(n) { if (n > 0) { second(n - 1); } }
function second(n) { write(65); first(n); }
""", ("external effect 'write'", "calls 'second'", "calls 'first'")),
        ("""class Check {
    public method process(view self) io {}
    public method inspect(view self) { self.process(); }
}
""", ("external effect 'Check#process'", "calls 'process'")),
        ("""class Check {
    public method process(view self) io { write(65); }
    public method inspect(view self) { self.process(); }
}
""", ("external effect 'write'", "calls 'process'")),
        ("""class Created { value: i64; init() { self.value = 1; write(65); } }
class Check { public method inspect(view self) { const result = new Created(); } }
""", ("external effect 'write'", "calls 'Created#init'", "calls 'Created'")),
        (protocol + caller, ("external effect 'P#virtual#probe'", "calls 'probe'")),
        (protocol + """class Loud { public method probe(view self) io { write(65); } }
impl P for Loud;
""" + caller, ("external effect 'P#virtual#probe'", "calls 'probe'")),
        ("""open class Base { public virtual method send(view self) io { write(65); } }
class Check { public method inspect(view self, view value: Base) { value.send(); } }
""", ("external effect 'Base#virtual#send'", "calls 'send'")),
        ("""open class Base { public virtual method send(view self) io { write(65); } }
class Check extends Base {
    init() { super.init(); }
    public method inspect(view self) { super.send(); }
}
""", ("external effect 'write'", "calls 'send'")),
        ("""open class Base { init() { write(65); } }
class Child extends Base { init() { super.init(); } }
class Check { public method inspect(view self) { const result = new Child(); } }
""", ("external effect 'write'", "calls 'init'", "calls 'Child#init'", "calls 'Child'")),
    )
    targets = (X86_TARGET, "aarch64-unknown-linux-gnu", "riscv64-unknown-linux-gnu",
               "x86_64-pc-windows-msvc", "aarch64-apple-darwin")
    for program, messages in cases:
        source.write_text(program)
        reference = run(seed, *flags, "--check", "--diagnostics=json", source)
        assert reference.returncode == 2 and not reference.stdout, reference
        expected = json.loads(reference.stderr)
        assert expected["code"] == "OOP037" and expected["message"].endswith("'Check#inspect'"), expected
        assert tuple(note["message"] for note in expected["related"]) == messages, (program, expected)
        for target in targets:
            current = run(compiler, *flags, "--target", target, "--check", "--diagnostics=json", source)
            assert current.returncode == 2 and not current.stdout, current
            actual = json.loads(current.stderr)
            for field in ("path", "code", "range", "message", "related"):
                assert actual[field] == expected[field], (program, target, actual, expected)

    pure = """class Check {
    value: i64;
    init() { self.value = 0; }
    public method mark(use self) { self.value = 1; }
    public method inspect(view self) { first(self.value); }
}
function first(n) { if (n > 0) { second(n - 1); } }
function second(n) { if (n > 0) { first(n - 1); } }
"""
    for program in (pure, protocol + caller.replace(") { p.probe();", ") io { p.probe();")):
        source.write_text(program)
        expect(run(seed, *flags, "--check", source), 0)
        for target in targets:
            expect(run(compiler, *flags, "--target", target, "--check", source), 0)

    # Native SDK operations retain their effects. Their diagnostic points to
    # the intrinsic call because the native compiler does not lower the SDK body.
    sdk_cases = (
        ("bytesFromCells", "bytesFromCells(0, 0);"),
        ("openRead", 'const file = openRead(Bytes("example"));'),
    )
    for symbol, statement in sdk_cases:
        source.write_text(f'import {{ {symbol} }} from "std/bytes";\n'
                          f"class Check {{ public method inspect(view self) {{ {statement} }} }}\n")
        reference = run(seed, *flags, "--check", "--diagnostics=json", source)
        assert reference.returncode == 2 and not reference.stdout, reference
        expected = json.loads(reference.stderr)
        assert expected["code"] == "OOP037", expected
        for target in targets:
            current = run(compiler, *flags, "--target", target, "--check", "--diagnostics=json", source)
            assert current.returncode == 2 and not current.stdout, current
            actual = json.loads(current.stderr)
            for field in ("path", "code", "range", "message"):
                assert actual[field] == expected[field], (symbol, target, actual, expected)
            assert actual["related"][0]["message"] == f"external effect '{symbol}'", actual
            assert actual["related"][0]["path"] == str(source), actual
    print(f"{profile}: {len(cases)} method effect diagnostics, {len(sdk_cases)} SDK effects and two valid programs on five targets PASS",
          flush=True)


def check_protocol_sources(profile, work, compiler, flags):
    root = work / "protocols"
    root.mkdir(exist_ok=True)
    source, binary, reference = (root / name for name in ("main.aila", "program", "reference"))
    seed = work / "seed"
    contract = "protocol Gauge { method step(use self, amount: i64); method read(view self) -> i64 io; }\n"
    counter = """class Counter {
    value: i64;
    init(first: i64) { self.value = first; }
    public method step(use self, amount: i64) { self.value = self.value + amount; }
    public method read(view self) -> i64 { return self.value; }
}
"""
    twice = """class Twice {
    value: i64;
    init(first: i64) { self.value = first; }
    public method step(use self, amount: i64) { self.value = self.value + amount * 2; }
    public method read(view self) -> i64 io {
        if (self.value === 0) { throw 67; }
        return self.value;
    }
}
"""
    (root / "api.aila").write_text("export " + contract)
    (root / "counter.aila").write_text('import { Gauge } from "./api.aila";\nexport ' + counter +
                                      "impl Gauge for Counter;\n")
    (root / "facade.aila").write_text('export { Gauge as Meter } from "./api.aila";\n'
                                     'export { Counter as GaugeCounter } from "./counter.aila";\n')
    (root / "local.aila").write_text('import { Gauge } from "./api.aila";\nexport ' + twice)
    (root / "bridge.aila").write_text('import { Gauge } from "./api.aila";\n'
                                     'import { Twice } from "./local.aila";\n'
                                     'impl Gauge for Twice;\n'
                                     'export function make() -> Gauge { return new Twice(66); }\n')
    manifest = root / "aila.toml"
    manifest.write_text('[package]\nname = "protocol-tests"\nversion = "0.1.0"\n')
    package = ("--manifest-path", manifest)
    cases = (
        (contract + counter + "impl Gauge for Counter;\n" + """
const p: Gauge = new Counter(65);
write(p.read());
(use p).step(1);
write(p.read());
""", b"AB", ()),
        (contract + counter + "impl Gauge for Counter;\n" + twice + "impl Gauge for Twice;\n" + """
function increase(use p: Gauge, amount: i64) { (use p).step(amount); }
function report(view p: Gauge) { write(p.read()); }
function make(value: i64) -> Gauge { return new Twice(value); }
const a = new Counter(64);
const b: Gauge = make(64);
increase(use a, 1);
increase(use b, 1);
report(view a);
report(view b);
const c = make(0);
try { report(view c); } catch (reason) { write(reason); }
""", b"ABC", ()),
        ('''import { Meter as Gauge, GaugeCounter } from "./facade.aila";
const p: Gauge = new GaugeCounter(65);
write(p.read());
''', b"A", ()),
        ('''import { Gauge } from "./api.aila";
import { make } from "./bridge.aila";
const p: Gauge = make();
write(p.read());
''', b"B", package),
        ("""protocol Empty {}
protocol Unused { method read(view self) -> i64; }
function unused(view p: Unused) -> i64 { return p.read(); }
class Plain {}
impl Empty for Plain;
const p: Empty = new Plain();
write(65);
""", b"A", ()),
    )
    for program, stdout, options in cases:
        source.write_text(program)
        expect(run(seed, *flags, source, "-o", reference, *options), 0)
        expect(run(compiler, "source", "compile", source, binary, *options), 0)
        expect(run(reference), 0, stdout=stdout)
        expect(run(binary), 0, stdout=stdout)

    pure = "protocol P { method value(view self) -> i64; } "
    value = "class C { public method value(view self) -> i64 { return 65; } } "
    mismatch = f"TYPE001 expected '{source}::P', found '{source}::C'"
    errors = (
        ("class C {} impl ^C for C;", "OOP030 expected a protocol 'C'", ()),
        (pure + "impl ^P for P;", "OOP001 expected a class 'P'", ()),
        (pure + "class C {} impl ^P for C;", "OOP032 conformance needs a public method 'value'", ()),
        (pure + value.replace("public ", "") + "impl ^P for C;",
         "OOP032 conformance needs a public method 'value'", ()),
        (pure + value.replace("view self", "use self") + "impl ^P for C;",
         "OOP033 protocol method has an incompatible signature 'value'", ()),
        (pure + value.replace("view self", "view self, extra: i64") + "impl ^P for C;",
         "OOP033 protocol method has an incompatible signature 'value'", ()),
        (pure + value.replace("-> i64 { return 65", "-> u8 { return 65u8") + "impl ^P for C;",
         "OOP033 protocol method has an incompatible signature 'value'", ()),
        (pure + value.replace("-> i64 {", "-> i64 io {") + "impl ^P for C;",
         "OOP036 implementation expands its I/O contract 'value'", ()),
        (pure + value + "impl P for C; impl ^P for C;", "OOP034 duplicate protocol conformance 'P'", ()),
        (pure + value + "const p: P = ^new C();", mismatch, ()),
        (pure + value + "function before() -> P { return ^new C(); } impl P for C;", mismatch, ()),
        (pure + value + "function readValue(view p: P) {} const c = new C(); readValue(^view c);", mismatch, ()),
        (pure + "const p = ^new P();", "OOP001 expected a class 'P'", ()),
        ('import { Gauge } from "./api.aila"; import { Twice } from "./local.aila"; impl ^Gauge for Twice;',
         "OOP031 conformance belongs in the class package 'Twice'", ()),
        ('''import { Gauge } from "./api.aila";
import { Twice } from "./local.aila";
import { make } from "./bridge.aila";
const p: Gauge = ^new Twice(66);
''', "TYPE001 expected 'protocol-tests::api.aila::Gauge', found 'protocol-tests::local.aila::Twice'", package),
    )
    previous = binary.read_bytes()
    for marked, message, options in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        line = before.count("\n") + 1
        column = len(before.rsplit("\n", 1)[-1]) + 1
        diagnostic = f"{line}:{column}: {message}".encode()
        path_prefix = os.fsencode(source) + b":"
        result = run(seed, *flags, "--check", source, *options)
        assert result.returncode == 2 and result.stdout == b"", result
        assert result.stderr.splitlines()[0].removeprefix(path_prefix) == diagnostic, (marked, result.stderr)
        expect(run(compiler, "source", "compile", source, binary, *options), 2, path_prefix + diagnostic)
        assert binary.read_bytes() == previous
    source.write_text('import { Gauge } from "./api.aila";\n'
                      'import { make } from "./bridge.aila";\n'
                      'const p = make();\n'
                      'write(p.read());\n')
    expected_gap = f"{source}:4:8: OOP016 expected a named object receiver 'read'".encode()
    expect(run(seed, *flags, "--check", source, *package), 2, expected_gap)
    expect(run(compiler, "source", "compile", source, binary, *package), 0)
    expect(run(binary), 0, stdout=b"B")
    print(f"{profile}: {len(cases)} differential protocol programs, {len(errors)} diagnostics and the recorded inference difference PASS",
          flush=True)


def check_call_ownership_modes(profile, work, compiler, flags):
    source = work / "call-ownership-mode.aila"
    cases = (
        ("function consume(take value: Buffer<Byte>) {}\nconst b = Buffer.bytes(4);\nconsume(use b);", "OWN006"),
        ('import {freeze as stop} from "std/bytes";\nconst b = Buffer.bytes(4);\nstop(use b);', "OWN006"),
        ('import {freeze} from "std/bytes";\nconst b = Buffer.bytes(4);\nfreeze(view b);', "OOP012"),
        ("class Box {}\nfunction inspect(view value: Box) {}\nconst b = new Box();\ninspect(use b);", "OOP019"),
        ("class Box { init(take value: Buffer<Byte>) {} }\nconst b = Buffer.bytes(4);\nconst wrapper = new Box(use b);", "OWN006"),
        ("class Box { public method add(view self, take v: Box) {} }\n"
         "const receiver = new Box();\nconst value = new Box();\nreceiver.add(use value);", "OWN006"),
    )
    targets = (X86_TARGET, "aarch64-unknown-linux-gnu", "riscv64-unknown-linux-gnu",
               "x86_64-pc-windows-msvc", "aarch64-apple-darwin")
    for data, code in cases:
        source.write_text(data)
        for target in targets:
            args = (*flags, "--check", source, "--target", target, "--diagnostics=json")
            expected = source_json(run(work / "seed", *args))
            actual = source_json(run(compiler, *args))
            assert actual == expected and actual["code"] == code, (data, actual, expected)
    print(f"{profile}: call ownership modes and related locations match on five analysis targets PASS", flush=True)


def check_object_ownership(profile, work, compiler, flags):
    source = work / "object-ownership.aila"
    binary = work / "object-ownership"
    reference = work / "reference-object-ownership"
    seed = work / "seed"
    model = """protocol Readable { method read(view self) -> i64; }
class Item {
    value: i64;
    init(v: i64) { self.value = v; }
    public method read(view self) -> i64 { return self.value; }
    public method advance(use self) { self.value = self.value + 1; }
    public method finish(take self) -> i64 { return self.value; }
}
impl Readable for Item;
class Box {
    item: Readable;
    init(take source: Readable) { self.item = give source; }
    public method read(view self) -> i64 { return (view self.item).read(); }
}
function consume(take value: Readable) -> i64 { return value.read(); }
function borrow(view value: Readable) -> i64 { return value.read(); }
function echo(take value: Readable) -> Readable { return give value; }
function boom(take value: Readable) { throw value.read(); }
"""
    cases = (
        ("""
const item = new Item(65);
const box = new Box(give item);
write(box.read());
const next = new Item(66);
const saved: Readable = echo(give next);
write(borrow(view saved));
const local = new Item(67);
const moved = give local;
write((give moved).finish());
""", b"ABC", b""),
        ("""
let item: Readable = new Item(65);
write(consume(give item));
item = new Item(66);
try {
    boom(give item);
} catch (reason) { write(reason); }
const after = new Item(67);
write(consume(give after));
""", b"ABC", b""),
        ("""
let item: Readable = new Item(65);
let i = 0;
while (i < 3) {
    write(consume(give item));
    i = i + 1;
    item = new Item(65 + i);
}
""", b"ABC", b""),
        ("""
function stop() { throw 65; }
const item = new Item(66);
try {
    if (read()) { consume(give item); stop(); }
    write(item.read());
} catch (reason) { write(reason); }
""", b"A", b"\x01"),
        ("""
function step(use first: Item, use second: Item) { (use first).advance(); (use second).advance(); }
class Pair {
    first: Item;
    second: Item;
    init() { self.first = new Item(64); self.second = new Item(65); }
    public method advance(use self) { step(use self.first, use self.second); }
    public method print(view self) io { write(self.first.read()); write(self.second.read()); }
}
const pair = new Pair();
(use pair).advance();
pair.print();
""", b"AB", b""),
        ("""
protocol Done { method done(take self) -> i64; }
class First { public method done(take self) -> i64 { return 65; } }
impl Done for First;
class Second { public method done(take self) -> i64 { return 66; } }
impl Done for Second;
function run(take task: Done) -> i64 { return (give task).done(); }
const first = new First();
const second = new Second();
write(run(give first));
write(run(give second));
""", b"AB", b""),
        ("""
function rejectArgument() -> i64 { throw 80; }
function consumeAfter(take item: Readable, number: i64) {}
class Delayed {
    item: Readable;
    init(take item: Readable, number: i64) { self.item = give item; }
    public method read(view self) -> i64 { return self.item.read(); }
    public method finish(take self, number: i64) {}
}
const first = new Item(65);
try { consumeAfter(give first, rejectArgument()); fail(); }
catch (reason) { if (reason !== 80) { fail(); } write(first.read()); }
const second = new Item(66);
try { const unused = new Delayed(give second, rejectArgument()); fail(); }
catch (reason) { if (reason !== 80) { fail(); } write(second.read()); }
const third = new Item(67);
const receiver = new Delayed(give third, 0);
try { (give receiver).finish(rejectArgument()); fail(); }
catch (reason) { if (reason !== 80) { fail(); } write(receiver.read()); }
""", b"ABC", b""),
    )
    for program, stdout, stdin in cases:
        source.write_text(model + program)
        expect(run(seed, *flags, source, "-o", reference), 0)
        expect(run(compiler, "source", "compile", source, binary, *flags), 0)
        expect(run(reference, input=stdin), 0, stdout=stdout)
        expect(run(binary, input=stdin), 0, stdout=stdout)

    dead = "OWN007 resource is not live on every path to this operation 'item'"
    errors = (
        ("const item = new Item(65); consume(@give item); write(^item.read());", dead),
        ("const item = new Item(65); consume(@give item); consume(^give item);", dead),
        ("const item = new Item(65); consume(@give item); write(borrow(^view item));", dead),
        ("const item = new Item(65); consume(@give item); write((^view item).read());", dead),
        ("function inspect(view p: Readable, n: i64) {} const item = new Item(65);"
         " inspect(^view item, consume(@give item));", dead),
        ("const item = new Item(65); if (read()) { consume(@give item); } write(^item.read());", dead),
        ("const item = new Item(65); while (read()) { consume(^@give item); }", dead),
        ("const item = new Item(65); try { boom(@give item); } catch (reason) { write(^item.read()); }", dead),
        ("function later(take first: Readable, n: i64) {} const item = new Item(65);"
         " try { later(@give item, 1 / 0); } catch (reason) { write(^item.read()); }", dead),
        ("let item = new Item(65); ^item = new Item(66);", "OWN008 assignment can overwrite a live resource 'item'"),
        ("let item = new Item(65); item = ^give item;", "OWN004 cannot give a resource to itself 'item'"),
        ("let item = new Item(65); item = (^give item);", "OWN004 cannot give a resource to itself 'item'"),
        ("function takeItem(take item: Item) { item = ^give item; }", "OWN004 cannot give a resource to itself 'item'"),
        ("let item = new Item(65); try { boom(give item); } catch (reason) { ^item = new Item(66); }",
         "OWN008 assignment can overwrite a live resource 'item'"),
        ("function moved(use item: Readable) { consume(^give item); }", "OWN003 cannot give a borrowed resource 'item'"),
        ("function moved(view item: Readable) -> Readable { return ^give item; }",
         "OOP013 a view cannot mutate or transfer the object 'item'"),
        ("write(^consume(new Item(65)));", "OWN006 call must match the parameter's use or take mode 'consume'"),
        ("const box = ^new Box(new Item(65));", "OWN006 call must match the parameter's use or take mode 'Box'"),
        ("class Bad { item: Readable; init(take x: Readable) { self.item = give x; self^.item = new Item(65); } }",
         "OOP009 initialization may repeat for field 'item'"),
        ("class Bad { item: Readable; init() { if (self^.item.read()) { return; } self.item = new Item(65); } }",
         "OOP008 field is not initialized on every path 'item'"),
        ("class Bad { item: Readable; init(){ self.item = new Item(65); }"
         " public method move(take self) -> Readable { return give self^.item; } }",
         "OOP038 an owned field can be borrowed through its instance 'item'"),
    )
    previous = binary.read_bytes()
    for marked, message in errors:
        line = model.count("\n") + 1
        before, _ = marked.split("^")
        column = len(before.replace("@", "")) + 1
        text = marked.replace("^", "").replace("@", "")
        source.write_text(model + text)
        prefix = os.fsencode(source) + b":"
        diagnostic = f"{line}:{column}: {message}".encode()
        old = run(seed, *flags, "--check", source)
        assert old.returncode == 2 and old.stdout == b"", old
        assert old.stderr.splitlines()[0].removeprefix(prefix) == diagnostic, (marked, old.stderr)
        new = run(compiler, "source", "compile", source, binary, *flags)
        expect(new, 2, prefix + diagnostic)
        if "@" in marked:
            position = len(marked.split("@")[0].replace("^", "")) + 1
            witness = b"note: resource transferred at " + prefix + f"{line}:{position}".encode()
            assert witness in old.stderr.splitlines() and witness in new.stderr.splitlines(), (marked, old.stderr, new.stderr)
        assert binary.read_bytes() == previous
    replacement_rejections = (
        ("use self, use proposed: Readable", "give proposed", "OWN003"),
        ("use self, view proposed: Readable", "proposed", "OWN001"),
        ("take self", "give self", "OWN004"),
    )
    for parameters, value, code in replacement_rejections:
        source.write_text(model + f"""
class Replaceable {{
    held: Readable;
    init(take first: Readable) {{ self.held = give first; }}
    public method read(view self) -> i64 {{ return self.held.read(); }}
    public method replace({parameters}) {{ self.held = {value}; }}
}}
impl Readable for Replaceable;
""")
        new = run(compiler, "source", "compile", source, binary, *flags)
        assert new.returncode == 2 and new.stdout == b"", new
        assert f": {code} ".encode() in new.stderr.splitlines()[0], new.stderr
        assert binary.read_bytes() == previous
    print(f"{profile}: {len(cases)} differential object ownership programs, {len(errors)} differential diagnostics "
          f"and {len(replacement_rejections)} field replacement diagnostics PASS", flush=True)


def check_byte_sources(profile, work, compiler, flags, *, target=(), runner=()):
    source = work / "byte-values.aila"
    binary = work / "byte-values"
    reference = work / "reference-byte-values"
    seed = work / "seed"
    (work / "byte-facade.aila").write_text(
        'export { byteLength as size, byteAt as at } from "std/bytes";\n'
        'export function bytes() -> Bytes { return Bytes("A\u00e9\\0BCDEFZ"); }\n'
    )
    imports = 'import { byteAt, byteLength } from "std/bytes";\n'
    cases = (
        (r"""
const a: Bytes = Bytes(("A\0é世界"));
const b = Bytes("A\0é世界");
if (a === b && a !== Bytes("A\0é世畀") && Bytes("") === Bytes("") &&
    a !== Bytes("A\0é") && Bytes("A") !== Bytes("A\0")) { write(65); }
""", b"A"),
        ("""
import { size, at, bytes } from "./byte-facade.aila";
const text: Bytes = bytes();
write(65 + size(text) - 10);
write(at(text, 0) + 1);
write(at(text, 3) + 67);
write(at(text, 9));
""", b"ABCZ"),
        (imports + """
function guarded(text: Bytes, offset: i64) -> i64 { return byteAt(text, offset); }
const a = Bytes("A");
try { guarded(a, -1); fail(); } catch (reason) { write(reason + 2166); }
try { guarded(a, byteLength(a)); fail(); } catch (reason) { write(reason + 2167); }
try { guarded(Bytes(""), 0); fail(); } catch (reason) { write(reason + 2168); }
""", b"ABC"),
        ("""
record Row { text: Bytes }
const a = Row { text: Bytes("A") };
const b = Row { text: Bytes("A") };
if (a === b && a !== Row { text: Bytes("B") }) { write(65); }
const opt = Option<Bytes>.Some(Bytes("B"));
if (opt === Option<Bytes>.Some(Bytes("B")) && opt !== Option<Bytes>.None) { write(66); }
const error = Result<i64, Bytes>.Err(Bytes("C"));
if (error === Result<i64, Bytes>.Err(Bytes("C")) && error !== Result<i64, Bytes>.Err(Bytes("D"))) { write(67); }
""", b"ABC"),
        (imports + """
const first = Bytes("A");
let next = Bytes("");
let i = 0;
while (i < 300) {
    next = Bytes("1234567890123456789012345678901234567890123456789B");
    i = i + 1;
}
write(byteAt(first, 0));
write(byteAt(next, byteLength(next) - 1));
""", b"AB"),
        ("""
function byteAt(value: i64) -> i64 { return value + 1; }
function byteLength() -> i64 { return 65; }
write(byteLength());
write(byteAt(65));
""", b"AB"),
    )
    for program, stdout in cases:
        source.write_text(program)
        expect(run(seed, *flags, source, "-o", reference), 0)
        expect(run(compiler, "source", "compile", source, binary, *target), 0)
        expect(run(reference), 0, stdout=stdout)
        expect(run(*runner, binary), 0, stdout=stdout)

    previous = binary.read_bytes()
    errors = (
        ('const bytes = Bytes(^42);', "TYPE013 Bytes constructor requires a string literal 'Bytes'"),
        ('const bytes: Bytes = ^"A";', "string literal requires a byte I/O function"),
        ('const bytes = ^Bytes("A") + Bytes("B");', "TYPE001 expected 'i64', found 'Bytes'"),
        ('const bytes = 1f64 + ^Bytes("A");', "TYPE001 expected 'f64', found 'Bytes'"),
        ('const bytes = 1 === ^Bytes("A");', "TYPE001 expected 'i64', found 'Bytes'"),
        ('if (^Bytes("A") < Bytes("B")) { write(65); }', "TYPE010 ordering requires numeric values 'Bytes'"),
        ('write(^Bytes("AB"));', "TYPE001 expected 'i64', found 'Bytes'"),
        ('const bytes = Bytes("A"); ^byteLength(bytes);', "unknown function 'byteLength'"),
    )
    for marked, message in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        diagnostic = f"1:{len(before) + 1}: {message}".encode()
        prefix = os.fsencode(source) + b":"
        result = run(seed, *flags, "--check", source)
        assert result.returncode == 2 and result.stdout == b"", result
        assert result.stderr.splitlines()[0].removeprefix(prefix) == diagnostic, (marked, result.stderr)
        expect(run(compiler, "source", "compile", source, binary, *target), 2,
               prefix + diagnostic + source_target_context(target))
        assert binary.read_bytes() == previous
    print(f"{profile}: {len(cases)} differential byte value programs and {len(errors)} diagnostics PASS", flush=True)


def check_argument_sources(profile, work, compiler, flags, *, target=(), runner=(), typed=True):
    source = work / "arguments.aila"
    binary = work / "arguments"
    reference = work / "reference-arguments"
    seed = work / "seed"
    source.write_text(r'''
import { bytesFromCells as snapshot, findByte } from "std/bytes";
import { readI64LeAt } from "std/binary";

function first() -> i64 { write(65); return 12; }
function second() -> i64 { write(66); return 1; }
memory[12] = 9223372036854775807i64;
if (atomicAdd(first(), second()) !== 9223372036854775807i64) { fail(); }
if (atomicSwap(12, 73) !== -9223372036854775808i64 || memory[12] !== 73) { fail(); }
try { atomicAdd(-1, 1); fail(); } catch (reason) { if (reason !== -1004) { fail(); } }
try { atomicSwap(1048576, 1); fail(); } catch (reason) { if (reason !== -1004) { fail(); } }

if (argument(0, 500) <= 0 || argument(-1, 1048576) !== -1 || argument(99, -1) !== -1) { fail(); }
try { argument(1, -1); fail(); } catch (reason) { if (reason !== -1004) { fail(); } }
const count = argument(1, 100);
if (count !== 3 || snapshot(100, count) !== Bytes("Bé") || memory[103] !== 0) { fail(); }
try { argument(1, 1048575); fail(); } catch (reason) { if (reason !== -1004) { fail(); } }
if (memory[1048575] !== 66 || argument(2, 1048575) !== 0 || memory[1048575] !== 0) { fail(); }

if (copyBytes(-1, "") !== 0 || copyBytes(20, ("\0é")) !== 3) { fail(); }
if (snapshot(20, 3) !== Bytes("\0é") || snapshot(1048576, 0) !== Bytes("")) { fail(); }
try { copyBytes(1048575, "BC"); fail(); } catch (reason) { if (reason !== -1004) { fail(); } }
if (memory[1048575] !== 66) { fail(); }
memory[23] = 256;
try { snapshot(20, 4); fail(); } catch (reason) { if (reason !== -22) { fail(); } }
try { snapshot(1048575, 2); fail(); } catch (reason) { if (reason !== -2101) { fail(); } }
try { snapshot(-1, 0); fail(); } catch (reason) { if (reason !== -2101) { fail(); } }
try { snapshot(20, -1); fail(); } catch (reason) { if (reason !== -2101) { fail(); } }

const bytes = snapshot(20, 3);
if (findByte(bytes, 195, 1) !== 1 || findByte(bytes, 0, 1) !== -1 || findByte(bytes, 169, 3) !== -1) { fail(); }
try { findByte(bytes, 256, -1); fail(); } catch (reason) { if (reason !== -22) { fail(); } }
try { findByte(bytes, 169, -1); fail(); } catch (reason) { if (reason !== -2101) { fail(); } }
try { findByte(bytes, 169, 4); fail(); } catch (reason) { if (reason !== -2101) { fail(); } }
const packed = Bytes("_abcdefgh");
if (readI64LeAt(packed, 1) !== 0x6867666564636261i64) { fail(); }
try { readI64LeAt(packed, 2); fail(); } catch (reason) { if (reason !== -61) { fail(); } }
try { readI64LeAt(packed, 9); fail(); } catch (reason) { if (reason !== -61) { fail(); } }
try { readI64LeAt(packed, 10); fail(); } catch (reason) { if (reason !== -2101) { fail(); } }
try { readI64LeAt(packed, -1); fail(); } catch (reason) { if (reason !== -2101) { fail(); } }
write(67);
''')
    expect(run(seed, *flags, source, "-o", reference), 0)
    expect(run(compiler, "source", "compile", source, binary, *target), 0)
    expect(run(reference, "Bé", ""), 0, stdout=b"ABC")
    expect(run(*runner, binary, "Bé", ""), 0, stdout=b"ABC")

    source.write_text("copyBytes(0, missing);\n")
    diagnostic = b"1:14: copyBytes expects a string literal"
    seed_result = run(seed, *flags, "--check", source)
    assert seed_result.returncode == 2 and seed_result.stderr.splitlines()[0].endswith(diagnostic), seed_result
    expect(run(compiler, "source", "compile", source, binary, *target), 2,
           os.fsencode(source) + b":" + diagnostic + source_target_context(target))

    if not typed:
        print(f"{profile}: argument cells, byte snapshots, byte search and little-endian reads match the reference PASS", flush=True)
        return

    spans = ROOT.parent / "stdlib/tests/byte-spans.aila"
    expect(run(seed, *flags, spans, "-o", reference), 0)
    expect(run(compiler, "source", "compile", spans, binary), 0)
    for image in (reference, binary):
        expect(run(image), 0)

    package = work / "safe-cli"
    (package / "src").mkdir(parents=True)
    manifest = package / "aila.toml"
    manifest.write_text('[package]\nname = "safe-cli"\nversion = "1.0.0"\nmode = "safe"\n')
    source = package / "src/main.aila"
    source.write_text('''
import { Arguments, ArgumentCursor, ArgumentSource } from "std/cli";

const source: ArgumentSource = new Arguments();
const cursor = new ArgumentCursor(give source, 1);
const option = (use cursor).next();
if (!option.isOption() || option.name() !== Bytes("--path") || option.index() !== 1) { fail(); }
if ((use cursor).requiredValue(view option) !== Bytes("two words")) { fail(); }
const empty = (use cursor).next();
if (!empty.present() || empty.isOption() || empty.name() !== Bytes("")) { fail(); }
const positional = (use cursor).next();
if (positional.isOption() || positional.name() !== Bytes("-h") || positional.index() !== 4) { fail(); }
const utf8 = (use cursor).next();
const end = (use cursor).next();
if (utf8.name() !== Bytes("é") || end.present()) { fail(); }
write(65);
''')
    expect(run(seed, *flags, "--package", "--manifest-path", manifest, "-o", reference), 0)
    expect(run(compiler, "source", "compile", source, binary, "--manifest-path", manifest), 0)
    for image in (reference, binary):
        expect(run(image, "--path=two words", "", "--", "-h", "é"), 0, stdout=b"A")

    previous = binary.read_bytes()
    errors = (
        ("^atomicAdd(0, 1);", "SAFE001 raw operation is unavailable in safe mode 'atomicAdd'"),
        ("^atomicSwap(0, 1);", "SAFE001 raw operation is unavailable in safe mode 'atomicSwap'"),
        ("^argument(0, 0);", "SAFE001 raw operation is unavailable in safe mode 'argument'"),
        ('^copyBytes(0, "A");', "SAFE001 raw operation is unavailable in safe mode 'copyBytes'"),
        ('import { ^bytesFromCells as snapshot } from "std/bytes";',
         "SAFE002 standard library export has no safe interface 'bytesFromCells'"),
    )
    for marked, message in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        diagnostic = os.fsencode(source) + f":1:{len(before) + 1}: {message}".encode()
        expect(run(seed, *flags, "--package", "--manifest-path", manifest, "--check"), 2, diagnostic)
        expect(run(compiler, "source", "compile", source, binary, "--manifest-path", manifest), 2, diagnostic)
        assert binary.read_bytes() == previous
    print(f"{profile}: atomic cells, argument boundaries, SDK byte spans, safe std/cli and {len(errors)} safe diagnostics PASS",
          flush=True)


def utf8_cases():
    rng = random.Random(72)
    corpus = [b"", b"01234567" * 7, b"\0" * 64, b"a" * 60 + b"\xf4\x8f\xbf\xbf"]
    for prefix in range(25):
        for sample in (b"\x80", b"\xc0\xbf", b"\xc2", b"\xe0\x80\xbf", b"\xed\xa0\x80",
                       b"\xf0\x8f\xbf\xbf", b"\xf4\x90\x80\x80", b"\xf5\x80\x80\x80",
                       b"\x00\x7f\xc2\x80\xdf\xbf\xe0\xa0\x80\xf4\x8f\xbf\xbf"):
            corpus.append(b"a" * prefix + sample)
        for scalar in ("é", "€", "🚀"):
            encoded = scalar.encode()
            for offset in range(1, len(encoded)):
                corpus.append(b"a" * prefix + encoded[:offset])
                corpus.append(b"a" * prefix + encoded[:offset] + b"!" + encoded[offset + 1:])
    for _ in range(900):
        size = rng.randrange(1, 21)
        corpus.append(b"a" * rng.randrange(33) + bytes(rng.randrange(256) for _ in range(size)))
        scalars = [rng.randrange(0x110000) for _ in range(rng.randrange(1, 8))]
        corpus.append("".join(chr(cp) for cp in scalars if not 0xD800 <= cp <= 0xDFFF).encode())
    expected = bytearray()
    for sample in corpus:
        result = -1
        try:
            sample.decode()
        except UnicodeDecodeError as error:
            result = error.start
        expected.append(result + 1)
    input_bytes = b"".join(bytes([len(sample)]) + sample for sample in corpus)
    return input_bytes, bytes(expected)


def check_immutable_utf8(profile, work, compiler, flags, *, target=(), runner=()):
    source = work / "utf8-byte-spans.aila"
    binary = work / "utf8-byte-spans"
    reference = work / "reference-utf8-byte-spans"
    source.write_text('''
import { bytesFromCells } from "std/bytes";
import { utf8ErrorOffset } from "std/string";
let count = read();
while (count >= 0) {
    let index = 0;
    while (index < count) {
        memory[1000 + index] = read();
        index = index + 1;
    }
    write(utf8ErrorOffset(bytesFromCells(1000, count)) + 1);
    count = read();
}
''')
    input_bytes, expected = utf8_cases()
    expect(run(work / "seed", *flags, source, "-o", reference), 0)
    expect(run(compiler, "source", "compile", source, binary, *target), 0)
    expect(run(reference, input=input_bytes), 0, stdout=expected)
    expect(run(*runner, binary, input=input_bytes), 0, stdout=expected)

    package = work / "safe-utf8"
    sources = package / "src"
    sources.mkdir(parents=True)
    manifest = package / "aila.toml"
    manifest.write_text('[package]\nname = "safe-utf8"\nversion = "1.0.0"\nmode = "safe"\n')
    (sources / "main.aila").write_text('import { utf8ErrorOffset } from "std/string";\n'
                                      'if (utf8ErrorOffset(Bytes("é")) !== -1) { fail(); }\nwrite(65);\n')
    expect(run(work / "seed", *flags, "--package", "--manifest-path", manifest, "-o", reference), 0)
    expect(run(compiler, "--package", "--manifest-path", manifest, "-o", binary, *target), 0)
    expect(run(reference), 0, stdout=b"A")
    expect(run(*runner, binary), 0, stdout=b"A")
    print(f"{profile}: {len(expected)} immutable UTF-8 spans and safe SDK entry match the reference PASS", flush=True)


def check_text_sources(profile, work, compiler, flags, *, target=(), runner=()):
    seed = work / "seed"
    binary = work / "sdk-test"
    reference = work / "reference-sdk-test"
    tests = ("string", "string-scalar-loop", "string-map", "binary", "float")
    for name in tests:
        source = ROOT.parent / "stdlib/tests" / (name + ".aila")
        expect(run(seed, *flags, source, "-o", reference), 0)
        expect(run(compiler, "source", "compile", source, binary, *target), 0)
        expect(run(reference), 0)
        expect(run(*runner, binary), 0)

    source = work / "utf8-corpus.aila"
    source.write_text('''
import { appendByte, bufferBytes, clearBuffer } from "std/bytes";
import { utf8BufferErrorOffset, utf8ErrorOffset } from "std/string";
const buffer = Buffer.bytes(64);
let size = read();
while (size >= 0) {
    clearBuffer(use buffer);
    let index = 0;
    while (index < size) {
        appendByte(use buffer, read());
        index = index + 1;
    }
    const bytes = bufferBytes(use buffer, 0, size);
    write(utf8ErrorOffset(bytes) + 1);
    write(utf8BufferErrorOffset(use buffer) + 1);
    size = read();
}
''')
    input_bytes, expected = utf8_cases()
    expected = bytes(value for offset in expected for value in (offset, offset))
    expect(run(seed, *flags, source, "-o", reference), 0)
    expect(run(compiler, "source", "compile", source, binary, *target), 0)
    expect(run(reference, input=input_bytes), 0, stdout=expected)
    expect(run(*runner, binary, input=input_bytes), 0, stdout=expected)

    source = work / "exit.aila"
    source.write_text('''
import { processExit } from "std/process";
write("buffered stdout");
writeError("written stderr");
try { processExit(77); } catch (reason) { fail(); }
write(65);
''')
    expect(run(seed, *flags, source, "-o", reference), 0)
    expect(run(compiler, "source", "compile", source, binary, *target), 0)
    expect(run(reference), 77, b"written stderr")
    expect(run(*runner, binary), 77, b"written stderr")

    print(f"{profile}: {len(tests)} SDK tests, {len(expected) // 2} UTF-8 spans and explicit process exit PASS", flush=True)


def check_buffer_sources(profile, work, compiler, flags, *, target=(), runner=()):
    source = work / "buffer-values.aila"
    binary = work / "buffer-values"
    reference = work / "reference-buffer-values"
    seed = work / "seed"
    (work / "buffer-facade.aila").write_text(
        'export { appendByte as push, growBuffer as grow, freeze as snapshot, byteAt } from "std/bytes";\n'
    )
    cases = (
        ('''import { push, grow, snapshot, byteAt } from "./buffer-facade.aila";
function retain(take value: Buffer<Byte>) -> Buffer<Byte> { return give value; }
let b = Buffer.bytes(1);
push(use b, 65);
b = grow(give b, 16384);
push(use b, 66);
const c = retain(give b);
const text = snapshot(give c);
write(byteAt(text, 0));
write(byteAt(text, 1));
''', b"AB"),
        ('''import { appendBytes, appendBytesRange, appendBufferHistory, bufferBytes, setBufferByte,
    bufferByteAt, bufferLength, clearBuffer, freeze, byteLength } from "std/bytes";
const b = Buffer.bytes(8);
appendBytesRange(use b, Bytes("xABy"), 1, 2);
appendBufferHistory(use b, 2, 6);
if (bufferLength(use b) === 8 && bufferBytes(use b, 0, 8) === Bytes("ABABABAB")) { write(65); }
const prefix = bufferBytes(use b, 1, 2);
setBufferByte(use b, 1, 67);
if (prefix === Bytes("BA")) { write(66); }
write(bufferByteAt(use b, 1));
clearBuffer(use b);
appendBytes(use b, Bytes("D"));
write(byteLength(freeze(give b)) + 67);
''', b"ABCD"),
        ('''import { appendBytes, appendBufferHistory, bufferBytes, setBufferByte, byteAt, byteLength } from "std/bytes";
const b = Buffer.bytes(4096);
appendBytes(use b, Bytes("AB"));
appendBufferHistory(use b, 2, 4094);
const part = bufferBytes(use b, 1, 4094);
setBufferByte(use b, 1, 90);
const far = Buffer.bytes(37);
appendBytes(use far, Bytes("abcdefghijkl"));
appendBufferHistory(use far, 12, 25);
if (bufferBytes(use far, 0, 37) !== Bytes("abcdefghijklabcdefghijklabcdefghijkla")) { fail(); }
if (byteLength(part) === 4094) { write(byteAt(part, 4093)); }
write(byteAt(part, 0));
''', b"AB"),
        ('''import { appendBytes, bufferI64, setBufferI64, bufferByteAt } from "std/bytes";
const b = Buffer.bytes(9);
const word = 0x4847464544434241i64;
appendBytes(use b, Bytes("ABCDEFGHI"));
setBufferI64(use b, 1, word);
write(bufferByteAt(use b, 8));
if (bufferI64(use b, 1) === word) { write(65); }
''', b"HA"),
        ('''import { appendByte, appendBytesRange, setBufferByte, bufferByteAt, bufferBytes, freeze, byteLength } from "std/bytes";
try { const negative = Buffer.bytes(-1); } catch (reason) { write(reason + 2166); }
try { const large = Buffer.bytes(4294967296i64); } catch (reason) { write(reason + 2167); }
const b = Buffer.bytes(1);
appendByte(use b, 88);
try { appendByte(use b, 65); } catch (reason) { write(reason + 2168); }
try { setBufferByte(use b, 9, 256); } catch (reason) { write(reason + 90); }
try { appendBytesRange(use b, Bytes("A"), 2, 0); } catch (reason) { write(reason + 2170); }
try { bufferByteAt(use b, -1); } catch (reason) { write(reason + 2171); }
try { bufferBytes(use b, 1, 1); } catch (reason) { write(reason + 2172); }
if (byteLength(bufferBytes(use b, 1, 0)) === 0 && freeze(give b) === Bytes("X")) { write(72); }
''', b"ABCDEFGH"),
        ('''import { appendByte, bufferByteAt } from "std/bytes";
class Counter {
    data: Buffer<Byte>;
    init() { self.data = Buffer.bytes(1); }
    public method put(use self, byte: i64) { appendByte(use self.data, byte); }
    public method item(use self) -> i64 { return bufferByteAt(use self.data, 0); }
}
const counter = new Counter();
(use counter).put(65);
write((use counter).item());
''', b"A"),
    )
    for program, stdout in cases:
        source.write_text(program)
        expect(run(seed, *flags, source, "-o", reference), 0)
        expect(run(compiler, "source", "compile", source, binary, *target), 0)
        expect(run(reference), 0, stdout=stdout)
        expect(run(*runner, binary), 0, stdout=stdout)

    errors = (
        ("function f(use x: Buffer<^i64>) {}", "OWN009 expected Buffer<Byte>"),
        ("function f(^view b: Buffer<Byte>) {}", "OOP012 view requires an object 'b'"),
        ("record Item { ^data: Buffer<Byte> }", "OWN012 a record field must be a value 'data'"),
        ("function f() -> ^Option<Buffer<Byte>> { return Option<Buffer<Byte>>.None; }",
         "GEN001 generic elements require a scalar or immutable snapshot, found 'Buffer'"),
        ("const b = Buffer.bytes(0); const c = ^b;", "OWN001 a resource needs use or give and an owner for each result 'Buffer'"),
        ('import { freeze, bufferLength } from "std/bytes"; const b = Buffer.bytes(0);'
         ' const bytes = freeze(give b); write(bufferLength(^use b));',
         "OWN007 resource is not live on every path to this operation 'b'"),
    )
    previous = binary.read_bytes()
    for marked, message in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        diagnostic = f"1:{len(before) + 1}: {message}".encode()
        prefix = os.fsencode(source) + b":"
        result = run(seed, *flags, "--check", source)
        assert result.returncode == 2 and result.stdout == b"", result
        assert result.stderr.splitlines()[0].removeprefix(prefix) == diagnostic, (marked, result.stderr)
        expect(run(compiler, "source", "compile", source, binary, *target), 2,
               prefix + diagnostic + source_target_context(target))
        assert binary.read_bytes() == previous
    print(f"{profile}: {len(cases)} differential buffer programs and {len(errors)} diagnostics PASS", flush=True)


def compile_runtime_fixture(compiler, source, image, target, fixture_compile, *options, message=b""):
    if fixture_compile is None:
        expect(run(compiler, "source", "compile", source, image, *options, *target), 0, message)
    else:
        fixture_compile(compiler, source, image, *options)


def check_file_sources(profile, work, compiler, flags, *, target=(), runner=(), descriptor_limit=True,
                       suffix="", native_link=None, fixture_compile=None):
    import resource

    source = work / "file-values.aila"
    seed = work / "seed"
    reference = work / "reference-file-values"
    binary = work / f"file-values{suffix}"
    cases = (
        ('''import { openRead, readInto, readIntoAt, fileByteLength, freeze, close } from "std/bytes";
const file = openRead(Bytes("input"));
const buffer = Buffer.bytes(6);
if (fileByteLength(use file) !== 6u64) { fail(); }
try { readIntoAt(use file, use buffer, 9223372036854775807u64, 1); fail(); }
catch (reason) { if (reason !== -34) { fail(); } }
try { readIntoAt(use file, use buffer, 18446744073709551615u64, 0); fail(); }
catch (reason) { if (reason !== -34) { fail(); } }
if (readIntoAt(use file, use buffer, 2u64, 2) !== 2) { fail(); }
if (readInto(use file, use buffer, 4) !== 4) { fail(); }
if (readInto(use file, use buffer, 0) !== 0) { fail(); }
if (freeze(give buffer) !== Bytes("repare") || close(give file) !== 0) { fail(); }
write(65);
''', b"A", None),
        ('''import { openCreate, openAppend, readIntoAt, writeBytes, writeBuffer, appendBytes, sync, close } from "std/bytes";
const file = openCreate(Bytes("output"));
if (writeBytes(use file, Bytes("xABy"), 1, 2) !== 2) { fail(); }
const buffer = Buffer.bytes(2);
try { readIntoAt(use file, use buffer, 0u64, 1); fail(); }
catch (reason) { if (reason !== -9) { fail(); } }
appendBytes(use buffer, Bytes("CD"));
if (writeBuffer(use file, use buffer, 0, 2) !== 2 || sync(use file) !== 0) { fail(); }
if (close(give file) !== 0) { fail(); }
const tail = openAppend(Bytes("output"));
if (writeBytes(use tail, Bytes("E"), 0, 1) !== 1 || sync(use tail) !== 0 || close(give tail) !== 0) { fail(); }
try { const duplicate = openCreate(Bytes("output")); fail(); }
catch (reason) { if (reason !== -17) { fail(); } }
write(65);
''', b"A", b"ABCDE"),
        ('''import { openRead, openReadFollowing, readInto, writeBytes, fileByteLength, close } from "std/bytes";
try { const absent = openRead(Bytes("missing")); fail(); } catch (reason) { if (reason !== -2) { fail(); } }
try { const empty = openRead(Bytes("")); fail(); } catch (reason) { if (reason !== -22) { fail(); } }
try { const link = openRead(Bytes("link")); fail(); } catch (reason) { if (reason !== -40) { fail(); } }
const file = openReadFollowing(Bytes("link"));
if (fileByteLength(use file) !== 6u64) { fail(); }
try { writeBytes(use file, Bytes("A"), 0, 1); fail(); } catch (reason) { if (reason !== -9) { fail(); } }
const buffer = Buffer.bytes(1);
try { readInto(use file, use buffer, 2); fail(); } catch (reason) { if (reason !== -2101) { fail(); } }
if (readInto(use file, use buffer, 1) !== 1 || close(give file) !== 0) { fail(); }
write(65);
''', b"A", None),
        ('''import { openRead, openReadFollowing, openAppend, openCreate, writeBytes, fileByteLength, sync, close } from "std/bytes";
const output = openCreate(Bytes("output"));
if (writeBytes(use output, Bytes("xABy"), 1, 2) !== 2 || writeBytes(use output, Bytes(""), 0, 0) !== 0) { fail(); }
try { writeBytes(use output, Bytes("A"), -1, 1); fail(); } catch (reason) { if (reason !== -2101) { fail(); } }
try { writeBytes(use output, Bytes("A"), 0, 2); fail(); } catch (reason) { if (reason !== -2101) { fail(); } }
if (sync(use output) !== 0 || close(give output) !== 0) { fail(); }
try { const duplicate = openCreate(Bytes("output")); fail(); } catch (reason) { if (reason !== -17) { fail(); } }
const tail = openAppend(Bytes("output"));
if (writeBytes(use tail, Bytes("C"), 0, 1) !== 1 || close(give tail) !== 0) { fail(); }
try { const bad = openRead(Bytes("in\\0put")); fail(); } catch (reason) { if (reason !== -22) { fail(); } }
try { const link = openRead(Bytes("link")); fail(); } catch (reason) { if (reason !== -40) { fail(); } }
const input = openReadFollowing(Bytes("link"));
if (fileByteLength(use input) !== 6u64 || close(give input) !== 0) { fail(); }
write(65);
''', b"A", b"ABC"),
        ('''import { openRead, fileByteLength } from "std/bytes";
class Holder {
    source: File;
    init(take source: File, reject: bool) {
        self.source = give source;
        if (reject) { throw 65; }
    }
    public method size(use self) -> u64 io { return fileByteLength(use self.source); }
}
function create(reject: bool) -> Holder {
    const file = openRead(Bytes("input"));
    return new Holder(give file, reject);
}
function reject(take file: File) { throw 66; }
let index = 0;
while (index < 64) {
    const direct = openRead(Bytes("input"));
    const holder = create(false);
    if ((use holder).size() !== 6u64) { fail(); }
    try { const broken = create(true); fail(); } catch (reason) { if (reason !== 65) { fail(); } }
    try { const file = openRead(Bytes("input")); reject(give file); }
    catch (reason) { if (reason !== 66) { fail(); } }
    index = index + 1;
    if (index < 64) { continue; }
    break;
}
write(65);
''', b"A", None),
        ('''import { openRead, readInto, freeze, sync, close } from "std/bytes";
const file = openRead(Bytes("вход-文.txt"));
const buffer = Buffer.bytes(6);
if (sync(use file) !== 0 || readInto(use file, use buffer, 6) !== 6) { fail(); }
if (freeze(give buffer) !== Bytes("parent") || close(give file) !== 0) { fail(); }
write(65);
''', b"A", None),
    )
    for index, (program, stdout, output) in enumerate(cases):
        source.write_text(program)
        expect(run(seed, *flags, source, "-o", reference), 0)
        compile_runtime_fixture(compiler, source, binary, target, fixture_compile)
        for executable in (reference, binary):
            directory = work / f"{profile}-{executable.name}-files-{index}"
            directory.mkdir()
            (directory / "input").write_bytes(b"parent")
            if executable == binary and native_link is not None:
                native_link(directory)
            else:
                (directory / "link").symlink_to("input")
            (directory / "вход-文.txt").write_bytes(b"parent")
            command = (executable,) if executable == reference else (*runner, executable)
            limit = executable == reference or descriptor_limit
            result = run(*command, cwd=directory, preexec_fn=(
                (lambda: resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))) if limit else None))
            assert (result.returncode, result.stdout, result.stderr) == (0, stdout, b""), (index, result)
            assert (directory / "input").read_bytes() == b"parent"
            if output is None:
                assert not (directory / "output").exists()
            else:
                assert (directory / "output").read_bytes() == output

    print(f"{profile}: {len(cases)} differential file programs, file contents and cleanup PASS", flush=True)


def check_stream_paths(profile, work, compiler, flags, *, target=(), runner=(), reference_retains_output=False):
    import resource

    directory = work / "stream paths"
    directory.mkdir()
    source = directory / "main.aila"
    reference = directory / "reference"
    image = directory / "native"
    artifacts = (reference, image)
    first = directory / "первый input"
    second = directory / "второй input"
    previous = directory / "previous output"
    output = directory / "новый output"
    missing = directory / "missing file"
    first.write_bytes(b"AB")
    second.write_bytes(bytes(range(256)) * 37)
    previous.write_bytes(b"untouched")

    def build(body):
        source.write_text(body)
        expect(run(work / "seed", *flags, source, "-o", reference, *target), 0)
        expect(run(compiler, "source", "compile", source, image, *target), 0)

    def limit_descriptors():
        resource.setrlimit(resource.RLIMIT_NOFILE, (12, 12))

    build(r"""
if (argument(1, 1000) < 1 || argument(2, 6000) < 1 || argument(3, 11000) < 1 ||
    argument(4, 16000) < 1 || argument(5, 21000) < 1) { fail(); }
if (read() !== 83 || inputFrom(1000) !== 0 || read() !== 65) { fail(); }
try { inputFrom(21000); fail(); } catch (reason) { if (reason !== -1013) { throw reason; } }
if (read() !== 66 || read() !== -1) { fail(); }
let attempt = 0;
while (attempt < 40) {
    inputFrom(1000);
    if (read() !== 65) { fail(); }
    attempt = attempt + 1;
}
inputFrom(6000);
if (outputTo(11000) !== 0) { fail(); }
write(255);
outputTo(16000);
memory[16000] = 0; // the selected path has already been copied
let current = read();
while (current >= 0) { write(current); current = read(); }
if (argument(6, 21000) >= 0) { fail(); }
""")
    paths = (first, second, previous, output, missing)
    payload = b"\xff" + second.read_bytes()
    for artifact in artifacts:
        expect(run(*runner, artifact, *paths, "reject", input=b"S", preexec_fn=limit_descriptors), 2, b"program rejected its input (fail)")
        assert not output.exists()
        expect(run(*runner, artifact, *paths, input=b"S", preexec_fn=limit_descriptors, umask=0o027), 0)
        assert output.read_bytes() == payload and stat.S_IMODE(output.stat().st_mode) == 0o750
        assert previous.read_bytes() == b"untouched"
        expect(run(*runner, artifact, *paths, "reject", input=b"S", preexec_fn=limit_descriptors), 2, b"program rejected its input (fail)")
        assert output.read_bytes() == payload
        output.unlink()

    build(r"""
memory[1048575] = 65;
try { inputFrom(1048575); fail(); } catch (reason) { if (reason !== -1004) { throw reason; } }
memory[1] = -1;
try { inputFrom(1); fail(); } catch (reason) { if (reason !== -1008) { throw reason; } }
try { outputTo(2); fail(); } catch (reason) { if (reason !== -1012) { throw reason; } }
let i = 0;
while (i < 4096) { memory[10000 + i] = 65; i = i + 1; }
try { outputTo(10000); fail(); } catch (reason) { if (reason !== -1012) { throw reason; } }
memory[14095] = 0;
if (outputTo(10000) !== 0) { fail(); }
if (argument(1, 1000) < 1) { fail(); }
outputTo(1000);
""")
    for artifact in artifacts:
        expect(run(*runner, artifact, missing / "uncreatable"), 2, b"cannot open file")
        expect(run(*runner, artifact, output), 0)
        assert output.is_file() and not output.read_bytes()
        output.unlink()

    # The reference x86-64 backend overwrote the previous path during copying.
    build(r"""
if (argument(1, 1000) < 1) { fail(); }
outputTo(1000);
try { outputTo(6000); fail(); } catch (reason) { if (reason !== -1012) { throw reason; } }
write("new payload");
""")
    if reference_retains_output:
        expect(run(*runner, reference, previous), 0)
        assert previous.read_bytes() == b"new payload"
        previous.write_bytes(b"untouched")
    else:
        expect(run(*runner, reference, previous), 0, stdout=b"new payload")
        assert previous.read_bytes() == b"untouched"
    expect(run(*runner, image, previous), 0)
    assert previous.read_bytes() == b"new payload"

    manifest = directory / "aila.toml"
    manifest.write_text('[package]\nname = "stream-paths"\nversion = "1"\nmode = "safe"\n')
    earlier = image.read_bytes()
    for name in ("inputFrom", "outputTo"):
        source.write_text(f"{name}(0);\n")
        message = f"{source}:1:1: SAFE001 raw operation is unavailable in safe mode '{name}'".encode()
        expect(run(compiler, "source", "compile", source, image, "--manifest-path", manifest, *target), 2,
               message + source_target_context(target))
    assert image.read_bytes() == earlier
    print(f"{profile}: redirected streams, binary data, path faults, descriptor reuse and output preservation PASS", flush=True)


def check_raw_file_runtime(profile, work, compiler, flags, *, target=(), runner=(), suffix=""):
    directory = work / "raw-file-runtime"
    directory.mkdir()
    image = directory / f"raw-file-runtime{suffix}"
    source = ROOT / "tests/fixtures/raw_file_runtime.aila"
    expect(run(compiler, source, "-o", image, *target, *flags), 0)
    expect(run(*runner, image, cwd=directory), 0, stdout=b"A")
    assert list(directory.iterdir()) == [image], directory
    print(f"{profile}: raw directory creation, locked files, binary I/O, metadata and removal PASS", flush=True)


def check_raw_memory_copy(profile, work, compiler, flags, *, target=(), runner=(), suffix=""):
    image = work / f"raw-memory-copy{suffix}"
    expect(run(compiler, ROOT / "tests/fixtures/raw_memory_copy.aila", "-o", image, *target, *flags), 0)
    expect(run(*runner, image), 0)
    print(f"{profile}: native raw cell copy, overlap, full-width values and atomic bounds rejection PASS", flush=True)


def check_sequential_sums(profile, work, compiler, flags, *, target=(), runner=(), suffix=""):
    image = work / f"sequential-sums{suffix}"
    expect(run(compiler, ROOT / "tests/fixtures/sequential_sums.aila", "-o", image, *target, *flags), 0)
    expect(run(*runner, image), 0)
    print(f"{profile}: sequential cell loops preserve sums, writes, zero trips and partial effects on faults PASS", flush=True)


def check_raw_stream_calls(work, compiler, *, target=(), runner=(), suffix=""):
    # Historical AILCORE keeps one entry with a memory frame and one with
    # positional arguments supplied in slots 1..3.
    with (ROOT / "spec/core.tsv").open(newline="") as catalog:
        rows = list(csv.DictReader(catalog, delimiter="\t"))
    bytecode = work / "raw-streams.alc"
    image = work / f"raw-streams{suffix}"
    bytecode.write_bytes(flow_fixture(rows,
        ("lit", 4, 6), ("lit", 1, 1), ("lit", 2, 100), ("lit", 3, 1), ("lit", 5, 65),
        ("store", 2, 5), ("ioargs", 0, 4), ("lit", 6, 105),
        ("store", 6, 1), ("lit", 7, 106), ("store", 7, 2), ("lit", 7, 107), ("store", 7, 3),
        ("lit", 5, 66), ("store", 2, 5), ("io", 0, 4, 6), "halt"))
    expect(run(compiler, "core", "link", bytecode, image, *target), 0)
    expect(run(*runner, image), 0, stdout=b"AB")


def check_raw_files(profile, work, compiler, flags, *, target=(), runner=()):
    source = ROOT / "tests/fixtures/raw_files.aila"
    reference = work / "reference-raw-files"
    image = work / "native-raw-files"
    expect(run(work / "seed", *flags, source, "-o", reference, *target), 0)
    expect(run(compiler, "source", "compile", source, image, *target), 0)
    for artifact in (reference, image):
        scratch = work / artifact.name.removesuffix("raw-files")
        scratch.mkdir(exist_ok=True)
        expect(run(*runner, artifact, cwd=scratch), 0, stdout=b"raw files ok\n")
        assert not list(scratch.iterdir())

    package = work / "safe-raw-files"
    package.mkdir(exist_ok=True)
    manifest = package / "aila.toml"
    manifest.write_text('[package]\nname = "safe-raw-files"\nversion = "1"\nmode = "safe"\n')
    forbidden = package / "main.aila"
    forbidden.write_text("const status = linuxIo(52, 0, 0, 0);\n")
    previous = image.read_bytes()
    message = f"{forbidden}:1:16: SAFE001 raw operation is unavailable in safe mode 'linuxIo'".encode()
    expect(run(compiler, "source", "compile", forbidden, image, "--manifest-path", manifest, *target), 2,
           message + source_target_context(target))
    assert image.read_bytes() == previous

    check_raw_stream_calls(work, compiler, target=target, runner=runner)

    termination = work / "raw-exit.aila"
    termination.write_text('write("pending output"); writeError("before exit\\n"); linuxIo(16, 23, 0, 0);\n')
    expect(run(work / "seed", *flags, termination, "-o", reference, *target), 0)
    expect(run(compiler, "source", "compile", termination, image, *target), 0)
    for artifact in (reference, image):
        expect(run(*runner, artifact), 23, b"before exit")
    print(f"{profile}: raw filesystem, cell boundaries, safe rejection and historical AILCORE calls PASS", flush=True)
    check_raw_file_runtime(profile, work, compiler, flags, target=target, runner=runner)


def check_raw_process(profile, work, compiler, flags, *, target=(), runner=(), fixture_compile=None):
    source = ROOT / "tests/fixtures/raw_process.aila"
    reference = work / "reference-raw-process"
    image = work / "native-raw-process"
    expect(run(work / "seed", *flags, source, "-o", reference), 0)
    compile_runtime_fixture(compiler, source, image, target, fixture_compile)
    environment = {**os.environ, "AILA_RAW_TEST": "héllo"}
    # The reference x86-64 backend implements the whole raw poll and payload ABI.
    for command in ((reference,), (*runner, image)):
        scratch = work / f"{command[-1].name}-work"
        scratch.mkdir(exist_ok=True)
        expect(run(*command, env=environment, cwd=scratch), 0, stdout=b"raw process ok\n")
        expect(run(*command, "replace", env=environment, cwd=scratch), 11, stdout=b"replacement")
        assert not list(scratch.iterdir())
    print(f"{profile}: raw process capture, exec, redirection, timeout and wait match the reference PASS", flush=True)
    check_raw_process_runtime(profile, work, compiler, flags, target=target, runner=runner,
                              fixture_compile=fixture_compile)


def check_raw_process_runtime(profile, work, compiler, flags, *, target=(), runner=(), suffix="", fixture_compile=None):
    fixture = work / "raw-process-runtime"
    fixture.mkdir()
    child = fixture / f"child probe{suffix}"
    driver = fixture / f"raw-process{suffix}"
    # QEMU user-mode parents can exec a host binary without binfmt registration.
    host = target if suffix == ".exe" else ()
    expect(run(compiler, ROOT / "tests/fixtures/command_child.aila", "-o", child, *host, *flags), 0)
    compile_runtime_fixture(compiler, ROOT / "tests/fixtures/raw_process_runtime.aila", driver, target, fixture_compile, *flags)
    invocation = (*runner, driver, "./" + child.name)
    expect(run(*invocation, cwd=fixture), 0, stdout=b"A")
    expect(run(*invocation, "replace", cwd=fixture), 7, stdout=b"capture")
    assert set(fixture.iterdir()) == {driver, child}, fixture
    print(f"{profile}: raw capture, exec, redirected diagnostics and timed process groups PASS", flush=True)


def check_raw_arenas(profile, work, compiler, flags, *, target=(), runner=(), suffix="", address_space_limit=True):
    import resource

    source = work / "raw-arenas.aila"
    source.write_text('''
if (linuxIo(56, 0, 0, 0) !== 0 || linuxIo(57, 0, 0, 0) !== -22 ||
    linuxIo(56, 15, 1, 0) !== -22 || linuxIo(56, -1, 1, 0) !== -22 ||
    linuxIo(56, 0, -1, 0) !== -22 || linuxIo(56, 0, 1152921504606846465i64, 0) !== -22) { fail(); }
if (linuxIo(56, 0, 1, 0) !== 0 || linuxIo(58, 0, 511, -7) !== 0 ||
    linuxIo(57, 0, -1, 0) !== -22 || linuxIo(58, 0, 512, 0) !== -22 || linuxIo(57, 14, 0, 0) !== -22) { fail(); }
if (linuxIo(56, 14, 1, 0) !== 0 || linuxIo(57, 14, 511, 0) !== 0 || linuxIo(58, 14, 511, 65) !== 0 ||
    linuxIo(56, 0, 513, 0) !== 0 || linuxIo(57, 0, 512, 0) !== 0 || linuxIo(57, 0, 511, 0) !== -7 ||
    linuxIo(56, 0, 1, 0) !== 0 || linuxIo(58, 0, 1023, 66) !== 0 || linuxIo(57, 0, 1024, 0) !== -22) { fail(); }
let excess = 1152921504606846464i64;
if (read() === 1) { excess = 128 * 1024 * 1024; }
if (linuxIo(56, 0, excess, 0) !== -12 || linuxIo(57, 0, 1023, 0) !== 66 ||
    linuxIo(57, 0, 1024, 0) !== -22) { fail(); }
memory[100] = 14;
memory[101] = 511;
memory[102] = 0;
write(linuxIo(57, 100));
write(linuxIo(57, 0, 1023, 0));
''')
    reference = work / "reference-raw-arenas"
    image = work / ("native-raw-arenas" + suffix)
    expect(run(work / "seed", *flags, source, "-o", reference), 0)
    expect(run(compiler, "source", "compile", source, image, *target), 0)
    # Leave room for QEMU and the small initial mappings. A 1 GiB growth
    # must still fail before it changes the arena.
    limit = 512 * 1024 * 1024
    def limit_memory():
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    expect(run(reference, input=b"\1", preexec_fn=limit_memory), 0, stdout=b"AB")
    expect(run(*runner, image, input=b""), 0, stdout=b"AB")
    if address_space_limit:
        expect(run(*runner, image, input=b"\1", preexec_fn=limit_memory), 0, stdout=b"AB")
    print(f"{profile}: raw arena bounds, rounded growth, isolation and allocation failure PASS", flush=True)


def check_directory_entry_sources(profile, work, compiler, flags, *, target=(), runner=(),
                                  suffix="", native_link=None, fixture_compile=None):
    import select

    source = work / "directory-lookup.aila"
    reference = work / "reference-directory-lookup"
    binary = work / f"directory-lookup{suffix}"
    sdk = work / "lookup-sdk"
    shutil.copytree(ROOT.parent / "stdlib/src", sdk / "stdlib/src")
    shutil.copy2(ROOT.parent / "stdlib/aila.toml", sdk / "stdlib/aila.toml")
    shutil.copy2(work / "seed", sdk / "seed")
    shutil.copy2(compiler, sdk / "ailac")
    # Expose trusted file primitives to the two differential programs.
    (sdk / "stdlib/src/directory-lookup.aila").write_text('''
export { openDirectoryAt, openScopedDirectoryAt, directoryEntryMode, createEntryAt, readDirectoryInto,
    makeDirectoryAt, removeDirectoryAt, renameEntryAt, unlinkEntryAt } from "./internal/buffers.aila";
export { entryMetadataSnapshot, fileMetadataSnapshot, ownedFileMode, setOwnedFileMode } from "./internal/directory_io.aila";
''')
    source.write_text(r'''
import { close, freeze, openRead, readInto, writeBytes } from "std/bytes";
import { readI64LeAt } from "std/binary";
import { openDirectoryAt, openScopedDirectoryAt, directoryEntryMode,
    entryMetadataSnapshot, fileMetadataSnapshot, ownedFileMode, setOwnedFileMode, createEntryAt, makeDirectoryAt,
    removeDirectoryAt, renameEntryAt, unlinkEntryAt } from "std/directory-lookup";

const root = openRead(Bytes("root"));
const permissionFile = createEntryAt(use root, Bytes("mode"));
const badMode = setOwnedFileMode(use permissionFile, -1);
if (badMode !== -22) { throw badMode; }
const publishMode = setOwnedFileMode(use permissionFile, 493); // 0755
if (publishMode !== 0) { throw publishMode; }
const modeStatus = setOwnedFileMode(use permissionFile, 432); // 0660
if (modeStatus !== 0) { throw modeStatus; }
if (close(give permissionFile) !== 0) { fail(); }
const permissionReader = openRead(Bytes("root/mode"));
const readHandleStatus = setOwnedFileMode(use permissionReader, 288); // 0440
if (readHandleStatus !== 0) { throw readHandleStatus; }
#[if target=linux]
    if (ownedFileMode(use permissionReader) % 4096 !== 288 ||
        directoryEntryMode(use root, Bytes("mode")) % 4096 !== 288) { fail(); }
#[endif]
if (close(give permissionReader) !== 0 || renameEntryAt(use root, Bytes("mode"), Bytes("permissions")) !== 0) { fail(); }
const initial = fileMetadataSnapshot(use root);
const target = Bytes("published");
const previous = entryMetadataSnapshot(use root, target);
const draft = Bytes("draft-данные");
const replacement = createEntryAt(use root, draft);
try { const duplicate = createEntryAt(use root, draft); fail(); }
catch (reason) { if (reason !== -17) { throw reason; } }
try { const reparse = createEntryAt(use root, Bytes("link")); fail(); }
catch (reason) { if (reason !== -17) { throw reason; } }
if (writeBytes(use replacement, Bytes("new"), 0, 3) !== 3 || close(give replacement) !== 0) { fail(); }
#[if target=windows]
    if (renameEntryAt(use root, draft, Bytes("..\\escaped")) !== -22) { fail(); }
#[endif]
if (renameEntryAt(use root, draft, target) !== 0) { fail(); }
const published = entryMetadataSnapshot(use root, target);
if (readI64LeAt(published, 16) === readI64LeAt(previous, 16) || readI64LeAt(published, 24) !== 3) { fail(); }
const fresh = openRead(Bytes("root/published"));
const newBytes = Buffer.bytes(3);
if (readInto(use fresh, use newBytes, 3) !== 3 || freeze(give newBytes) !== Bytes("new") || close(give fresh) !== 0) { fail(); }
if (ownedFileMode(use root) / 4096 !== 4) { fail(); }
const apparent = entryMetadataSnapshot(use root, Bytes("link"));
if (readI64LeAt(apparent, 0) / 4096 !== 10 ||
    readI64LeAt(apparent, 16) === readI64LeAt(entryMetadataSnapshot(use root, Bytes("child")), 16)) { fail(); }
try { const forbidden = openScopedDirectoryAt(use root, Bytes("link")); fail(); }
catch (reason) { if (reason !== -20) { throw reason; } }
const created = Bytes("made-文");
if (makeDirectoryAt(use root, created) !== 0 || makeDirectoryAt(use root, created) !== -17) { fail(); }
const made = openDirectoryAt(use root, created);
const inner = createEntryAt(use made, Bytes("inner"));
if (removeDirectoryAt(use root, created) !== -39 || unlinkEntryAt(use root, created) !== -21 ||
    removeDirectoryAt(use made, Bytes("inner")) !== -20 || unlinkEntryAt(use made, Bytes("inner")) !== 0 ||
    removeDirectoryAt(use root, created) !== 0) { fail(); }
try { const absentDir = directoryEntryMode(use root, created); fail(); }
catch (reason) { if (reason !== -2) { throw reason; } }
if (unlinkEntryAt(use root, Bytes("published")) !== 0 || unlinkEntryAt(use root, Bytes("link")) !== 0 ||
    directoryEntryMode(use root, Bytes("child")) / 4096 !== 4) { fail(); }
try { const absent = directoryEntryMode(use root, Bytes("published")); fail(); }
catch (reason) { if (reason !== -2) { throw reason; } }
if (close(give inner) !== 0 || close(give made) !== 0) { fail(); }
writeError("held\n");
if (read() !== 65) { fail(); }
const anchor = openScopedDirectoryAt(use root, Bytes("."));
const same = fileMetadataSnapshot(use anchor);
if (readI64LeAt(initial, 8) !== readI64LeAt(same, 8) ||
    readI64LeAt(initial, 16) !== readI64LeAt(same, 16)) { fail(); }
const name = Bytes("данные-文");
const named = entryMetadataSnapshot(use anchor, name);
if (readI64LeAt(named, 0) / 4096 !== 8 || readI64LeAt(named, 24) !== 4294967303i64 ||
    readI64LeAt(named, 32) !== 1700000000 || readI64LeAt(named, 40) !== 123456700) { fail(); }
const beforeEpoch = entryMetadataSnapshot(use anchor, Bytes("epoch"));
if (readI64LeAt(beforeEpoch, 32) !== -1 || readI64LeAt(beforeEpoch, 40) !== 999999900) { fail(); }
const child = openDirectoryAt(use anchor, Bytes("child"));
const childOnDisk = fileMetadataSnapshot(use child);
const childByName = entryMetadataSnapshot(use anchor, Bytes("child"));
if (readI64LeAt(childOnDisk, 8) !== readI64LeAt(childByName, 8) ||
    readI64LeAt(childOnDisk, 16) !== readI64LeAt(childByName, 16)) { fail(); }
try { const notDirectory = openDirectoryAt(use anchor, name); fail(); }
catch (reason) { if (reason !== -20) { throw reason; } }
try { const missing = directoryEntryMode(use anchor, Bytes("missing")); fail(); }
catch (reason) { if (reason !== -2) { throw reason; } }
#[if target=windows]
    try { const stream = directoryEntryMode(use anchor, Bytes("child:stream")); fail(); }
    catch (reason) { if (reason !== -22) { throw reason; } }
    try { const escape = directoryEntryMode(use anchor, Bytes("..\\root")); fail(); }
    catch (reason) { if (reason !== -22) { throw reason; } }
#[endif]

const anchored = createEntryAt(use anchor, Bytes("anchored-created"));
if (writeBytes(use anchored, Bytes("held"), 0, 4) !== 4 || close(give anchored) !== 0) { fail(); }
if (close(give child) !== 0 || close(give anchor) !== 0 || close(give root) !== 0) { fail(); }
write(65);
''')
    expect(run(sdk / "seed", *flags, source, "-o", reference), 0)
    compile_runtime_fixture(sdk / "ailac", source, binary, target, fixture_compile)
    for image, prefix in ((reference, ()), (binary, runner)):
        fixture = work / f"{image.name}-lookup"
        fixture.mkdir()
        root = fixture / "root"
        root.mkdir()
        (root / "child").mkdir()
        member = root / "данные-文"
        member.touch()
        os.truncate(member, 2**32 + 7)
        mtime = 1_700_000_000_123_456_700
        os.utime(member, ns=(mtime, mtime))
        epoch = root / "epoch"
        epoch.touch()
        os.utime(epoch, ns=(-100, -100))
        published = root / "published"
        published.write_bytes(b"old")
        published.chmod(0o444)
        if image == binary and native_link is not None:
            native_link(root)
        else:
            (root / "link").symlink_to("child", target_is_directory=True)
        with subprocess.Popen((*prefix, image), cwd=fixture, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as child:
            try:
                ready, _, _ = select.select([child.stderr], [], [], 65)
                assert ready, (image, "directory handshake timed out")
                line = child.stderr.readline()
                assert line == b"held\n", (image, line)
                root.rename(fixture / "moved")
                root.mkdir()
                (root / member.name).touch()
                stdout, stderr = child.communicate(b"A", timeout=30)
                assert (child.returncode, stdout, stderr) == (0, b"A", b""), (image, child.returncode, stdout, stderr)
                moved = fixture / "moved"
                assert sorted(path.name for path in moved.iterdir()) == ["anchored-created", "child", "epoch", "permissions", member.name]
                assert (moved / "anchored-created").read_bytes() == b"held"
                # Wine projects its DACL into host file permissions. Check
                # that projection here since it synthesizes a DACL on lookup.
                actual_permissions = (moved / "permissions").stat().st_mode & 0o777
                assert actual_permissions == 0o440, (image, oct(actual_permissions))
                assert sorted(path.name for path in root.iterdir()) == [member.name]
            finally:
                if child.poll() is None:
                    child.kill()
    print(f"{profile}: held directory lookup, metadata, atomic replacement, permissions and removal PASS", flush=True)
    check_directory_iteration(profile, work, sdk, flags, target, runner, suffix, native_link, fixture_compile)


def check_directory_iteration(profile, work, sdk, flags, target, runner, suffix, native_link, fixture_compile):
    import select
    import struct

    source = work / "directory-iteration.aila"
    reference = work / "reference-directory-iteration"
    binary = work / f"directory-iteration{suffix}"
    source.write_text(r'''
import { appendByte, appendBytes, bufferByteAt, bufferLength, clearBuffer, close, openRead } from "std/bytes";
import { AtomicWrite, Directory } from "std/directory";
import { EntryName } from "std/path";
import { Writer } from "std/stream";
import { openScopedDirectoryAt, readDirectoryInto } from "std/directory-lookup";

function emitBlock(use data: Buffer<Byte>, count: i64) {
    write(count % 256);
    write(count / 256);
    let at = 0;
    while (at < count) {
        write(bufferByteAt(use data, at));
        at = at + 1;
    }
    clearBuffer(use data);
}

function drain(use handle: File, use data: Buffer<Byte>) {
    while (true) {
        const count = readDirectoryInto(use handle, use data, 4096);
        emitBlock(use data, count);
        if (count === 0) { return; }
    }
}

class Publish {
    init() {}

    public method run(use self, take destination: Writer) io {
        const data = Buffer.bytes(3);
        appendBytes(use data, Bytes("new"));
        if ((use destination).write(use data, 0, 3) !== 3) { fail(); }
    }
}
impl AtomicWrite for Publish;

const output = openRead(Bytes("output"));
const publication = new Directory(give output);
const published = new EntryName(Bytes("published"));
const task = new Publish();
const durability = (use publication).atomicWritePermissions(view published, use task, 493); // 0755
if (durability !== 0) { throw durability; }

const root = openRead(Bytes("scan"));
const regular = openRead(Bytes("scan/plain"));
const data = Buffer.bytes(4096);
try { readDirectoryInto(use regular, use data, 24); fail(); }
catch (reason) { if (reason !== -20) { throw reason; } }
if (close(give regular) !== 0) { fail(); }
appendByte(use data, 90);
if (readDirectoryInto(use root, use data, 0) !== 0) { fail(); }
try { readDirectoryInto(use root, use data, 1); fail(); }
catch (reason) { if (reason !== -22) { throw reason; } }
if (bufferLength(use data) !== 1 || bufferByteAt(use data, 0) !== 90) { fail(); }
clearBuffer(use data);

const abandoned = openScopedDirectoryAt(use root, Bytes("."));
if (readDirectoryInto(use abandoned, use data, 24) !== 24 || close(give abandoned) !== 0) { fail(); }
clearBuffer(use data);
try {
    const unwound = openScopedDirectoryAt(use root, Bytes("."));
    if (readDirectoryInto(use unwound, use data, 24) !== 24) { fail(); }
    throw -29;
} catch (reason) { if (reason !== -29) { throw reason; } }
clearBuffer(use data);
const another = openScopedDirectoryAt(use root, Bytes("."));
const first = readDirectoryInto(use root, use data, 24);
if (first !== 24) { fail(); }
emitBlock(use data, first);
writeError("scan\n");
if (read() !== 65) { fail(); }

drain(use root, use data);
drain(use another, use data);
if (readDirectoryInto(use root, use data, 4096) !== 0 ||
    readDirectoryInto(use another, use data, 4096) !== 0 || close(give another) !== 0) { fail(); }

const held = openScopedDirectoryAt(use root, Bytes("."));
const directory = new Directory(give held);
let files = 0;
let children = 0;
let links = 0;
while (true) {
    const item = (use directory).next();
    if (!item.present()) { break; }
    if (item.regularFile()) { files = files + 1; }
    else if (item.directory()) { children = children + 1; }
    else if (item.symbolicLink()) { links = links + 1; }
    else { fail(); }
}
if (files !== 1102 || children !== 1 || links !== 1 || close(give root) !== 0) { fail(); }
write(65);
''')
    expect(run(sdk / "seed", *flags, source, "-o", reference), 0)
    compile_runtime_fixture(sdk / "ailac", source, binary, target, fixture_compile)
    file_names = ["plain", "данные-文-🚀"] + [f"entry-{index:04d}-{36 * 'x'}" for index in range(1100)]
    expected = {name: 8 for name in file_names}
    expected.update({".": 4, "..": 4, "child": 4, "link": 10})

    def read_scan(payload, offset, expected_names):
        entries = {}
        while True:
            assert offset + 2 <= len(payload)
            count = int.from_bytes(payload[offset:offset + 2], "little")
            offset += 2
            if count == 0:
                assert entries == expected_names, (
                    len(entries), len(expected_names), sorted(expected_names.keys() - entries.keys())[:5]
                )
                return offset
            end = offset + count
            assert end <= len(payload) and count <= 4096
            while offset < end:
                assert end - offset >= 20
                _, _, size, kind = struct.unpack_from("<QqHB", payload, offset)
                assert 20 <= size <= end - offset and size % 8 == 0
                name, separator, _ = payload[offset + 19:offset + size].partition(b"\0")
                assert name and separator
                name = name.decode("utf-8")
                assert name not in entries, name
                entries[name] = kind
                offset += size

    for image, prefix in ((reference, ()), (binary, runner)):
        fixture = work / f"{image.name}-scan"
        fixture.mkdir()
        output = fixture / "output"
        output.mkdir()
        (output / "published").write_bytes(b"old")
        root = fixture / "scan"
        root.mkdir()
        (root / "child").mkdir()
        for name in file_names:
            (root / name).touch()
        if image == binary and native_link is not None:
            native_link(root)
        else:
            (root / "link").symlink_to("child", target_is_directory=True)
        with subprocess.Popen((*prefix, image), cwd=fixture, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as child:
            try:
                ready, _, _ = select.select([child.stderr], [], [], 40)
                assert ready, (image, "directory iteration handshake timed out")
                line = child.stderr.readline()
                assert line == b"scan\n", (image, line)
                root.rename(fixture / "moved")
                root.mkdir()
                (root / "impostor").touch()
                stdout, stderr = child.communicate(b"A", timeout=40)
                assert (child.returncode, stderr) == (0, b""), (image, child.returncode, stderr)
                second = read_scan(stdout, 0, expected)
                done = read_scan(stdout, second, expected)
                assert stdout[done:] == b"A"
                assert sorted(path.name for path in output.iterdir()) == ["published"]
                published = output / "published"
                assert published.read_bytes() == b"new" and published.stat().st_mode & 0o111 == 0o111
            finally:
                if child.poll() is None:
                    child.kill()
    print(f"{profile}: directory record framing, small-buffer retry, independent cursors, Unicode across batches and durable publication PASS", flush=True)


def check_directory_sources(profile, work, compiler, flags, *, target=(), runner=(), fixture_compile=None):
    seed = work / "seed"
    reference = work / "reference-directories"
    binary = work / "directories"
    suite = ROOT.parent / "stdlib/tests/directory.aila"
    expect(run(seed, *flags, suite, "-o", reference), 0)
    compile_runtime_fixture(compiler, suite, binary, target, fixture_compile)
    for image, prefix in ((reference, ()), (binary, runner)):
        expect(run(*prefix, image, cwd=ROOT.parent / "stdlib"), 0)

    source = work / "directory-operations.aila"
    source.write_text('''
import { appendBytes, close, freeze, openRead, readInto, writeBytes } from "std/bytes";
import { AtomicWrite, Directory, DirectoryContents, TemporaryDirectoryWork } from "std/directory";
import { EntryName } from "std/path";
import { Writer } from "std/stream";

class Publish {
    reject: bool;
    init(reject: bool) { self.reject = reject; }

    public method run(use self, take destination: Writer) io {
        const data = Buffer.bytes(3);
        appendBytes(use data, Bytes("new"));
        if ((use destination).write(use data, 0, 3) !== 3) { fail(); }
        if (self.reject) { throw -29; }
    }
}
impl AtomicWrite for Publish;

class Temporary {
    failure: bool;
    init(failure: bool) { self.failure = failure; }

    public method run(use self, use directory: DirectoryContents, view name: EntryName) io {
        const base = (use directory).metadata();
        if (!base.directory() || base.permissions() !== 448) { fail(); }
        const childName = new EntryName(Bytes("child"));
        const child = (use directory).makeChild(view childName);
        const named = (use directory).metadataAt(view childName);
        const held = (use child).metadata();
        if (!named.sameEntry(view held)) { fail(); }
        const leaf = new EntryName(Bytes("file"));
        const file = (use child).createFile(view leaf);
        if (writeBytes(use file, Bytes("data"), 0, 4) !== 4 || close(give file) !== 0) { fail(); }
        const item = (use child).metadataAt(view leaf);
        if (!item.regularFile() || item.size() !== 4 || !base.directory() ||
            item.modificationNanoseconds() < 0 || item.modificationNanoseconds() >= 1000000000) { fail(); }
        while (true) {
            const entry = (use directory).next();
            if (!entry.present()) { break; }
        }
        if (self.failure) { throw 0; }
    }
}
impl TemporaryDirectoryWork for Temporary;

const root = openRead(Bytes("."));
const directory = new Directory(give root);
const original = new EntryName(Bytes("published"));
const moved = new EntryName(Bytes("moved"));
const link = new EntryName(Bytes("link"));
const target = (use directory).metadataAt(view original);
const linkInfo = (use directory).metadataAt(view link);
if (!target.regularFile() || target.size() !== 8 || !linkInfo.symbolicLink() ||
    linkInfo.sameEntry(view target)) { fail(); }

const failing = new Publish(true);
try { (use directory).atomicWrite(view original, use failing); fail(); }
catch (reason) { if (reason !== -29) { fail(); } }
const unchanged = (use directory).metadataAt(view original);
if (!target.sameEntry(view unchanged)) { fail(); }
const success = new Publish(false);
if ((use directory).atomicWritePermissions(view original, use success, 416) !== 0) { fail(); }
const replaced = (use directory).metadataAt(view original);
if (target.sameEntry(view replaced) || replaced.permissions() !== 416 || replaced.size() !== 3) { fail(); }
(use directory).rename(view original, view moved);
try { const missing = (use directory).metadataAt(view original); fail(); }
catch (reason) { if (reason !== -2) { fail(); } }
const reopened = openRead(Bytes("moved"));
const bytes = Buffer.bytes(3);
if (readInto(use reopened, use bytes, 3) !== 3 || freeze(give bytes) !== Bytes("new")) { fail(); }
(use directory).unlink(view link);

const normal = new Temporary(false);
(use directory).withTemporaryDirectory(use normal);
const aborting = new Temporary(true);
try { (use directory).withTemporaryDirectory(use aborting); fail(); }
catch (reason) { if (reason !== 0) { fail(); } }
write(65);
''')
    expect(run(seed, *flags, source, "-o", reference), 0)
    compile_runtime_fixture(compiler, source, binary, target, fixture_compile)
    for image, prefix in ((reference, ()), (binary, runner)):
        folder = work / (image.name + "-sandbox")
        folder.mkdir()
        (folder / "published").write_bytes(b"original")
        (folder / "link").symlink_to("published")
        expect(run(*prefix, image, cwd=folder), 0, stdout=b"A")
        assert sorted(path.name for path in folder.iterdir()) == ["moved"]
        assert (folder / "moved").read_bytes() == b"new"
        assert stat.S_IMODE((folder / "moved").stat().st_mode) == 0o640
    print(f"{profile}: directory iteration, metadata, atomic replacement and scoped cleanup match the reference PASS", flush=True)
    check_directory_entry_sources(profile, work, compiler, flags, target=target, runner=runner,
                                  fixture_compile=fixture_compile)


def check_command_transfers(profile, work, compiler, flags, *, target=(), runner=(), suffix="", fixture_compile=None):
    sdk = work / "command-transfer-sdk"
    shutil.copytree(ROOT.parent / "stdlib/src", sdk / "stdlib/src")
    shutil.copy2(ROOT.parent / "stdlib/aila.toml", sdk / "stdlib/aila.toml")
    shutil.copy2(work / "seed", sdk / "seed")
    shutil.copy2(compiler, sdk / "ailac")
    (sdk / "stdlib/src/command-transfers.aila").write_text('''
export { hostCommandPipe, hostDuplicateCommandFd, hostNonblockingCommandFd, hostCloseCommandFd,
    hostCommandClock, hostCommandPause, hostWaitCommandPipes, hostPrepareCommand } from "./internal/command_host.aila";
export { ownedFileDescriptor, readCommandPipe } from "./internal/buffers.aila";
''')
    source = work / "command-transfers.aila"
    reference = work / "reference-command-transfers"
    binary = work / f"command-transfers{suffix}"
    source.write_text(r'''
import { appendByte, bufferLength, close, freeze, openRead } from "std/bytes";
import { hostCommandPipe, hostDuplicateCommandFd, hostNonblockingCommandFd, hostCloseCommandFd,
    hostCommandClock, hostCommandPause, hostWaitCommandPipes, hostPrepareCommand,
    ownedFileDescriptor, readCommandPipe } from "std/command-transfers";

if (hostPrepareCommand(Bytes("tool\0two words\0\0"), Bytes("KEY=значение\0"), false, Bytes(".")) !== 0) { fail(); }
const pair = hostCommandPipe();
if (pair < 0) { throw pair; }
const reader = pair / 4294967296i64;
const writer = pair % 4294967296i64;
const duplicate = hostDuplicateCommandFd(reader);
if (duplicate < 3 || duplicate === reader || duplicate === writer || hostDuplicateCommandFd(-1) !== -9) { fail(); }
if (hostCloseCommandFd(reader) !== 0 || hostNonblockingCommandFd(duplicate) !== 0) { fail(); }
const before = hostCommandClock();
if (before < 0 || hostCommandPause(1) !== 0 || hostWaitCommandPipes(duplicate, -1, -1, 10) !== 0) { fail(); }
const after = hostCommandClock();
if (after - before < 10) { fail(); }

const data = Buffer.bytes(8);
appendByte(use data, 90);
try { readCommandPipe(duplicate, use data, 4); fail(); }
catch (reason) { if (reason !== -11) { throw reason; } }
if (bufferLength(use data) !== 1 || hostCloseCommandFd(writer) !== 0 ||
    hostWaitCommandPipes(duplicate, -1, -1, 1000) !== 1) { fail(); }
if (readCommandPipe(duplicate, use data, 4) !== 0 || bufferLength(use data) !== 1 ||
    hostCloseCommandFd(duplicate) !== 0) { fail(); }
try { readCommandPipe(duplicate, use data, 4); fail(); }
catch (reason) { if (reason !== -9) { throw reason; } }

const input = openRead(Bytes("command-input"));
if (readCommandPipe(ownedFileDescriptor(use input), use data, 4) !== 2 ||
    freeze(give data) !== Bytes("ZAB") || close(give input) !== 0) { fail(); }
write(65);
''')
    (work / "command-input").write_bytes(b"AB")
    expect(run(sdk / "seed", *flags, source, "-o", reference), 0)
    compile_runtime_fixture(sdk / "ailac", source, binary, target, fixture_compile)
    for image, prefix in ((reference, ()), (binary, runner)):
        expect(run(*prefix, image, cwd=work), 0, stdout=b"A")
    print(f"{profile}: command preparation, descriptor duplication, timeout, empty pipe and EOF PASS", flush=True)


def check_command_children_sources(profile, work, compiler, flags, *, target=(), runner=(), suffix="", fixture_compile=None):
    fixture = work / "public-command"
    fixture.mkdir()
    directory = fixture / "рабочий каталог"
    directory.mkdir()
    marker = directory / "marker"
    marker.write_bytes(b"ok")
    marker.chmod(0o755)
    child = directory / f"child probe{suffix}"
    driver = fixture / f"capture{suffix}"
    cases = ROOT / "tests/fixtures"
    # QEMU user-mode parents can exec a host binary without binfmt registration.
    child_target = target if suffix == ".exe" else ()
    expect(run(compiler, cases / "command_child.aila", "-o", child, *child_target, *flags), 0)
    compile_runtime_fixture(compiler, cases / "command_capture.aila", driver, target, fixture_compile, *flags)
    expect(run(*runner, driver, child.name, directory.name, cwd=fixture), 0, stdout=b"A")
    print(f"{profile}: public capture of Unicode arguments, two streams, launch errors, exits and group cleanup PASS",
          flush=True)


def check_command_sources(profile, work, compiler, flags, *, target=(), runner=(), fixture_compile=None):
    from shlex import quote

    seed = work / "seed"
    example = ROOT.parent / "examples/child-capture"
    folder = work / "command"
    folder.mkdir()
    directory = folder / "child working directory"
    directory.mkdir()
    (directory / "marker").touch()
    fixture = folder / "fixture"
    expect(run(seed, *flags, example / "fixture.aila", "-o", fixture), 0)
    program = folder / "program"
    compile_runtime_fixture(compiler, example / "src/main.aila", program, target, fixture_compile,
                            "--manifest-path", example / "aila.toml", message=b"Trusted adapter: std/command")
    launcher = program
    if runner:
        launcher = folder / "launcher"
        invocation = " ".join(quote(os.fsdecode(value)) for value in (*runner, program))
        launcher.write_text(f'#!/bin/sh\nexec {invocation} "$@"\n')
        launcher.chmod(0o755)
    check = run(sys.executable, example / "check.py", launcher, fixture, directory)
    assert check.returncode == 0, (check.returncode, check.stdout, check.stderr)

    source = folder / "ungranted.aila"
    source.write_text('import { capture as run } from "std/command";\n')
    manifest = folder / "aila.toml"
    manifest.write_text('[package]\nname = "ungranted-command"\nversion = "1.0.0"\nmode = "safe"\n')
    diagnostic = os.fsencode(source) + b":1:10: SAFE003 adapter must be named in [package].trusted-adapters 'std/command'"
    previous = program.read_bytes()
    expect(run(seed, *flags, "--check", source, "--manifest-path", manifest), 2, diagnostic)
    if fixture_compile is None:
        rejected = run(compiler, "source", "compile", source, program, "--manifest-path", manifest, *target)
    else:
        rejected = run(compiler, "--check", source, "--manifest-path", manifest, *target)
    if target:
        diagnostic += f" [target {target[-1]}]".encode()
    expect(rejected, 2, diagnostic)
    assert program.read_bytes() == previous

    source.write_text(r'''
import { CaptureResult, Command, capture } from "std/command";
import { MemoryWriter } from "std/stream";
const command = new Command(Bytes("/bin/sh"));
(use command).addArgument(Bytes("-c"));
(use command).addArgument(Bytes("test \"$AILA_INHERITED\" = 'two words' && printf A"));
const output = new MemoryWriter(8, 8);
const errors = new MemoryWriter(8, 8);
const result: CaptureResult = capture(view command, use output, use errors, 3000);
if (!result.started() || result.error() || result.exitCode() !== 0 ||
    output.bytes() !== Bytes("A") || errors.bytes() !== Bytes("")) { fail(); }
''')
    reference = folder / "reference"
    expect(run(seed, *flags, source, "-o", reference), 0)
    compile_runtime_fixture(compiler, source, program, target, fixture_compile)
    environment = dict(os.environ, AILA_INHERITED="two words")
    for image in ((reference,), (*runner, program)):
        expect(run(*image, env=environment), 0)
    print(f"{profile}: child-capture launch, streams, environment, timeout, cleanup and safe grant PASS", flush=True)
    check_command_transfers(profile, work, compiler, flags, target=target, runner=runner,
                            fixture_compile=fixture_compile)
    check_command_children_sources(profile, work, compiler, flags, target=target, runner=runner,
                                   fixture_compile=fixture_compile)


def check_socket_sources(profile, work, compiler, flags, *, target=(), runner=(), descriptor_limit=True, suffix="",
                         fixture_compile=None):
    import resource

    seed = work / "seed"
    source = work / "socket-values.aila"
    reference = work / "reference-socket-values"
    binary = work / f"socket-values{suffix}"
    data = work / "socket-values-data"
    data.write_bytes(b"A")
    cases = (
        '''import { tcp4, bindIpv4, listen, localPort, connectIpv4, waitSocket, finishConnect, accept,
    sendBytes, receiveInto, shutdownWrite, close } from "std/socket";
import { freeze } from "std/bytes";
const loopback = 2130706433;
const listener = tcp4();
if (waitSocket(use listener, 1, 0) < 0 || bindIpv4(use listener, loopback, 0) !== 0) { fail(); }
const port = localPort(use listener);
if (port <= 0 || listen(use listener, 8) !== 0) { fail(); }
try { const pending = accept(use listener); fail(); } catch (reason) { if (reason !== -11) { fail(); } }
const client = tcp4();
if (!connectIpv4(use client, loopback, port)) {
    if (waitSocket(use client, 4, 1000) === 0 || finishConnect(use client) !== 0) { fail(); }
}
if (waitSocket(use listener, 1, 1000) !== 1) { fail(); }
const server = accept(use listener);
if (localPort(use server) !== port || waitSocket(use server, 1, 1) !== 0) { fail(); }
if (sendBytes(use client, Bytes("xABy"), 1, 2) !== 2 || shutdownWrite(use client) !== 0) { fail(); }
try { sendBytes(use client, Bytes("x"), 0, 1); fail(); }
catch (reason) { if (reason !== -32) { throw reason; } }
const received = Buffer.bytes(3);
let count = 0;
while (count < 2) {
    if (waitSocket(use server, 1, 1000) === 0) { fail(); }
    const part = receiveInto(use server, use received, 2 - count);
    if (part <= 0) { fail(); }
    count = count + part;
}
if (waitSocket(use server, 1, 1000) === 0 || receiveInto(use server, use received, 1) !== 0) { fail(); }
if (freeze(give received) !== Bytes("AB")) { fail(); }
if (close(give server) !== 0 || close(give client) !== 0 || close(give listener) !== 0) { fail(); }
write(65);
''',
        '''import { udp4, bindIpv4, localPort, connectIpv4, waitSocket, sendDatagram, receiveDatagram, listen, close } from "std/socket";
import { appendBytes, freeze } from "std/bytes";
const loopback = 2130706433;
const sender = udp4();
const receiver = udp4();
if (bindIpv4(use receiver, loopback, 0) !== 0) { fail(); }
const port = localPort(use receiver);
if (!connectIpv4(use sender, loopback, port)) { fail(); }
try { listen(use sender, 8); fail(); } catch (reason) { if (reason !== -93) { fail(); } }
try { waitSocket(use receiver, 3, 0); fail(); } catch (reason) { if (reason !== -22) { fail(); } }
try { waitSocket(use receiver, 1, -1); fail(); } catch (reason) { if (reason !== -22) { fail(); } }
try { connectIpv4(use sender, 4294967296i64, port); fail(); } catch (reason) { if (reason !== -22) { fail(); } }
const message = Buffer.bytes(4);
appendBytes(use message, Bytes("zABz"));
if (sendDatagram(use sender, use message, 0, 4) !== 4 || sendDatagram(use sender, use message, 0, 0) !== 0 ||
    sendDatagram(use sender, use message, 1, 2) !== 2) { fail(); }
const received = Buffer.bytes(2);
if (waitSocket(use receiver, 1, 1000) !== 1 || receiveDatagram(use receiver, use received, 2) !== 4) { fail(); }
if (waitSocket(use receiver, 1, 1000) !== 1 || receiveDatagram(use receiver, use received, 0) !== 0) { fail(); }
if (waitSocket(use receiver, 1, 1000) !== 1 || receiveDatagram(use receiver, use received, 0) !== 2) { fail(); }
if (freeze(give received) !== Bytes("zA") || close(give sender) !== 0 || close(give receiver) !== 0) { fail(); }
write(65);
''',
        '''import { tcp4, tcp6, udp6, unixStream, localPort, bindIpv4, close } from "std/socket";
import { openRead, fileByteLength } from "std/bytes";
class Connection {
    socket: Socket;
    log: File;
    init(take socket: Socket, take log: File, reject: bool) {
        self.socket = give socket;
        self.log = give log;
        if (reject) { throw 65; }
    }
    public method ready(use self) -> bool io {
        return localPort(use self.socket) === 0 && fileByteLength(use self.log) === 1u64;
    }
}
function connection(reject: bool) -> Connection {
    const socket = tcp4();
    const log = openRead(Bytes("socket-values-data"));
    return new Connection(give socket, give log, reject);
}
function reject(take socket: Socket) { throw 66; }
let iteration = 0;
while (iteration < 64) {
    const client = connection(false);
    if (!(use client).ready()) { fail(); }
    try { const broken = connection(true); fail(); } catch (reason) { if (reason !== 65) { fail(); } }
    try { const socket = unixStream(); reject(give socket); } catch (reason) { if (reason !== 66) { fail(); } }
    iteration = iteration + 1;
}
try {
    const stream = tcp6();
    const datagram = udp6();
    if (localPort(use stream) !== 0 || localPort(use datagram) !== 0) { fail(); }
    try { bindIpv4(use stream, 2130706433, 0); fail(); } catch (reason) { if (reason !== -97) { fail(); } }
    if (close(give stream) !== 0 || close(give datagram) !== 0) { fail(); }
} catch (reason) { if (reason !== -97 && reason !== -93) { fail(); } }
write(65);
''',
        '''import { tcp4, bindIpv4, listen, localPort, connectIpv4, finishConnect, waitSocket, accept } from "std/socket";
import { MemoryWriter, SocketReader, SocketWriter, Transfer, readExact, writeAll } from "std/stream";
import { appendBytes } from "std/bytes";
const loopback = 2130706433;
const listener = tcp4();
if (bindIpv4(use listener, loopback, 0) !== 0 || listen(use listener, 8) !== 0) { fail(); }
const client = tcp4();
if (!connectIpv4(use client, loopback, localPort(use listener))) {
    if (waitSocket(use client, 4, 1000) === 0 || finishConnect(use client) !== 0) { fail(); }
}
if (waitSocket(use listener, 1, 1000) === 0) { fail(); }
const server = accept(use listener);
const writer = new SocketWriter(give client);
const input = Buffer.bytes(2);
appendBytes(use input, Bytes("AB"));
const sent: Transfer = writeAll(use writer, use input, 0, 2);
if (sent.count() !== 2 || sent.error() !== 0 || waitSocket(use server, 1, 1000) === 0) { fail(); }
const reader = new SocketReader(give server);
const output = Buffer.bytes(2);
const received: Transfer = readExact(use reader, use output, 2);
if (received.count() !== 2 || received.error() !== 0) { fail(); }
const snapshot = new MemoryWriter(2, 2);
const saved: Transfer = writeAll(use snapshot, use output, 0, 2);
if (saved.count() !== 2 || snapshot.bytes() !== Bytes("AB")) { fail(); }
if ((use reader).close() !== 0 || (use reader).close() !== 0 || (use writer).close() !== 0) { fail(); }
try { (use reader).read(use output, 0); fail(); } catch (reason) { if (reason !== -9) { fail(); } }
write(65);
''',
        '''import { tcp4, bindIpv4, localPort, connectIpv4, finishConnect, waitSocket } from "std/socket";
const loopback = 2130706433;
const reserved = tcp4();
if (bindIpv4(use reserved, loopback, 0) !== 0) { fail(); }
const client = tcp4();
try {
    if (!connectIpv4(use client, loopback, localPort(use reserved))) {
        if (waitSocket(use client, 4, 1000) === 0) { fail(); }
        finishConnect(use client);
    }
    fail();
} catch (reason) { if (reason !== -111) { throw reason; } }
write(65);
''',
        '''import { tcp4, tcp6, unixStream, bindIpv6, bindUnix, connectIpv6, connectUnix, localIpv6, localPort,
    listen, accept, waitSocket, finishConnect, sendBytes, receiveInto, close } from "std/socket";
import { appendByte, freeze } from "std/bytes";
import { IpAddress, IpAddressParser, IpEndpoint } from "std/net/address";
import { String, decodeUtf8 } from "std/string";

function receive(use listener: Socket, use client: Socket, connected: i64) {
    if (!connected) {
        if (waitSocket(use client, 4, 2000) === 0) { fail(); }
        finishConnect(use client);
    }
    if (waitSocket(use listener, 1, 2000) === 0) { fail(); }
    const peer = accept(use listener);
    if (sendBytes(use client, Bytes("X"), 0, 1) !== 1 || waitSocket(use peer, 1, 2000) === 0) { fail(); }
    const output = Buffer.bytes(1);
    if (receiveInto(use peer, use output, 1) !== 1 || freeze(give output) !== Bytes("X") || close(give peer) !== 0) { fail(); }
}

const parser = new IpAddressParser();
const address: String = decodeUtf8(Bytes("[::1]:0"));
const loopback = parser.endpoint(view address);
const listener = tcp6();
const unbound = tcp6();
const otherFamily = tcp4();
try { bindIpv6(use otherFamily, view loopback); fail(); }
catch (reason) { if (reason !== -97) { throw reason; } }
close(give otherFamily);
bindIpv6(use listener, view loopback);
listen(use listener, 4);
const destination: IpEndpoint = localIpv6(use listener);
const received: IpAddress = destination.address();
const expected: IpAddress = loopback.address();
if (destination.port() === 0 || destination.port() !== localPort(use listener) || !received.equals(view expected)) { fail(); }
const unnamed: IpEndpoint = localIpv6(use unbound);
const unnamedIp: IpAddress = unnamed.address();
const wildcardText: String = decodeUtf8(Bytes("::"));
const wildcard = parser.address(view wildcardText);
if (unnamed.port() !== 0 || !unnamedIp.equals(view wildcard)) { fail(); }
close(give unbound);
const client = tcp6();
const connected = connectIpv6(use client, view destination);
receive(use listener, use client, connected);
close(give client);
close(give listener);

const unixListener = unixStream();
try { bindUnix(use unixListener, Bytes("bad\\0path")); fail(); }
catch (reason) { if (reason !== -22) { throw reason; } }
#[if target=macos]
    const oversized = Buffer.bytes(104);
    let remaining = 104;
    while (remaining > 0) { appendByte(use oversized, 65); remaining = remaining - 1; }
    try { bindUnix(use unixListener, freeze(give oversized)); fail(); }
    catch (reason) { if (reason !== -36) { throw reason; } }
#[endif]
const path = Bytes("socket-address-fixture");
bindUnix(use unixListener, path);
listen(use unixListener, 4);
const unixClient = unixStream();
const unixConnected = connectUnix(use unixClient, path);
receive(use unixListener, use unixClient, unixConnected);
close(give unixClient);
close(give unixListener);
write(65);
''',
        '''import { udp4, bindIpv4, localPort, sendToIpv4, receiveFromIpv4, waitSocket, close } from "std/socket";
import { appendByte, bufferLength, freeze } from "std/bytes";
const ip = 2130706433;
const sender = udp4();
const receiver = udp4();
bindIpv4(use sender, ip, 0);
bindIpv4(use receiver, ip, 0);
const sourcePort = localPort(use sender);
const port = localPort(use receiver);
const input = Bytes("<abcd>");
const output = Buffer.bytes(3);
appendByte(use output, 90);
try { receiveFromIpv4(use receiver, use output, 2); fail(); }
catch (reason) { if (reason !== -11 || bufferLength(use output) !== 1) { throw reason; } }
if (sendToIpv4(use sender, input, 1, 4, ip, port) !== 4 || waitSocket(use receiver, 1, 2000) === 0) { fail(); }
try { receiveFromIpv4(use receiver, use output, 3); fail(); }
catch (reason) { if (reason !== -2101 || bufferLength(use output) !== 1) { throw reason; } }
const packet = receiveFromIpv4(use receiver, use output, 2);
if (packet.address !== ip || packet.port !== sourcePort || packet.size !== 4 || packet.copied !== 2
    || freeze(give output) !== Bytes("Zab")) { fail(); }
const empty = Buffer.bytes(0);
if (sendToIpv4(use sender, input, 0, 3, ip, port) !== 3 || waitSocket(use receiver, 1, 2000) === 0) { fail(); }
const discarded = receiveFromIpv4(use receiver, use empty, 0);
if (discarded.address !== ip || discarded.port !== sourcePort || discarded.size !== 3 || discarded.copied !== 0) { fail(); }
if (close(give sender) !== 0 || close(give receiver) !== 0) { fail(); }
write(65);
''',
        '''import { tcp6, udp4, bindDevice, bindIpv4, localPort, sendToIpv4, receiveFromIpv4, close, waitSocket } from "std/socket";
import { freeze } from "std/bytes";
const receiver = udp4();
try { bindDevice(use receiver, Bytes("")); fail(); }
catch (reason) { if (reason !== -22) { throw reason; } }
try { bindDevice(use receiver, Bytes("1234567890123456")); fail(); }
catch (reason) { if (reason !== -22) { throw reason; } }
try { bindDevice(use receiver, Bytes("lo\\0other")); fail(); }
catch (reason) { if (reason !== -22) { throw reason; } }
const ipv6 = tcp6();
try { bindDevice(use ipv6, Bytes("")); fail(); }
catch (reason) { if (reason !== -97) { throw reason; } }
close(give ipv6);
#[if target=windows]
    try { bindDevice(use receiver, Bytes("lo")); fail(); }
    catch (reason) { if (reason !== -95) { throw reason; } }
#[else]
    try { bindDevice(use receiver, Bytes("aila-no-device")); fail(); }
    catch (reason) { if (reason !== -19) { throw reason; } }
    if (bindDevice(use receiver, Bytes("lo")) !== 0) { fail(); }
#[endif]
const ip = 2130706433;
bindIpv4(use receiver, ip, 0);
const sender = udp4();
bindIpv4(use sender, ip, 0);
if (sendToIpv4(use sender, Bytes("X"), 0, 1, ip, localPort(use receiver)) !== 1
    || waitSocket(use receiver, 1, 2000) === 0) { fail(); }
const output = Buffer.bytes(1);
const packet = receiveFromIpv4(use receiver, use output, 1);
if (packet.size !== 1 || packet.port !== localPort(use sender) || freeze(give output) !== Bytes("X")) { fail(); }
close(give sender);
close(give receiver);
write(65);
''',
    )
    fixtures = [(program, b"A", 16) for program in cases]
    for path, output, descriptors in (
        ("tests/native/owned-ipv6.aila", b"owned IPv6 sockets ok\n", 16),
        ("stdlib/tests/owned-http.aila", b"", 16),
        # HTTP always passes all 17 rows to poll, including inactive slots.
        ("tests/native/http-contexts.aila", b"http contexts ok\n", 32),
    ):
        fixtures.append(((ROOT.parent / path).read_text(), output, descriptors))
    for index, (program, expected, descriptors) in enumerate(fixtures):
        source.write_text(program)
        expect(run(seed, *flags, source, "-o", reference), 0)
        compile_runtime_fixture(compiler, source, binary, target, fixture_compile, *flags)
        for executable in ((reference,), (*runner, binary)):
            (work / "socket-address-fixture").unlink(missing_ok=True)
            limit = executable == (reference,) or descriptor_limit
            result = run(*executable, cwd=work, preexec_fn=(
                (lambda: resource.setrlimit(resource.RLIMIT_NOFILE, (descriptors, descriptors))) if limit else None))
            assert (result.returncode, result.stdout, result.stderr) == (0, expected, b""), (index, result)
    print(f"{profile}: {len(fixtures)} differential socket programs, loopback traffic and descriptor cleanup PASS", flush=True)


def check_borrowed_slice_sources(profile, work, compiler, flags, *, target=(), runner=(), suffix=""):
    source = ROOT / "tests/fixtures/borrowed_slices.aila"
    reference = work / "reference-borrowed-slices"
    binary = work / ("borrowed-slices" + suffix)
    expect(run(work / "seed", *flags, source, "-o", reference), 0)
    expect(run(compiler, *flags, *target, source, "-o", binary), 0)
    expect(run(reference), 0, stdout=b"A")
    expect(run(*runner, binary), 0, stdout=b"A")
    print(f"{profile} {target[-1] if target else X86_TARGET}: local slice, failures, and escaping snapshot PASS", flush=True)


def check_sequence_sources(profile, work, compiler, flags, *, target=(), runner=()):
    seed = work / "seed"
    source = work / "sequences.aila"
    reference = work / "reference-sequences"
    binary = work / "sequence-values"
    (work / "sequence-library.aila").write_text('''export function buildList() -> List<i64> {
    const values = new List<i64>(3);
    (use values).append(65);
    return give values;
}
export function first(view values: List<i64>) -> i64 { return values.at(0); }
''')
    cases = (
        '''import { buildList, first } from "./sequence-library.aila";
const values: List<i64> = buildList();
if (first(view values) !== 65 || values.length() !== 1) { fail(); }
if ((use values).append(9) !== 0 || (use values).set(1, -12) !== 0) { fail(); }
if ((use values).removeAt(0) !== 65 || values.at(0) !== -12) { fail(); }
const present: Option<i64> = values.get(0);
match present { Some(value) { if (value !== -12) { fail(); } } None { fail(); } }
const absent: Option<i64> = values.get(-1);
match absent { Some(value) { fail(); } None {} }
const last: Option<i64> = (use values).pop();
match last { Some(value) { if (value !== -12) { fail(); } } None { fail(); } }
const empty: Option<i64> = (use values).pop();
match empty { Some(value) { fail(); } None {} }
if ((use values).clear() !== 0 || values.length() !== 0) { fail(); }
write(65);
''',
        '''function snapshot() -> Slice<u64> {
    const values = new List<u64>(1431655764);
    let index = 0;
    while (index < 8192) { (use values).append(u64(index)); index = index + 1; }
    const old = values.slice(100, 8000);
    (use values).set(102, 99u64);
    if (values.at(102) !== 99u64) { fail(); }
    if ((use values).removeAt(103) !== 103u64 || values.at(103) !== 104u64) { fail(); }
    (use values).clear();
    if ((use values).append(0xffffffffffffffffu64) !== 0 || values.at(0) !== 0xffffffffffffffffu64) { fail(); }
    return give old;
}
const frozen: Slice<u64> = snapshot();
if (frozen.length() !== 7900 || frozen.at(2) !== 102u64 || frozen.at(3) !== 103u64 || frozen.at(7899) !== 7999u64) { fail(); }
const inner = frozen.slice(2, 4);
if (inner.length() !== 2 || inner.at(0) !== 102u64 || inner.at(1) !== 103u64) { fail(); }
const empty = inner.slice(2, 2);
if (empty.length() !== 0) { fail(); }
try { const bad = inner.slice(1, 3); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
write(65);
''',
        '''record Observation { topic: Bytes; reading: f32; valid: Truth3; }
const values = new List<Observation>(1);
const observation = Observation { topic: Bytes("A"), reading: 0.5f32, valid: Truth3.Yes };
(use values).append(observation);
try { (use values).append(observation); fail(); } catch (reason) { if (reason !== -28) { fail(); } }
try { (use values).set(-1, observation); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
try { (use values).removeAt(1); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
try { const missing = values.at(1); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
if (values.length() !== 1 || values.at(0) !== observation) { fail(); }
const previous = values.slice(0, 1);
const last: Option<Observation> = (use values).pop();
match last { Some(value) { if (value !== observation) { fail(); } } None { fail(); } }
const other = Observation { topic: Bytes("B"), reading: 0.25f32, valid: Truth3.Maybe };
(use values).append(other);
if (previous.at(0) !== observation || values.at(0) !== other) { fail(); }
const nested = new List<Option<Observation>>(3);
(use nested).append(last);
if (nested.at(0) !== Option<Observation>.Some(observation)) { fail(); }
write(65);
''',
        '''const empty = new List<bool>(0);
try { (use empty).append(false); fail(); } catch (reason) { if (reason !== -28) { fail(); } }
try { const bad = new List<i64>(-1); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
try { const bad = new List<i64>(1431655765); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
const last = empty.slice(0, 0);
if (last.length() !== 0) { fail(); }
write(65);
''',
        '''function first(view queue: Deque<i64>) -> i64 { return queue.at(0); }
function enqueue(use queue: Deque<i64>, value: i64) { (use queue).pushBack(value); }
const queue = new Deque<i64>(13);
let index = 0;
while (index < 8) { enqueue(use queue, index); index = index + 1; }
let expected = 0;
while (expected < 5) {
    const front = (use queue).popFront();
    match front { Some(value) { if (value !== expected) { fail(); } } None { fail(); } }
    expected = expected + 1;
}
while (index < 13) { (use queue).pushBack(index); index = index + 1; }
if ((use queue).pushFront(-2) !== 0 || first(view queue) !== -2 || queue.length() !== 9) { fail(); }
index = 1;
while (index < 9) { if (queue.at(index) !== index + 4) { fail(); } index = index + 1; }
if ((use queue).set(2, -4) !== 0 || (use queue).removeAt(0) !== -2) { fail(); }
match queue.get(1) { Some(value) { if (value !== -4) { fail(); } } None { fail(); } }
const back = (use queue).popBack();
match back { Some(value) { if (value !== 12) { fail(); } } None { fail(); } }
const front = (use queue).popFront();
match front { Some(value) { if (value !== 5) { fail(); } } None { fail(); } }
if (queue.length() !== 6 || first(view queue) !== -4 || queue.at(5) !== 11) { fail(); }
if ((use queue).clear() !== 0 || queue.length() !== 0) { fail(); }
const cleared = (use queue).popBack();
match cleared { None {} Some(value) { fail(); } }
(use queue).pushFront(67);
(use queue).pushBack(41);
if (queue.length() !== 2 || queue.at(0) !== 67 || queue.at(1) !== 41) { fail(); }
write(65);
''',
        '''record Reading { label: Bytes; sequence: u32; }
const queue = new Deque<Option<Reading>>(1);
const reading = Reading { label: Bytes("A"), sequence: 0xffffffffu32 };
const saved = Option<Reading>.Some(reading);
(use queue).pushFront(saved);
try { (use queue).pushBack(saved); fail(); } catch (reason) { if (reason !== -28) { fail(); } }
try { (use queue).pushFront(saved); fail(); } catch (reason) { if (reason !== -28) { fail(); } }
try { (use queue).set(-1, saved); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
try { const missing = queue.at(1); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
try { (use queue).removeAt(1); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
match queue.get(-1) { None {} Some(value) { fail(); } }
if (queue.length() !== 1 || queue.at(0) !== saved) { fail(); }
const back = (use queue).popBack();
match back { Some(value) { if (value !== saved) { fail(); } } None { fail(); } }
const front = (use queue).popFront();
match front { None {} Some(value) { fail(); } }
const empty = new Deque<bool>(0);
try { (use empty).pushBack(false); fail(); } catch (reason) { if (reason !== -28) { fail(); } }
try { const bad = new Deque<bool>(-1); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
try { const bad = new Deque<bool>(1431655765); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
match empty.get(0) { None {} Some(value) { fail(); } }
write(65);
''',
        '''const queue = new Deque<u64>(1431655764);
let index = 0;
while (index < 4096) { (use queue).pushBack(u64(index)); index = index + 1; }
let expected = 0;
while (expected < 4093) {
    const front = (use queue).popFront();
    match front { Some(value) { if (value !== u64(expected)) { fail(); } } None { fail(); } }
    expected = expected + 1;
}
while (index < 16384) { (use queue).pushBack(u64(index)); index = index + 1; }
if (queue.length() !== index - expected) { fail(); }
let position = 0;
while (position < queue.length()) {
    if (queue.at(position) !== u64(expected + position)) { fail(); }
    position = position + 1;
}
write(65);
''',
    )
    for program in cases:
        source.write_text(program)
        expect(run(seed, *flags, source, "-o", reference), 0)
        expect(run(compiler, "source", "compile", source, binary, *target), 0)
        for executable in ((reference,), (*runner, binary)):
            expect(run(*executable), 0, stdout=b"A")
    errors = (
        ("const a = new List<i64>(3); a^.append(1);", "OOP019 argument mode must match view, use or take 'append'"),
        ("const a = new List<i64>(3); write(65 + (use a)^.length());",
         "OOP019 argument mode must match view, use or take 'length'"),
        ("const a = new List<i64>(3); (use a).append(^1u8);", "TYPE001 expected 'i64', found 'u8'"),
        ("const a = new List<i64>(3); (use a)^.append();", "wrong number of arguments 'append'"),
        ("const a = ^new List<Slice<i64>>(4);", "GEN001 generic elements require a scalar or immutable snapshot, found 'Slice<i64>'"),
        ("const a = new List<i64>(1); const s = a.slice(0, 0); (use s)^.clear();", "OOP014 unknown object method 'clear'"),
        ("function put(view a: List<i64>) { (^use a).append(1); }", "OOP013 a view cannot mutate or transfer the object 'a'"),
        ("function sink(take a: List<i64>) {} const a = new List<i64>(3); sink(give a); write(^a.length());",
         "OWN007 resource is not live on every path to this operation 'a'"),
        ("function consume(view list: List<u64>) {} const a = new List<i64>(3); consume(^view a);",
         "TYPE001 expected 'List<u64>', found 'List<i64>'"),
        ("const a = new List<i64>(^3u64);", "TYPE001 expected 'i64', found 'u64'"),
        ("const a = ^new List<i64>();", "wrong number of arguments 'List'"),
        ("const a = new List<i64^,u64>(3);", "unexpected punctuation or end of input"),
        ("const a = ^new List(3);", "OOP001 expected a class 'List'"),
        ("const a = new Deque<i64>(3); a^.pushBack(1);", "OOP019 argument mode must match view, use or take 'pushBack'"),
        ("const a = new Deque<i64>(3); (use a).pushFront(^1u8);", "TYPE001 expected 'i64', found 'u8'"),
        ("const a = new Deque<i64>(3); a^.slice(0, 1);", "OOP014 unknown object method 'slice'"),
        ("const a = ^new Deque<List<i64>>(4);", "GEN001 generic elements require a scalar or immutable snapshot, found 'List<i64>'"),
    )
    previous = binary.read_bytes()
    prefix = os.fsencode(source) + b":"
    for marked, message in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        diagnostic = f"1:{len(before) + 1}: {message}".encode()
        result = run(seed, *flags, "--check", source)
        assert result.returncode == 2 and result.stdout == b"", result
        assert result.stderr.splitlines()[0].removeprefix(prefix) == diagnostic, (marked, result.stderr)
        expect(run(compiler, "source", "compile", source, binary, *target), 2,
               prefix + diagnostic + source_target_context(target))
        assert binary.read_bytes() == previous
    print(f"{profile}: {len(cases)} differential List/Slice/Deque programs and {len(errors)} diagnostics PASS", flush=True)


def check_table_sources(profile, work, compiler, flags, *, target=(), runner=()):
    import resource

    seed = work / "seed"
    source = work / "tables.aila"
    reference = work / "reference-tables"
    binary = work / "table-values"
    (work / "table-library.aila").write_text('''export function buildMap() -> HashMap<i64, Bytes> {
    const table = new HashMap<i64, Bytes>(3);
    (use table).put(7, Bytes("first"));
    return give table;
}
export function entries(view values: HashMap<i64, Bytes>) -> i64 { return values.length(); }
''')
    cases = (
        ('''const map = new HashMap<Bytes, i64>(2);
const first: Option<i64> = (use map).put(Bytes("B"), 65);
match first { Some(value) { fail(); } None {} }
(use map).put(Bytes("A"), 66);
const replaced: Option<i64> = (use map).put(Bytes("B"), 67);
match replaced { Some(value) { write(value); } None { fail(); } }
try { (use map).put(Bytes("C"), 66); fail(); } catch (reason) { write(94 + reason); }
if (map.keyAt(0) !== Bytes("B") || map.keyAt(1) !== Bytes("A")) { fail(); }
const removed: Option<i64> = (use map).remove(Bytes("B"));
match removed { Some(value) { write(value); } None { fail(); } }
(use map).put(Bytes("B"), 68);
if (map.keyAt(0) !== Bytes("A") || map.valueAt(1) !== 68 || !map.contains(Bytes("B"))) { fail(); }
match replaced { Some(value) { if (value !== 65) { fail(); } } None { fail(); } }
const missing: Option<i64> = (use map).remove(Bytes("missing"));
match missing { Some(value) { fail(); } None {} }
write(68);
''', b"ABCD"),
        ('''import { buildMap, entries } from "./table-library.aila";
const imported: HashMap<i64, Bytes> = buildMap();
if (entries(view imported) !== 1 || imported.valueAt(0) !== Bytes("first")) { fail(); }
const map = new HashMap<i64, i64>(1431655764);
let index = 0;
while (index < 8192) {
    (use map).put(index * 65536, 0 - index);
    index = index + 1;
}
index = 0;
while (index < 8192) {
    const item: Option<i64> = map.get(index * 65536);
    match item { Some(value) { if (value !== 0 - index) { fail(); } } None { fail(); } }
    if (map.keyAt(index) !== index * 65536 || map.contains(index * 65536 + 1)) { fail(); }
    index = index + 1;
}
const removed: Option<i64> = (use map).remove(4096 * 65536);
match removed { Some(value) { if (value !== -4096) { fail(); } } None { fail(); } }
if (map.length() !== 8191 || map.keyAt(4096) !== 4097 * 65536 || map.contains(4096 * 65536)) { fail(); }
(use map).put(4096 * 65536, 65);
if (map.valueAt(8191) !== 65 || map.keyAt(8191) !== 4096 * 65536) { fail(); }
if ((use map).clear() !== 0 || map.length() !== 0 || map.contains(0)) { fail(); }
(use map).put(-1, 65);
if (map.keyAt(0) !== -1 || map.valueAt(0) !== 65 || imported.length() !== 1) { fail(); }
write(65);
''', b"A"),
        ('''id Device;
enum State { Active, Idle }
record Observation { state: State; label: Bytes; count: u64; }
const records = new HashMap<Device, Observation>(5);
const key = Device(-7);
const sample = Observation { state: State.Active, label: Bytes("x"), count: 0xffffffffffffffffu64 };
(use records).put(key, sample);
const saved: Option<Observation> = records.get(key);
const other = Observation { state: State.Idle, label: Bytes("y"), count: 0u64 };
(use records).put(key, other);
match saved { Some(value) { if (value !== sample) { fail(); } } None { fail(); } }
if (records.keyAt(0) !== key || records.valueAt(0) !== other) { fail(); }
const flags = new HashSet<bool>(2);
if (!(use flags).add(false) || !(use flags).add(true) || !flags.contains(false)) { fail(); }
const states = new HashSet<State>(4);
if (!(use states).add(State.Active) || !(use states).add(State.Idle) || states.keyAt(1) !== State.Idle) { fail(); }
const lengths = new HashMap<u64, u8>(2);
(use lengths).put(0xffffffffffffffffu64, 65u8);
(use lengths).put(0u64, 0u8);
if (lengths.valueAt(0) !== 65u8 || lengths.keyAt(0) !== 0xffffffffffffffffu64) { fail(); }
write(65);
''', b"A"),
        ('''const set = new HashSet<Bytes>(3);
if (!(use set).add(Bytes("Aa")) || !(use set).add(Bytes("BB")) || !(use set).add(Bytes(""))) { fail(); }
if ((use set).add(Bytes("Aa")) || !set.contains(Bytes("BB"))) { fail(); }
try { (use set).add(Bytes("full")); fail(); } catch (reason) { if (reason !== -28) { fail(); } }
try { const missing = set.keyAt(-1); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
if (!(use set).remove(Bytes("Aa")) || (use set).remove(Bytes("Aa")) || set.contains(Bytes("Aa"))) { fail(); }
if (set.keyAt(0) !== Bytes("BB") || !(use set).add(Bytes("Aa")) || set.keyAt(2) !== Bytes("Aa")) { fail(); }
(use set).clear();
if (set.length() !== 0 || set.contains(Bytes("")) || !(use set).add(Bytes(""))) { fail(); }
const empty = new HashMap<i64, i64>(0);
try { (use empty).put(0, 0); fail(); } catch (reason) { if (reason !== -28) { fail(); } }
try { const bad = new HashSet<Bytes>(-1); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
try { const bad = new HashMap<Bytes, i64>(1431655765); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
write(65);
''', b"A"),
    )
    for program, output in cases:
        source.write_text(program)
        expect(run(seed, *flags, source, "-o", reference), 0)
        expect(run(compiler, "source", "compile", source, binary, *target), 0)
        for executable in ((reference,), (*runner, binary)):
            expect(run(*executable), 0, stdout=output)

    errors = (
        ("const a = ^new HashMap<f32,i64>(0);", "GEN004 collection keys require integers, enums or Bytes, found 'f32'"),
        ("const a = ^new HashSet<Result<i64,i64>>(0);", "GEN004 collection keys require integers, enums or Bytes, found 'Result<i64, i64>'"),
        ("const a=new HashSet<i64>(1); a^.remove(0);", "OOP019 argument mode must match view, use or take 'remove'"),
        ("const a=new HashSet<i64>(1); const n=a^.get(0);", "OOP014 unknown object method 'get'"),
        ("const a=new HashMap<i64^>(0);", "unexpected punctuation or end of input"),
        ("const a=new HashSet<i64^,i64>(0);", "unexpected punctuation or end of input"),
        ("const a=^new HashMap(0);", "OOP001 expected a class 'HashMap'"),
        ("const a=^new HashSet<i64>();", "wrong number of arguments 'HashSet'"),
    )
    previous = binary.read_bytes()
    prefix = os.fsencode(source) + b":"
    for marked, message in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        diagnostic = f"1:{len(before) + 1}: {message}".encode()
        result = run(seed, *flags, "--check", source)
        assert result.returncode == 2 and result.stdout == b"", result
        assert result.stderr.splitlines()[0].removeprefix(prefix) == diagnostic, (marked, result.stderr)
        expect(run(compiler, "source", "compile", source, binary, *target), 2,
               prefix + diagnostic + source_target_context(target))
        assert binary.read_bytes() == previous
    source.write_text('''const capacity = 8388608;
const map = new HashMap<i64, i64>(capacity);
let count = 0;
try { while (count < capacity) { (use map).put(count, count + 1); count = count + 1; } fail(); }
catch (reason) { if (reason !== -12) { fail(); } }
if (count < 32 || map.length() !== count || map.keyAt(0) !== 0 || map.valueAt(count - 1) !== count || map.contains(count)) { fail(); }
const removed: Option<i64> = (use map).remove(count - 1);
match removed { Some(value) { if (value !== count) { fail(); } } None { fail(); } }
(use map).put(-1, 65);
if (map.keyAt(count - 1) !== -1 || map.valueAt(count - 1) !== 65 || map.length() !== count) { fail(); }
write(65);
''')
    expect(run(compiler, "source", "compile", source, binary, *target), 0)
    # QEMU reserves address space for itself as well as the guest ELF.
    limit = (512 if runner else 64) * 1024 * 1024
    expect(run(*runner, binary, preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_AS, (limit, limit))), 0, stdout=b"A")
    print(f"{profile}: {len(cases)} differential HashMap/HashSet programs, {len(errors)} diagnostics and rejected growth PASS", flush=True)


def check_ordered_table_sources(profile, work, compiler, flags, *, target=(), runner=()):
    seed = work / "seed"
    source = work / "ordered-tables.aila"
    reference = work / "reference-ordered-tables"
    binary = work / "ordered-table-values"
    cases = (
        '''function first(view map: SortedMap<i64, u64>) -> i64 { return map.keyAt(0); }
const map = new SortedMap<i64, u64>(1025);
const minimum = -9223372036854775808i64;
if (map.lowerBound(minimum) !== 0 || map.contains(0)) { fail(); }
let index = 1024;
while (index > 0) { (use map).put(index * 2 - 1024, u64(index)); index = index - 1; }
const absent = (use map).put(minimum, 0xffffffffffffffffu64);
match absent { None {} Some(value) { fail(); } }
if (map.length() !== 1025 || first(view map) !== minimum || map.keyAt(1024) !== 1024) { fail(); }
if (map.lowerBound(minimum) !== 0 || map.lowerBound(minimum + 1) !== 1 || map.lowerBound(1025) !== 1025) { fail(); }
if (map.lowerBound(-1021) !== 2 || map.lowerBound(0) !== 512 || map.contains(-1021)) { fail(); }
try { (use map).put(1, 0u64); fail(); } catch (reason) { if (reason !== -28) { fail(); } }
try { const missing = map.keyAt(-1); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
try { const missing = map.valueAt(1025); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
const replaced = (use map).put(0, 0u64);
match replaced { None { fail(); } Some(value) { if (value !== 512u64) { fail(); } } }
const removed = (use map).remove(0);
match removed { None { fail(); } Some(value) { if (value !== 0u64) { fail(); } } }
if (map.length() !== 1024 || map.keyAt(512) !== 2 || map.valueAt(512) !== 513u64) { fail(); }
const missing = (use map).remove(0);
match missing { None {} Some(value) { fail(); } }
if ((use map).clear() !== 0 || map.length() !== 0 || map.lowerBound(minimum) !== 0) { fail(); }
(use map).put(65, 1u64);
if (map.length() !== 1 || map.keyAt(0) !== 65 || map.valueAt(0) !== 1u64) { fail(); }
write(65);
''',
        '''type Stamp = distinct u64;
const map = new SortedMap<Stamp, i64>(4);
const high = Stamp(0x8000000000000000u64);
const greatest = Stamp(0xffffffffffffffffu64);
const middle = Stamp(0x7fffffffffffffffu64);
(use map).put(greatest, 3);
(use map).put(high, 2);
(use map).put(Stamp(0u64), 0);
(use map).put(middle, 1);
if (map.keyAt(1) !== middle || map.keyAt(2) !== high || map.lowerBound(Stamp(0x8000000000000001u64)) !== 3) { fail(); }
match map.get(greatest) { None { fail(); } Some(value) { if (value !== 3) { fail(); } } }
const flags = new SortedMap<bool, i64>(2);
(use flags).put(true, 1);
(use flags).put(false, 0);
if (flags.keyAt(0) || !flags.keyAt(1) || flags.lowerBound(true) !== 1) { fail(); }
const empty = new SortedMap<i64, i64>(0);
try { (use empty).put(0, 0); fail(); } catch (reason) { if (reason !== -28) { fail(); } }
try { const bad = new SortedMap<i64, i64>(-1); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
try { const bad = new SortedMap<i64, i64>(1431655765); fail(); } catch (reason) { if (reason !== -34) { fail(); } }
write(65);
''',
        '''import { appendByte, freeze } from "std/bytes";
record Reading { text: Bytes; sequence: u32; }
const map = new SortedMap<Bytes, Reading>(5);
const hash = new HashMap<Bytes, i64>(1);
const reading = Reading { text: Bytes("open"), sequence: 0xffffffffu32 };
(use hash).put(Bytes("aa"), 65);
(use map).put(Bytes("Я"), reading);
(use map).put(Bytes("b"), reading);
(use map).put(Bytes("aa"), reading);
(use map).put(Bytes("a"), reading);
(use map).put(Bytes(""), reading);
if (map.keyAt(0) !== Bytes("") || map.keyAt(4) !== Bytes("Я") || map.lowerBound(Bytes("ab")) !== 3) { fail(); }
const bytes = Buffer.bytes(2);
appendByte(use bytes, 97);
appendByte(use bytes, 97);
const equalKey = freeze(give bytes);
const previous = (use map).put(equalKey, Reading { text: Bytes("closed"), sequence: 7u32 });
match previous { None { fail(); } Some(value) { if (value !== reading) { fail(); } } }
if (map.length() !== 5 || !map.contains(equalKey) || map.lowerBound(equalKey) !== 2) { fail(); }
const removed = (use map).remove(equalKey);
match removed { None { fail(); } Some(value) { if (value.sequence !== 7u32) { fail(); } } }
if (map.length() !== 4 || map.keyAt(2) !== Bytes("b") || map.contains(equalKey)) { fail(); }
match hash.get(equalKey) { None { fail(); } Some(value) { write(value); } }
''',
    )
    for program in cases:
        source.write_text(program)
        expect(run(seed, *flags, source, "-o", reference), 0)
        expect(run(compiler, "source", "compile", source, binary, *target), 0)
        for executable in ((reference,), (*runner, binary)):
            expect(run(*executable), 0, stdout=b"A")
    errors = (
        ("const a = ^new SortedMap<f32,i64>(0);", "GEN004 collection keys require integers, enums or Bytes, found 'f32'"),
        ("const a=new SortedMap<Bytes,i64>(1); a^.remove(Bytes(\"x\"));", "OOP019 argument mode must match view, use or take 'remove'"),
        ("const a=new HashMap<i64,i64>(1); const n=a^.lowerBound(0);", "OOP014 unknown object method 'lowerBound'"),
        ("const a=new SortedMap<Bytes,i64>(1); const n=a.lowerBound(^0);", "TYPE001 expected 'Bytes', found 'i64'"),
    )
    previous = binary.read_bytes()
    prefix = os.fsencode(source) + b":"
    for marked, message in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        diagnostic = f"1:{len(before) + 1}: {message}".encode()
        result = run(seed, *flags, "--check", source)
        assert result.returncode == 2 and result.stdout == b"", result
        assert result.stderr.splitlines()[0].removeprefix(prefix) == diagnostic, (marked, result.stderr)
        expect(run(compiler, "source", "compile", source, binary, *target), 2,
               prefix + diagnostic + source_target_context(target))
        assert binary.read_bytes() == previous
    print(f"{profile}: {len(cases)} differential SortedMap programs and {len(errors)} diagnostics PASS", flush=True)


def check_task_syntax(profile, work, compiler, flags):
    source = work / "checked-task-syntax.aila"
    seed = work / "seed"
    source.write_text("""\
function worker(take left: Buffer<Byte>, take right: Buffer<Byte>) { return 7; }
const left = Buffer.bytes(1);
const right = Buffer.bytes(1);
match spawn worker(give left, give right) {
    Started(task) { join all(give task); }
    NotStarted(error, first, second) { throw error; }
}
""")
    for target in (X86_TARGET, "aarch64-unknown-linux-gnu", "riscv64-unknown-linux-gnu",
                   "x86_64-pc-windows-msvc", "aarch64-apple-darwin"):
        expect(run(compiler, "source", "check", source, "--target", target), 0)
        expect(run(seed, *flags, "--target", target, "--check", source), 0)

    cases = (
        ("NotStarted(error) { throw error; } Started(task) { join(give task); }", "TASK001"),
        ("Started(task) { join(give task); }", "TASK001"),
        ("Started(task, other) { join(give task); } NotStarted(error) { throw error; }", "AIL002"),
    )
    for arms, code in cases:
        source.write_text(f"function worker() {{ return 7; }}\nmatch spawn worker() {{ {arms} }}\n")
        old = run(seed, *flags, "--check", "--diagnostics=json", source)
        current = run(compiler, "source", "check", source, "--diagnostics=json")
        assert old.returncode == current.returncode == 2 and not old.stdout and not current.stdout, (old, current)
        expected = json.loads(old.stderr)
        actual = json.loads(current.stderr)
        assert actual["code"] == expected["code"] == code, (old, current)
        assert actual["range"]["start"] == expected["range"]["start"], (old, current)
        assert actual["message"] == expected["message"], (old, current)
    print(f"{profile}: checked task arm syntax on five targets and {len(cases)} reference diagnostics PASS", flush=True)


def check_task_output_exhaustion(work, compiler, flags, *, target, runner, fixture_compile=None):
    import resource
    import select

    source = work / "task-output-exhaustion.aila"
    image = work / "task-output-exhaustion"
    source.write_text("""\
function output() {
    let count = 0;
    while (count < 262144) { write(65); count = count + 1; }
    atomicAdd(42, 1);
    return 17;
}
function nextByte() { return 81; }
write(80);
const worker = spawn output();
while (atomicAdd(42, 0) === 0) {}
writeError("worker output ready\\n");
if (read() !== 43) { fail(); }
try { join(worker); fail(); }
catch (error) { if (error !== -1009) { throw error; } }
try { join(worker); fail(); }
catch (error) { if (error !== -22) { throw error; } }
write(join(spawn nextByte()));
""")
    compile_runtime_fixture(compiler, source, image, target, fixture_compile, *flags)
    with subprocess.Popen([*runner, image], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        try:
            assert select.select([child.stderr], [], [], 5)[0], child.poll()
            assert child.stderr.readline() == b"worker output ready\n", child.poll()
            pages = int(Path(f"/proc/{child.pid}/statm").read_text().split()[0])
            cap = pages * os.sysconf("SC_PAGE_SIZE")
            resource.prlimit(child.pid, resource.RLIMIT_AS, (cap, cap))
            output, errors = child.communicate(b"+", timeout=8)
            assert (child.returncode, output, errors) == (0, b"PQ", b""), (child.returncode, output, errors)
        finally:
            if child.poll() is None:
                child.kill()


def check_task_values(profile, work, compiler, flags, *, target, runner, fixture_compile=None):
    manifest = work / "task-values.toml"
    manifest.write_text('[package]\nname = "task-values"\nversion = "0.1.0"\nmode = "safe"\n'
                        'trusted-adapters = ["std/bytes"]\n')
    source = work / "task-values.aila"
    shutil.copyfile(ROOT / "tests/task_values.aila", source)
    image = work / "task-values"
    for tool, target_args, prefix in ((work / "seed", (), ()), (compiler, target, runner)):
        if fixture_compile is not None and tool == compiler:
            fixture_compile(tool, source, image, *flags, "--manifest-path", manifest)
        else:
            expect(run(tool, *target_args, *flags, "--manifest-path", manifest, source, "-o", image), 0)
        expect(run(*prefix, image), 0, stdout=b"payloads ok\n")

    rejected = (
        ('function relay(take data: Buffer<Byte>) -> Buffer<Byte> { return give data; } '
         'const data = Buffer.bytes(32); match spawn relay(give data) { '
         'Started(task) { freeze(give data); const result = join(give task); } NotStarted(reason, saved) { throw reason; } }', "OWN007"),
        ('function relay(take data: Buffer<Byte>) -> Buffer<Byte> { return give data; } '
         'const data = Buffer.bytes(32); match spawn relay(give data) { '
         'Started(task) { const result = join(give task); } NotStarted(reason) { throw reason; } }', "AIL002"),
    )
    for text, code in rejected:
        source.write_text('import { freeze } from "std/bytes";\n' + text)
        for tool in (work / "seed", compiler):
            result = run(tool, *flags, "--manifest-path", manifest, "--check", "--diagnostics=json", source)
            assert result.returncode == 2 and not result.stdout, result
            assert json.loads(result.stderr)["code"] == code, result
    print(f"{profile} {target[-1] if target else X86_TARGET}: Bytes, Buffer, record and sum snapshots, restoration and ownership PASS", flush=True)


def check_task_value_pressure(work, compiler, flags, *, target, runner, fixture_compile=None):
    import resource
    import select

    source = work / "checked-task-pressure.aila"
    image = work / "checked-task-pressure"
    source.write_text("""\
import { appendBytes, freeze } from "std/bytes";
function idle() { return 66; }
function relay(prefix: Bytes, take data: Buffer<Byte>) -> Buffer<Byte> {
    appendBytes(use data, prefix);
    return give data;
}

const data = Buffer.bytes(131072);
appendBytes(use data, Bytes("retained"));
const prefix = Bytes("small");
const calibrated = spawn idle();
writeError("worker ready\\n");
if (read() !== 43 || join(calibrated) !== 66) { fail(); }
// One page is available for staging prefix. The larger buffer cannot fit.
match spawn relay(prefix, give data) {
    Started(task) { const result = join(give task); fail(); }
    NotStarted(reason, restored) {
        if (reason !== -12 || freeze(give restored) !== Bytes("retained")) { fail(); }
        write(65);
    }
}
write(join(spawn idle()));
""")

    def limited(extra_pages, input_byte, expected):
        with subprocess.Popen([*runner, image], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as child:
            try:
                assert select.select([child.stderr], [], [], 5)[0], child.poll()
                assert child.stderr.readline() == b"worker ready\n", child.poll()
                pages = int(Path(f"/proc/{child.pid}/statm").read_text().split()[0])
                cap = (pages + extra_pages) * os.sysconf("SC_PAGE_SIZE")
                resource.prlimit(child.pid, resource.RLIMIT_AS, (cap, cap))
                stdout, stderr = child.communicate(input_byte, timeout=8)
                assert (child.returncode, stdout, stderr) == (0, expected, b""), (child.returncode, stdout, stderr)
            finally:
                if child.poll() is None:
                    child.kill()

    # With a native thread, each empty clone contributes just one worker
    # context mapping. A QEMU host thread can reserve additional mappings.
    if not runner:
        compile_runtime_fixture(compiler, source, image, target, fixture_compile, *flags)
        limited(1, b"+", b"AB")

    source.write_text("""\
import { appendByte, freeze } from "std/bytes";
record Report { prefix: Bytes, content: Bytes }
function produced() -> Report {
    const data = Buffer.bytes(16384);
    let at = 0;
    while (at < 16384) { appendByte(use data, 65); at = at + 1; }
    const result = Report { prefix: Bytes("small"), content: freeze(give data) };
    writeError("worker ready\\n");
    return result;
}
const retained = Bytes("retained");
match spawn produced() {
    Started(task) {
        if (read() === 43) {
            try { join(give task); fail(); }
            catch (reason) {
                if (reason !== -12) { throw reason; }
                if (retained !== Bytes("retained")) { fail(); }
            }
        } else {
            if (join all(give task) !== 0) { fail(); }
        }
    }
    NotStarted(reason) { throw reason; }
}
""")
    compile_runtime_fixture(compiler, source, image, target, fixture_compile, *flags)
    limited(0, b"+", b"")
    limited(0, b"-", b"")


def check_task_descriptor_lifetimes(profile, work, compiler, flags, *, target, runner, fixture_compile=None):
    import select

    with TemporaryDirectory(prefix="task-descriptors-", dir=work) as directory:
        fixture = Path(directory)
        manifest = fixture / "aila.toml"
        manifest.write_text('[package]\nname = "task-descriptors"\nversion = "0.1.0"\nmode = "safe"\n'
                            'trusted-adapters = ["std/bytes", "std/socket"]\n')
        source = fixture / "main.aila"
        shutil.copyfile(ROOT / "tests/fixtures/task_descriptors.aila", source)
        (fixture / "fixture").write_bytes(b"task data")
        image = fixture / "image"

        def marker(child, line):
            assert select.select([child.stderr], [], [], 5)[0], child.poll()
            assert child.stderr.readline() == line, child.poll()

        def descriptors(child):
            return {entry.name: os.readlink(entry) for entry in Path(f"/proc/{child.pid}/fd").iterdir()}

        for tool, target_args, prefix in ((work / "seed", (), ()), (compiler, target, runner)):
            if fixture_compile is not None and tool == compiler:
                fixture_compile(tool, source, image, *flags, "--manifest-path", manifest)
            else:
                built = run(tool, *target_args, *flags, "--manifest-path", manifest, source, "-o", image)
                assert built.returncode == 0 and not built.stdout, built
                assert set(built.stderr.splitlines()) <= {b"Trusted adapter: std/bytes", b"Trusted adapter: std/socket"}, built
            with subprocess.Popen([*prefix, image], cwd=fixture, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) as child:
                try:
                    marker(child, b"before group\n")
                    initial = descriptors(child)
                    assert not any(path == str(fixture / "fixture") or path.startswith("socket:") for path in initial.values()), initial
                    child.stdin.write(b"+")
                    child.stdin.flush()
                    marker(child, b"members live\n")
                    active = [path for fd, path in descriptors(child).items() if fd not in initial]
                    assert len(active) == 2 and str(fixture / "fixture") in active, active
                    assert any(path.startswith("socket:") for path in active), active
                    child.stdin.write(b"+")
                    child.stdin.flush()
                    marker(child, b"after group\n")
                    assert descriptors(child) == initial
                    stdout, stderr = child.communicate(b"+", timeout=8)
                    assert (child.returncode, stdout, stderr) == (0, b"file socket\n", b""), (child.returncode, stdout, stderr)
                finally:
                    if child.poll() is None:
                        child.kill()
    print(f"{profile} {target[-1] if target else X86_TARGET}: descriptor roundtrips and grouped cleanup PASS", flush=True)


def check_task_descriptor_pressure(work, compiler, flags, *, target, runner, fixture_compile=None):
    import resource
    import select

    source = work / "task-descriptor-pressure.aila"
    image = work / "task-descriptor-pressure"
    fixture = work / "task-pressure-input.txt"
    fixture.write_bytes(b"descriptor")
    source.write_text("""\
import { close, openRead } from "std/bytes";
function produceFile() -> File {
    const file = openRead(Bytes("task-pressure-input.txt"));
    let at = 0;
    while (at < 65536) { write(65); at = at + 1; }
    writeError("file ready\\n");
    return give file;
}
match spawn produceFile() {
    Started(task) {
        let expected = -12;
        if (read() === 45) { expected = -1009; }
        try {
            const result = join(give task);
            close(give result);
            fail();
        } catch (reason) { if (reason !== expected) { throw reason; } }
    }
    NotStarted(reason) { throw reason; }
}
writeError("file retired\\n");
if (read() !== 43) { fail(); }
""")
    compile_runtime_fixture(compiler, source, image, target, fixture_compile, *flags)

    def marker(child, expected):
        assert select.select([child.stderr], [], [], 5)[0], child.poll()
        assert child.stderr.readline() == expected, child.poll()

    def fixture_descriptors(child):
        files = Path(f"/proc/{child.pid}/fd")
        return [entry for entry in files.iterdir() if entry.readlink() == fixture]

    # No room to copy the descriptor, then one page for the copied descriptor
    # with insufficient room to append the worker's stdout.
    for extra_pages, signal in ((0, b"+"), (1, b"-")):
        with subprocess.Popen([*runner, image], cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as child:
            try:
                marker(child, b"file ready\n")
                assert len(fixture_descriptors(child)) == 1
                pages = int(Path(f"/proc/{child.pid}/statm").read_text().split()[0])
                cap = (pages + extra_pages) * os.sysconf("SC_PAGE_SIZE")
                resource.prlimit(child.pid, resource.RLIMIT_AS, (cap, cap))
                child.stdin.write(signal)
                child.stdin.flush()
                marker(child, b"file retired\n")
                assert not fixture_descriptors(child)
                stdout, stderr = child.communicate(b"+", timeout=8)
                assert (child.returncode, stdout, stderr) == (0, b"", b""), (child.returncode, stdout, stderr)
            finally:
                if child.poll() is None:
                    child.kill()


def check_checked_scalar_tasks(profile, work, compiler, flags, *, target, runner, fixture_compile=None):
    seed = work / "seed"
    source = work / "checked-scalar-tasks.aila"
    image = work / "checked-scalar-tasks"
    manifest = work / "checked-scalar-tasks.toml"
    manifest.write_text('[package]\nname = "checked-scalar-tasks"\nversion = "0.1.0"\nmode = "safe"\n')
    safe = ("--manifest-path", manifest)
    cases = (
        ("typed result, nested launch rejection and loop exit", safe, b'AB', b'', """\
enum Mark { Empty, Ready }
function leaf(value: i16) -> i16 { return value + 1i16; }
function mark(value: Mark) -> Mark { return value; }
function worker(value: i16) -> i16 {
    match spawn leaf(value) {
        Started(inner) { return join(give inner); }
        NotStarted(reason) {
            if (reason !== -1014) { throw reason; }
            return value;
        }
    }
}
function checked() -> i16 {
    match spawn worker(65i16) {
        Started(job) {
            while (true) { break; }
            return join(give job);
        }
        NotStarted(reason) { throw reason; }
    }
}
write(i64(checked()));
match spawn mark(Mark.Ready) {
    Started(job) {
        match join(give job) {
            Mark.Empty { fail(); }
            Mark.Ready { write(66); }
        }
    }
    NotStarted(reason) { throw reason; }
}
type Stamp = distinct u64;
function echoStamp(value: Stamp) -> Stamp { return value; }
match spawn echoStamp(Stamp(0xffffffffffffffffu64)) {
    Started(job) {
        const result = join(give job);
        if ((result as u64) !== 0xffffffffffffffffu64) { fail(); }
    }
    NotStarted(reason) { throw reason; }
}
function echoReal(value: f64) -> f64 { return value; }
match spawn echoReal(41.5) {
    Started(job) { if (join(give job) !== 41.5) { fail(); } }
    NotStarted(reason) { throw reason; }
}
"""),
        ("ordered wait and unwind", safe, b'DEF', b'error discarding a task during cleanup: -9223372036854775808\n', """\
function worker(value) {
    if (value === 1) { throw 0; }
    if (value === 2) { throw 99; }
    if (value === 3) { throw -9223372036854775808i64; }
    write(64 + value);
    return value;
}
function argumentFault() { throw 38; }
try {
    match spawn worker(argumentFault()) {
        Started(task) { join(give task); fail(); }
        NotStarted(reason) { writeError("must bypass NotStarted\\n"); throw reason; }
    }
    fail();
} catch (reason) { if (reason !== 38) { throw reason; } }
try {
    match spawn worker(1) {
        Started(first) {
            match spawn worker(4) {
                Started(second) {
                    match spawn worker(2) {
                        Started(third) { join all(give first, give second, give third); fail(); }
                        NotStarted(reason) { throw reason; }
                    }
                }
                NotStarted(reason) { throw reason; }
            }
        }
        NotStarted(reason) { throw reason; }
    }
} catch (reason) { if (reason !== 0) { throw reason; } }
try {
    match spawn worker(3) {
        Started(task) { throw 41; }
        NotStarted(reason) { throw reason; }
    }
} catch (reason) {
    if (reason !== 41) { throw reason; }
    write(69);
}
match spawn worker(6) {
    Started(task) {
        if (join all(give task) !== 0) { fail(); }
    }
    NotStarted(reason) { throw reason; }
}
match spawn worker(1) {
    Started(task) {
        try { const ignored = join(give task); fail(); }
        catch (reason) { if (reason !== 0) { throw reason; } }
    }
    NotStarted(reason) { throw reason; }
}
"""),
        ("recoverable refusal and reuse", (), b'A', b'', """\
function worker() { return 65; }
let slot = 0;
while (slot < 64) {
    memory[slot] = spawn worker();
    slot = slot + 1;
}
match spawn worker() {
    Started(task) { join(give task); fail(); }
    NotStarted(reason) { if (reason !== -11) { throw reason; } }
}
while (slot > 0) {
    slot = slot - 1;
    join(memory[slot]);
}
match spawn worker() {
    Started(task) { write(join(give task)); }
    NotStarted(reason) { throw reason; }
}
"""),
    )
    for name, mode, stdout, stderr, text in cases:
        source.write_text(text)
        for tool, target_args, prefix in ((seed, (), ()), (compiler, target, runner)):
            if fixture_compile is not None and tool == compiler:
                fixture_compile(tool, source, image, *mode, *flags)
            else:
                expect(run(tool, *mode, *target_args, *flags, source, "-o", image), 0)
            result = run(*prefix, image)
            assert (result.returncode, result.stdout, result.stderr) == (0, stdout, stderr), (name, result)

    definition = "function worker() { return 65; }\n"
    errors = (
        (definition + "match spawn worker() { Started(job) { if (read() === 0) { join(give job); } } NotStarted(reason) { throw reason; } }", "TASK002"),
        (definition + "function abandon() { match spawn worker() { Started(job) { return 9; } NotStarted(reason) { throw reason; } } }", "TASK002"),
        (definition + "while (true) { match spawn worker() { Started(job) { break; } NotStarted(reason) { throw reason; } } }", "TASK002"),
        (definition + "while (true) { match spawn worker() { Started(job) { continue; } NotStarted(reason) { throw reason; } } }", "TASK002"),
        (definition + "match spawn worker() { Started(job) { join(give job); join(give job); } NotStarted(reason) { throw reason; } }", "OWN007"),
        (definition + "match spawn worker() { Started(job) { join all(give job, give job); } NotStarted(reason) { throw reason; } }", "OWN007"),
        (definition + "match spawn worker() { Started(job) { const other = give job; } NotStarted(reason) { throw reason; } }", "TASK003"),
        (definition + "match spawn worker() { Started(job) { join all(use job); } NotStarted(reason) { throw reason; } }", "TASK006"),
        ("join all();", "TASK006"),
        (definition + "match spawn worker() { Started(job) { join(give job); } "
         "NotStarted(reason, extra) { throw reason; } }", "AIL002"),
        ("match spawn missing() { Started(job) { join(give job); } NotStarted(reason) { throw reason; } }", "AIL011"),
        ("const bytes = Buffer.bytes(1); join all(give bytes);", "TASK006"),
        ("function work(use bytes: Buffer<Byte>) {} const bytes = Buffer.bytes(1); "
         "match spawn work(use bytes) { Started(job) { join(give job); } NotStarted(reason) { throw reason; } }", "TASK004"),
    )
    for text, code in errors:
        source.write_text(text)
        reports = []
        for tool in (seed, compiler):
            result = run(tool, *flags, *safe, "--check", "--diagnostics=json", source)
            assert result.returncode == 2 and not result.stdout, result
            diagnostic = json.loads(result.stderr)
            assert diagnostic["code"] == code, (text, diagnostic)
            reports.append((diagnostic["range"]["start"], diagnostic["message"]))
        assert reports[0] == reports[1], (text, reports)

    print(f"{profile} {target[-1] if target else X86_TARGET}: "
          f"{len(cases)} checked task executions and {len(errors)} ownership diagnostics PASS", flush=True)


def check_safe_sources(profile, work, compiler, flags):
    with TemporaryDirectory(prefix="safe-mode-", dir=work) as directory:
        package = Path(directory)
        manifest = package / "aila.toml"
        source = package / "main.aila"
        helper = package / "helper.aila"
        image = package / "program"
        seed = work / "seed"
        raw = '[package]\nname = "safe-mode"\nversion = "0.1.0"\nmode = "raw"\n'
        manifest.write_text(raw)
        image.write_bytes(b"previous image")
        helper.write_text('export function readCell() { return memory[0]; }\n')
        cases = (
            ("memory[0] = 65;", "SAFE001", "memory", source),
            ("const value = memory[0];", "SAFE001", "memory", source),
            ("atomicAdd(0, 1);", "SAFE001", "atomicAdd", source),
            ('import { readCell } from "./helper.aila"; readCell();', "SAFE001", "memory", helper),
            ('import { bytesFromCells } from "std/bytes";', "SAFE002", "bytesFromCells", source),
            ('import { ffiPointer } from "std/ffi";', "SAFE002", "ffiPointer", source),
            ('import { openRead } from "std/bytes";', "SAFE003", "std/bytes", source),
            ('import { readBytes } from "std/bytes";', "SAFE003", "std/bytes", source),
            ('import { tcp4 } from "std/socket";', "SAFE003", "std/socket", source),
            ('import { parseIpv4 } from "std/socket";', "SAFE003", "std/socket", source),
            ('import { bindIpv6 } from "std/socket";', "SAFE003", "std/socket", source),
            ('import { capture } from "std/command";', "SAFE003", "std/command", source),
            ('const socket = Socket(missing());', "OWN001", "Socket", source),
            ('const file = File(4);', "OWN001", "File", source),
            ('const buffer = Buffer(4);', "OWN001", "Buffer", source),
            ('function Socket(x) { return x; }', "AIL041", "Socket", source),
        )
        for program, code, name, path in cases:
            source.write_text(program)
            reference = run(seed, *flags, "--safe", "--check", "--diagnostics=json", source)
            assert reference.returncode == 2 and not reference.stdout, reference
            expected = json.loads(reference.stderr)
            assert expected["code"] == code and name in expected["message"], expected
            for target in (X86_TARGET, "aarch64-unknown-linux-gnu", "riscv64-unknown-linux-gnu",
                           "x86_64-pc-windows-msvc", "aarch64-apple-darwin"):
                current = run(compiler, *flags, "--target", target, "--safe", "--check", "--diagnostics=json", source)
                assert current.returncode == 2 and not current.stdout, current
                diagnostic = json.loads(current.stderr)
                assert diagnostic["path"] == str(path), diagnostic
                for field in ("code", "message"):
                    assert diagnostic[field] == expected[field], (program, diagnostic, expected)
                assert diagnostic["range"]["start"] == expected["range"]["start"], (program, diagnostic, expected)
                if code in {"OWN001", "AIL041"}:
                    assert diagnostic["range"] == expected["range"], (program, diagnostic, expected)
        source.write_text("memory[0] = 65; write(memory[0]);")
        rejected = run(compiler, *flags, "--safe", "--manifest-path", manifest,
                       "--diagnostics=json", source, "-o", image)
        assert rejected.returncode == 2 and json.loads(rejected.stderr)["code"] == "SAFE001", rejected
        assert image.read_bytes() == b"previous image"
        expect(run(compiler, *flags, "--manifest-path", manifest, source, "-o", image), 0)
        expect(run(image), 0, stdout=b"A")
        manifest.write_text(raw.replace('mode = "raw"', 'mode = "safe"'))
        rejected = run(compiler, *flags, "--manifest-path", manifest, "--check", "--diagnostics=json", source)
        assert rejected.returncode == 2 and json.loads(rejected.stderr)["code"] == "SAFE001", rejected

        manifest.write_text(raw + 'trusted-adapters = ["std/bytes"]\n')
        source.write_text('import { openRead } from "std/bytes"; import { tcp4 } from "std/socket";')
        rejected = run(compiler, *flags, "--safe", "--manifest-path", manifest, "--check", "--diagnostics=json", source)
        assert rejected.returncode == 2, rejected
        diagnostic = json.loads(rejected.stderr)
        assert diagnostic["code"] == "SAFE003" and "std/socket" in diagnostic["message"], diagnostic
        manifest.write_text(raw + 'trusted-adapters = ["std/bytes", "std/socket"]\n')
        expect(run(compiler, *flags, "--safe", "--manifest-path", manifest, "--check", source), 0)
        helper.write_text('export { parseIpv4 } from "std/socket";\n'
                          'export function invalid() { return missingCall(); }\n')
        source.write_text('import { parseIpv4 } from "./helper.aila"; parseIpv4(Bytes("127.0.0.1"));')
        rejected = run(compiler, *flags, "--safe", "--manifest-path", manifest, "--check", "--diagnostics=json", source)
        assert rejected.returncode == 2 and not rejected.stdout, rejected
        diagnostic = json.loads(rejected.stderr)
        assert diagnostic["code"] == "AIL011" and diagnostic["path"] == str(helper), diagnostic
    print(f"{profile}: safe flag and manifest enforcement, SDK adapters and reference diagnostics on five targets PASS",
          flush=True)


def check_source_queues(profile, work, compiler, flags, *, target=(), runner=(), fixture_compile=None):
    with TemporaryDirectory(prefix="queue-sdk-", dir=work) as directory:
        package = Path(directory)
        manifest = package / "aila.toml"
        manifest.write_text('[package]\nname = "queue-sdk"\nversion = "0.1.0"\nmode = "safe"\n')
        source = package / "main.aila"
        image = package / "program"
        for name in ("job-queue", "semaphore"):
            shutil.copyfile(ROOT.parent / f"stdlib/tests/{name}.aila", source)
            for tool, target_args, prefix in ((work / "seed", (), ()), (compiler, target, runner)):
                if fixture_compile is not None and tool == compiler:
                    fixture_compile(tool, source, image, *flags, "--manifest-path", manifest)
                else:
                    expect(run(tool, *target_args, *flags, "--manifest-path", manifest, source, "-o", image), 0)
                expect(run(*prefix, image), 0)
    print(f"{profile} {target[-1] if target else X86_TARGET}: SDK queue and semaphore behavior matches the reference", flush=True)


def check_object_task_transport(profile, work, compiler, flags):
    seed = work / "seed"
    source = work / "object-task-transport.aila"
    fixtures = (
        ("class Item {}\nfunction worker(take item: Item) { return 0; }\nconst item = new Item();\n"
         "match spawn worker(give item) { Started(task) { join(give task); } NotStarted(error, restored) { fail(); } }", "Item"),
        ("protocol Reader {}\nclass Item {}\nimpl Reader for Item;\nfunction worker(take item: Reader) { return 0; }\n"
         "const item: Reader = new Item();\n"
         "match spawn worker(give item) { Started(task) { join(give task); } NotStarted(error, restored) { fail(); } }", "Reader"),
    )
    pair = ("class A {{}}\nclass B {{}}\nclass C {{}}\nfunction worker(take a: A, take b: B){signature} {{ {body} }}\n"
            "const a = new A();\nconst b = new B();\n"
            "match spawn worker(give a, give b) {{ Started(task) {{ join(give task); }} NotStarted(error, x, y) {{ fail(); }} }}")
    cases = (*fixtures, (pair.format(signature="", body="return 0;"), "B"),
             (pair.format(signature=" -> C", body="return new C();"), "C"))
    targets = (X86_TARGET, "aarch64-unknown-linux-gnu", "riscv64-unknown-linux-gnu",
               "x86_64-pc-windows-msvc", "aarch64-apple-darwin")
    for data, name in cases:
        source.write_text(data)
        for target in targets:
            command = (*flags, "--safe", "--check", source, "--target", target, "--diagnostics=json")
            expected = source_json(run(seed, *command))
            actual = source_json(run(compiler, *command))
            assert actual == expected and actual["code"] == "OOP002", (actual, expected)
            assert actual["message"] == f"task transfer needs a field transport for '{name}'", actual
    print(f"{profile}: object task transfer diagnostics match on five analysis targets PASS", flush=True)


def check_source_tasks(profile, work, compiler, flags, *, target=(), runner=(), fixture_compile=None):
    threaded = ROOT.parent / "tests/native/threads.aila"
    source = work / "source-tasks.aila"
    worker = work / "source-tasks-worker.aila"
    image = work / "source-tasks"
    seed = work / "seed"
    safe = work / "safe-source-tasks"
    safe.mkdir(exist_ok=True)
    safe_manifest = safe / "aila.toml"
    safe_manifest.write_text('[package]\nname = "safe-source-tasks"\nversion = "0.1.0"\nmode = "safe"\n')
    inputs = (work / "task A", work / "task B")
    for path, byte in zip(inputs, b"AB"):
        path.write_bytes(bytes((byte,)))

    def execute(path, expected, *arguments):
        for tool, target_args, prefix in ((seed, (), ()), (compiler, target, runner)):
            if fixture_compile is not None and tool == compiler:
                fixture_compile(tool, path, image, *flags)
            else:
                expect(run(tool, *target_args, *flags, path, "-o", image), 0)
            result = run(*prefix, image, *arguments)
            assert (result.returncode, result.stdout, result.stderr) == expected, result

    execute(threaded, (0, b"B" * 5000 + b"\n" + b"A" * 5000 + b"\nthreads ok\n", b""), *inputs)
    worker.write_text("export function combine(left, right) { return left * 10 + right; }\n")
    source.write_text("""\
import { combine as worker } from "./source-tasks-worker.aila";
import { processId } from "std/process";

function mark(value) {
    memory[42] = memory[42] * 10 + value;
    return value;
}
function refused() { throw 37; }
function workerCannotSpawn(value) {
    const saved = value + 2;
    try { spawn worker(value, 1); fail(); }
    catch (error) { if (error !== -1014) { fail(); } }
    return saved;
}
function checked(a, b, c, d, e, f, g, h) {
    try { spawn worker(mark(1), refused()); fail(); }
    catch (error) { if (error !== 37 || memory[42] !== 1) { fail(); } }
    const result = join(spawn worker(mark(6), join(spawn worker(0, mark(5)))));
    if (result !== 65 || memory[42] !== 165 || a + b + c + d + e + f + g + h !== 36) { fail(); }
    return result;
}
if (join(spawn processId()) !== processId()) { fail(); }
if (join(spawn workerCannotSpawn(40)) !== 42) { fail(); }
write(checked(1, 2, 3, 4, 5, 6, 7, 8));
""")
    execute(source, (0, b"A", b""))

    source.write_text("function worker() { throw 19; } join(spawn worker());")
    execute(source, (2, b"", b"uncaught exception: 19\n"))
    source.write_text("function worker() { return 1; } spawn worker();")
    execute(source, (2, b"", b"main exited with unjoined tasks\n"))

    errors = (
        ("spawn worker;", "AIL023", 13, ()),
        ("spawn missing();", "AIL011", 1, ()),
        ("spawn write(65);", "AIL003", 7, ()),
        ("join();", "AIL012", 1, ()),
        ("join(1i8);", "TYPE001", 6, ()),
        ("join(1);", "SAFE001", 1, ("--manifest-path", safe_manifest)),
        ("function f() {} spawn f();", "SAFE001", 17, ("--manifest-path", safe_manifest)),
        ("function f() -> i8 { return 1i8; } spawn f();", "AIL044", 36, ()),
        ('function f(v: Bytes) {} spawn f(Bytes("a"));', "TYPE012", 25, ()),
        ("const b = Buffer.bytes(1); join(give b);", "TASK003", 33, ()),
        ("const b = Buffer.bytes(1); join(use b);", "OWN002", 33, ()),
        (
            "function f(take v: Buffer<Byte>) { return 0; } const b = Buffer.bytes(1); join(spawn f(give b));",
            "OWN002", 88, (),
        ),
    )
    for text, code, column, options in errors:
        path = safe / "main.aila" if options else source
        path.write_text(text)
        for tool in (seed, compiler):
            result = run(tool, *flags, *options, "--check", "--diagnostics=json", path)
            assert result.returncode == 2 and not result.stdout, result
            diagnostic = json.loads(result.stderr)
            assert diagnostic["code"] == code and diagnostic["path"] == str(path), (text, diagnostic)
            assert diagnostic["range"]["start"] == {"line": 1, "column": column}, (text, diagnostic)

    source.write_text("function worker() { return 65; } write(join(spawn worker()));")
    previous = b"previous executable"
    image.write_bytes(previous)
    darwin = "aarch64-apple-darwin"
    unconfigured = dict(os.environ, SDKROOT=str(work / "missing-sdk"))
    unconfigured.pop("DARWIN_ZIG", None)
    for tool in (seed, compiler):
        expect(run(tool, *flags, "--target", darwin, "--check", source), 0)
    result = run(compiler, *flags, "--target", darwin, "--diagnostics=json", source, "-o", image, env=unconfigured)
    assert result.returncode == 2 and not result.stdout, result
    assert json.loads(result.stderr)["code"] == "TARGET002", result
    assert image.read_bytes() == previous, result
    if not target and not runner:
        check_task_syntax(profile, work, compiler, flags)
        check_safe_sources(profile, work, compiler, flags)
    check_task_output_exhaustion(work, compiler, flags, target=target, runner=runner, fixture_compile=fixture_compile)
    check_checked_scalar_tasks(profile, work, compiler, flags, target=target, runner=runner, fixture_compile=fixture_compile)
    check_task_values(profile, work, compiler, flags, target=target, runner=runner, fixture_compile=fixture_compile)
    check_task_value_pressure(work, compiler, flags, target=target, runner=runner, fixture_compile=fixture_compile)
    check_task_descriptor_lifetimes(profile, work, compiler, flags, target=target, runner=runner, fixture_compile=fixture_compile)
    check_task_descriptor_pressure(work, compiler, flags, target=target, runner=runner, fixture_compile=fixture_compile)
    check_source_queues(profile, work, compiler, flags, target=target, runner=runner, fixture_compile=fixture_compile)
    print(f"{profile} {target[-1] if target else X86_TARGET}: raw source tasks, staged arguments and {len(errors)} diagnostics PASS", flush=True)


def check_source_handlers(profile, work, compiler, flags):
    source = work / "handlers.aila"
    binary = work / "handlers"
    reference = work / "reference-handlers"
    seed = work / "seed"
    cases = (
        ("outer local and pending output survive", """
let outer = 90;
try { outer = 66; write(65); throw 67; }
catch (code) { write(outer); write(code); }
write(outer);
""", b"", (0, b"ABCB", b"")),
        ("catch binding shadows and can be shadowed", """
const code = 65;
try { const code = 66; throw code; }
catch (code) { write(code); { const code = 67; write(code); } write(code); }
write(code);
""", b"", (0, b"BCBA", b"")),
        ("nested catch rethrows to the next active handler", """
try {
    try { throw -1; }
    catch (code) { write(64 - code); throw code - 1; }
} catch (code) { write(64 - code); }
""", b"", (0, b"AB", b"")),
        ("cross-frame unwind preserves caller locals and output", """
function leaf(value) { writeError(69); throw value + 1; }
function relay(value) { let held = value; return leaf(held + 1); }
let live = 90;
try { live = 66; write(65); write(relay(65)); }
catch (code) { write(live); write(code); }
write(68);
""", b"", (0, b"ABCD", b"E")),
        ("return expression can raise before local handlers close", """
function choose(divisor) {
    try {
        try { return 65 / divisor; }
        catch (code) { if (code !== -1005) { throw code; } return 66; }
    } catch (code) { return 67; }
}
write(choose(1)); write(choose(0));
try { write(choose(1)); throw 68; } catch (code) { write(code); }
""", b"", (0, b"ABAD", b"")),
        ("leave an inner handler and retain the enclosing one on loop control", """
try {
    let count = 0;
    while (count < 4) {
        try {
            count = count + 1;
            if (count === 1) { continue; }
            if (count === 3) { break; }
            write(65);
        } catch (unexpected) { throw unexpected; }
    }
    throw 66;
} catch (kept) { write(kept); }
while (true) {
    try { try { break; } catch (bad) { throw bad; } }
    catch (bad) { throw bad; }
}
try { throw 67; } catch (code) { write(code); }
""", b"", (0, b"ABC", b"")),
        ("break and continue from a catch consume exactly their active contexts", """
let count = 0;
try {
    while (true) {
        count = count + 1;
        try { throw count + 64; }
        catch (code) { if (code === 65) { continue; } write(code); break; }
    }
    throw 67;
} catch (code) { write(code); }
""", b"", (0, b"BC", b"")),
        ("built-in error codes", """
try { fail(); } catch (code) { write(code + 1066); }
try { write(65 / read()); } catch (code) { write(code + 1071); }
try { write(65 % read()); } catch (code) { write(code + 1073); }
try { write(256); } catch (code) { write(code + 1076); }
""", b"\0\0", (0, b"ABCD", b"")),
        ("typed return and throw both terminate a branch", """
function first() -> bool { try { throw 0; } catch (code) { return !code; } }
function second() -> bool { try { return false; } catch (code) { throw code; } }
function last() -> bool { throw 67; }
write(64 + i64(first())); write(66 + i64(second()));
try { last(); } catch (code) { write(code); }
""", b"", (0, b"ABC", b"")),
        ("catch binding survives another framed result", """
function byte() { return 65; }
try { throw 66; } catch (code) { write(byte()); write(code); }
""", b"", (0, b"AB", b"")),
        ("catch an exception from an SDK module", """
import { maximumI64, checkedAddI64 } from "std/int";
try { checkedAddI64(maximumI64(), 1); } catch (code) { write(code + 99); }
""", b"", (0, b"A", b"")),
        ("memory writes remain visible after unwinding a function", """
function update() { memory[63] = 66; throw 67; }
memory[63] = 65;
write(memory[63]);
try { update(); } catch (code) { write(memory[63]); write(code); }
""", b"", (0, b"ABC", b"")),
        ("memory checks its first and last cells and rejects out-of-range loads", """
memory[0] = 65;
memory[1048575] = 66;
write(memory[0]);
write(memory[1048575]);
try { write(memory[1048576] + writeError(70)); } catch (code) { write(code + 1071); }
""", b"", (0, b"ABC", b"")),
        ("a store checks its index after evaluating both operands", """
function index() { writeError(65); return -1; }
function data() { writeError(66); return 99; }
function raised() { writeError(67); throw 69; }
try { memory[index()] = data(); } catch (code) { write(code + 1072); }
try { memory[-1] = raised(); } catch (code) { write(code); }
""", b"", (0, b"DE", b"ABC")),
        ("uncaught rethrow preserves the full signed value", """
try { throw -9223372036854775808i64; } catch (code) { writeError(65); throw code; }
""", b"", (2, b"", b"Auncaught exception: -9223372036854775808\n")),
    )
    for name, program, input_data, expected in cases:
        source.write_text(program)
        expect(run(compiler, "source", "compile", source, binary), 0)
        expect(run(seed, *flags, source, "-o", reference), 0)
        for artifact in (binary, reference):
            result = run(artifact, input=input_data)
            assert (result.returncode, result.stdout, result.stderr) == expected, (name, result)

    previous = binary.read_bytes()
    errors = (
        ("try { throw 65; } catch (code) { ^code = 66; }", "cannot assign to const 'code'"),
        ("try { throw 65; } catch (code) { ^let code = 66; }", "duplicate variable 'code'"),
        ("try { throw 65; } catch (code) {} write(^code);", "unknown variable 'code'"),
        ("try { let trapped = 65; throw 1; } catch (code) { write(^trapped); }", "unknown variable 'trapped'"),
        ("try { write(^code); } catch (code) { write(code); }", "unknown variable 'code'"),
        ("function ^bad() -> bool { try { return true; } catch (err) {} }",
         "TYPE003 nominal return needs a value on every normal path 'bad'"),
    )
    for marked, message in errors:
        before, after = marked.split("^")
        source.write_text(before + after)
        location = f"1:{len(before) + 1}: {message}".encode()
        expect(run(compiler, "source", "compile", source, binary), 2, os.fsencode(source) + b":" + location)
        expect(run(seed, *flags, "--check", source), 2, location)
        assert binary.read_bytes() == previous
    print(f"{profile}: {len(cases)} differential source handler executions and {len(errors)} scope/return diagnostics PASS", flush=True)


def check_compiled_units(profile, work, compiler, flags):
    project = work / f"compiled units {profile}"
    src = project / "src"
    src.mkdir(parents=True)
    seed = work / "seed"
    main = src / "main.aila"
    core = src / "first.aila"
    second = src / "second.aila"
    facade = src / "facade.aila"
    exposed = src / "exposed.aila"
    symlink = src / "same-first.aila"
    symlink.symlink_to(core.name)
    core.write_text('function step(value) { return value + 1; }\n'
                    'export function first(value) { return step(value); }\n')
    second.write_text('function step(value) { return value + 2; }\n'
                      'export function second(value) { return step(value); }\n')
    facade.write_text('export { first as relay } from "./same-first.aila";\n'
                      'export { second } from "./second.aila";\n')
    exposed.write_text('export { relay as answer, second } from "./facade.aila";\n')
    main.write_text('''#[if target=linux]
import { answer as forward, second as later } from "./exposed.aila";
#[else]
import { absent } from "./missing.aila";
#[endif]
import { first } from "./first.aila";
function step() { return 68; }
write(forward(64)); write(later(64)); write(first(66)); write(step());
''')
    image = project / "executable"
    reference_image = project / "reference"

    def compile_unit(*options, output=image):
        return run(compiler, "source", "compile", main, output, *options)

    def verify(expected, *options):
        expect(compile_unit(*options), 0)
        expect(run(seed, *flags, main, *options, "-o", reference_image), 0)
        expect(run(image), 0, stdout=expected)
        expect(run(reference_image), 0, stdout=expected)

    verify(b"ABCD")
    expect(compile_unit(output="-"), 0, stdout=image.read_bytes())
    original_input = core.read_bytes()
    expect(compile_unit(output=symlink), 2,
           os.fsencode(symlink) + b": compiler output refers to an input file")
    assert symlink.is_symlink() and core.read_bytes() == original_input
    previous = image.read_bytes()

    bad_body = src / "bad-body.aila"
    bad_body.write_text("export function bad() { return unknown; }\n")
    bad_export = src / "bad-export.aila"
    bad_export.write_text('export function ok() {}\nexport { missing } from "./first.aila";\n')
    cases = (
        ('import { step } from "./first.aila";', main, 1, 10, "unit does not export 'step'"),
        ('import { first as first } from "./first.aila";\n'
         'import { first as first } from "./same-first.aila";',
         main, 2, 10, "duplicate import or export name 'first'"),
        ('import { answer as first } from "./exposed.aila";\nfunction first() {}',
         main, 1, 10, "duplicate import or export name 'first'"),
        ('import { bad } from "./bad-body.aila";', bad_body, 1, 32, "unknown variable 'unknown'"),
        ('import { ok } from "./bad-export.aila";', bad_export, 2, 10, "unit does not export 'missing'"),
        ('import { answer as first } from "./exposed.aila";\nwrite(first());',
         main, 2, 7, "wrong number of arguments 'first'"),
    )
    for source, path, line, column, message in cases:
        main.write_text(source)
        expected = f"{path}:{line}:{column}: {message}".encode()
        actual = compile_unit()
        old = run(seed, *flags, "--check", main)
        expect(actual, 2, expected)
        expect(old, 2, expected)
        if message.startswith("duplicate import"):
            assert actual.stderr.splitlines()[1] == old.stderr.splitlines()[1], (actual, old)
        assert image.read_bytes() == previous

    manifest = project / "aila.toml"
    manifest.write_text('[package]\nname = "recursive"\nversion = "1"\nrecursive-units = true\n')
    core.write_text('import { odd } from "./second.aila";\n'
                    'export function even(value) -> bool { return value === 0 || odd(value - 1); }\n')
    second.write_text('import { even } from "./first.aila";\n'
                      'export function odd(value) -> bool { return value !== 0 && even(value - 1); }\n')
    main.write_text('import { even } from "./first.aila";\nwrite(65 + i64(even(12)));\n'
                    'write(65 + i64(even(11)));\n')
    verify(b"BA", "--manifest-path", manifest)
    previous = image.read_bytes()
    core.write_text('export { even } from "./second.aila";\n')
    second.write_text('export { even } from "./first.aila";\n')
    expected = os.fsencode(core) + b":1:10: cyclic re-export 'even'"
    expect(compile_unit("--manifest-path", manifest), 2, expected)
    expect(run(seed, *flags, "--check", main, "--manifest-path", manifest), 2, expected)
    assert image.read_bytes() == previous

    catalog = project / "releases"
    for version, value in (("1.0.0", 65), ("1.1.0", 66)):
        release = catalog / "library" / version
        (release / "src").mkdir(parents=True)
        (release / "aila.toml").write_text(f'[package]\nname = "library"\nversion = "{version}"\n')
        (release / "src/lib.aila").write_text(f"export function byte() {{ return {value}; }}")
    manifest.write_text('[package]\nname = "app"\nversion = "1"\n'
                        '[dependencies]\nlibrary = { source = "releases", version = "1" }\n')
    main.write_text('import { byte } from "library";\nwrite(byte());\n')
    verify(b"B", "--manifest-path", manifest)
    dependency_manifest = catalog / "library/1.1.0/aila.toml"
    for protected in (manifest, dependency_manifest):
        original = protected.read_bytes()
        expect(compile_unit("--manifest-path", manifest, output=protected), 2,
               os.fsencode(protected) + b": compiler output refers to an input file")
        assert protected.read_bytes() == original
    pins = project / "pins"
    pins.write_bytes(b"\0".join(map(os.fsencode, ("AILA-PINS-1", manifest, "library", catalog, "library", "1.0.0"))) + b"\0")
    verify(b"A", "--manifest-path", manifest, "--pin-file", pins, "--require-pins")
    main.write_text('import { compareI64, checkedAddI64 } from "std/int";\n'
                    'write(65 + compareI64(5, 2)); write(checkedAddI64(30, 35));\n')
    verify(b"BA")
    main.write_text('import { maximumI64, checkedAddI64 } from "std/int";\n'
                    'write(65); checkedAddI64(maximumI64(), 1);\n')
    expect(compile_unit(), 0)
    expect(run(seed, *flags, main, "-o", reference_image), 0)
    for artifact in (image, reference_image):
        expect(run(artifact), 2, b"uncaught exception: -34")
    print(f"{profile}: compiled unit aliases, visibility, reexports, recursive imports and package pins PASS", flush=True)


def check_state_read_reports(profile, work, compiler, flags):
    seed = work / "seed"
    source = work / "state-reads.aila"
    module = work / "state-read-library.aila"
    module.write_text("""record Value { number: i64 }
state Rows[i64]: Value;
export function hasRow() { return Rows.has(23); }
""")
    ordinary = """record Value { number: i64 }
record Query { id: i64 }
state Rows[i64]: Value;
state Unused[i64]: Value;
function plain(key: i64) { if (Rows.has(key)) { return Rows[key].number; } return Rows.version(-3); }
function worker(key: i64) { return Rows.has(key); }
function taskUse(key: i64) { return join(spawn worker(key)); }
function probe(input: Query) reads Rows[input.id] { return Rows.has(input.id); }
function relay(input: Query, depth: i64) reads Rows[input.id], Unused[input.id] {
    if (depth > 0) { return cycle(input, depth - 1); }
    return probe(input);
}
function cycle(input: Query, depth: i64) reads Rows[input.id], Unused[input.id] { return relay(input, depth); }
transition demand(input: Query) reads Rows[input.id], Unused[input.id] { return cycle(input, 1); }
transition checkProperty(key: i64) reads Rows[key] {}
property fromAfter on checkProperty(key) require !after.Rows.has(key);
function exact() { return Rows.has(17); }
function noReads() {}
"""
    inheritance = """record Reading { number: i64 }
state Values[i64]: Reading;
open class Base {
    public virtual method lookup(view self, first: i64, second: i64)
        reads Values[first], Values[second]
    { return Values.has(first); }
}
open class Left extends Base { init() { super.init(); } }
class Right extends Base {
    init() { super.init(); }
    public override method lookup(view self, first: i64, second: i64) reads Values[second] { return Values.has(second); }
}
transition narrow(first: i64, second: i64) reads Values[first], Values[second] {
    const source = new Left();
    return source.lookup(first, second);
}
transition wide(first: i64, second: i64) reads Values[first], Values[second] {
    const source: Base = new Left();
    return source.lookup(first, second);
}
"""
    imported = """import { hasRow } from "./state-read-library.aila";
function imported() { return hasRow(); }
"""
    programs = (ordinary, inheritance, imported, (ROOT.parent / "tests/native/object-state.aila").read_text())
    targets = (X86_TARGET, "aarch64-unknown-linux-gnu", "riscv64-unknown-linux-gnu",
               "x86_64-pc-windows-msvc", "aarch64-apple-darwin")

    def project_rows(result):
        assert result.returncode == 0 and not result.stderr, result
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        # The retained SDK and native intrinsics have different private callable sets.
        return [row for row in rows if not Path(row["unit"]).is_absolute()]

    def sorted_rows(rows):
        return sorted(json.dumps(row, sort_keys=True) for row in rows)

    def compare(arguments, run_targets, *, correct_property_keys=False):
        expected = project_rows(run(seed, *flags, "--state-reads", *arguments))
        if correct_property_keys:
            property_reads = [row for row in expected
                              if row["unit"] == "offers.aila" and row["rule"] == ":journal_preserves_actor"]
            # The seed uses another record's field names for this property.
            assert {row["state"]: row["key"] for row in property_reads} == {
                "Offers": "$1.participant", "ReplyHistory": "$1.subject",
            }
            for row in property_reads:
                row["key"] = {"Offers": "$1.offer", "ReplyHistory": "$1.event"}[row["state"]]
        expected = sorted_rows(expected)
        for target in run_targets:
            actual = sorted_rows(project_rows(run(compiler, *flags, "--target", target, "--state-reads", *arguments)))
            assert actual == expected, (arguments, target, sorted(set(actual) - set(expected)),
                                        sorted(set(expected) - set(actual)))

    for program in programs:
        source.write_text(program)
        compare((source,), targets)
    compare(("--manifest-path", ROOT.parent / "examples/maybe/aila.toml"), targets, correct_property_keys=True)

    source.write_text(ordinary.replace("reads Rows[input.id], Unused[input.id] { return cycle(input, 1); }",
                                       "reads Unused[input.id] { return cycle(input, 1); }"))
    for tool in (seed, compiler):
        result = run(tool, *flags, "--state-reads", "--diagnostics=json", source)
        assert result.returncode == 2 and not result.stdout, result
        assert json.loads(result.stderr)["code"] == "STATE014", result
    print(f"{profile}: state-read reports match project rows in five inputs on five targets PASS", flush=True)


def check_dependencies(profile, work, compiler, flags):
    root = work / "unit graph ё"
    sources = root / "sources"
    links = root / "links"
    sources.mkdir(parents=True, exist_ok=True)
    links.mkdir(exist_ok=True)
    main = root / "main.aila"
    facade = sources / "facade.aila"
    leaf = sources / "leaf.aila"
    linux = root / "linux.aila"
    windows = root / "windows.aila"
    facade_alias = links / "facade.aila"
    main_alias = root / "entry.aila"
    if not facade_alias.is_symlink():
        (sources / "nested").mkdir()
        (links / "directory").symlink_to("../sources/nested", target_is_directory=True)
        facade_alias.symlink_to("../sources/facade.aila")
        main_alias.symlink_to("main.aila")
    leaf.write_text("export function marker() { return 65; }\n")
    facade.write_text("export { marker } from './leaf.aila';\n")
    linux.write_text("import { marker } from './sources/leaf.aila';\nexport function selected() { return marker() + 1; }\n")
    windows.write_text("export function selected() { return 67; }\n")
    main.write_text('''import { marker } from "./links/facade.aila";
import { marker as sameUnit } from "./links/directory/../facade.aila";
#[if target=linux]
import { selected } from "./linux.aila";
#[elif target=windows]
import { selected } from "./windows.aila";
#[else]
import { selected } from "./absent.aila";
#[endif]
write(marker() + sameUnit() - selected());
''')
    host = "x86_64-unknown-linux-gnu"
    for target, selected in ((host, linux), ("x86_64-pc-windows-msvc", windows)):
        expected = b"".join(os.fsencode(path) + b"\0" for path in (main, facade, selected, leaf))
        for entry in (main, main_alias):
            expect(run(compiler, "source", "dependencies", entry, "--target", target), 0, stdout=expected)
        reference = run(work / "seed", *flags, "--dependencies", main, "--target", target)
        assert reference.returncode == 0 and not reference.stderr, reference
        local = [path for path in reference.stdout.split(b"\0") if path.startswith(os.fsencode(root) + b"/")]
        assert b"\0".join(local) + b"\0" == expected, reference

    invalid = root / "invalid.aila"
    fifo = sources / "pipe.aila"
    if not fifo.exists():
        os.mkfifo(fifo)
    for specifier, diagnostic in (
        ("./missing.aila", os.fsencode(f"cannot open imported source '{root}/./missing.aila'")),
        ("./sources/pipe.aila", os.fsencode(f"cannot open imported source '{root}/./sources/pipe.aila'")),
        ("./wrong.ail", b"expected a relative .aila source path"),
        ("package", b"package imports require a package resolver"),
    ):
        invalid.write_text(f'import {{ marker }} from "{specifier}";\n')
        expect(run(compiler, "source", "dependencies", invalid), 2,
               os.fsencode(invalid) + b":1:24: " + diagnostic)

    invalid.write_text("import { marker } from './sources/leaf.aila';\n")
    leaf.write_text("write(65);\n")
    expect(run(compiler, "source", "dependencies", invalid), 2,
           os.fsencode(leaf) + b":1:1: imported unit may contain only declarations")
    leaf.write_text("import { marker } from '../entry.aila';\n")
    cycle = run(compiler, "source", "dependencies", main)
    expect(cycle, 2, os.fsencode(leaf) + b":1:10: cyclic unit import")
    assert cycle.stderr.splitlines()[1] == b"  " + b" -> ".join(map(os.fsencode, (main, facade, leaf, main))), cycle
    reference = run(work / "seed", *flags, "--check", main)
    assert reference.returncode == 2 and reference.stderr.splitlines()[:2] == cycle.stderr.splitlines()[:2], reference
    print(f"{profile}: ordered dependency graph matches the reference, with symlinks, target branches and cycles PASS", flush=True)


def check_package_dependencies(profile, work, compiler, flags):
    root = work / f"package graph {profile}"
    app, lib, leaf, idle = (root / name for name in ("app", "library", "leaf", "unused"))
    for package in (app, lib, leaf, idle):
        (package / "src").mkdir(parents=True)

    def manifest(package, name, extra=""):
        path = package / "aila.toml"
        path.write_text(f'[package]\nname = "{name}"\nversion = \'0.1.0\'\n{extra}')
        return path

    def command(entry, owner, *options):
        return run(compiler, "source", "dependencies", entry, "--manifest-path", owner, *options)

    alias = root / "alias"
    alias.symlink_to(lib, target_is_directory=True)
    app_manifest = manifest(app, "app", '''# The import uses an alias.
[dependencies]
policy = { path = "../library" }
unused = { path = '../unused' }
same = { path = "../alias" } # same canonical manifest
''')
    lib_manifest = manifest(lib, "probe-policy", f'[dependencies]\nhelper = {{ path = "{leaf}" }}\n')
    leaf_manifest = manifest(leaf, "probe-helper")
    idle_manifest = manifest(idle, "unused")
    main = app / "src" / "main.aila"
    library = lib / "src" / "lib.aila"
    helper = leaf / "src" / "lib.aila"
    selected = app / "src" / "windows.aila"
    selected.write_text("export function selected() { return 66; }\n")
    helper.write_text("export function marker() { return 65; }\n")
    library.write_text('export { marker } from "helper";\n')
    main.write_text('''import { marker } from "policy";
import { marker as same } from "same";
#[if target=windows]
import { selected } from "./windows.aila";
write(selected());
#[endif]
write(marker() + same());
''')
    for target, additional in (("x86_64-unknown-linux-gnu", ()), ("x86_64-pc-windows-msvc", (selected,))):
        paths = (app_manifest, lib_manifest, idle_manifest, leaf_manifest, main, library, *additional, helper)
        expected = b"\0".join(map(os.fsencode, paths)) + b"\0"
        expect(command(main, app_manifest, "--target", target), 0, stdout=expected)
        expect(run(compiler, "source", "dependencies", main, "--target", target, "--manifest-path", app_manifest),
               0, stdout=expected)
        reference = run(work / "seed", *flags, "--dependencies", main, "--target", target,
                        "--manifest-path", app_manifest)
        assert reference.returncode == 0 and not reference.stderr, reference
        local = [path for path in reference.stdout.split(b"\0") if path.startswith(os.fsencode(root) + b"/")]
        assert b"\0".join(local) + b"\0" == expected, reference

    expect(command(library, app_manifest), 2,
           os.fsencode(app_manifest) + b":1:1: entry source escapes its package directory")
    main.write_text('import { marker } from "helper";\n')
    expect(command(main, app_manifest), 2, os.fsencode(main) + b":1:24: undeclared package dependency")
    expect(run(compiler, "source", "check", main), 0)
    escaped = app / "src" / "escape.aila"
    escaped.symlink_to(helper)
    main.write_text('import { marker } from "./escape.aila";\n')
    expect(command(main, app_manifest), 2, os.fsencode(main) + b":1:24: import escapes its package directory")

    main.write_text('import { marker } from "policy";\nwrite(marker());\n')
    repeated = lib / "src" / "peer.aila"
    library.write_text('import { next } from "./peer.aila";\nexport function marker() { return 65; }\n')
    repeated.write_text('import { marker } from "./lib.aila";\nexport function next() { return marker(); }\n')
    expect(command(main, app_manifest), 2, os.fsencode(repeated) + b":1:10: cyclic unit import")
    manifest(lib, "probe-policy", 'recursive-units = true\n')
    paths = (app_manifest, lib_manifest, idle_manifest, main, library, repeated)
    expect(command(main, app_manifest), 0, stdout=b"\0".join(map(os.fsencode, paths)) + b"\0")
    manifest(lib, "probe-policy", '[dependencies]\nroot = { path = "../app" }\n')
    cycle = command(main, app_manifest)
    expect(cycle, 2, os.fsencode(lib_manifest) + b":5:1: cyclic package dependency")
    assert cycle.stderr.splitlines()[1] == b"  app -> probe-policy -> app", cycle
    reference = run(work / "seed", *flags, "--dependencies", main, "--manifest-path", app_manifest)
    assert reference.returncode == 2 and reference.stderr.splitlines()[:2] == cycle.stderr.splitlines()[:2], reference

    for extra, message in (
        ('[dependencies]\nmissing = { path = "../missing" }\n', b"cannot open dependency manifest"),
        ('[dependencies]\nrelease = { source = "../releases", version = "*" }\n',
         b"PKG036 cannot read dependency release catalog '../releases'"),
        ('[dependencies]\ninvalid = { path = }\n', b"invalid manifest value"),
    ):
        manifest(app, "app", extra)
        expect(command(main, app_manifest), 2, os.fsencode(app_manifest) + b":5:1: " + message)
    manifest(app, "app", 'name = "also-app"\n')
    expect(command(main, app_manifest), 2, os.fsencode(app_manifest) + b":4:1: duplicate manifest key or section")
    for extra, message in (
        ('trusted-adapters = ["std/bytes", "std/bytes"]\n', b"duplicate manifest key or section"),
        ('trusted-adapters = ["std/unknown"]\n', b"invalid manifest value"),
        ('trusted-adapters = ["std/bytes" "std/command"]\n', b"malformed manifest"),
    ):
        manifest(app, "app", extra)
        expect(command(main, app_manifest), 2, os.fsencode(app_manifest) + b":4:1: " + message)
    print(f"{profile}: local package manifest and source ordering, alias and containment rules PASS", flush=True)


def check_workspace_files(profile, work, compiler):
    root = work / "workspace-file-members"
    first = root / "alpha"
    second = root / "пакет с пробелами"
    first.mkdir(parents=True)
    second.mkdir()
    workspace = root / "aila.toml"
    workspace.write_text('[workspace]\nmembers = ["alpha", "пакет с пробелами"]\ntarget-dir = "shared output"\n')
    (first / "aila.toml").write_text('[package]\nname = "alpha"\nversion = "1"\n'
                                    '[dependencies]\nmissing = { path = "../missing" }\n')
    manifest = second / "aila.toml"
    package = '[package]\nname = "beta"\nversion = "1"\n'
    ffi = ('[ffi]\nbridge = "toolchain"\nlibraries = ["system.so"]\n'
           '[ffi.adapters]\nlocal = { source = "native/missing.cpp", library = "liblocal.so" }\n')
    manifest.write_text(package + ffi)
    expected = b"\0".join(map(os.fsencode, (root / "shared output", "alpha", first / "aila.toml", "beta", manifest))) + b"\0"
    for binary in (work / "seed", compiler):
        expect(run(binary, "--workspace-files", "--manifest-path", workspace), 0, stdout=expected)
        expect(run(binary, "--workspace-files", cwd=second), 0, stdout=expected)

    for invalid, code in ((package.replace('"beta"', '"alpha"') + ffi, "WORK004"),
                          (package + ffi.replace('bridge = "toolchain"\n', ""), "PKG021"),
                          (package + ffi + 'local = "liblocal.so"\n', "PKG003")):
        manifest.write_text(invalid)
        for binary in (work / "seed", compiler):
            report = source_json(run(binary, "--workspace-files", "--manifest-path", workspace, "--diagnostics=json"))
            assert report["code"] == code, (binary, report)
    print(f"{profile}: workspace file locations without dependencies or FFI resolution PASS", flush=True)


def check_catalog_dependencies(profile, work, compiler, flags):
    root = work / f'catalog graph "данные" {profile}'
    catalog, app = root / "release catalog", root / "app"

    def package(base, name, version, body, filename="lib.aila", dependencies=""):
        (base / "src").mkdir(parents=True, exist_ok=True)
        manifest = base / "aila.toml"
        manifest.write_text(f'[package]\nname = "{name}"\nversion = "{version}"\n{dependencies}')
        unit = base / "src" / filename
        unit.write_text(body)
        return manifest, unit

    def release(name, version):
        return package(catalog / name / version, name, version, "export function marker() { return 65; }\n")

    versions = (
        "0.0.4", "0.0.5", "0.2.3", "0.2.9", "0.3.0", "1.2.0", "1.2.9", "1.9.9", "1.10.0", "2.0.0",
        "1.99.0-rc.1", "1.099.0",
    )
    series = {version: release("series", version) for version in versions}
    (catalog / "series/99.0.0").symlink_to("1.10.0", target_is_directory=True)
    (catalog / "series/100.0.0").mkdir()
    (catalog / "series/101.0.0").mkdir()
    (catalog / "series/101.0.0/aila.toml").symlink_to("../1.10.0/aila.toml")
    long = release("long", "9223372036854775809.2.0")
    release("long", "9223372036854775808.99.0")
    consumer = package(catalog / "compute/1.0.0", "compute", "1.0.0",
                       'import { marker } from "series";\nexport function derived() { return marker(); }\n',
                       dependencies='[dependencies]\nseries = { version = "^1.2", source = "../.." }\n')
    local = package(root / "local", "local", "work", "export function localMarker() { return 65; }\n")

    requirements = {
        "stable": ("1.2", "1.10.0"), "exact": ("=1.10.0", "1.10.0"), "minor": ("~1.2", "1.2.9"),
        "early": ("^0.2.3", "0.2.9"), "patch": ("0.0.4", "0.0.4"), "preOne": ("0.0", "0.0.5"), "any": ("*", "2.0.0"),
    }
    declarations = "[dependencies]\n" + "".join(
        f'{alias} = {{ source = "../release catalog", package = "series", version = "{requirement}" }}\n'
        for alias, (requirement, _) in requirements.items()
    )
    declarations += ('compute = { version = "1", source = "../release catalog" }\n'
                     'long = { source = "../release catalog", version = "*" }\n'
                     'local = { path = "../local" }\n')
    imports = "".join(f'import {{ marker as {alias} }} from "{alias}";\n' for alias in requirements)
    imports += ('import { derived } from "compute";\nimport { marker as long } from "long";\n'
                'import { localMarker } from "local";\nwrite(stable() + derived() - localMarker());\n')
    root_manifest, source = package(app, "catalog-app", "0.1.0", imports, "main.aila", declarations)
    manifest_text = root_manifest.read_text()

    def new(*options):
        return run(compiler, "source", "dependencies", source, "--manifest-path", root_manifest, *options)

    def reference(*options):
        return run(work / "seed", *flags, "--dependencies", source, "--manifest-path", root_manifest, *options)

    def verify(expected, *options):
        output = b"\0".join(map(os.fsencode, expected)) + b"\0"
        expect(new(*options), 0, stdout=output)
        old = reference(*options)
        assert old.returncode == 0 and not old.stderr, old
        assert reference_inputs(old) == list(map(os.fsencode, expected)), old

    def verify_plan(*options, cwd=app):
        old = run(work / "seed", "--lock-plan", *options, cwd=cwd)
        assert old.returncode == 0 and not old.stderr, old
        expect(run(compiler, *options, "--lock-plan", cwd=cwd), 0, stdout=old.stdout)
        return old.stdout

    def verify_tree(*options, cwd=app):
        reports = []
        for output in ((), ("--json",)):
            args = ("--package-tree", *options, *output)
            old = run(work / "seed", *args, cwd=cwd)
            assert old.returncode == 0 and not old.stderr, old
            expect(run(compiler, *args, cwd=cwd), 0, stdout=old.stdout)
            reports.append(old.stdout)
        return reports[0], json.loads(reports[1])

    roots = list(dict.fromkeys(series[chosen] for _, chosen in requirements.values())) + [consumer, long, local]
    original = [root_manifest, *(manifest for manifest, _ in roots), source, *(unit for _, unit in roots)]
    verify(original)
    assert verify_plan().startswith(b"AILA-LOCK-PLAN-1\0package\0" + os.fsencode(root_manifest) + b"\0")
    workspace = root / "aila.toml"
    workspace.write_text('# scope\n[workspace]\nmembers = [\n  "app", # primary\n  "local",\n]\ntarget-dir = "shared build"\n')
    workspace_arguments = ("--workspace", "--manifest-path", workspace)
    workspace_plan = verify_plan(*workspace_arguments)
    assert workspace_plan == verify_plan("--manifest-path", workspace) == verify_plan("--workspace")
    text_tree, graph_report = verify_tree()
    text_workspace, workspace_graph = verify_tree(*workspace_arguments)
    assert workspace_graph == verify_tree(cwd=root)[1] == verify_tree("--workspace")[1]
    assert graph_report["workspace"] is None and graph_report["roots"] == [1]
    assert workspace_graph["roots"] == [1, 2]
    assert workspace_graph["workspace"] == {"manifest": str(workspace), "target_dir": str(root / "shared build")}
    assert b"  exact -> series v1.10.0 (" in text_tree and b") (*)\n" in text_tree
    assert text_workspace.splitlines()[-1].endswith(b") (*)")
    first = graph_report["dependencies"][0]
    assert first["source"] == {"kind": "catalog", "directory": str(catalog), "declared": "../release catalog"}
    assert first["requirement"] == "1.2"
    assert first["declaration"] == {
        "path": str(root_manifest),
        "range": {"start": {"line": 5, "column": 1}, "end": {"line": 5, "column": 7}},
    }
    for target in ("x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu", "riscv64-unknown-linux-gnu",
                   "x86_64-pc-windows-msvc", "aarch64-apple-darwin"):
        assert graph_report == verify_tree("--target", target)[1]
    workspace_text = workspace.read_text()
    for setting, output in (("shared build", root / "shared build"), (None, root / "target"),
                            (str(root / "absolute output"), root / "absolute output")):
        text = workspace_text.split("target-dir", 1)[0]
        if setting is not None:
            text += f"target-dir = {json.dumps(setting, ensure_ascii=False)}\n"
        workspace.write_text(text)
        expected = b"\0".join((os.fsencode(output), b"catalog-app", os.fsencode(root_manifest), b"local", os.fsencode(local[0]))) + b"\0"
        expect(run(work / "seed", "--workspace-info", "--manifest-path", workspace), 0, stdout=expected)
        expect(run(compiler, "--workspace-info", "--manifest-path", workspace), 0, stdout=expected)
        expect(run(compiler, "--workspace-info", cwd=app), 0, stdout=expected)
    workspace.write_text(workspace_text)
    for manifest, directory, switches in ((root_manifest, app, ()), (workspace, root, ("--workspace",))):
        expected = b"\0".join(map(os.fsencode, (manifest, directory))) + b"\0"
        expect(run(compiler, "--diagnostics=json", *switches, "--package-location", cwd=app), 0, stdout=expected)
        expect(run(work / "seed", "--package-location", *switches, cwd=app), 0, stdout=expected)

    pins = root / "catalog-pins"
    records = [(root_manifest, alias, catalog, "series", selection)
               for alias, (_, selection) in requirements.items()]
    records.extend(((root_manifest, "compute", catalog, "compute", "1.0.0"),
                    (root_manifest, "long", catalog, "long", "9223372036854775809.2.0"),
                    (consumer[0], "series", catalog, "series", "1.10.0")))
    encoded = b"\0".join([b"AILA-PINS-1", *(os.fsencode(field) for row in records for field in row)]) + b"\0"
    pins.write_bytes(encoded)
    latest = release("series", "1.11.0")
    chosen = [latest, *roots]
    updated = [root_manifest, *(manifest for manifest, _ in chosen), source, *(unit for _, unit in chosen)]
    verify(updated)
    pin_options = ("--pin-file", pins, "--require-pins")
    assert next(item["version"] for item in verify_tree()[1]["packages"] if item["name"] == "series") == "1.11.0"
    assert graph_report == verify_tree(*pin_options)[1]
    assert workspace_graph == verify_tree(*workspace_arguments, *pin_options)[1]
    verify(original, *pin_options)
    verify(original, "--pin-file", pins, "--target", "x86_64-pc-windows-msvc")
    assert pins.read_bytes() == encoded and not (app / "aila.lock").exists()
    assert verify_plan("--manifest-path", root_manifest, *pin_options).startswith(b"AILA-LOCK-PLAN-1\0package\0")
    assert verify_plan(*workspace_arguments, *pin_options) == workspace_plan

    for options, code in (
        (("--workspace", "--manifest-path", root_manifest), "WORK001"),
        (("--target", "unknown-target"), "TARGET001"),
        (("--pin-file", root / "missing pin", "--require-pins"), "PKG039"),
    ):
        args = ("--package-tree", "--diagnostics=json", "--json", *options)
        for binary in (work / "seed", compiler):
            rejected = run(binary, *args, cwd=app)
            assert rejected.returncode == 2 and not rejected.stdout, rejected
            assert json.loads(rejected.stderr)["code"] == code, rejected
    rejected = run(compiler, "--package-tree", "--json", "--workspace", "--manifest-path", root_manifest)
    assert rejected.returncode == 2 and not rejected.stdout and b"WORK001" in rejected.stderr, rejected

    def reject(code, message, *options, path=root_manifest, line=5):
        old = reference(*options, "--diagnostics=json")
        assert old.returncode == 2 and not old.stdout, old
        recorded = json.loads(old.stderr.splitlines()[0])
        assert recorded["code"] == code, old
        if code in {"PKG035", "PKG036", "PKG037", "PKG038", "PKG040", "PKG041"}:
            subject_message = recorded["message"].encode()
            assert subject_message.startswith(message + b" '"), recorded
            message = subject_message
        prefix = os.fsencode(path) + f":{line}:1: ".encode()
        expect(new(*options), 2, prefix + code.encode() + b" " + message)
        result = run(compiler, "--diagnostics=json", "--manifest-path", root_manifest, "--lock-plan", *options)
        assert result.returncode == 2 and not result.stdout, result
        issue = json.loads(result.stderr)
        assert issue["code"] == code and issue["path"] == str(path), result
        assert issue["message"].encode() == message, result

    for data in (encoded[:-1], encoded + encoded.split(b"\0", 1)[1]):
        pins.write_bytes(data)
        reject("PKG039", b"invalid package pin file", *pin_options, path=pins, line=1)
    pins.write_bytes(b"AILA-PINS-1\0")
    reject("PKG040", b"dependency has no compatible pinned release", *pin_options)
    verify(updated, "--pin-file", pins)
    pins.write_bytes(encoded)
    selected_directory = series["1.10.0"][0].parent
    withdrawn = selected_directory.with_name("withdrawn")
    selected_directory.rename(withdrawn)
    reject("PKG041", b"pinned release is missing or outside its catalog entry", *pin_options)
    withdrawn.rename(selected_directory)

    for requirement, code, message in (
        ("01.2.0", "PKG035", b"invalid version requirement"),
        ("=1.2", "PKG035", b"invalid version requirement"),
        ("3", "PKG037", b"no release satisfies dependency version"),
    ):
        root_manifest.write_text(manifest_text.replace('version = "1.2"', f'version = "{requirement}"', 1))
        reject(code, message)
    root_manifest.write_text(manifest_text.replace('source = "../release catalog"', 'source = "../missing"', 1))
    reject("PKG036", b"cannot read dependency release catalog")
    root_manifest.write_text(manifest_text.replace('version = "1.2"', 'version = "1.2", path = "../local"', 1))
    reject("PKG007", b"expected dependency with path or with version and source")
    root_manifest.write_text(manifest_text)
    relocated = latest[0]
    relocated.write_text(relocated.read_text().replace('version = "1.11.0"', 'version = "1.12.0"'))
    reject("PKG038", b"release manifest name or version differs from its catalog entry")
    relocated.write_text(relocated.read_text().replace('version = "1.12.0"', 'version = "1.11.0"'))
    check_builder_lock(profile, work, compiler, root_manifest, workspace, latest[1])

    cycle, _ = package(root / "cycle", "cycle", "1", "", dependencies=(
        'recursive-units = true\n[dependencies]\npeer = { path = "../peer" }\n'
    ))
    peer, _ = package(root / "peer", "peer", "1", "", dependencies=(
        'recursive-units = true\n[dependencies]\ncycle = { path = "../cycle" }\n'
    ))
    workspace.write_text('[workspace]\nmembers = ["local", "cycle"]\n')
    result = run(compiler, "--diagnostics=json", "--lock-plan", *workspace_arguments)
    assert result.returncode == 2 and not result.stdout, result
    issue = json.loads(result.stderr)
    assert issue["code"] == "PKG011" and issue["path"] == str(peer), result
    old = run(work / "seed", "--diagnostics=json", "--lock-plan", *workspace_arguments)
    assert old.returncode == 2 and not old.stdout and json.loads(old.stderr)["code"] == "PKG011", old
    for binary in (work / "seed", compiler):
        invalid = run(binary, "--workspace-info", "--manifest-path", workspace, "--diagnostics=json")
        assert invalid.returncode == 2 and not invalid.stdout, invalid
        assert json.loads(invalid.stderr)["code"] == "PKG011", invalid
        invalid = run(binary, "--package-tree", "--json", "--diagnostics=json", *workspace_arguments)
        assert invalid.returncode == 2 and not invalid.stdout, invalid
        assert json.loads(invalid.stderr)["code"] == "PKG011", invalid
    assert cycle.exists()
    print(f"{profile}: package trees, catalog ordering, numeric version ranges, pins and rejections match the reference PASS", flush=True)


def check_builder_lock(profile, work, compiler, package, workspace, release_source):
    checker = work / f"builder-lock-{profile}"
    build = run(work / "seed", ROOT.parent / "tools/build/tests/fixtures/lock-check.aila", "-o", checker)
    assert build.returncode == 0, build
    for manifest, scope in ((package, "0"), (workspace, "1")):
        lock = manifest.with_name("aila.lock")
        seed = work / "seed"
        expect(run(checker, seed, manifest, scope, "0"), 0)
        expected = lock.read_bytes()
        lock.unlink()
        expect(run(checker, compiler, manifest, scope, "0"), 0)
        assert lock.read_bytes() == expected
        expect(run(checker, compiler, manifest, scope, "1"), 0)
        original = release_source.read_bytes()
        release_source.write_bytes(original + b"// modified published release\n")
        try:
            result = run(checker, compiler, manifest, scope, "1")
            assert result.returncode == 2 and not result.stdout, result
            issue = json.loads(result.stderr.splitlines()[0])
            assert issue["code"] == "LOCK005" and issue["path"] == str(release_source.parent.parent / "aila.toml"), result
            assert lock.read_bytes() == expected
        finally:
            release_source.write_bytes(original)
        expect(run(checker, compiler, manifest, scope, "1"), 0)
    print(f"{profile}: builder writes byte-identical locks and rejects changed releases in package and workspace PASS", flush=True)


def check_generated_dependencies(profile, work, compiler, flags):
    root = work / f"generated graph {profile}"
    app, dependency, stage = (root / name for name in ("app", "rules", "stage with spaces"))
    for package in (app, dependency):
        (package / "src").mkdir(parents=True)
    for owner in ("1", "2"):
        (stage / owner).mkdir(parents=True)
    args = ["two words", "", *map(str, range(17))]
    inputs = ["policy.txt", "extra.txt"]
    app_manifest = app / "aila.toml"
    text = ('[package]\nname = "app"\nversion = "1"\n[dependencies]\npolicy = { path = "../rules" }\n'
            '[generate.policy]\ntool = "src/generate.aila"\noutput = "policy.aila"\n'
            f'args = {json.dumps(args)}\ninputs = {json.dumps(inputs)}\ntarget-input = true\n')
    app_manifest.write_text(text)
    rules_manifest = dependency / "aila.toml"
    rules_manifest.write_text('[package]\nname = "rules"\nversion = "1"\n'
                              '[generate.policy]\noutput = "policy.aila"\ntool = "src/generate.aila"\n'
                              '[generate.extra]\ntool = "src/generate.aila"\noutput = "extra.aila"\nargs = []\ninputs = []\n')
    (app / inputs[0]).write_bytes(b"X")
    (app / inputs[1]).write_bytes(b"Z")

    seed = work / "seed"
    target = "x86_64-unknown-linux-gnu"
    root_tool = app / "src/generate.aila"
    root_tool.write_text('''if (argument(1, 1000) !== 9 || argument(2, 2000) !== 0 ||
    argument(20, 3000) < 1 || argument(22, 4000) !== 8 || argument(23, 5000) < 1) { fail(); }
inputFrom(3000);
if (read() !== 88) { fail(); }
write("export function value() { return 65; }\\n");
''')
    rules_tool = dependency / "src/generate.aila"
    rules_tool.write_text('write("export function value() { return 66; }\\n");\n')
    generated = (stage / "1/policy.aila", stage / "2/policy.aila")
    for tool, manifest, output, arguments in (
        (root_tool, app_manifest, generated[0], (*args, *(app / item for item in inputs), "--target", target)),
        (rules_tool, rules_manifest, generated[1], ()),
    ):
        executable = output.parent / "generator"
        expect(run(seed, *flags, "--manifest-path", manifest, tool, "-o", executable), 0)
        produced = run(executable, *arguments, cwd=manifest.parent)
        assert produced.returncode == 0 and not produced.stderr and produced.stdout, produced
        output.write_bytes(produced.stdout)

    main = app / "src/main.aila"
    original = ('import { value } from "generated/policy.aila";\n'
                'import { answer } from "policy";\nwrite(value()); write(answer());\n')
    main.write_text(original)
    library = dependency / "src/lib.aila"
    library.write_text('import { value } from "generated/policy.aila";\nexport function answer() { return value(); }\n')
    scope = ("--manifest-path", app_manifest)
    previous_info = run(seed, "--package-info", *scope)
    assert previous_info.returncode == 0 and not previous_info.stderr, previous_info
    fields = previous_info.stdout.split(b"\0")
    assert fields[6:13] == [os.fsencode(app_manifest), os.fsencode(app), b"1", b"policy",
                            os.fsencode(root_tool), b"policy.aila", b"@target"], fields
    assert fields[13:16] == [str(len(args)).encode(), b"two words", b""], fields
    expect(run(compiler, *scope, "--diagnostics=json", "--package-info"), 0, stdout=previous_info.stdout)
    previous_plan = run(seed, "--lock-plan", *scope)
    assert previous_plan.returncode == 0 and not previous_plan.stderr, previous_plan
    expect(run(compiler, "--lock-plan", *scope), 0, stdout=previous_plan.stdout)

    def dependencies(*options):
        return run(compiler, "source", "dependencies", main, *scope, *options)

    def reference(*options):
        return run(seed, *flags, "--dependencies", main, *scope, *options)

    paths = (app_manifest, rules_manifest, main, generated[0], library, generated[1])
    expected = b"\0".join(map(os.fsencode, paths)) + b"\0"
    for selected in (target, "x86_64-pc-windows-msvc"):
        options = ("--generated-dir", stage, "--target", selected)
        expect(dependencies(*options), 0, stdout=expected)
        old = reference(*options)
        assert old.returncode == 0 and not old.stderr and reference_inputs(old) == list(map(os.fsencode, paths)), old
    executable = root / "application"
    expect(run(seed, *flags, main, *scope, "--generated-dir", stage, "-o", executable), 0)
    expect(run(executable), 0, stdout=b"AB")
    expect(run(compiler, "source", "compile", main, executable, *scope, "--generated-dir", stage), 0)
    expect(run(executable), 0, stdout=b"AB")

    def invalid_source(code, message, *options):
        expect(dependencies(*options), 2, os.fsencode(main) + b":1:23: " + message)
        old = reference("--diagnostics=json", *options)
        assert old.returncode == 2 and not old.stdout and json.loads(old.stderr)["code"] == code, old

    invalid_source("AIL037", b"generated unit requires aila build or check")
    main.write_text(original.replace("generated/policy.aila", "generated/extra.aila"))
    invalid_source("AIL036", b"undeclared generated unit 'generated/extra.aila'", "--generated-dir", stage)
    main.write_text(original)
    saved = generated[0].with_name("saved.aila")
    generated[0].rename(saved)
    invalid_source("AIL032", os.fsencode(f"cannot open imported source '{generated[0]}'"), "--generated-dir", stage)
    generated[0].symlink_to(saved.name)
    invalid_source("AIL033", b"import escapes its package directory", "--generated-dir", stage)
    generated[0].unlink()
    saved.rename(generated[0])

    for edited, code in (
        (text.replace('output = "policy.aila"', 'output = "path/policy.aila"'), "PKG017"),
        (text.replace('"policy.txt"', '"../rules/src/generate.aila"'), "PKG018"),
        (text + '\n[generate.repeat]\ntool = "src/generate.aila"\noutput = "policy.aila"\n', "PKG003"),
        (text + '\n[generate.policy]\n', "PKG003"),
    ):
        app_manifest.write_text(edited)
        for binary in (compiler, seed):
            rejected = run(binary, "--package-info", "--diagnostics=json", *scope)
            assert rejected.returncode == 2 and not rejected.stdout, rejected
            assert json.loads(rejected.stderr)["code"] == code, rejected
    print(f"{profile}: generator metadata, owner slots and generated import boundaries match the reference PASS", flush=True)


def check_sdk_dependencies(profile, work, compiler, flags):
    root = work / f"sdk graph {profile}"
    root.mkdir()
    sdk = ROOT.parent / "stdlib"
    module = sdk / "src/int.aila"
    app_manifest = root / "aila.toml"
    app_manifest.write_text('[package]\nname = "sdk-user"\nversion = "1"\n')
    source = root / "main.aila"
    source.write_text('import { checkedAddI64 } from "std/int";\nwrite(checkedAddI64(60, 5));\n')

    def paths(*values):
        return b"\0".join(map(os.fsencode, values)) + b"\0"

    for target in ("x86_64-unknown-linux-gnu", "aarch64-apple-darwin"):
        options = ("--target", target, "--manifest-path", app_manifest)
        expected = paths(app_manifest, sdk / "aila.toml", source, module)
        expect(run(compiler, "source", "dependencies", source, *options), 0, stdout=expected)
        reference = run(work / "seed", *flags, "--dependencies", source, *options)
        assert reference.returncode == 0 and not reference.stderr, reference
        assert b"\0".join(reference_inputs(reference)) + b"\0" == expected, reference

    installed = root / "bin"
    installed.mkdir()
    binary = installed / "ailac"
    shutil.copy2(compiler, binary)
    launch = root / "launch"
    launch.symlink_to(binary)
    expect(run(launch, "source", "dependencies", source), 2,
           os.fsencode(source) + b":1:31: cannot locate the installed standard library")
    (installed / "stdlib").symlink_to(sdk, target_is_directory=True)
    expect(run(launch, "source", "dependencies", source), 0,
           stdout=paths(sdk / "aila.toml", source, module))

    for specifier, diagnostic in (
        ("std/", b"invalid standard library unit name 'std/'"),
        ("std/internal/buffers", b"invalid standard library unit name 'std/internal/buffers'"),
        ("std/internal/property-input", b"invalid standard library unit name 'std/internal/property-input'"),
        ("std//int", b"invalid standard library unit name 'std//int'"),
        ("std/int/../int", b"invalid standard library unit name 'std/int/../int'"),
        ("std/int.aila", b"invalid standard library unit name 'std/int.aila'"),
        ("std/unavailable-test-module", os.fsencode(f"cannot open imported source '{sdk}/src/unavailable-test-module.aila'")),
    ):
        source.write_text(f'import {{ marker }} from "{specifier}";\n')
        expect(run(launch, "source", "dependencies", source), 2, os.fsencode(source) + b":1:24: " + diagnostic)

    (installed / "stdlib").unlink()
    isolated_sdk = root / "sdk"
    nested = isolated_sdk / "src/nested"
    nested.mkdir(parents=True)
    (isolated_sdk / "aila.toml").write_text('[package]\nname = "stdlib"\nversion = "1"\n')
    (installed / "stdlib").symlink_to(isolated_sdk, target_is_directory=True)
    library = nested / "facade.aila"
    unit = nested.parent / "leaf.aila"
    library.write_text('export { marker } from "../leaf.aila";\n')
    unit.write_text('export function marker() { return 65; }\n')
    source.write_text('import { marker } from "std/nested/facade";\nwrite(marker());\n')
    expect(run(launch, "source", "dependencies", source), 0,
           stdout=paths(isolated_sdk / "aila.toml", source, library, unit))
    outside = root / "outside.aila"
    unit.rename(outside)
    unit.symlink_to(outside)
    expect(run(launch, "source", "dependencies", source), 2,
           os.fsencode(library) + b":1:24: import escapes its package directory")
    print(f"{profile}: installed SDK import ordering, executable location and path checks PASS", flush=True)


def check_object_syntax(profile, work, compiler, flags):
    root = work / f"object syntax {profile}"
    root.mkdir()
    unit = root / "pages.aila"
    source = root / "app.aila"
    declarations = '''export protocol Measure {
    method size(view self) -> i64 io;
}

export open class Page {
    width: i64;
    init(width: i64) { self.width = width; }
    public virtual method size(view self) -> i64 io { return self.width; }
    public method resize(use self, width: i64) { self.width = width; }
}

export class WidePage extends Page {
    init(width: i64) { super.init(width); }
    public override method size(view self) -> i64 io { return super.size(); }
}
impl Measure for Page;
#[if target=linux]
function tag() -> i64 { return 65; }
#[else]
function tag() -> i64 { return 66; }
#[endif]
'''
    unit.write_text(declarations)
    source.write_text('''import { Measure, WidePage } from "./pages.aila";
const page = new WidePage(8,);
(use page).resize(65);
const measure: Measure = give page;
memory[123] = measure.size();
write(memory[123]);
''')
    expected = b"\0".join(map(os.fsencode, (source, unit))) + b"\0"
    for target in ("x86_64-unknown-linux-gnu", "x86_64-pc-windows-msvc"):
        opts = ("--target", target)
        expect(run(compiler, "source", "check", unit, *opts), 0)
        expect(run(compiler, "source", "dependencies", source, *opts), 0, stdout=expected)
        reference = run(work / "seed", *flags, "--dependencies", source, *opts)
        assert reference.returncode == 0 and not reference.stderr, reference
        local = [path for path in reference.stdout.split(b"\0") if path.startswith(os.fsencode(root) + b"/")]
        assert b"\0".join(local) + b"\0" == expected, reference
    app = root / "native"
    build = run(work / "seed", *flags, source, "-o", app)
    assert build.returncode == 0, build
    expect(run(app), 0, stdout=b"A")

    sdk = ROOT.parent / "stdlib"
    source.write_text('import { BitMask } from "std/bits";\nconst mask = new BitMask(65);\nwrite(mask.bits());\n')
    explicit = (sdk / "aila.toml", source, sdk / "src/bits.aila", sdk / "src/int.aila")
    expected = b"\0".join(map(os.fsencode, explicit)) + b"\0"
    expect(run(compiler, "source", "dependencies", source), 0, stdout=expected)
    reference = run(work / "seed", *flags, "--dependencies", source)
    assert reference.returncode == 0 and not reference.stderr, reference
    inputs = reference_inputs(reference)
    assert inputs[:len(explicit)] == list(map(os.fsencode, explicit)), reference
    assert os.fsencode(sdk / "src/internal/buffers.aila") in inputs, reference

    invalid = root / "invalid.aila"
    for marked, message in (
        ("class Page { method size(^self) {} }", b"OOP011 expected a view, use or take self receiver"),
        ("class Page { init() {} ^width: i64; }", b"OOP018 fields precede constructors and methods"),
        ("protocol Measure { method size(view self) -> i64 ^{} }", b"unexpected punctuation or end of input"),
        ("class Page { init(value: i64) { self.^= value; } }", b"expected identifier"),
        ("class Page { ^#[if target=linux] method size(view self) {} #[endif] }",
         b"CFG005 conditional branches must contain complete statements or declarations"),
    ):
        prefix, suffix = marked.split("^")
        invalid.write_text(prefix + suffix)
        path_prefix = os.fsencode(invalid) + b":"
        diagnostic = f"1:{len(prefix) + 1}: ".encode() + message
        candidate = diagnostic + f" [target {X86_TARGET}]".encode() if message.startswith(b"CFG") else diagnostic
        expect(run(compiler, "source", "check", invalid), 2, path_prefix + candidate)
        reference = run(work / "seed", *flags, "--check", invalid)
        assert reference.returncode == 2 and reference.stderr.splitlines()[0].removeprefix(path_prefix).startswith(diagnostic), reference
    print(f"{profile}: object syntax, two target selections and explicit std/bits imports PASS", flush=True)


def check_value_syntax(profile, work, compiler, flags):
    source = work / "value-syntax.aila"
    source.write_text('''export enum ReadingStatus { Active, Missing, }
id ReadingId;
type Sequence = distinct ReadingId;
record Reading schema "build.sensor" version 3 {
    index @1: i64,
    status @2: ReadingStatus = ReadingStatus.Missing
    signal @4: i64 = -12;
}

function measure() -> Result<Option<i64>, i64> {
    return Result<Option<i64>, i64>.Ok(Option<i64>.Some(65));
}
function unavailable() -> Option<i64> { return Option<i64>.None(); }
const reading = Reading { status: ReadingStatus.Active, index: 1, signal: 7, };
match reading.status {
    ReadingStatus.Active { write(reading.signal + 58); }
    ReadingStatus.Missing { fail(); }
}
const result = measure();
match result {
    Ok(payload) { match payload { Some(value) { write(value + 1); } None { fail(); } } }
    Err(code) { throw code; }
}
let Option = 2;
if (Option < 3) { write(67); }
let attempt = 0;
while (attempt < 5) {
    attempt = attempt + 1;
    if (attempt < 2) { continue; }
    write(68);
    break;
}
''')
    for target in ("x86_64-unknown-linux-gnu", "aarch64-apple-darwin"):
        opts = ("--target", target)
        expect(run(compiler, "source", "check", source, *opts), 0)
        expect(run(work / "seed", *flags, "--check", source, *opts), 0)
    app = work / "value-syntax-native"
    built = run(work / "seed", *flags, source, "-o", app)
    assert built.returncode == 0, built
    expect(run(app), 0, stdout=b"ABCD")

    for marked, message in (
        ('record Reading schema "sensor" version ^0 { value @1: i64 }',
         b"TYPE009 expected a schema name, positive version or field number"),
        ('record Reading schema "sensor" version 1 { value @^1i64: i64 }',
         b"TYPE009 expected a schema name, positive version or field number"),
        ("record Reading { value: i64 = ^0; }", b"SCHEMA001 expected a numeric default for a published field"),
        ("const value = Result<i64, i64>.^Some(1);", b"GEN002 unknown variant 'Some'"),
        ("const value = Result<i64^>.Ok(1);", b"unexpected punctuation or end of input"),
        ("const value = Option<i64^, i64>.Some(1);", b"unexpected punctuation or end of input"),
        ("type Sequence = ^i64;", b"expected 'distinct' in type declaration"),
        ("^break;", b"break or continue outside a loop"),
    ):
        prefix, suffix = marked.split("^")
        source.write_text(prefix + suffix)
        path_prefix = os.fsencode(source) + b":"
        diagnostic = f"1:{len(prefix) + 1}: ".encode() + message
        expect(run(compiler, "source", "check", source), 2, path_prefix + diagnostic)
        old = run(work / "seed", *flags, "--check", source)
        assert old.returncode == 2 and old.stderr.splitlines()[0].removeprefix(path_prefix).startswith(diagnostic), old
    print(f"{profile}: records, enums, nested variants, match and loop control match the reference PASS", flush=True)


def check_self_source_graph(profile, work, compiler, flags):
    source = ROOT / "src/main.aila"
    manifest = ROOT / "aila.toml"
    windows = "x86_64-pc-windows-msvc"
    # Compare identical compiler sources and SDK with the verified bootstrap,
    # which supports the syntax and safe adapters used by this package.
    seed_directory = ROOT.parent / "bootstrap/seed"
    expect(run("sha256sum", "--check", "--quiet", seed_directory / "SHA256SUMS", cwd=ROOT.parent), 0)
    oracle = work / "graph-bootstrap"
    shutil.copy2(seed_directory / "ailac-linux-x86_64", oracle)
    for target in ("x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu", "riscv64-unknown-linux-gnu",
                   windows, "aarch64-apple-darwin"):
        options = ("--manifest-path", manifest, "--target", target)
        reference = run(oracle, *flags, "--dependencies", source, *options, timeout=240)
        assert reference.returncode == 0, reference
        expected = b"\0".join(reference_inputs(reference)) + b"\0"
        expect(run(compiler, "source", "dependencies", source, *options), 0, stdout=expected)
        if target == windows:
            expect(run(compiler, *flags, "--check", "--package", *options), 0)
    print(f"{profile}: all five self-host source graphs match the bootstrap inputs, Windows safe package checked PASS", flush=True)


def check_import_syntax(profile, work, compiler, flags):
    source = work / "import-syntax.aila"
    dependency = work / "numbers.aila"
    facade = work / "facade.aila"
    dependency.write_text("export function total(value: i64) -> i64 { return 42 + value; }\nexport function marker() { return 65; }\n")
    facade.write_text("export { total as sum, marker } from './numbers.aila';\n")
    source.write_text('''#[if target=windows]
import { total as chosen } from './numbers.aila';
#[else]
import { sum as chosen, marker } from "./facade.aila";
#[endif]
function value(base, offset: i64,) -> i64 { return chosen(base) + offset; }
write(value(1, 2));
''')
    host = "x86_64-unknown-linux-gnu"
    for path in (dependency, facade, source):
        for target in (host, "x86_64-pc-windows-msvc"):
            expect(run(compiler, "source", "check", path, "--target", target), 0)
            expect(run(work / "seed", *flags, "--check", path, "--target", target), 0)

    failures = (
        (b"import { ^} from './numbers.aila';", b"expected identifier"),
        (b"import { total as ^} from './numbers.aila';", b"expected identifier"),
        (b"import { total, ^} from './numbers.aila';", b"expected identifier"),
        (b"import { ^while } from './numbers.aila';", b"expected identifier"),
        (b"import { total ^marker } from './numbers.aila';", b"unexpected punctuation or end of input"),
        (b"import { total } ^'./numbers.aila';", b"expected from and a relative source path"),
        (b"import { total } from ^1;", b"expected from and a relative source path"),
        (b"import { total } from ^'./numbers\\0.aila';", b"expected a relative .aila source path"),
        (b"import { total } from './numbers.aila'\n^", b"unexpected punctuation or end of input"),
        (b"^return;", b"return outside a function"),
    )
    for marked, message in failures:
        before, after = marked.split(b"^", 1)
        source.write_bytes(before + after)
        line = before.count(b"\n") + 1
        column = len(before.rsplit(b"\n", 1)[-1]) + 1
        location = f"{line}:{column}: ".encode() + message
        prefix = os.fsencode(source) + b":"
        expect(run(compiler, "source", "check", source), 2, prefix + location)
        result = run(work / "seed", *flags, "--check", source)
        assert result.returncode == 2 and result.stdout == b"", (marked, result)
        assert result.stderr.splitlines()[0].removeprefix(prefix).startswith(location), (marked, result.stderr)
    print(f"{profile}: imports and reexports across three units, two targets and {len(failures)} matching diagnostics PASS", flush=True)


def check_conditionals(profile, work, compiler, flags):
    host = "x86_64-unknown-linux-gnu"
    linux_arm = "aarch64-unknown-linux-gnu"
    windows = "x86_64-pc-windows-msvc"
    darwin = "aarch64-apple-darwin"
    riscv = "riscv64-unknown-linux-gnu"
    source = work / "conditionals.aila"
    source.write_text('''// #[if target=unknown]
write("#[endif]"); /* #[else] */
if (true) {
    #[if target=linux]
        #[if arch=x86_64] write(1); #[elif arch=aarch64] write(2); #[else] write(3); #[endif]
    #[elif target=windows] write(4);
    #[elif target=macos] write(5);
    #[else] const unused = ;
    #[endif]
}
''')
    for target in (host, linux_arm, windows, darwin, riscv):
        expect(run(compiler, "source", "check", source, "--target", target), 0)
        expect(run(work / "seed", *flags, "--check", source, "--target", target), 0)
    expect(run(compiler, "source", "check", source), 0)
    expect(run(compiler, "source", "check", source, "--target", "native"), 0)
    expect(run(compiler, "source", "check", source, "--target", "missing"), 2, b"TARGET001 unknown target 'missing'")
    expect(run(compiler, "source", "check", source, "--target"), 2, b"usage: ailac core check|roundtrip|graph FILE.alc")
    expect(run(compiler, "source", "check", source, "--target", host, "extra"), 2, b"usage: ailac core check|roundtrip|graph FILE.alc")

    source.write_text('''#[if target=windows]
const win = ;
#[elif target=macos]
const mac = ;
#[elif arch=aarch64]
const arm = ;
#[elif arch=riscv64]
const rvc = ;
#[elif arch=x86_64]
const x86 = ;
#[endif]
''')
    for target, line in ((windows, 2), (darwin, 4), (linux_arm, 6), (riscv, 8), (host, 10)):
        expect(run(compiler, "source", "check", source, "--target", target), 2,
               f"{source}:{line}:13: expected expression [target {target}]".encode())
        reference = run(work / "seed", *flags, "--check", source, "--target", target, "--diagnostics=json")
        assert reference.returncode == 2, reference
        assert json.loads(reference.stderr)["range"]["start"] == {"line": line, "column": 13}, reference

    cases = (
        ("#[if target=linux\n", 1, 1, 1, "malformed conditional directive"),
        ("#[if target=linux /* */]\n", 1, 1, 1, "malformed conditional directive"),
        ("#[select target=linux]\n", 2, 1, 1, "unknown conditional directive"),
        ("#[endif]\n", 3, 1, 1, "conditional directive has no matching if"),
        ('write("ёж"); #[if target=linux]\nwrite(1);\n', 4, 1, 14, "unclosed conditional block"),
        ("const n = 1 + #[if target=linux] 2 #[endif];\n", 5, 1, 15, "conditional branches must contain complete statements or declarations"),
        ("const n = 1 + #[if target=windows] 2 #[endif];\n", 5, 1, 15, "conditional branches must contain complete statements or declarations"),
        ("function f(#[if target=linux]n#[endif]) {}\n", 5, 1, 12, "conditional branches must contain complete statements or declarations"),
        ("import { a } from #[if target=linux]\"absent.aila\"#[endif];\n", 5, 1, 19, "conditional branches must contain complete statements or declarations"),
        ("#[if target=linux]\nif (true) {\n#[endif]\n}\n", 5, 3, 1, "conditional branches must contain complete statements or declarations"),
        ("if (true) {\n#[if target=linux]\n}\n#[endif]\n", 5, 3, 1, "conditional branches must contain complete statements or declarations"),
        ("#[if target=linux]\n#[else]\n#[else]\n#[endif]\n", 6, 3, 1, "second else in conditional block"),
        ("#[if target=windows]\n#[else]\n#[elif arch=x86_64]\n#[endif]\n", 7, 3, 1, "elif follows else in conditional block"),
        ("#[if os=linux]\n#[endif]\n", 8, 1, 1, "unknown conditional key"),
        ("#[if target=windows]\n#[if target=windwos]\n#[endif]\n#[endif]\n", 9, 2, 1, "unknown conditional value"),
    )
    for fixture, code, line, column, message in cases:
        source.write_bytes(fixture.replace("\n", "\r\n").encode())
        diagnostic = f"CFG{code:03}"
        expect(run(compiler, "source", "check", source, "--target", host), 2,
               f"{source}:{line}:{column}: {diagnostic} {message} [target {host}]".encode())
        reference = run(work / "seed", *flags, "--check", source, "--target", host, "--diagnostics=json")
        assert reference.returncode == 2, reference
        observation = json.loads(reference.stderr)
        assert observation["code"] == diagnostic and observation["range"]["start"] == {"line": line, "column": column}, (fixture, observation)
    # The legacy token number for #[ also served as the expression operator and.
    # A directive following an operand still belongs to the CFG005 boundary check.
    source.write_text("write(1 #[if target=windows] + 2 #[endif]);\n")
    expect(run(compiler, "source", "check", source, "--target", host), 2,
           f"{source}:1:9: CFG005 conditional branches must contain complete statements or declarations [target {host}]".encode())
    print(f"{profile}: five target selections and {len(cases)} conditional diagnostics match the reference", flush=True)


def check_native(profile, work, compiler, linker, catalog, recorded_calls):
    flags = ("--release",) if profile == "release" else ()
    encoder = work / "x86-encoding"
    build = run(compiler, *flags, "--manifest-path", ROOT / "aila.toml",
                ROOT / "tests/fixtures/x86_encoding.aila", "-o", encoder)
    assert build.returncode == 0, (build.args, build.stderr)
    encoded = bytes.fromhex("49c7c0 ffffffff 488b4424 f8 4f8b8ce7 00020000 0f84 05000000 e9 e1ffffff c3 49ffe2 f3a4")
    expect(run(encoder), 0, stdout=encoded)

    def core(*instructions):
        return flow_fixture(catalog, *instructions)

    # Emit the caught code as a byte offset from -1024 using the supported arithmetic and output instructions.
    error_offset = 1024
    report_handler = (("lit", 1, error_offset), ("add", 0, 0, 1), ("write", 0), "halt")

    def error_output(value):
        return bytes([value + error_offset])

    def caught(*instructions, offset=error_offset):
        return core(("try", len(instructions) + 2), *instructions, "halt", ("lit", 1, offset), *report_handler[1:])

    def word(slot, value):
        return ("lit64", slot, value & 0xFFFFFFFF, (value >> 32) & 0xFFFFFFFF)

    assembled_echo = run(work / "core-assembler", input=(ROOT.parent / "examples/core/echo.aila").read_bytes())
    assert assembled_echo.returncode == 0, assembled_echo.stderr
    echo_data = bytes(range(256)) * 67
    cases = (
        ("echo and output growth", assembled_echo.stdout, echo_data, (0, echo_data, b"")),
        ("historical empty input path", core(("lit", 1, 0), ("input", 1), "halt"),
         b"", (2, b"", b"empty file path or path too long\n")),
        ("historical invalid output path cell",
         core(("lit", 1, 3), ("lit", 2, 256), ("store", 1, 2), ("out", 1), "halt"),
         b"", (2, b"", b"write expects a byte in 0..256\n")),
        ("historical calls", recorded_calls, b"", (0, b"BBC", b"")),
        ("historical atomic cells and argc boundary",
         core(("lit", 1, 12), ("lit", 2, 65), ("store", 1, 2), ("lit", 3, 1),
              ("atomadd", 0, 1, 3), ("write", 0), ("atomswap", 0, 1, 2), ("write", 0),
              ("lit", 1, 99), ("argv", 0, 1, 2), ("lit", 1, 68), ("add", 0, 0, 1), ("write", 0), "halt"),
         b"", (0, b"ABC", b"")),
        ("nested calls", core(("lit", 63, 65), ("lit", 1, 66), ("apply", 6), ("write", 63), ("write", 0), "halt",
                             ("lit", 63, 67), ("call", 9), "ret", ("mov", 0, 63), "ret"), b"", (0, b"AC", b"")),
        ("signed arithmetic", core(("lit64", 1, 2**32 - 7, 2**32 - 1), ("lit", 2, 3), ("lit", 5, 48),
                                    ("div", 3, 1, 2), ("rem", 4, 1, 2), ("mul", 8, 3, 4), ("lt", 9, 1, 2),
                                    ("eq", 10, 3, 4), ("add", 3, 3, 5), ("add", 4, 4, 5), ("sub", 8, 5, 8),
                                    ("add", 9, 9, 5), ("add", 10, 10, 5),
                                    ("write", 3), ("write", 4), ("write", 8), ("write", 9), ("write", 10), "halt"),
         b"", (0, b"./.10", b"")),
        ("raw binary32 ignores unused top bits",
         core(word(1, 0xDEADBEEF3F800000), ("f32neg", 0, 1), word(2, 0xBF800000),
              ("eq", 0, 0, 2), ("write", 0), ("f32add", 0, 1, 1), word(2, 0x40000000),
              ("eq", 0, 0, 2), ("write", 0), "halt"), b"", (0, b"\1\1", b"")),
        ("raw binary32 signaling NaN payload and unordered comparison",
         core(word(1, 0x7F812345), ("f32eq", 0, 1, 1), ("write", 0),
              ("f32lt", 0, 1, 1), ("write", 0), ("f32le", 0, 1, 1), ("write", 0),
              ("f32neg", 0, 1), word(2, 0xFF812345), ("eq", 0, 0, 2), ("write", 0), "halt"),
         b"", (0, b"\0\0\0\1", b"")),
        ("raw binary64 division by negative zero",
         core(word(1, 0x3FF0000000000000), word(2, 0x8000000000000000), ("f64div", 0, 1, 2),
              word(3, 0xFFF0000000000000), ("eq", 0, 0, 3), ("write", 0), "halt"), b"", (0, b"\1", b"")),
        ("raw bits32 zero extends",
         core(word(1, 0xFEDCBAFF87654321), ("bits32", 0, 1), word(2, 0x87654321),
              ("eq", 0, 0, 2), ("write", 0), "halt"), b"", (0, b"\1", b"")),
        ("raw signed range applies to the result", core(word(1, 256), word(2, -191),
                                                       ("i8add", 3, 1, 2), ("write", 3), "halt"), b"", (0, b"A", b"")),
        ("raw signed multiplication checks the wrapped word", core(word(1, 2**48), ("i8mul", 3, 1, 1),
                                                                  ("write", 3), "halt"), b"", (0, b"\0", b"")),
        ("raw signed remainder checks its width", caught(word(1, 256), word(2, 257), ("i8rem", 3, 1, 2), offset=99),
         b"", (0, b"A", b"")),
        ("raw signed division range failure", caught(word(1, -128), word(2, -1), ("i8div", 3, 1, 2), offset=99),
         b"", (0, b"A", b"")),
        ("raw unsigned addition handles carry", caught(word(1, 2**64 - 1), ("lit", 2, 1), ("u32add", 3, 1, 2), offset=99),
         b"", (0, b"A", b"")),
        ("raw unsigned product checks its high word", caught(word(1, 2**48), ("u32mul", 3, 1, 1), offset=99),
         b"", (0, b"A", b"")),
        ("raw unsigned subtraction accepts large inputs with in-range difference",
         core(word(1, 2**64 - 2), word(2, 2**64 - 67), ("u32sub", 3, 1, 2), ("write", 3), "halt"),
         b"", (0, b"A", b"")),
        ("raw unsigned 64-bit bound rejects negative values", caught(word(1, -1), ("ubound", 2, 1, 64), offset=99),
         b"", (0, b"A", b"")),
        ("raw negative shift count", caught(("lit", 1, 1), word(2, -1), ("ushl", 3, 1, 2), offset=99),
         b"", (0, b"A", b"")),
        ("memory and zero initialization", core(("lit", 1, 1048575), ("load", 0, 1), ("lit", 2, 65),
                                                 ("add", 0, 0, 2), ("store", 1, 0), ("load", 0, 1), ("write", 0), "halt"),
         b"", (0, b"A", b"")),
        ("long forward relocation", core(("jmp", 12001), *([("lit", 1, 1)] * 12000),
                                         ("lit", 1, 65), ("write", 1), "halt"), b"", (0, b"A", b"")),
        ("fallthrough", core(("lit", 0, 65)), b"", (2, b"", b"execution reached the end without halt\n")),
        ("uncommitted stdout", core(("lit", 1, 65), ("write", 1), ("diag", 1), "fail"), b"",
         (2, b"", b"Aprogram rejected its input (fail)\n")),
        ("invalid write", core(("lit", 1, 256), ("write", 1), "halt"), b"", (2, b"", b"write expects a byte in 0..256\n")),
        ("division by zero", core(("div", 0, 0, 0), "halt"), b"", (2, b"", b"division by zero or overflow\n")),
        ("remainder overflow", core(("lit64", 1, 0, 2**31), ("lit64", 2, 2**32 - 1, 2**32 - 1), ("rem", 0, 1, 2), "halt"),
         b"", (2, b"", b"remainder by zero or overflow\n")),
        ("negative index", core(("lit64", 1, 2**32 - 1, 2**32 - 1), ("load", 0, 1), "halt"), b"",
         (2, b"", b"memory address out of range\n")),
        ("empty call stack", core("ret"), b"", (2, b"", b"return with an empty call stack\n")),
        ("call stack overflow", core(("apply", 0), "halt"), b"", (2, b"", b"call stack overflow\n")),
        ("handler catches fail", caught("fail"), b"", (0, error_output(-1001), b"")),
        ("handler catches division", caught(("div", 0, 0, 0)), b"", (0, error_output(-1005), b"")),
        ("handler catches remainder", caught(("rem", 0, 0, 0)), b"", (0, error_output(-1006), b"")),
        ("handler catches bad memory address", caught(("lit", 1, 1048576), ("load", 0, 1)), b"", (0, error_output(-1004), b"")),
        ("handler catches invalid byte", caught(("lit", 1, 256), ("write", 1)), b"", (0, error_output(-1008), b"")),
        ("handler catches read failure", caught(("read", 1)), b"", (0, error_output(-1010), b"")),
        ("handler catches stderr failure", caught(("lit", 1, 65), ("diag", 1)), b"", (0, error_output(-1016), b"")),
        ("handler catches stdout failure", core(("try", 4), ("lit", 1, 65), ("write", 1), "halt", ("throw", 0)),
         b"", (2, b"", b"uncaught exception: -1011\n")),
        ("handler catches empty return", caught("ret"), b"", (0, error_output(-1002), b"")),
        ("handler catches call overflow", caught(("call", 1)), b"", (0, error_output(-1003), b"")),
        ("handler stack exhaustion preserves Core memory", core(("lit", 4, 1048575), ("lit", 1, 65), ("store", 4, 1),
                                                                ("try", 5), ("jmp", 3), ("load", 1, 4), ("write", 1), *report_handler),
         b"", (0, b"A" + error_output(-1003), b"")),
        ("handler catches fallthrough", core(("try", 2), ("jmp", 2 + len(report_handler)), *report_handler, ("lit", 5, 65)),
         b"", (0, error_output(-1007), b"")),
        ("endtry without handler", core("endtry", "halt"), b"", (2, b"", b"invalid Core control flow across a try block\n")),
        ("endtry in a child frame", core(("try", 4), ("call", 3), "halt", "endtry", *report_handler),
         b"", (0, error_output(-1015), b"")),
        ("return with local handler", core(("call", 2), "halt", ("try", 4), "ret", *report_handler), b"", (0, error_output(-1015), b"")),
        ("return with inherited handler", core(("try", 5), ("call", 6), "endtry", ("write", 0), "halt", "fail", ("lit", 0, 65), "ret"),
         b"", (0, b"A", b"")),
        ("nested handler rethrows", core(("try", 6), ("try", 4), ("lit", 1, 65), ("throw", 1), ("write", 0), ("throw", 0),
                                          ("write", 0), "halt"), b"", (0, b"AA", b"")),
        ("nested apply unwind", core(("lit", 1, 65), ("try", 4), ("apply", 7), "halt", ("write", 1), ("write", 0),
                                      "halt", ("lit", 1, 66), ("apply", 10), "ret", ("lit", 1, 67), ("throw", 1)),
         b"", (0, b"AC", b"")),
        ("catch inside apply preserves current frame", core(("lit", 1, 65), ("apply", 5), ("write", 1), ("write", 0), "halt",
                                                             ("try", 9), ("lit", 1, 66), ("throw", 1), "endtry", "ret"),
         b"", (0, b"AB", b"")),
        ("shared call changes survive unwind", core(("lit", 1, 65), ("try", 4), ("call", 7), "halt", ("write", 1),
                                                     ("write", 0), "halt", ("lit", 1, 66), ("call", 10), "ret", ("lit", 1, 67),
                                                     ("throw", 1)), b"", (0, b"CC", b"")),
        ("handler preserves pending stdout", core(("lit", 1, 65), ("try", 5), ("write", 1), ("throw", 1), "halt", ("write", 0),
                                                 "halt"), b"", (0, b"AA", b"")),
        ("uncaught throw", core(("lit", 1, 42), ("throw", 1)), b"", (2, b"", b"uncaught exception: 42\n")),
        ("uncaught throw zero", core(("throw", 0)), b"", (2, b"", b"uncaught exception: 0\n")),
        ("uncaught throw signed minimum", core(("lit64", 1, 0, 2**31), ("throw", 1)), b"",
         (2, b"", b"uncaught exception: -9223372036854775808\n")),
        ("uncaught throw signed maximum", core(("lit64", 1, 2**32 - 1, 2**31 - 1), ("throw", 1)), b"",
         (2, b"", b"uncaught exception: 9223372036854775807\n")),
    )
    closed_descriptors = {"handler catches read failure": 0, "handler catches stdout failure": 1,
                          "handler catches stderr failure": 2}
    fixture = work / "native.alc"
    program = work / "native"
    reference_image = work / "reference-image"
    for name, bytecode, input_data, expected in cases:
        fixture.write_bytes(bytecode)
        expect(run(compiler, "core", "link", fixture, program), 0)
        assert stat.S_IMODE(program.stat().st_mode) == 0o755
        check_elf(program.read_bytes())
        old_image = run(linker, input=bytecode)
        assert old_image.returncode == 0, (name, old_image.stderr)
        reference_image.write_bytes(old_image.stdout)
        reference_image.chmod(0o755)
        for image in (program, reference_image):
            if name in closed_descriptors:
                output = run(image, input=input_data, preexec_fn=lambda: os.close(closed_descriptors[name]))
            else:
                output = run(image, input=input_data)
            observed = output.returncode, output.stdout, output.stderr
            assert observed == expected, (name, image, observed, expected)

    fixture.write_bytes(recorded_calls)
    expect(run(compiler, "core", "link", fixture, program), 0)
    expect(run(compiler, "core", "link", fixture, "-"), 0, stdout=program.read_bytes())
    previous = program.read_bytes()
    fixture.write_bytes(recorded_calls[:-1])
    expect(run(compiler, "core", "link", fixture, program), 2, b"AILCORE input instruction 11: truncated instruction")
    assert program.read_bytes() == previous and stat.S_IMODE(program.stat().st_mode) == 0o755
    fixture.write_bytes(recorded_calls)
    obstacle = work / "existing-directory"
    obstacle.mkdir(exist_ok=True)
    expect(run(compiler, "core", "link", fixture, obstacle), 2,
           f"CLI003 ailac: cannot link the image for target '{X86_TARGET}'".encode())
    assert obstacle.is_dir() and not list(work.glob(".aila-tmp-*"))
    print(f"{profile}: {len(cases)} differential native executions, x86 bytes, ELF and publication PASS", flush=True)


def check_native_tasks(profile, work, compiler, linker, *, target=(), runner=()):
    fixture = work / "tasks.alc"
    image = work / "tasks"
    reference = work / "reference-tasks"
    worker_input = work / "worker input"
    worker_input.write_bytes(b"F")
    cases = (
        ("concurrent argument snapshots and output in join order", b"""lit 1 65
spawn worker
mov 10 0
lit 1 66
spawn worker
mov 11 0
lit 1 88
lit 12 100
lit 13 0
lit 14 2
rule waiting
atomadd 15 12 13
lt 16 15 14
jz 16 ready
jmp waiting
rule ready
store 14 14
join 20 11
join 21 10
write 20
write 21
write 1
halt
rule worker
lit 30 100
lit 31 1
atomadd 32 30 31
lit 33 2
rule gate
atomadd 32 33 34
jz 32 gate
write 1
mov 0 1
ret
""", (0, b"BABAX", b"")),
        ("zero-valued worker failure and consumed handle", b"""spawn worker
mov 12 0
try failed
join 1 12
endtry
fail
rule failed
jz 0 consumed
fail
rule consumed
try stale
join 1 12
endtry
fail
rule stale
lit 1 87
add 0 0 1
write 0
halt
rule worker
lit 1 88
write 1
lit 0 0
throw 0
""", (0, b"A", b"")),
        ("worker cannot spawn another task", b"""spawn worker
mov 12 0
join 0 12
write 0
halt
rule worker
try caught
spawn leaf
endtry
fail
rule caught
lit 1 1079
add 0 0 1
ret
rule leaf
ret
""", (0, b"A", b"")),
        ("worker cannot redirect process output", b"""spawn worker
try error
join 10 0
endtry
fail
rule error
lit 1 1079
add 0 0 1
write 0
halt
rule worker
out 1
ret
""", (0, b"A", b"")),
        ("worker memory fault reaches the parent handler", b"""spawn worker
try error
join 10 0
endtry
fail
rule error
lit 1 1069
add 0 0 1
write 0
halt
rule worker
lit 1 88
write 1
lit 1 1048576
load 2 1
ret
""", (0, b"A", b"")),
        ("worker argument paths and private redirected input", b"""lit 1 1
lit 2 100
spawn worker
join 10 0
read 10
write 10
halt
rule worker
argv 3 1 2
input 2
read 0
write 0
lit 1 87
diag 1
ret
""", (0, b"FP", b"W")),
        ("joins output across several buffer pages", b"""spawn worker
mov 10 0
lit 1 66
lit 2 5000
call repeat
join 10 10
halt
rule worker
lit 1 65
lit 2 10000
call repeat
ret
rule repeat
lit 3 1
rule next
write 1
sub 2 2 3
jz 2 done
jmp next
rule done
ret
""", (0, b"B" * 5000 + b"A" * 10000, b"")),
        ("main exits with an outstanding task", b"spawn worker\nhalt\nrule worker\nret\n",
         (2, b"", b"main exited with unjoined tasks\n")),
        ("fills and reuses the table", b"""lit 8 64
lit 9 1
lit 10 0
rule filling
spawn worker
store 10 0
add 10 10 9
lt 11 10 8
jz 11 full
jmp filling
rule full
try refused
spawn worker
endtry
fail
rule refused
lit 12 76
add 0 0 12
write 0
lit 10 0
rule collect
load 13 10
join 14 13
add 10 10 9
lt 11 10 8
jz 11 reuse
jmp collect
rule reuse
spawn worker
mov 13 0
join 14 13
halt
rule worker
ret
""", (0, b"A", b"")),
    )
    for name, assembly, expected in cases:
        encoded = run(work / "core-assembler", input=assembly)
        assert encoded.returncode == 0 and not encoded.stderr, (name, encoded)
        fixture.write_bytes(encoded.stdout)
        expect(run(compiler, "core", "link", fixture, image, *target), 0)
        old_image = run(linker, input=encoded.stdout)
        assert old_image.returncode == 0 and not old_image.stderr, (name, old_image)
        reference.write_bytes(old_image.stdout)
        reference.chmod(0o755)
        for executable in ((reference,), (*runner, image)):
            observed = subprocess.run([*executable, worker_input], input=b"P", capture_output=True, timeout=15)
            assert (observed.returncode, observed.stdout, observed.stderr) == expected, (name, observed, expected)
    print(f"{profile} {target[-1] if target else X86_TARGET}: {len(cases)} differential Core task cases PASS", flush=True)


def check_public_core(profile, work, compiler, *, target=(), runner=()):
    example = ROOT.parent / "examples/core/echo.aila"
    assembly = example.read_bytes() + b"\nhalt\n" * 513
    assembled = run(work / "core-assembler", input=assembly)
    assert assembled.returncode == 0 and not assembled.stderr, assembled
    bytecode = work / "core input.alc"
    bytecode.write_bytes(assembled.stdout)
    image = work / "core output"
    payload = bytes(range(256)) * 67
    example_input = work / "user data"
    example_input.write_bytes(payload)
    cli = (ROOT.parent / "native/aila", "core")
    # Linking and execution of serialized Core must work without the builder.
    env = {**os.environ, "AILAC": str(compiler), "AILABUILD": str(work / "absent-builder")}
    expect(run(*cli, "link", bytecode, image, *target, env=env), 0)
    expect(run(*runner, image, input=payload), 0, stdout=payload)
    assert stat.S_IMODE(image.stat().st_mode) == 0o755
    expected_image = image.read_bytes()
    expect(run(*cli, "link", "-", "-", *target, input=assembled.stdout, env=env), 0, stdout=expected_image)
    expect(run(compiler, "core", "roundtrip", "-", input=assembled.stdout), 0, stdout=assembled.stdout)
    instruction = (len(assembled.stdout) - len(HEADER)) // struct.calcsize("<IIII") - 1
    diagnostic = f"AILCORE input instruction {instruction}: truncated instruction".encode()
    inode = image.stat().st_ino
    expect(run(*cli, "link", "-", image, *target, input=assembled.stdout[:-1], env=env), 2, diagnostic)
    assert image.stat().st_ino == inode and image.read_bytes() == expected_image
    expect(run(*cli, "link", "-", "-", *target, input=assembled.stdout[:-1], env=env), 2, diagnostic)
    if not target:
        expect(run(*cli, "exec", bytecode, "-", input=payload, env=env), 0, stdout=payload)
        expect(run(*cli, "exec", "-", example_input, input=assembled.stdout, env=env), 0, stdout=payload)
        builder = work / "rebuilt-core-builder"
        expect(run(compiler, "--package", "--manifest-path", ROOT.parent / "tools/build/aila.toml", "-o", builder), 0)
        env["AILABUILD"] = str(builder)
        expect(run(*cli, "run", example, "-", input=payload, env=env), 0, stdout=payload)
    print(f"{profile}: public Core link, binary streams and atomic failure PASS", flush=True)


def check_value_runtime(profile, work, compiler, flags, catalog, *, target, runner):
    check_raw_memory_copy(profile, work, compiler, flags, target=("--target", target), runner=runner)
    check_sequential_sums(profile, work, compiler, flags, target=("--target", target), runner=runner)
    verifier = build_lowered_verifier(work, flags, compiler=compiler)
    opcodes = {row["name"]: int(row["opcode"]) for row in catalog}
    suffix = ".exe" if target.endswith("windows-msvc") else ""
    check_required_float_effects(work, verifier, opcodes, target=target, runner=runner, suffix=suffix)
    check_record_inline(work, verifier, opcodes, target=target, runner=runner)
    check_record_loop(work, verifier, opcodes, target=target, runner=runner)
    check_immediate_operands(work, verifier, opcodes, target=target, runner=runner)
    check_scalar_call_continuations(work, verifier, opcodes, target=target, runner=runner)
    check_inverted_comparisons(work, verifier, opcodes, target=target, runner=runner)
    check_conditional_updates(work, verifier, opcodes, target=target, runner=runner)
    check_register_branch_joins(work, verifier, opcodes, target=target, runner=runner)
    check_register_float_loops(work, verifier, opcodes, target=target, runner=runner, suffix=suffix)
    check_register_doubling(work, verifier, opcodes, target=target, runner=runner, suffix=suffix)
    check_register_unsigned_loops(work, verifier, opcodes, target=target, runner=runner)
    check_u32_operand_proofs(work, verifier, opcodes, target=target, runner=runner, suffix=suffix)
    check_signed_register_loops(work, verifier, opcodes, target=target, runner=runner, suffix=suffix)
    check_register_shifted_products(work, verifier, opcodes, target=target, runner=runner, suffix=suffix)
    check_fused_buffer_append(work, verifier, opcodes, target=target, runner=runner, suffix=suffix)
    check_register_call_loops(work, verifier, opcodes, target=target, runner=runner, suffix=suffix)
    check_unsigned_doubling(work, verifier, opcodes, target=target, runner=runner, suffix=suffix)
    check_reciprocal_loops(work, verifier, opcodes, target=target, runner=runner, suffix=suffix)
    check_loop_offsets(work, verifier, opcodes, target=target, runner=runner)
    check_counter_ranges(work, verifier, opcodes, target=target, runner=runner)
    check_signed_counter_guards(work, verifier, opcodes, target=target, runner=runner)
    check_full_raw_sums(work, verifier, opcodes, target=target, runner=runner)
    check_native_records(profile, work, verifier, opcodes, target=target, runner=runner)
    check_native_bytes(profile, work, verifier, opcodes, target=target, runner=runner)
    check_native_buffer(profile, work, verifier, opcodes, target=target, runner=runner)
    check_native_utf8_decode(work, verifier, opcodes, target=target, runner=runner)
    check_shared_cell_runtime(profile, work, verifier, opcodes, target=target, runner=runner)
    check_state_capture(profile, work, verifier, opcodes, target=target, runner=runner)
    check_state_commit(profile, work, verifier, opcodes, target=target, runner=runner)
    check_record_scope(profile, work, verifier, opcodes, target=target, runner=runner)
    check_owned_resource_diagnostics(profile, work, verifier, opcodes, target=target, runner=runner)
    check_native_command(profile, work, verifier, opcodes, target=target, runner=runner)
    check_argument_sources(profile, work, compiler, flags, target=("--target", target), runner=runner, typed=False)
    checks = (check_float_sources, check_record_sources, check_byte_sources, check_immutable_utf8,
              check_buffer_sources, check_sequence_sources, check_table_sources, check_ordered_table_sources, check_text_sources)
    for check_sources in checks:
        check_sources(profile, work, compiler, flags, target=("--target", target), runner=runner)


def check_native_command(profile, work, verifier, opcodes, *, target, runner):
    pipe, duplicate, nonblocking, close, clock = range(5)
    image = work / "native-command"
    sections = (
        ("main", ("lit", 7, 0), ("command_call", 1, 0, clock), ("lt", 6, 1, 7),
         ("jz", 6, "open-pipe"), "fail"),
        ("open-pipe", ("command_call", 1, 0, pipe), ("lt", 6, 1, 7),
         ("jz", 6, "unpack"), "fail"),
        ("unpack", ("lit", 7, 2**32), ("udiv", 2, 1, 7), ("urem", 3, 1, 7),
         ("command_call", 4, 2, duplicate), ("lit", 7, 3), ("lt", 6, 4, 7),
         ("jz", 6, "nonblocking"), "fail"),
        ("nonblocking", ("command_call", 1, 4, nonblocking),
         ("command_call", 2, 2, close), ("command_call", 3, 3, close),
         ("command_call", 4, 4, close), ("add", 1, 1, 2), ("add", 1, 1, 3), ("add", 1, 1, 4),
         ("jz", 1, "success"), "fail"),
        ("success", ("lit", 1, 65), ("write", 1), "halt"),
    )
    _, arguments = lower_sections(opcodes, *sections)
    expect(run(verifier, "--link", target, image, "-1", "-1", "-1", *arguments), 0)
    expect(run(*runner, image), 0, stdout=b"A")
    print(f"{profile}: native command clock, pipe and descriptor control PASS", flush=True)


def check_profile(profile, work, reference, linker, catalog):
    build = run("sh", ROOT / "bootstrap/build.sh", profile, timeout=240)
    assert build.returncode == 0, (build.args, build.stderr)
    compiler = Path(os.fsdecode(build.stdout.rstrip(b"\n")))
    expect(run(compiler, "core", "check", reference), 0)
    data = reference.read_bytes()
    expect(run(compiler, "core", "roundtrip", reference), 0, stdout=data)
    fixture = work / "invalid.alc"
    cases = (
        (b"", b"AILCORE input: invalid signature"),
        (HEADER[:3], b"AILCORE input: invalid signature"),
        (HEADER[:-1], b"AILCORE input: expected format version 1"),
        (HEADER, b"AILCORE input: empty instruction stream"),
        (b"BADCORE" + data[7:], b"AILCORE input: invalid signature"),
        (data[:7] + b"\x02" + data[8:], b"AILCORE input: expected format version 1"),
        (data[:-1], b"AILCORE input instruction 3: truncated instruction"),
        (HEADER + b"\x02", b"AILCORE input instruction 0: truncated instruction"),
        (HEADER + struct.pack("<I", 35), b"AILCORE input instruction 0: unknown or non-serialized opcode"),
        (HEADER + struct.pack("<IIII", 2, 64, 65, 0), b"AILCORE input instruction 0: invalid operands for serialized instruction"),
        (data + struct.pack("<IIII", 16, 0, 1, 0), b"AILCORE input instruction 4: invalid operands for serialized instruction"),
        (HEADER + struct.pack("<IIII", 35, 0, 0, 0), b"AILCORE input instruction 0: unknown or non-serialized opcode"),
        (HEADER + struct.pack("<IIII", 142, 0, 0, 0), b"AILCORE input instruction 0: unknown or non-serialized opcode"),
        (HEADER + struct.pack("<IIII", 143, 0, 0, 0), b"AILCORE input instruction 0: unknown or non-serialized opcode"),
        (HEADER + struct.pack("<IIII", 2**32 - 1, 0, 0, 0), b"AILCORE input instruction 0: unknown or non-serialized opcode"),
        (HEADER + struct.pack("<IIII", 11, 1, 0, 0), b"AILCORE input instruction 0: invalid operands for serialized instruction"),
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
            expect(run(compiler, "core", "check", fixture), 2, b"AILCORE input instruction 0: unknown or non-serialized opcode")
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
            expect(run(compiler, "core", "check", fixture), 2, b"AILCORE input instruction 0: invalid operands for serialized instruction")
            rejected += 1
    records = instructions * 27
    corpus = HEADER + b"".join(records)
    fixture.write_bytes(corpus)
    expect(run(compiler, "core", "roundtrip", fixture), 0, stdout=corpus)

    forward_jump = flow_fixture(catalog, ("jmp", 2048), *(["halt"] * 2048), ("lit", 63, 2**32 - 1), "halt")
    fixture.write_bytes(forward_jump)
    expect(run(compiler, "core", "roundtrip", fixture), 0, stdout=forward_jump)
    fixture.write_bytes(corpus + struct.pack("<IIII", 11, len(records) + 1, 0, 0))
    diagnostic = f"AILCORE input instruction {len(records)}: invalid operands for serialized instruction".encode()
    expect(run(compiler, "core", "roundtrip", fixture), 2, diagnostic)

    snapshot = ROOT.parent / "tech_doc/compiler-robustness/release-observations.json"
    historical = bytes.fromhex(json.loads(snapshot.read_text())["core/wire-v1"])
    fixture.write_bytes(historical)
    expect(run(compiler, "core", "roundtrip", fixture), 0, stdout=historical)
    print(f"{profile}: {serialized} wire opcodes, {rejected} operand rejections and byte-identical roundtrips PASS", flush=True)
    check_flow(profile, work, compiler, catalog)
    check_lowered(profile, work, catalog, compiler)
    check_storage(profile, work, compiler)
    check_native(profile, work, compiler, linker, catalog, historical)
    check_native_tasks(profile, work, compiler, linker)
    check_public_core(profile, work, compiler)
    check_source(profile, work, compiler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contracts", type=Path, metavar="COMPILER",
                        help="check Core flow and lowering using the installed compiler")
    parser.add_argument("--group", choices=("core", "state", "buffer", "tasks"), default="core",
                        help="select contracts to check using the installed compiler")
    options = parser.parse_args()
    if options.group != "core" and options.contracts is None:
        parser.error("--group requires --contracts")
    with (ROOT / "spec/core.tsv").open(newline="") as source:
        catalog = list(csv.DictReader(source, delimiter="\t"))
    with TemporaryDirectory(prefix="ailac-core-check-") as directory:
        fixtures = Path(directory)
        if options.contracts is not None:
            compiler = options.contracts.resolve(strict=True)
            opcodes = {row["name"]: int(row["opcode"]) for row in catalog}
            for profile in ("debug", "release"):
                work = fixtures / profile
                work.mkdir()
                (work / "seed").symlink_to(compiler)
                flags = ("--release",) if profile == "release" else ()
                if options.group == "tasks":
                    check_task_output_exhaustion(work, compiler, flags, target=(), runner=())
                    check_task_value_pressure(work, compiler, flags, target=(), runner=())
                    check_task_descriptor_pressure(work, compiler, flags, target=(), runner=())
                elif options.group in ("state", "buffer"):
                    verifier = build_lowered_verifier(work, flags)
                    if options.group == "state":
                        check_state_capture(profile, work, verifier, opcodes)
                        check_state_commit(profile, work, verifier, opcodes)
                    else:
                        check_native_bytes(profile, work, verifier, opcodes)
                        check_native_buffer(profile, work, verifier, opcodes)
                else:
                    check_flow(profile, work, compiler, catalog)
                    check_lowered(profile, work, catalog, compiler)
                    if profile == "release":
                        check_deep_call_frames(work, compiler)
            return
        reference = prepare_reference(fixtures)
        bytecode = reference_program(fixtures, reference)
        linker = reference_linker(fixtures, reference)
        for profile in ("debug", "release"):
            work = fixtures / profile
            work.mkdir()
            copy_reference_seed(work, reference)
            shutil.copy2(fixtures / "core-assembler", work / "core-assembler")
            check_profile(profile, work, bytecode, linker, catalog)


if __name__ == "__main__":
    main()
