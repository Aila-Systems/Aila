"""Verify target execution through package run, test and AILTR comparison."""

import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

cli = Path(__file__).resolve().with_name("ailang")
target = "aarch64-unknown-linux-gnu"
runner = os.environ.get("AILANG_AARCH64_RUNNER")


def invoke(*args, stdin=b"", status=0):
    result = subprocess.run([cli, *args], input=stdin, capture_output=True, timeout=45)
    assert result.returncode == status, (args, result)
    return result


with TemporaryDirectory(prefix="ailang runner данные ") as directory:
    root = Path(directory)
    member = root / "member"
    (member / "src").mkdir(parents=True)
    (member / "tests").mkdir()
    manifest = member / "ailang.toml"
    workspace = root / "ailang.toml"
    workspace.write_text('[workspace]\nmembers = ["member"]\n')
    manifest.write_text('[package]\nname = "assembly"\nversion = "0.1.0"\nmode = "raw"\n')
    (member / "src/main.ail").write_text("""\
const size = argument(1, 100);
if (size < 0) { fail(); }
let index = 0;
while (index < size) { write(memory[100 + index]); index = index + 1; }
""")
    (member / "tests/suite.ail").write_text("""\
function check(expected: Truth3, actual: Truth3) {
    if (actual !== expected) { fail(); }
}
function unavailable() -> Truth3 { throw -79; }
check(Truth3.Maybe, not Truth3.Maybe);
check(Truth3.No, Truth3.No and unavailable());
check(Truth3.Yes, Truth3.Yes or unavailable());
try {
    check(Truth3.No, Truth3.Maybe and unavailable());
    fail();
} catch (reason) {
    if (reason !== -79) { fail(); }
}
if (-7 % 3 !== -1 || -7 / 3 !== -2) { fail(); }
""")
    flags = ("--manifest-path", manifest, "--target", target, "--release")
    blocked = invoke("test", *flags, "--json", status=2)
    built, result, summary, missing = map(json.loads, blocked.stderr.splitlines())
    assert (built["type"], built["status"], built["runner"]) == ("test_build", "built", "native")
    assert (result["type"], result["status"], result["phase"], result["runner"]) == ("test", "blocked", "run", None)
    assert all(record["target"] == target and record["profile"] == "release" for record in (built, result, summary))
    assert summary["passed"] == 0 and summary["blocked"] == 1
    assert missing["code"] == "TARGET004"

    missing = invoke("run", *flags, "--", "unused", status=2)
    assert not missing.stdout and b"TARGET004" in missing.stderr
    image = member / "target" / target / "release/assembly"
    assert image.read_bytes()[18:20] == b"\xb7\0"

    trace = root / "reading.ailtr"
    source = root / "reading.ail"
    writer = root / "write.ail"
    record = 'record Reading schema "sensor.reading" version 1 { degrees @1: i64 }\n'
    writer.write_text(record + "trace.write(Reading { degrees: 23 });\n")
    source.write_text(record + "const reading = trace.read(Reading); write(42 + reading.degrees);\n")
    trace.write_bytes(invoke("run", writer).stdout)
    unavailable = invoke("compare", source, source, trace, "--target", target, status=2)
    assert b"TARGET004" in unavailable.stderr

    if runner:
        # The builder forwards one literal executable path. Use a symlink with
        # Unicode and spaces to exercise parameter framing across the workspace.
        configured = root / "arm runner данные"
        configured.symlink_to(Path(runner).resolve(strict=True))
        execution = ("--target", target, "--runner", configured)
        ran = invoke("run", "-p", "assembly", "--manifest-path", workspace, *execution, "--", "argument with spaces")
        assert ran.stdout == b"argument with spaces", ran
        tested = invoke("test", "--workspace", "--manifest-path", workspace, *execution, "--json", "--release")
        built, result, summary = map(json.loads, tested.stderr.splitlines())
        assert built["status"] == "built" and built["runner"] == "native"
        assert result["status"] == "passed" and result["runner"] == str(configured)
        assert summary["passed"] == 1 and summary["blocked"] == 0
        replay = invoke("run", source, trace, *execution)
        assert replay.stdout == b"A", replay
        compared = invoke("compare", source, source, trace, *execution, "--release")
        assert compared.stdout == b"No behavioral difference observed on this trace.\n", compared
        print("Target run, test and comparison executed under AArch64 emulation.")
    else:
        print("Foreign test built and reported a blocked run. Emulator execution was not configured.")
