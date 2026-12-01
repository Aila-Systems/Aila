"""Compile one Core behavior corpus in both profiles on all declared targets."""

import argparse
import json
import os
import platform
import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "tech_doc/compiler-robustness/release-observations.json"
TARGETS = {
    "x86_64-unknown-linux-gnu": (62, None),
    "x86_64-pc-windows-msvc": (0x8664, "AILA_WINDOWS_RUNNER"),
    "aarch64-unknown-linux-gnu": (183, "AILA_AARCH64_RUNNER"),
    "riscv64-unknown-linux-gnu": (243, "AILA_RISCV64_RUNNER"),
    "aarch64-apple-darwin": (0x0100000C, None),
}
CASES = ("release-call-frames", "release-take-inline", "try", "ownership", "state-permissions")
REPEAT_EVENT = "robustness-repeat-event"
# The v0.1.0 cross-target run produced these ENOSYS results in both profiles.
# Keep the actual run status visible and verify that the refactor preserves it.
STATE_CASES = {"state-permissions", REPEAT_EVENT}
RELEASE_LIMITS = {
    "x86_64-pc-windows-msvc": STATE_CASES | {"ownership"},
    "aarch64-unknown-linux-gnu": STATE_CASES,
    "riscv64-unknown-linux-gnu": STATE_CASES,
}


def invoke(arguments, directory):
    try:
        result = subprocess.run(arguments, cwd=directory, capture_output=True, timeout=100)
        return result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        return -1, b"", b"execution timed out after 100 seconds"
    except OSError as error:
        return -1, b"", str(error).encode()


def image_matches_target(image, target, machine):
    data = image.read_bytes()
    if target.endswith("darwin"):
        return data[:4] == b"\xcf\xfa\xed\xfe" and int.from_bytes(data[4:8], "little") == machine
    if target.endswith("msvc"):
        if len(data) < 64 or data[:2] != b"MZ":
            return False
        header, = struct.unpack_from("<I", data, 60)
        return (data[header:header + 4] == b"PE\0\0"
                and int.from_bytes(data[header + 4:header + 6], "little") == machine)
    return data[:4] == b"\x7fELF" and int.from_bytes(data[18:20], "little") == machine


def exercise(compiler, target, profile, machine, runner_key, work, expected):
    runs = []
    macos = target.endswith("darwin")
    runner = os.environ.get(runner_key) if runner_key else None
    target_args = () if profile == "debug" else ("--release",)
    if macos:
        target_args += ("--emit-object",)
    for case in (*CASES, REPEAT_EVENT):
        source = ROOT / f"tests/native/{case}.aila"
        image = work / (f"{case}.exe" if target.endswith("msvc") else case)
        status, stdout, stderr = invoke([compiler, "--target", target, *target_args, source, "-o", image], work)
        entry = {"target": target, "profile": profile, "case": case, "build": "PASS", "run": "NOT_RUN"}
        if status != 0 or stdout or not image.is_file() or not image_matches_target(image, target, machine):
            entry.update(build="FAIL", reason=stderr.decode(errors="replace") or "invalid target image")
        elif macos:
            entry["reason"] = "object built; macOS arm64 native execution requires its own stand"
        elif not runner and (runner_key or platform.system() != "Linux" or platform.machine() != "x86_64"):
            entry["reason"] = f"configure {runner_key}" if runner_key else "x86-64 Linux host unavailable"
        else:
            command = [runner, image] if runner else [image]
            status, stdout, stderr = invoke(command, work)
            wanted = (expected[f"{profile}/{case}"]["run"]["stdout"] if case != REPEAT_EVENT
                      else "repeated event keeps the committed position\n")
            if status == 0 and not stderr and stdout == wanted.encode():
                entry.update(run="PASS", runner=runner or "native")
            else:
                entry.update(run="FAIL", reason=f"exit {status}, stdout={stdout!r}, stderr={stderr!r}")
                if (case in RELEASE_LIMITS.get(target, ()) and status == 2 and not stdout
                        and stderr == b"uncaught exception: -38\n"):
                    entry["matches_release_limit"] = True
        runs.append(entry)
    return runs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/native/ailac")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    expected = json.loads(SNAPSHOT.read_text())
    compiler = args.compiler.resolve()
    rows = []
    with TemporaryDirectory(prefix="aila-robustness-matrix-") as directory:
        root = Path(directory)
        for target, (machine, runner) in TARGETS.items():
            for profile in ("debug", "release"):
                work = root / target / profile
                work.mkdir(parents=True)
                (work / "packet.bin").write_bytes(b"007:042:120:055\n\x00")
                tests = exercise(compiler, target, profile, machine, runner, work, expected)
                rows.extend(tests)
                built = sum(row["build"] == "PASS" for row in tests)
                passed = sum(row["run"] == "PASS" for row in tests)
                skipped = sum(row["run"] == "NOT_RUN" and row["build"] == "PASS" for row in tests)
                known = sum(row.get("matches_release_limit", False) for row in tests)
                print(f"{target} {profile}: {built}/{len(tests)} built, {passed} run PASS, "
                      f"{known} known FAIL, {skipped} run NOT_RUN", flush=True)
                for row in tests:
                    if "FAIL" in (row["build"], row["run"]):
                        limit = " [matches v0.1.0]" if row.get("matches_release_limit") else ""
                        print(f"  {row['case']}: {row['reason']}{limit}", flush=True)
    if args.report:
        args.report.write_text(json.dumps(rows, indent=2) + "\n")
    return int(any(row["build"] == "FAIL" or (row["run"] == "FAIL" and not row.get("matches_release_limit"))
                   for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
