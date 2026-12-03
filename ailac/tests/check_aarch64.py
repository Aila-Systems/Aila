"""Exercise AArch64 Linux executables and the Aila build tool under QEMU."""

import argparse
import csv
import os
import struct
from pathlib import Path
from tempfile import TemporaryDirectory

from check_core import (
    ROOT, check_command_sources, check_directory_sources, check_file_sources, check_raw_arenas,
    check_borrowed_slice_sources, check_compact_calls, check_inheritance_sources, check_signed_power_division,
    check_raw_files, check_raw_process, check_socket_sources, check_source_tasks, check_state_snapshots, check_state_transitions, check_replay_reports, check_property_capture, check_stream_paths, check_trace_inputs, check_trace_migrations, check_trace_outputs, check_value_runtime,
    expect, flow_fixture, run,
)
from native_scalar_cases import SCALAR_CASES
from native_sdk import check_builder, check_self_host
from reference import copy_reference_seed


ARM = "aarch64-unknown-linux-gnu"
X86 = "x86_64-unknown-linux-gnu"


def check_elf(image):
    data = image.read_bytes()
    assert data[:7] == b"\x7fELF\x02\x01\x01", image
    assert struct.unpack_from("<HH", data, 16) == (2, 183), image
    for offset, permissions in ((64, 5), (120, 6)):
        kind, flags, position, address, _, _, _, alignment = struct.unpack_from("<IIQQQQQQ", data, offset)
        assert (kind, flags, alignment) == (1, permissions, 65536)
        assert position % alignment == address % alignment == 0
    assert image.stat().st_mode & 0o777 == 0o755, image
    return data


def check(compiler, runner, profile, *, self_host=False):
    with TemporaryDirectory(prefix="ailac-aarch64-") as directory:
        work = Path(directory)
        seed = copy_reference_seed(work)
        flags = ("--release",) if profile == "release" else ()
        source = work / "script.aila"
        reference = work / "reference"
        arm = work / "arm"
        host = work / "host"
        for name, body, args, data, status, stdout, stderr in SCALAR_CASES:
            source.write_text(body)
            expect(run(compiler, "source", "compile", source, arm, "--target", ARM), 0)
            expect(run(compiler, source, "-o", host, "--target", X86, *flags), 0)
            reference_command = (runner, reference)
            if name == "atomic cells":
                # The reference AArch64 emitter rejects atomic Core opcodes.
                unavailable = run(seed, source, "-o", reference, "--target", ARM, *flags)
                assert unavailable.returncode == 2 and b"TARGET006" in unavailable.stderr, unavailable
                expect(run(seed, source, "-o", reference, "--target", X86, *flags), 0)
                reference_command = (reference,)
            else:
                expect(run(seed, source, "-o", reference, "--target", ARM, *flags), 0)
            check_elf(arm)
            for command in ((runner, arm), (host,), reference_command):
                outcome = run(*command, *args, input=data)
                assert (outcome.returncode, outcome.stdout, outcome.stderr) == (status, stdout, stderr), (name, outcome)

        if profile == "release":
            check_compact_calls(work, compiler, target=("--target", ARM), runner=(runner,))
            check_signed_power_division(work, compiler, target=("--target", ARM), runner=(runner,))

        payload = "abc" * 2500
        source.write_text(f'if (read() === 1) {{ write("{payload}"); }} write("end");')
        expect(run(compiler, source, "-o", arm, "--target", ARM, *flags), 0)
        assert len(check_elf(arm)) > 65536
        expect(run(runner, arm, input=b"\0"), 0, stdout=b"end")
        expect(run(runner, arm, input=b"\1"), 0, stdout=payload.encode() + b"end")

        with (ROOT / "spec/core.tsv").open(newline="") as spec:
            catalog = list(csv.DictReader(spec, delimiter="\t"))
        bytecode = work / "program.alc"
        bytecode.write_bytes(flow_fixture(catalog,
            ("lit", 63, 65), ("apply", 5), ("write", 63), ("write", 0), "halt",
            ("lit", 63, 70), ("lit", 0, 66), "ret"))
        expect(run(compiler, "core", "link", bytecode, arm, "--target", ARM), 0)
        previous = check_elf(arm)
        expect(run(compiler, "core", "link", bytecode, "-", "--target", ARM), 0, stdout=previous)
        expect(run(runner, arm), 0, stdout=b"AB")
        expect(run(compiler, "core", "link", bytecode, arm, "--target", "aarch64-apple-darwin"), 2,
               b"TARGET002 compiler backend is unavailable for target 'aarch64-apple-darwin'")
        bytecode.write_bytes(flow_fixture(catalog, ("spawn", 2), "halt"))
        expect(run(compiler, "core", "link", bytecode, arm, "--target", ARM), 2,
               b"AILCORE input instruction 0: invalid operands for serialized instruction")
        assert arm.read_bytes() == previous
        bytecode.write_bytes(flow_fixture(catalog, ("spawn", 4), ("join", 0, 0), ("write", 0), "halt",
                                          ("lit", 0, 65), "ret"))
        expect(run(compiler, "core", "link", bytecode, arm, "--target", ARM), 0)
        expect(run(runner, arm), 0, stdout=b"A")
        check_source_tasks(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_state_snapshots(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_state_transitions(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_inheritance_sources(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_borrowed_slice_sources(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_trace_outputs(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_trace_inputs(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_trace_migrations(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_replay_reports(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_property_capture(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))

        builder = work / "aila-build"
        builder_manifest = ROOT.parent / "tools/build/aila.toml"
        expect(run(compiler, "--package", "--manifest-path", builder_manifest, "-o", builder, *flags), 0)
        package = work / "package"
        units = package / "src"
        units.mkdir(parents=True)
        (package / "aila.toml").write_text('[package]\nname = "arm-scalar"\nversion = "1"\nmode = "safe"\n')
        (units / "main.aila").write_text('write("arm package");\n')
        environment = {**os.environ, "AILAC": str(compiler), "AILABUILD": str(builder)}
        cli = ROOT.parent / "native/aila"
        native = run(cli, "run", "--target", ARM, "--runner", runner, *flags, env=environment, cwd=package)
        assert native.returncode == 0 and native.stdout == b"arm package", native
        image = package / "target" / ARM / profile / "arm-scalar"
        check_elf(image)
        check_raw_files(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_raw_process(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_raw_arenas(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_stream_paths(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,),
                           reference_retains_output=True)
        check_value_runtime(profile, work, compiler, flags, catalog, target=ARM, runner=(runner,))
        check_file_sources(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_directory_sources(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_socket_sources(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_command_sources(profile, work, compiler, flags, target=("--target", ARM), runner=(runner,))
        check_builder(profile, work, compiler, runner, flags, builder_manifest, ARM, check_elf)
        print(f"{profile}: AArch64 ELF, relocations, Core/source/package execution and atomic rejection PASS")
        if self_host:
            check_self_host(profile, work, compiler, runner, flags, ARM, check_elf)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("runner", type=Path)
    parser.add_argument("--profile", choices=("debug", "release"), default="debug")
    parser.add_argument("--self-host", action="store_true", help="also verify three matching AArch64 compiler images")
    args = parser.parse_args()
    check(args.compiler.resolve(), args.runner.resolve(), args.profile, self_host=args.self_host)
