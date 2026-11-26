#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
export AILANGC
AILANGC=$(realpath "${1:-target/native/ailangc}")

python3 - <<'PY'
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


compiler = Path(os.environ["AILANGC"])


def span(line, start, end):
    return {"start": {"line": line, "column": start}, "end": {"line": line, "column": end}}


def compile_error(source, artifact, code, expected_range, flags=()):
    previous_artifact = artifact.read_bytes()
    result = subprocess.run([compiler, *flags, "--diagnostics=json", source, "-o", artifact],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 2 and not result.stdout, result
    record, = map(json.loads, result.stderr.splitlines())
    assert (record["severity"], record["code"], record["path"], record["range"]) == (
        "error", code, str(source), expected_range), record
    assert artifact.read_bytes() == previous_artifact
    return record


with TemporaryDirectory(prefix="ailang compiler ") as temporary:
    root = Path(temporary)
    image = root / "program"
    source = root / "program.ail"
    source.write_text('if (false && fail()) { fail(); }\n'
                      'const value = (70 + 2) / 2 * 2 - 7;\n'
                      'write(value);\n')
    for flags in ([], ["--release"], ["--safe"], ["--safe", "--release"]):
        subprocess.run([compiler, *flags, source, "-o", image], check=True, timeout=30)
        assert image.read_bytes()[:4] == b"\x7fELF"
        assert subprocess.check_output([image], timeout=30) == b"A"

    source.write_text("let number = 0x;\n")
    compile_error(source, image, "AIL001", span(1, 14, 14))
    source.write_text("let answer = (2 + 3;\n")
    compile_error(source, image, "AIL002", span(1, 20, 20))
    source.write_text("id Position;\nid Distance;\nlet position = Position(1);\nposition = Distance(2);\n")
    compile_error(source, image, "TYPE001", span(4, 12, 13))
    source.write_text('import { bufferLength, freeze } from "std/bytes";\n'
                      'const buffer = Buffer.bytes(16);\n'
                      'if (read() > 0) { freeze(give buffer); }\n'
                      'bufferLength(use buffer);\n')
    record = compile_error(source, image, "OWN007", span(4, 14, 15))
    assert record["related"] == [
        {"path": str(source), "range": span(3, 26, 27), "message": "resource transferred here"}], record
    source.write_text("write(memory[0]);\n")
    compile_error(source, image, "SAFE001", span(1, 7, 8), flags=["--safe"])

print("Native code in both profiles and exact lexer, parser, type, ownership and safe diagnostics verified.")
PY
