"""Verify the SDK and compiler generations on a native target under a runner."""

import hashlib
import json
import os
import subprocess
from pathlib import Path
from shlex import quote

from check_core import ROOT, check_source_json, expect, run


X86 = "x86_64-unknown-linux-gnu"


def check_builder(profile, work, compiler, runner, flags, manifest, triple, check_elf):
    builder = work / "native-aila-build"
    expect(run(compiler, "--package", "--manifest-path", manifest, "--target", triple, "-o", builder, *flags), 0)
    check_elf(builder)
    invoke = (runner, builder, compiler)
    expect(run(*invoke, "new", "native-builder-app", cwd=work), 0)
    project = work / "native-builder-app"
    plan = run(*invoke, "plan", "--target", triple, *flags, cwd=project)
    assert plan.returncode == 0 and not plan.stderr, plan
    metadata = json.loads(plan.stdout)
    assert metadata["profile"] == profile and metadata["target"] == triple, metadata
    assert [step["kind"] for step in metadata["steps"]] == ["compile", "publish"], metadata
    assert not (project / "target").exists()
    checked = run(*invoke, "check", "--target", triple, *flags, cwd=project)
    assert checked.returncode == 0, checked
    result = run(*invoke, "run", "--target", triple, "--runner", runner, *flags, cwd=project)
    assert result.returncode == 0 and result.stdout == b"Hello, Aila!\n", result
    check_elf(project / "target" / triple / profile / "native-builder-app")
    tests = project / "tests"
    tests.mkdir()
    (tests / "smoke.aila").write_text('record Number { value: i64 }\n'
                                     'if ((Number { value: 42 }).value !== 42) { fail(); }\n')
    tested = run(*invoke, "test", "--target", triple, "--runner", runner, *flags, cwd=project)
    expect(tested, 0, b"PASS smoke.aila")
    assert tested.stderr.splitlines()[-1] == b"1 passed, 0 failed", tested
    print(f"{profile}: {triple}-built aila-build creates, plans, checks, runs and tests a package PASS", flush=True)
    check_workspace(profile, work, compiler, runner, flags, builder, triple, check_elf)


def check_workspace(profile, work, compiler, runner, flags, builder, triple, check_elf):
    # Keep recursive builder launches inside QEMU when the host lacks binfmt registration.
    launcher = work / "native-builder-launcher"
    launcher.write_text(f'#!/bin/sh\nexec {quote(str(runner))} -0 "$0" {quote(str(builder))} "$@"\n')
    launcher.chmod(0o755)
    workspace = work / "native-workspace"
    members = {"alpha": 65, "beta": 66}
    for name, value in members.items():
        package = workspace / name
        (package / "src").mkdir(parents=True)
        (package / "aila.toml").write_text(f'[package]\nname = "{name}"\nversion = "1.0.0"\nmode = "safe"\n')
        (package / "src/main.aila").write_text(f"write({value});\n")
    (workspace / "aila.toml").write_text('[workspace]\nmembers = ["alpha", "beta"]\ntarget-dir = "output"\n')
    target = ("--workspace", "--target", triple, *flags)
    plan = run(launcher, compiler, "plan", *target, cwd=workspace)
    assert plan.returncode == 0 and not plan.stderr, plan
    plans = [json.loads(line) for line in plan.stdout.splitlines()]
    assert [Path(item["manifest"]).parent.name for item in plans] == list(members), plans
    assert all(item["target"] == triple and item["profile"] == profile for item in plans), plans
    output = workspace / "output"
    assert not output.exists()
    result = run(launcher, compiler, "build", *target, "--jobs", "2", cwd=workspace)
    assert result.returncode == 0 and not result.stdout, result
    for name, value in members.items():
        image = output / name / triple / profile / name
        check_elf(image)
        expect(run(runner, image), 0, stdout=bytes([value]))
    print(f"{profile}: {triple}-built aila-build plans and builds a workspace with two jobs PASS", flush=True)


def compile_package(prefix, source, output, target, flags, work):
    # A PE program launched through Wine receives the argument strings
    # unchanged. Relative paths work on both sides of the host boundary.
    result = subprocess.run(
        [*prefix, "--package", "--manifest-path", os.path.relpath(source, work),
         "--target", target, "-o", os.path.relpath(output, work), *flags],
        cwd=work, capture_output=True, timeout=600,
    )
    expect(result, 0)


def check_self_host(profile, work, compiler, runner, flags, triple, check_image, *, executable_suffix=""):
    manifest = ROOT / "aila.toml"
    initial = work / f"cross-ailac{executable_suffix}"
    rebuilt = work / f"rebuilt-ailac{executable_suffix}"
    repeated = work / f"repeated-ailac{executable_suffix}"

    compile_package((compiler,), manifest, initial, triple, flags, work)
    image = check_image(initial)
    compile_package((runner, initial), manifest, rebuilt, triple, flags, work)
    assert image == check_image(rebuilt), f"{triple} first self-hosted image differs from the cross image"
    compile_package((runner, rebuilt), manifest, repeated, triple, flags, work)
    assert image == check_image(repeated), f"{triple} second self-hosted image differs from the cross image"
    check_source_json(work, (runner, repeated))

    project = work / "self-host app эхо"
    (project / "src").mkdir(parents=True)
    package = project / "aila.toml"
    package.write_text('[package]\nname = "native-self-host-app"\nversion = "1"\nmode = "safe"\n')
    (project / "src" / "message.aila").write_text(
        'export function message() -> Bytes { return Bytes("self-hosted эхо"); }\n', encoding="utf-8")
    (project / "src" / "main.aila").write_text(
        'import { message } from "./message.aila";\n'
        'import { utf8ErrorOffset } from "std/string";\n'
        'if (utf8ErrorOffset(message()) !== -1 || message() !== Bytes("self-hosted эхо")) { fail(); }\n'
        'write(65);\n',
        encoding="utf-8",
    )
    for target, prefix in ((triple, (runner,)), (X86, ())):
        suffix = executable_suffix if target == triple else ""
        output = work / f"self-host-app-{target}{suffix}"
        compile_package((runner, repeated), package, output, target, flags, work)
        if target == triple:
            check_image(output)
        expect(run(*prefix, output), 0, stdout=b"A")
    checksum = hashlib.sha256(image).hexdigest()
    print(f"{profile}: {triple} cross and self-hosted stages match ({len(image)} bytes, SHA-256 {checksum})", flush=True)
    print(f"{profile}: {triple} compiler builds an independent SDK package for its own target and x86-64 PASS", flush=True)
    return repeated
