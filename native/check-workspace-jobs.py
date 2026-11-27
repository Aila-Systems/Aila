"""Exercise parallel workspace publication, ordered errors and cancellation."""

import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

cli = Path(__file__).resolve().with_name("ailang")
host = "x86_64-unknown-linux-gnu"
arm = "aarch64-unknown-linux-gnu"


with TemporaryDirectory(prefix="ailang jobs данные ") as directory:
    root = Path(directory)
    manifest = root / "ailang.toml"
    manifest.write_text('[workspace]\nmembers = ["first", "second"]\ntarget-dir = "build output"\n')
    for name, text in (("first", 'import { code } from "generated/code.ail"; write(code());'),
                       ("second", 'write("B");')):
        package = root / name
        (package / "src").mkdir(parents=True)
        package_manifest = f'[package]\nname = "{name}"\nversion = "0.1.0"\nmode = "raw"\n'
        if name == "first":
            package_manifest += '[generate.code]\ntool = "src/generate.ail"\noutput = "code.ail"\n'
        (package / "ailang.toml").write_text(package_manifest)
        (package / "src/main.ail").write_text(text + "\n")
    generator = root / "first/src/generate.ail"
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
        (root / name / "src/main.ail").write_text("const missing = ;\n")
    invalid = invoke("check", "--jobs", "4", "--diagnostics=json", status=2)
    issues = [json.loads(line) for line in invalid.stderr.splitlines()]
    assert [Path(issue["path"]).parent.parent.name for issue in issues if issue["path"]] == ["first", "second"]
    assert not list(output.rglob(".ailang-job-*"))
    assert b"CLI001" in invoke("build", "--diagnostics=json", "--jobs", "0", status=2).stderr

print("Concurrent workspaces preserve target outputs and ordered diagnostics and recover after cancellation.")
