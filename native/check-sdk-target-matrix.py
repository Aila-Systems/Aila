"""Record the strict telemetry build and replay matrix for an extracted Linux SDK."""

import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

repository = Path(__file__).resolve().parent.parent
host = "x86_64-unknown-linux-gnu"
aarch64 = "aarch64-unknown-linux-gnu"
windows = "x86_64-pc-windows-msvc"
riscv64 = "riscv64-unknown-linux-gnu"
macos = "aarch64-apple-darwin"
platforms = {
    host: (b"linux/x86_64", 62),
    aarch64: (b"linux/aarch64", 183),
    windows: (b"windows/x86_64", 0x8664),
    riscv64: (b"linux/riscv64", 243),
    macos: (b"macos/aarch64", 0x0100000C),
}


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


def matrix_rows(info, checksum, runners):
    return [
        {
            "host": host,
            "target": target,
            "profile": profile,
            "sdk_version": info["sdk-version"],
            "sdk_sha256": checksum,
            "compiler_sha256": info["compiler-sha256"],
            "runner": str(runner) if runner else None,
            "build": "NOT_RUN",
            "run": "NOT_RUN",
            "tests_passed": 0,
            "reason": "configuration not reached",
        }
        for profile in ("debug", "release")
        for target, runner in runners.items()
    ]


def matches_target(image, target):
    _, machine = platforms[target]
    try:
        with image.open("rb") as executable:
            header = executable.read(64)
            if target == windows:
                if header[:2] != b"MZ" or len(header) < 64:
                    return False
                executable.seek(struct.unpack_from("<I", header, 60)[0])
                return executable.read(6) == b"PE\0\0" + struct.pack("<H", machine)
            if target == macos:
                return len(header) >= 16 and struct.unpack_from("<4I", header) == (0xFEEDFACF, machine, 0, 2)
            return header[:7] == b"\x7fELF\x02\x01\x01" and header[18:20] == struct.pack("<H", machine)
    except OSError:
        return False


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
    if target == windows:
        image += ".exe"
    if not matches_target(root / image, target):
        row.update(build="FAIL", reason="executable format or architecture mismatch")
        return False
    row["build"] = "BUILT"

    runner = row["runner"]
    if runner is None or (runner != "native" and (not Path(runner).is_file() or not os.access(runner, os.X_OK))):
        row.update(run="BLOCKED", reason="runner unavailable")
        return True

    command = ["./" + image] if runner == "native" else [runner, image]
    row["run_argv"] = command
    platform = b"platform " + platforms[target][0]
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


def export_macos_artifacts(destination, root, rows, trace):
    builds = [row for row in rows if row["target"] == macos and row["build"] == "BUILT"]
    if len(builds) != 2:
        return

    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temporary:
        replay = Path(temporary) / "replay"
        replay.mkdir()
        fixture_path = replay / "legacy.ailtr"
        fixture_path.write_bytes(trace)
        hashed = [fixture_path]
        for row in builds:
            relative = Path(row["profile"]) / "telemetry-normalizer"
            output = replay / relative
            output.parent.mkdir()
            shutil.copy2(root / "build" / macos / relative, output)
            hashed.append(output)
        info = replay / "build-info.json"
        info.write_text(json.dumps(builds, indent=2) + "\n")
        hashed.append(info)
        (replay / "SHA256SUMS").write_text("".join(
            f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(replay).as_posix()}\n"
            for path in hashed
        ))
        replay.replace(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--runner", type=Path, help="Linux AArch64 runner")
    parser.add_argument("--windows-runner", type=Path, help="include Windows x86-64 with this runner")
    parser.add_argument("--riscv64-runner", type=Path, help="include Linux RISC-V 64 with this runner")
    parser.add_argument("--macos", action="store_true", help="include macOS AArch64 using the configured toolchain")
    parser.add_argument("--macos-runner", type=Path, help="include macOS AArch64 with this runner")
    parser.add_argument("--macos-artifacts", type=Path, help="export the strict macOS builds and replay input")
    args = parser.parse_args()
    artifacts = args.macos_artifacts
    if artifacts:
        artifacts = artifacts.resolve()
        if artifacts.exists() and (not artifacts.is_dir() or any(artifacts.iterdir())):
            parser.error("--macos-artifacts requires an empty or new directory")
    runners = {host: "native", aarch64: args.runner.resolve() if args.runner else None}
    if args.windows_runner:
        runners[windows] = args.windows_runner.resolve()
    if args.riscv64_runner:
        runners[riscv64] = args.riscv64_runner.resolve()
    if args.macos or args.macos_runner or artifacts:
        runners[macos] = args.macos_runner.resolve() if args.macos_runner else None
    checksum = verify_archive(args.archive)
    with TemporaryDirectory(prefix="ailang-sdk-matrix-") as directory:
        root = Path(directory)
        with tarfile.open(args.archive) as archive:
            archive.extractall(root / "sdk", filter="data")
        info = dict(line.split("\t", 1) for line in (root / "sdk/build-info.tsv").read_text().splitlines())
        shutil.copytree(repository / "examples/telemetry-normalizer", root / "telemetry",
                        ignore=shutil.ignore_patterns("target", "ailang.lock"))
        rows = matrix_rows(info, checksum, runners)
        try:
            trace = fixture(root)
            for row in rows:
                if not run_configuration(root, row, trace):
                    break
            if artifacts:
                export_macos_artifacts(artifacts, root, rows, trace)
        finally:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n")
    for row in rows:
        print(row["target"], row["profile"], row["build"], row["run"], row["tests_passed"])
    return 0 if all(row["run"] == "PASS" for row in rows) else 2


if __name__ == "__main__":
    raise SystemExit(main())
