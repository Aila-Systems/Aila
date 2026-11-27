"""Record the strict telemetry build and replay matrix for an extracted Linux SDK."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

repository = Path(__file__).resolve().parent.parent
host = "x86_64-unknown-linux-gnu"
aarch64 = "aarch64-unknown-linux-gnu"


def verify_archive(archive):
    checksum = archive.with_name(archive.name + ".sha256").read_text().split()[0]
    with archive.open("rb") as contents:
        actual = hashlib.file_digest(contents, "sha256").hexdigest()
    if actual != checksum:
        raise ValueError("SDK archive checksum differs")
    return actual


def invoke(arguments, root, stdin=b""):
    return subprocess.run(arguments, cwd=root, input=stdin, capture_output=True, timeout=90)


def fixture(root):
    compiled = invoke(["sdk/ailang", "compile", "telemetry/fixture.ail", "fixture"], root)
    compiled.check_returncode()
    recorded = invoke(["./fixture"], root)
    recorded.check_returncode()
    return recorded.stdout


def matrix_rows(info, checksum, runner):
    return [
        {
            "host": host,
            "target": target,
            "profile": profile,
            "sdk_version": info["sdk-version"],
            "sdk_sha256": checksum,
            "compiler_sha256": info["compiler-sha256"],
            "runner": "native" if target == host else str(runner) if runner else None,
            "build": "NOT_RUN",
            "run": "NOT_RUN",
            "tests_passed": 0,
            "reason": "configuration not reached",
        }
        for profile in ("debug", "release")
        for target in (host, aarch64)
    ]


def run_configuration(root, row, trace):
    target, profile = row["target"], row["profile"]
    command = [
        "sdk/ailang", "build", "--manifest-path", "telemetry/ailang.toml",
        "--target-dir", "build", "--target", target, "--verify-generator-inputs",
    ]
    if profile == "release":
        command.append("--release")
    row["build_argv"] = command
    try:
        built = invoke(command, root)
    except (OSError, subprocess.TimeoutExpired) as error:
        row.update(build="FAIL", reason=str(error))
        return False
    if built.returncode:
        row.update(build="FAIL", reason=built.stderr.decode(errors="replace").strip())
        return False

    image = f"build/{target}/{profile}/telemetry-normalizer"
    architecture = "x86_64" if target == host else "aarch64"
    machine = b"\x3e\0" if target == host else b"\xb7\0"
    with (root / image).open("rb") as executable:
        header = executable.read(20)
    if header[:4] != b"\x7fELF" or header[18:20] != machine:
        row.update(build="FAIL", reason="ELF architecture mismatch")
        return False
    row["build"] = "BUILT"

    runner = row["runner"]
    if runner is None or (runner != "native" and (not Path(runner).is_file() or not os.access(runner, os.X_OK))):
        row.update(run="BLOCKED", reason="runner unavailable")
        return True

    command = ["./" + image] if runner == "native" else [runner, image]
    row["run_argv"] = command
    platform = f"platform linux/{architecture}".encode()
    for payload, expected_code, expected_stdout, expected_diagnostics in (
        (trace, 0, b"230 1\n", [platform, b"migration sensor.reading@1->2:toTenths", b"directive spelling: #[endif]"]),
        (trace[:-1], 2, b"", [platform, b"uncaught exception: -2001"]),
    ):
        try:
            executed = invoke(command, root, payload)
        except (OSError, subprocess.TimeoutExpired) as error:
            row.update(run="FAIL", reason=str(error))
            return False
        observed = (executed.returncode, executed.stdout, executed.stderr.splitlines())
        if observed != (expected_code, expected_stdout, expected_diagnostics):
            row.update(run="FAIL", reason=f"unexpected replay result: {observed!r}")
            return False
        row["tests_passed"] += 1
    row.update(run="PASS", reason=None)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--runner", type=Path)
    args = parser.parse_args()
    runner = args.runner.resolve() if args.runner else None
    checksum = verify_archive(args.archive)
    with TemporaryDirectory(prefix="ailang-sdk-matrix-") as directory:
        root = Path(directory)
        with tarfile.open(args.archive) as archive:
            archive.extractall(root / "sdk", filter="data")
        info = dict(line.split("\t", 1) for line in (root / "sdk/build-info.tsv").read_text().splitlines())
        shutil.copytree(repository / "examples/telemetry-normalizer", root / "telemetry",
                        ignore=shutil.ignore_patterns("target", "ailang.lock"))
        rows = matrix_rows(info, checksum, runner)
        try:
            trace = fixture(root)
            for row in rows:
                if not run_configuration(root, row, trace):
                    break
        finally:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n")
    for row in rows:
        print(row["target"], row["profile"], row["build"], row["run"], row["tests_passed"])
    return 0 if all(row["run"] == "PASS" for row in rows) else 2


if __name__ == "__main__":
    raise SystemExit(main())
