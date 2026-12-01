"""Exercise AArch64 Linux executables and the Aila build tool under QEMU."""

import argparse
import csv
import hashlib
import json
import os
import shutil
import struct
import subprocess
from shlex import quote
from pathlib import Path
from tempfile import TemporaryDirectory

from check_core import (
    ROOT, check_command_sources, check_directory_sources, check_file_sources, check_raw_arenas,
    check_raw_files, check_raw_process, check_socket_sources, check_stream_paths, check_value_runtime,
    expect, flow_fixture, run,
)
from native_scalar_cases import SCALAR_CASES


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


def check_arm_builder(profile, work, compiler, runner, flags, manifest):
    builder = work / "arm-aila-build"
    expect(run(compiler, "--package", "--manifest-path", manifest, "--target", ARM, "-o", builder, *flags), 0)
    check_elf(builder)
    invoke = (runner, builder, compiler)
    expect(run(*invoke, "new", "arm-builder-app", cwd=work), 0)
    project = work / "arm-builder-app"
    plan = run(*invoke, "plan", "--target", ARM, *flags, cwd=project)
    assert plan.returncode == 0 and not plan.stderr, plan
    metadata = json.loads(plan.stdout)
    assert metadata["profile"] == profile and metadata["target"] == ARM, metadata
    assert [step["kind"] for step in metadata["steps"]] == ["compile", "publish"], metadata
    assert not (project / "target").exists()
    checked = run(*invoke, "check", "--target", ARM, *flags, cwd=project)
    assert checked.returncode == 0, checked
    result = run(*invoke, "run", "--target", ARM, "--runner", runner, *flags, cwd=project)
    assert result.returncode == 0 and result.stdout == b"Hello, Aila!\n", result
    check_elf(project / "target" / ARM / profile / "arm-builder-app")
    tests = project / "tests"
    tests.mkdir()
    (tests / "smoke.aila").write_text('record Number { value: i64 }\n'
                                     'if ((Number { value: 42 }).value !== 42) { fail(); }\n')
    tested = run(*invoke, "test", "--target", ARM, "--runner", runner, *flags, cwd=project)
    expect(tested, 0, b"PASS smoke.aila")
    assert tested.stderr.splitlines()[-1] == b"1 passed, 0 failed", tested
    print(f"{profile}: AArch64-built aila-build creates, plans, checks, runs and tests a package PASS", flush=True)
    check_arm_workspace(profile, work, compiler, runner, flags, builder)


def check_arm_workspace(profile, work, compiler, runner, flags, builder):
    # Keep recursive builder launches inside QEMU when the host lacks binfmt registration.
    launcher = work / "arm-builder-launcher"
    launcher.write_text(f'#!/bin/sh\nexec {quote(str(runner))} -0 "$0" {quote(str(builder))} "$@"\n')
    launcher.chmod(0o755)
    workspace = work / "arm-workspace"
    members = {"alpha": 65, "beta": 66}
    for name, value in members.items():
        package = workspace / name
        (package / "src").mkdir(parents=True)
        (package / "aila.toml").write_text(f'[package]\nname = "{name}"\nversion = "1.0.0"\nmode = "safe"\n')
        (package / "src/main.aila").write_text(f"write({value});\n")
    (workspace / "aila.toml").write_text('[workspace]\nmembers = ["alpha", "beta"]\ntarget-dir = "output"\n')
    target = ("--workspace", "--target", ARM, *flags)
    plan = run(launcher, compiler, "plan", *target, cwd=workspace)
    assert plan.returncode == 0 and not plan.stderr, plan
    plans = [json.loads(line) for line in plan.stdout.splitlines()]
    assert [Path(item["manifest"]).parent.name for item in plans] == list(members), plans
    assert all(item["target"] == ARM and item["profile"] == profile for item in plans), plans
    output = workspace / "output"
    assert not output.exists()
    result = run(launcher, compiler, "build", *target, "--jobs", "2", cwd=workspace)
    assert result.returncode == 0 and not result.stdout, result
    for name, value in members.items():
        image = output / name / ARM / profile / name
        check_elf(image)
        expect(run(runner, image), 0, stdout=bytes([value]))
    print(f"{profile}: AArch64-built aila-build plans and builds a workspace with two jobs PASS", flush=True)


def check_arm_self_host(profile, work, compiler, runner, flags):
    manifest = ROOT / "aila.toml"
    initial = work / "cross-ailac"
    rebuilt = work / "rebuilt-ailac"
    repeated = work / "repeated-ailac"

    def compile_package(prefix, source, output, target):
        result = subprocess.run(
            [*prefix, "--package", "--manifest-path", source, "--target", target, "-o", output, *flags],
            cwd=ROOT, capture_output=True, timeout=240,
        )
        expect(result, 0)

    compile_package((compiler,), manifest, initial, ARM)
    compile_package((runner, initial), manifest, rebuilt, ARM)
    compile_package((runner, rebuilt), manifest, repeated, ARM)
    image = check_elf(initial)
    assert image == check_elf(rebuilt) == check_elf(repeated), "AArch64 self-hosted compiler images differ"

    project = work / "self-host-app"
    (project / "src").mkdir(parents=True)
    package = project / "aila.toml"
    package.write_text('[package]\nname = "arm-self-host-app"\nversion = "1"\nmode = "safe"\n')
    (project / "src" / "message.aila").write_text('export function message() -> Bytes { return Bytes("self-hosted"); }\n')
    (project / "src" / "main.aila").write_text(
        'import { message } from "./message.aila";\n'
        'import { utf8ErrorOffset } from "std/string";\n'
        'if (utf8ErrorOffset(message()) !== -1) { fail(); }\n'
        'write(65);\n'
    )
    for target, prefix in ((ARM, (runner,)), (X86, ())):
        output = work / ("self-host-app-" + target)
        compile_package((runner, repeated), package, output, target)
        if target == ARM:
            check_elf(output)
        expect(run(*prefix, output), 0, stdout=b"A")
    checksum = hashlib.sha256(image).hexdigest()
    print(f"{profile}: AArch64 cross and self-hosted stages match ({len(image)} bytes, SHA-256 {checksum})", flush=True)
    print(f"{profile}: AArch64 compiler builds and runs an independent SDK package for both Linux targets PASS", flush=True)


def check(compiler, runner, profile, *, self_host=False):
    with TemporaryDirectory(prefix="ailac-aarch64-") as directory:
        work = Path(directory)
        seed = work / "seed"
        shutil.copy2(ROOT.parent / "bootstrap/seed/ailac-linux-x86_64", seed)
        (work / "stdlib").symlink_to(ROOT.parent / "stdlib")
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
        bytecode.write_bytes(flow_fixture(catalog, ("spawn", 1), "halt"))
        expect(run(compiler, "core", "link", bytecode, arm, "--target", ARM), 2,
               b"AILCORE instruction 0: opcode unavailable in the Linux AArch64 backend")
        assert arm.read_bytes() == previous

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
        check_arm_builder(profile, work, compiler, runner, flags, builder_manifest)
        print(f"{profile}: AArch64 ELF, relocations, Core/source/package execution and atomic rejection PASS")
        if self_host:
            check_arm_self_host(profile, work, compiler, runner, flags)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("runner", type=Path)
    parser.add_argument("--profile", choices=("debug", "release"), default="debug")
    parser.add_argument("--self-host", action="store_true", help="also verify three matching AArch64 compiler images")
    args = parser.parse_args()
    check(args.compiler.resolve(), args.runner.resolve(), args.profile, self_host=args.self_host)
