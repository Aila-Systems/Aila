"""Reproduce the v0.1.0 compiler contract with released inputs and wire formats."""

import argparse
import difflib
import gzip
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
RELEASE = "0692d4a955bac5c5a4632a3d00e3b37e4e2393b0"
EXPECTED = ROOT / "tech_doc/compiler-robustness/release-observations.json"
FIXTURES = ROOT / "native/fixtures/release-inputs.tar.gz"
NATIVE_CASES = (
    "unsigned", "signed-widths", "floats", "ownership", "release-call-frames",
    "release-take-inline", "try", "state-permissions",
)
PACKET_FILES = ("position.aila", "position-regression.aila", "late-packet.trace")
FIXTURE_PATHS = (
    *(f"tests/native/{name}.aila" for name in NATIVE_CASES),
    *(f"examples/packet/{name}" for name in PACKET_FILES),
)
EXIT_OK = 0
SOURCE_RANGE_END_COLUMNS = {
    "diagnostic/ownership": 21,  # use owner
    "diagnostic/safe": 7,       # memory
    "diagnostic/syntax": 29,    # unexpected semicolon
    "diagnostic/type": 22,      # literal 17
}


def command(arguments, *, cwd=ROOT, env=None, data=None):
    return subprocess.run(arguments, cwd=cwd, env=env, input=data, capture_output=True, timeout=180)


def require(result):
    if result.returncode != EXIT_OK:
        raise RuntimeError(result.stderr.decode(errors="replace"))
    return result.stdout


def archive_release(paths=()):
    git_root = Path(os.fsdecode(require(command(["git", "rev-parse", "--show-toplevel"])).strip()))
    return require(command(["git", "archive", RELEASE, *paths], cwd=git_root))


def unpack_inputs(path, record_release):
    path.mkdir()
    if record_release:
        archive = archive_release()
        require(command(["tar", "-x", "-C", path], data=archive))
    else:
        require(command(["tar", "-xzf", FIXTURES, "-C", path]))
    for fixture in FIXTURE_PATHS:
        if not (path / fixture).is_file():
            raise RuntimeError(f"release corpus is missing {fixture} from {RELEASE}")


def normalize(data, paths):
    text = data.decode("utf-8", errors="backslashreplace")
    for path, replacement in paths:
        text = text.replace(str(path), replacement)
    return text


def collect(repository, compiler, release, work, reference_core=None):
    cli = repository / "native/aila"
    env = {**os.environ, "AILAC": str(compiler), "LC_ALL": "C"}
    for override in ("AILABUILD", "AILAFMT", "AILA_SDK", "AILA_STDLIB"):
        env.pop(override, None)
    if compiler.parent.joinpath("aila-build").is_file():
        env["AILABUILD"] = str(compiler.parent / "aila-build")
    else:
        builder = work / "aila-build"
        require(command([compiler, repository / "tools/build/src/main.aila", "-o", builder]))
        env["AILABUILD"] = str(builder)
    paths = [(work, "<case>"), (release, "<release>"), (repository, "<repository>")]
    results = {}

    def record(*args, json_stderr=False, json_stdout=False, cwd=work, data=None):
        output = command(args, cwd=cwd, env=env, data=data)
        stdout = normalize(output.stdout, paths)
        stderr = normalize(output.stderr, paths)
        return {
            "exit": output.returncode,
            "stdout": json.loads(stdout) if json_stdout and stdout else stdout,
            "stderr": [json.loads(line) for line in stderr.splitlines()] if json_stderr else stderr,
        }

    def source(name, text):
        path = work / f"{name}.aila"
        path.write_text(text)
        return path

    source("arithmetic", "export function gain(value: i64) -> i64 { return value + 21; }\n")
    imports = source("use-units", 'import { gain } from "./arithmetic.aila";\nwrite(gain(21));\n')
    safe = source("safe", 'import { byteLength } from "std/bytes";\nwrite(byteLength(Bytes("seal")) + 48);\n')
    (work / "packet.bin").write_bytes(b"007:042:120:055\n\x00")
    cases = {
        "units": imports,
        "safe": safe,
        **{name: release / f"tests/native/{name}.aila" for name in NATIVE_CASES},
    }
    for profile in ("debug", "release"):
        for name, path in cases.items():
            output = work / name
            flags = ["--release"] if profile == "release" else []
            if name == "safe":
                flags.append("--safe")
            compiled = record(compiler, *flags, path, "-o", output)
            results[f"{profile}/{name}"] = {"compile": compiled}
            if compiled["exit"] == EXIT_OK:
                results[f"{profile}/{name}"]["run"] = record(output)

    invalid = {
        "safe": ("memory[42];\n", ["--safe"]),
        "type": ("const flag: bool = 17;\n", []),
        "ownership": (
            "import { appendByte, freeze } from \"std/bytes\";\n"
            "const owner = Buffer.bytes(1);\nfreeze(give owner);\nappendByte(use owner, 42);\n",
            [],
        ),
        "syntax": ("function broken() { return +; }\n", []),
    }
    for name, (text, flags) in invalid.items():
        path = source(f"invalid-{name}", text)
        results[f"diagnostic/{name}"] = record(
            compiler, "--check", "--diagnostics=json", *flags, path, json_stderr=True,
        )

    core = source(
        "call-frames",
        "lit 1 65\ncall update\nwrite 1\napply framed\nwrite 1\nwrite 0\nhalt\n"
        "rule update\nlit 1 66\nret\nrule framed\nlit 1 68\nlit 0 67\nret\n",
    )
    encoded = work / "call.alc"
    results["core/assemble"] = record(cli, "core", "compile", core, encoded)
    if encoded.is_file():
        results["core/wire-v1"] = encoded.read_bytes().hex()
    original = work / "released.alc"
    if reference_core:
        original.write_bytes(bytes.fromhex(reference_core))
    else:
        original.write_bytes(encoded.read_bytes())
    results["core/replay-v1"] = record(cli, "core", "exec", original)
    truncated = work / "truncated.alc"
    truncated.write_bytes(b"AILCORE\x01\x02")
    protected = work / "existing-image"
    protected.write_bytes(b"previous image")
    results["core/invalid-wire"] = record(cli, "core", "link", truncated, protected)
    results["core/previous-image"] = protected.read_bytes().decode("ascii")

    packet = release / "examples/packet"
    baseline, regression, trace = (packet / name for name in PACKET_FILES)
    results["trace/replay"] = record(cli, "run", baseline, trace)
    results["trace/equal"] = record(cli, "compare", "--json", baseline, baseline, trace, json_stdout=True)
    results["trace/divergent"] = record(cli, "compare", "--json", baseline, regression, trace, json_stdout=True)
    return results


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/native/ailac")
    records = parser.add_mutually_exclusive_group()
    records.add_argument("--record-release", action="store_true")
    records.add_argument("--record-fixtures", action="store_true")
    args = parser.parse_args()
    if args.record_fixtures:
        with gzip.GzipFile(fileobj=sys.stdout.buffer, mode="wb", mtime=0) as stream:
            stream.write(archive_release(FIXTURE_PATHS))
        return
    expected = None if args.record_release else json.loads(EXPECTED.read_text())
    with TemporaryDirectory(prefix="aila-robustness-") as directory:
        root = Path(directory)
        release = root / "release"
        unpack_inputs(release, args.record_release)
        work = root / "cases"
        work.mkdir()
        if args.record_release:
            bin_dir = root / "bin"
            bin_dir.mkdir()
            compiler = bin_dir / "ailac"
            shutil.copy2(release / "bootstrap/seed/ailac-linux-x86_64", compiler)
            (bin_dir / "stdlib").symlink_to(release / "stdlib")
            repository = release
        else:
            compiler = args.compiler.resolve()
            repository = ROOT
        actual = collect(repository, compiler, release, work, expected and expected["core/wire-v1"])
    if args.record_release:
        print(json_text(actual), end="")
        return
    wire_case = "core/invalid-wire"
    wire_diagnostic = "AILCORE input instruction 0: truncated instruction\n"
    if actual[wire_case] == {**expected[wire_case], "stderr": wire_diagnostic + expected[wire_case]["stderr"]}:
        print("PASS added context for truncated AILCORE input with the same exit and artifact behavior")
        actual[wire_case] = expected[wire_case]
    for case, column in SOURCE_RANGE_END_COLUMNS.items():
        message, = expected[case]["stderr"]
        span = message["range"]
        end = {**span["end"], "column": column}
        expanded_message = {**message, "range": {**span, "end": end}}
        if actual[case] == {**expected[case], "stderr": [expanded_message]}:
            print(f"PASS {case} preserves the release diagnostic and covers the full source span")
            actual[case] = expected[case]
    if actual != expected:
        print("".join(difflib.unified_diff(
            json_text(expected).splitlines(keepends=True),
            json_text(actual).splitlines(keepends=True),
            fromfile="v0.1.0", tofile="candidate",
        )), end="")
        raise SystemExit(1)
    print(f"PASS compatibility with v0.1.0 ({len(actual)} observations)")


if __name__ == "__main__":
    main()
