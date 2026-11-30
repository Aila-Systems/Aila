"""Exercise parallel workspace publication, ordered errors and cancellation."""

import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

cli = Path(__file__).resolve().with_name("aila")
host = "x86_64-unknown-linux-gnu"
arm = "aarch64-unknown-linux-gnu"


with TemporaryDirectory(prefix="aila jobs данные ") as directory:
    root = Path(directory)
    manifest = root / "aila.toml"
    manifest.write_text('[workspace]\nmembers = ["first", "second"]\ntarget-dir = "build output"\n')
    for name, text in (("first", 'import { code } from "generated/code.aila"; write(code());'),
                       ("second", 'write("B");')):
        package = root / name
        (package / "src").mkdir(parents=True)
        package_manifest = f'[package]\nname = "{name}"\nversion = "0.1.0"\nmode = "raw"\n'
        if name == "first":
            package_manifest += '[generate.code]\ntool = "src/generate.aila"\noutput = "code.aila"\n'
        (package / "aila.toml").write_text(package_manifest)
        (package / "src/main.aila").write_text(text + "\n")
    generator = root / "first/src/generate.aila"
    normal = """\
import { fileAppend, fileClose } from "std/fs";
import { fileWriteAll } from "std/io";
copyBytes(128, "generator-runs\\0");
const runLog = fileAppend(128);
if (runLog < 0 || fileWriteAll(runLog, 256, copyBytes(256, "x")) < 0 || fileClose(runLog) < 0) { fail(); }
write("export function code() { return 65; }\\n");
"""
    generator.write_text(normal)
    output = root / "build output"
    common = ("--workspace", "--manifest-path", manifest)

    def invoke(*argv, status=0):
        result = subprocess.run([cli, argv[0], *common, *argv[1:]], capture_output=True, timeout=60)
        assert result.returncode == status, (argv, result)
        return result

    def image(package, target=host, profile="debug"):
        return output / package / target / profile / package

    invoke("build", "--jobs", "1", "--target", host)
    serial = [image(name).read_bytes() for name in ("first", "second")]
    runs = root / "first/generator-runs"
    assert runs.read_bytes() == b"x"
    shutil.rmtree(output)
    processes = [
        subprocess.Popen([cli, "build", *common, "--jobs", "4", "--target", target],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for target in (host, arm)
    ]
    for process in processes:
        stdout, stderr = process.communicate(timeout=60)
        assert process.returncode == 0, (stdout, stderr)
    assert [image(name).read_bytes() for name in ("first", "second")] == serial
    assert runs.read_bytes() == b"xx", "Each cold build shares one generated source across both targets"
    for name, byte in (("first", b"A"), ("second", b"B")):
        assert subprocess.check_output([image(name)], timeout=10) == byte
        assert image(name, arm).read_bytes()[18:20] == b"\xb7\0"

    generator.write_text("""\
import { fileAppend as markerAppend, fileClose as markerClose } from "std/fs";
import { monotonicMillis } from "std/time";
copyBytes(128, "generator-started\\0");
const fd = markerAppend(128);
if (fd < 0 || markerClose(fd) < 0) { fail(); }
const started = monotonicMillis();
while (monotonicMillis() - started < 30000) {}
""" + normal)
    interrupted = subprocess.Popen(
        [cli, "build", *common, "--jobs", "4", "--target", host, "--release"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
    )
    try:
        marker = root / "first/generator-started"
        other_image = image("second", host, "release")
        deadline = time.monotonic() + 20
        while not (marker.exists() and other_image.exists()):
            assert interrupted.poll() is None and time.monotonic() < deadline
            time.sleep(0.02)
        assert not image("first", host, "release").exists()
    finally:
        if interrupted.poll() is None:
            os.killpg(interrupted.pid, signal.SIGTERM)
        interrupted.communicate(timeout=15)
    assert interrupted.returncode == -signal.SIGTERM
    assert [image(name).read_bytes() for name in ("first", "second")] == serial
    generator.write_text(normal)
    invoke("build", "--jobs", "4", "--target", host, "--release")
    for name, byte in (("first", b"A"), ("second", b"B")):
        assert subprocess.check_output([image(name, host, "release")], timeout=10) == byte

    for name in ("first", "second"):
        (root / name / "src/main.aila").write_text("const missing = ;\n")
    invalid = invoke("check", "--jobs", "4", "--diagnostics=json", status=2)
    issues = [json.loads(line) for line in invalid.stderr.splitlines()]
    assert [Path(issue["path"]).parent.parent.name for issue in issues if issue["path"]] == ["first", "second"]
    assert not list(output.rglob(".aila-job-*"))
    assert b"CLI001" in invoke("build", "--diagnostics=json", "--jobs", "0", status=2).stderr

print("Concurrent workspaces preserve target outputs and ordered diagnostics and recover after cancellation.")

with TemporaryDirectory(prefix="aila generator jobs данные ") as directory:
    root = Path(directory)
    source = root / "src"
    source.mkdir()
    manifest = root / "aila.toml"
    manifest.write_text("""\
[package]
name = "generators"
version = "0.1.0"
mode = "raw"

[generate.alpha]
tool = "src/alpha.aila"
output = "alpha.aila"

[generate.beta]
tool = "src/beta.aila"
output = "beta.aila"
""")
    (source / "main.aila").write_text("""\
import { alpha } from "generated/alpha.aila";
import { beta } from "generated/beta.aila";
write(alpha());
write(beta());
""")
    names = ("alpha", "beta")
    common = ("--manifest-path", manifest, "--verify-generator-inputs")

    def write_generators(wait=False):
        for name, value in zip(names, (65, 66)):
            program = f'writeError("{name}\\n");\nwrite("export function {name}() {{ return {value}; }}\\n");\n'
            if wait:
                program = f'''\
import {{ fileAppend, fileClose }} from "std/fs";
import {{ monotonicMillis }} from "std/time";
copyBytes(128, "{name}-started\\0");
const fd = fileAppend(128);
if (fd < 0 || fileClose(fd) < 0) {{ fail(); }}
const started = monotonicMillis();
while (monotonicMillis() - started < 30000) {{}}
''' + program
            (source / f"{name}.aila").write_text(program)

    def build(output, jobs):
        return [cli, "build", *common, "--target-dir", output, "--jobs", str(jobs)]

    write_generators()
    outputs = (root / "serial", root / "parallel")
    for output, jobs in zip(outputs, (1, 4)):
        result = subprocess.run(build(output, jobs), capture_output=True, timeout=60)
        messages = [line for line in result.stderr.splitlines() if not line.startswith(b"rebuild: ")]
        assert result.returncode == 0 and messages == [b"alpha", b"beta"], result
    serial, parallel = [output / "debug/generators" for output in outputs]
    expected = serial.read_bytes()
    assert parallel.read_bytes() == expected
    assert subprocess.check_output([parallel], timeout=10) == b"AB"
    assert not list(outputs[1].rglob(".generator-job"))

    write_generators(wait=True)
    interrupted = subprocess.Popen(
        build(outputs[1], 4), start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 20
        while not all((root / f"{name}-started").exists() for name in names):
            assert interrupted.poll() is None and time.monotonic() < deadline
            time.sleep(0.02)
    finally:
        if interrupted.poll() is None:
            os.killpg(interrupted.pid, signal.SIGTERM)
        interrupted.communicate(timeout=15)
    assert interrupted.returncode == -signal.SIGTERM
    assert parallel.read_bytes() == expected
    write_generators()
    result = subprocess.run(build(outputs[1], 4), capture_output=True, timeout=60)
    assert result.returncode == 0 and parallel.read_bytes() == expected, result

print("Independent generators overlap, retain ordered diagnostics, and survive cancellation.")
