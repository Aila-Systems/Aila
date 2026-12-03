"""Build Linux RV64 executables and compare their behavior under QEMU."""

import argparse
import csv
import stat
import struct
from pathlib import Path
from tempfile import TemporaryDirectory

from check_core import (
    ROOT, check_command_sources, check_directory_sources, check_file_sources, check_raw_arenas,
    check_borrowed_slice_sources, check_compact_calls, check_inheritance_sources, check_signed_power_division,
    check_raw_files, check_raw_process, check_socket_sources, check_source_tasks, check_state_snapshots, check_state_transitions, check_replay_reports, check_property_capture, check_trace_inputs, check_trace_migrations, check_trace_outputs,
    check_stream_paths, check_value_runtime, expect, flow_fixture, run,
)
from native_scalar_cases import SCALAR_CASES
from native_sdk import check_builder, check_self_host
from reference import copy_reference_seed


RISCV = "riscv64-unknown-linux-gnu"


def check_elf(image):
    data = image.read_bytes()
    assert data[:7] == b"\x7fELF\x02\x01\x01", image
    assert struct.unpack_from("<HH", data, 16) == (2, 243), image
    assert struct.unpack_from("<I", data, 48) == (4,), image
    for offset, permissions in ((64, 5), (120, 6)):
        kind, flags, position, address, _, _, _, alignment = struct.unpack_from("<IIQQQQQQ", data, offset)
        assert (kind, flags, alignment) == (1, permissions, 4096), image
        assert position % alignment == address % alignment == 0, image
    assert stat.S_IMODE(image.stat().st_mode) == 0o755, image
    return data


def check_wire(work, compiler, runner, catalog):
    fixture = work / "riscv.alc"
    binary = work / "wire"
    fixture.write_bytes(flow_fixture(catalog,
        ("lit", 63, 65), ("apply", 5), ("write", 63), ("write", 0), "halt",
        ("lit", 63, 70), ("lit", 0, 66), "ret"))
    expect(run(compiler, "core", "link", fixture, binary, "--target", RISCV), 0)
    previous = check_elf(binary)
    expect(run(compiler, "core", "link", fixture, "-", "--target", RISCV), 0, stdout=previous)
    expect(run(runner, binary), 0, stdout=b"AB")
    fixture.write_bytes(flow_fixture(catalog, ("spawn", 2), "halt"))
    expect(run(compiler, "core", "link", fixture, binary, "--target", RISCV), 2,
           b"AILCORE input instruction 0: invalid operands for serialized instruction")
    assert check_elf(binary) == previous
    fixture.write_bytes(flow_fixture(catalog, ("spawn", 4), ("join", 0, 0), ("write", 0), "halt",
                                     ("lit", 0, 65), "ret"))
    expect(run(compiler, "core", "link", fixture, binary, "--target", RISCV), 0)
    expect(run(runner, binary), 0, stdout=b"A")


def check(compiler, runner, profile, *, self_host=False):
    flags = ("--release",) if profile == "release" else ()
    target = ("--target", RISCV)
    with TemporaryDirectory(prefix="ailac-riscv64-") as directory:
        work = Path(directory)
        seed = copy_reference_seed(work)
        source = work / "scalar.aila"
        binary = work / "riscv"
        reference = work / "reference"
        for name, body, args, data, status, stdout, stderr in SCALAR_CASES:
            source.write_text(body)
            expect(run(compiler, source, "-o", binary, *target, *flags), 0)
            check_elf(binary)
            expect(run(seed, *flags, source, "-o", reference), 0)
            for command in ((runner, binary), (reference,)):
                outcome = run(*command, *args, input=data)
                assert (outcome.returncode, outcome.stdout, outcome.stderr) == (status, stdout, stderr), (name, outcome)

        if profile == "release":
            check_compact_calls(work, compiler, target=("--target", RISCV), runner=(runner,))
            check_signed_power_division(work, compiler, target=("--target", RISCV), runner=(runner,))

        payload = "abc" * 2500
        source.write_text(f'if (read() === 1) {{ write("{payload}"); }} write("end");')
        expect(run(compiler, "source", "compile", source, binary, *target), 0)
        assert len(check_elf(binary)) > 65536
        expect(run(runner, binary, input=b"\0"), 0, stdout=b"end")
        expect(run(runner, binary, input=b"\1"), 0, stdout=payload.encode() + b"end")
        with (ROOT / "spec/core.tsv").open(newline="") as spec:
            catalog = list(csv.DictReader(spec, delimiter="\t"))
        check_wire(work, compiler, runner, catalog)
        check_source_tasks(profile, work, compiler, flags, target=target, runner=(runner,))
        check_state_snapshots(profile, work, compiler, flags, target=target, runner=(runner,))
        check_state_transitions(profile, work, compiler, flags, target=target, runner=(runner,))
        check_inheritance_sources(profile, work, compiler, flags, target=target, runner=(runner,))
        check_borrowed_slice_sources(profile, work, compiler, flags, target=target, runner=(runner,))
        check_trace_outputs(profile, work, compiler, flags, target=target, runner=(runner,))
        check_trace_inputs(profile, work, compiler, flags, target=target, runner=(runner,))
        check_trace_migrations(profile, work, compiler, flags, target=target, runner=(runner,))
        check_replay_reports(profile, work, compiler, flags, target=target, runner=(runner,))
        check_property_capture(profile, work, compiler, flags, target=target, runner=(runner,))
        check_value_runtime(profile, work, compiler, flags, catalog, target=RISCV, runner=(runner,))
        checks = (check_raw_files, check_raw_process, check_raw_arenas, check_file_sources,
                  check_directory_sources, check_socket_sources, check_command_sources)
        for check_sources in checks:
            check_sources(profile, work, compiler, flags, target=target, runner=(runner,))
        check_stream_paths(profile, work, compiler, flags, target=target, runner=(runner,),
                           reference_retains_output=True)
        check_builder(profile, work, compiler, runner, flags, ROOT.parent / "tools/build/aila.toml", RISCV, check_elf)
        print(f"{profile}: RISC-V ELF, scalar sources, values, I/O and AILCORE publication PASS", flush=True)
        if self_host:
            check_self_host(profile, work, compiler, runner, flags, RISCV, check_elf)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("runner", type=Path)
    parser.add_argument("--profile", choices=("debug", "release"), default="debug")
    parser.add_argument("--self-host", action="store_true", help="also verify three matching RISC-V compiler images")
    args = parser.parse_args()
    check(args.compiler.resolve(), args.runner.resolve(), args.profile, self_host=args.self_host)
