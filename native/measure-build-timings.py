"""Measure build phases on working copies of the reference AILang packages."""

import argparse
import hashlib
import json
import platform
import shutil
import statistics
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path
from time import perf_counter


REPOSITORY = Path(__file__).resolve().parent.parent
PACKAGES = {"csv-json": "examples/csv-json", "ailangc": "compiler"}
REQUIRED = {
    "resolve-package-graph", "package-graph", "parse-units", "resolve-imports",
    "checks", "validate-dependency-plan", "read-and-hash", "artifact-cache",
}
EMISSION = {"machine-code", "link-elf", "publish"}
GENERATION = {"generator-build", "generator-run", "generator-publish"}


def stage_package(work, package):
    def copy(relative):
        src = REPOSITORY / relative
        dst = work / relative
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("target", "ailang.lock"))
        return dst

    root = copy(PACKAGES[package])
    if package == "ailangc":
        copy("tools/rule-text")
    with (root / "ailang.toml").open("a", encoding="utf-8") as file:
        file.write('\n[generate.measurement]\ntool = "src/timing-generator.ail"\noutput = "timing.ail"\n')
    main = root / "src/main.ail"
    original = main.read_text()
    main.write_text(
        'import { timingGenerated } from "generated/timing.ail";\n'
        'import { timingImported } from "./timing-import.ail";\n'
        'if (timingGenerated() < 0 || timingImported() < 0) { fail(); }\n'
        + original
    )
    return root


def write_inputs(root, imported, generated):
    (root / "src/timing-import.ail").write_text(f"export function timingImported() {{ return {imported}; }}\n")
    (root / "src/timing-generator.ail").write_text(
        f'write("export function timingGenerated() {{ return {generated}; }}\\n");\n'
    )


def build(root, output, package, timings=True):
    command = [
        REPOSITORY / "native/ailang", "build", "--release", "--diagnostics=json",
        "--manifest-path", root / "ailang.toml", "--target-dir", output,
    ]
    if timings:
        command.append("--timings")
    started = perf_counter()
    run = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=90)
    elapsed = perf_counter() - started
    if run.returncode != 0 or run.stdout:
        raise RuntimeError(f"{package} build returned {run.returncode}\n{run.stdout}{run.stderr}")
    result = [json.loads(line) for line in run.stderr.splitlines()]
    assert all(row["kind"] == "timing" and row["milliseconds"] >= 0 for row in result), result
    return output / "release" / package, elapsed, result


def verify(rows, emitted, generated):
    phases = {row["phase"] for row in rows}
    assert REQUIRED <= phases, phases
    assert ("dependencies" in phases) == emitted, phases
    assert EMISSION & phases == (EMISSION if emitted else set()), phases
    assert GENERATION & phases == (GENERATION if generated else set()), phases
    outcomes = [row["result"] for row in rows if row["phase"] == "artifact-cache"]
    generator = "miss" if generated else "hit"
    assert outcomes == [generator, generator, "miss" if emitted else "hit"], rows


def measure(root, package, repeats, evidence):
    stats = defaultdict(list)
    digests = {}
    for repeat in range(repeats):
        output = root / f"measured-{repeat}"
        write_inputs(root, 17, 18)
        binary, elapsed, rows = build(root, output, package)
        verify(rows, emitted=True, generated=True)
        baseline = binary.read_bytes()
        before = binary.stat()
        record("cold", elapsed, rows, baseline, repeat, stats, digests, evidence)
        _, elapsed, rows = build(root, output, package)
        verify(rows, emitted=False, generated=False)
        after = binary.stat()
        assert (before.st_ino, before.st_mtime_ns) == (after.st_ino, after.st_mtime_ns)
        assert baseline == binary.read_bytes()
        record("warm", elapsed, rows, baseline, repeat, stats, digests, evidence)

        for scenario, imported, generated, name, reruns in (
            ("changed-import", 19, 18, "timing-import.ail", False),
            ("changed-generator", 19, 20, "timing-generator.ail", True),
        ):
            write_inputs(root, imported, generated)
            binary, elapsed, rows = build(root, output, package)
            verify(rows, emitted=True, generated=reruns)
            assert any(row.get("result") == "miss" and row["path"].endswith("/" + name) for row in rows)
            actual = binary.read_bytes()
            assert actual != baseline
            clean, _, untimed = build(root, root / f"clean-{scenario}-{repeat}", package, timings=False)
            assert not untimed and clean.read_bytes() == actual
            record(scenario, elapsed, rows, actual, repeat, stats, digests, evidence)
    for scenario, samples in stats.items():
        digest = digests[scenario]
        print(f"{package}\trelease\t{scenario}\t{len(samples)}\t{statistics.median(samples):.3f}\t{digest}", flush=True)


def record(scenario, elapsed, rows, binary, repeat, stats, digests, evidence):
    digest = hashlib.sha256(binary).hexdigest()
    assert digests.setdefault(scenario, digest) == digest, scenario
    stats[scenario].append(elapsed)
    if evidence is not None:
        path = evidence / f"{scenario}-{repeat + 1}.jsonl"
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", choices=PACKAGES, action="append")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    print("#", platform.platform(), flush=True)
    print("package\tprofile\tscenario\tsamples\tmedian_wall_s\tsha256", flush=True)
    with tempfile.TemporaryDirectory(prefix="ailang-build-timings-") as scratch:
        for package in args.package or PACKAGES:
            root = stage_package(Path(scratch), package)
            evidence = args.evidence / package if args.evidence is not None else None
            if evidence is not None:
                evidence.mkdir(parents=True, exist_ok=True)
            measure(root, package, args.repeats, evidence)


if __name__ == "__main__":
    main()
