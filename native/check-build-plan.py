"""Check the package plan against an actual native generator build."""

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


CLI = Path(__file__).resolve().with_name("ailang")
HOST = "x86_64-unknown-linux-gnu"
AARCH64 = "aarch64-unknown-linux-gnu"
UNAVAILABLE = "aarch64-apple-darwin"


def invoke(*args, status=0):
    result = subprocess.run([CLI, *args], capture_output=True, text=True, timeout=45)
    assert result.returncode == status, (args, result)
    return result


with tempfile.TemporaryDirectory(prefix="ailang-plan-данные-") as directory:
    root = Path(directory)
    workspace = root / "ailang.toml"
    workspace.write_text('[workspace]\nmembers = ["app", "helper"]\n')
    helper = root / "helper"
    (helper / "src").mkdir(parents=True)
    (helper / "ailang.toml").write_text('[package]\nname = "helper"\nversion = "0.1.0"\n')
    (helper / "src/lib.ail").write_text('export function marker() { return 1; }\n')
    package = root / "app"
    source = package / "src"
    source.mkdir(parents=True)
    manifest = package / "ailang.toml"
    manifest.write_text(
        '[package]\nname = "plan-example"\nversion = "0.1.0"\n'
        '[dependencies]\nhelper = { path = "../helper" }\n'
        '[generate.sensor]\ntool = "src/generate.ail"\ninputs = ["sensor.reading"]\n'
        'output = "reading.ail"\ntarget-input = true\n'
    )
    (package / "sensor.reading").write_text("23\n")
    (source / "generate.ail").write_text(
        'import { equalBytes } from "std/text";\n'
        'if (argument(1, 1000) < 1) { fail(); }\n'
        'const flag = copyBytes(9000, "--target");\n'
        'const host = copyBytes(9100, "x86_64-unknown-linux-gnu");\n'
        'const arm = copyBytes(9200, "aarch64-unknown-linux-gnu");\n'
        'if (argument(2, 6000) !== flag || !equalBytes(6000, 9000, flag)) { fail(); }\n'
        'const size = argument(3, 7000);\n'
        'const isHost = size === host && equalBytes(7000, 9100, host);\n'
        'const isArm = size === arm && equalBytes(7000, 9200, arm);\n'
        'if (!isHost && !isArm) { fail(); }\n'
        'inputFrom(1000);\n'
        'write("export function degrees() { return ");\n'
        'write(read());\n'
        'const units = read();\n'
        'if (!isHost) { write(units + 1); } else { write(units); }\n'
        'write("; }\\n");\n'
    )
    (source / "main.ail").write_text(
        'import { degrees } from "generated/reading.ail";\n'
        'import { writeI64 } from "std/io";\n'
        'writeI64(10000, degrees() * 10); write("\\n");\n'
    )
    target_dir = root / "results"
    common = ("--manifest-path", str(manifest), "--target-dir", str(target_dir))
    paths = {}

    for target in (HOST, AARCH64):
        result = invoke("plan", *common, "--target", target)
        assert not result.stderr and len(result.stdout.splitlines()) == 1, result
        data = json.loads(result.stdout)
        assert data["version"] == 1 and data["profile"] == "debug", data
        assert data["manifest"] == str(manifest) and data["lock"] == str(package / "ailang.lock"), data
        assert (data["host"], data["target"]) == (HOST, target), data
        graph = data["package_graph"]
        assert graph["roots"] == [1] and [p["name"] for p in graph["packages"]] == ["plan-example", "helper"], graph
        assert [edge["alias"] for edge in graph["dependencies"]] == ["helper"], graph
        steps = data["steps"]
        assert [step["kind"] for step in steps] == ["generator-build", "generator-run", "compile", "publish"]
        assert all(step["host"] == HOST and step["tool"] for step in steps), steps
        assert [step["target"] for step in steps] == [HOST, HOST, target, target], steps
        assert [step["needs"] for step in steps] == [[], [1], [2], [3]], steps
        assert steps[0]["inputs"] == [str(manifest), str(source / "generate.ail")]
        assert steps[1]["inputs"] == [*steps[0]["outputs"], str(package / "sensor.reading")]
        assert steps[1]["argv"] == [str(package / "sensor.reading"), "--target", target]
        assert steps[1]["outputs"][0].endswith("/reading.ail")
        assert steps[2]["inputs"] == [str(manifest), str(source / "main.ail")]
        paths[target] = Path(steps[3]["outputs"][0])
        assert paths[target] == target_dir / target / "debug/plan-example"

    assert paths[HOST] != paths[AARCH64]
    assert not target_dir.exists() and not (package / "ailang.lock").exists()
    selected = invoke("plan", "-p", "plan-example", "--manifest-path", str(workspace), "--target", AARCH64)
    assert json.loads(selected.stdout)["target"] == AARCH64
    whole = invoke("plan", "--workspace", "--manifest-path", str(workspace))
    plans = [json.loads(line) for line in whole.stdout.splitlines()]
    assert [plan["manifest"] for plan in plans] == [str(manifest), str(helper / "ailang.toml")], plans
    assert [step["kind"] for step in plans[1]["steps"]] == ["check-library"], plans
    assert not (root / "target").exists() and not (root / "ailang.lock").exists()

    unknown = invoke("plan", *common, "--target", "unknown-target", "--diagnostics=json", status=2)
    assert not unknown.stdout and json.loads(unknown.stderr)["code"] == "TARGET001", unknown
    blocked = invoke("build", *common, "--target", UNAVAILABLE, "--diagnostics=json", status=2)
    assert not blocked.stdout and json.loads(blocked.stderr)["code"] == "TARGET002", blocked
    assert not target_dir.exists()

    invoke("build", *common, "--target", HOST)
    assert paths[HOST].is_file() and not paths[AARCH64].exists()
    native_image = paths[HOST].read_bytes()
    invoke("build", *common, "--target", AARCH64)
    assert paths[AARCH64].read_bytes()[18:20] == b"\xb7\x00"
    assert paths[HOST].read_bytes() == native_image
    native_inode = paths[HOST].stat().st_ino
    for generated in (target_dir / HOST / "generated").glob("build-*"):
        shutil.rmtree(generated)
    invoke("build", *common, "--target", HOST)
    assert paths[HOST].stat().st_ino == native_inode
    ran = subprocess.run([paths[HOST]], capture_output=True, text=True, check=True)
    assert ran.stdout == "230\n" and not ran.stderr, ran
    runner = os.environ.get("AILANG_AARCH64_RUNNER")
    if runner:
        emulated = subprocess.run([runner, paths[AARCH64]], capture_output=True, text=True, check=True, timeout=45)
        assert emulated.stdout == "240\n" and not emulated.stderr, emulated
    implicit = invoke("run", "--manifest-path", str(manifest))
    assert implicit.stdout == ran.stdout
    print("The host generator and both ELF targets follow the plan and keep separate outputs.")
