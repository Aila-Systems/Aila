#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
export AILAC
AILAC=$(realpath "${1:-target/native/ailac}")

python3 - <<'PY'
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


fence = re.compile(r"^```(\w+)\n(.*?)^```$", re.MULTILINE | re.DOTALL)
readme_examples = fence.findall(Path("README.md").read_text())
for locale in ("ru", "zh-CN"):
    path = Path(f"README.{locale}.md")
    assert fence.findall(path.read_text()) == readme_examples, f"README examples differ in {path}"

documents = ("tech_doc/SYNTAX.md", "stdlib/README.md", "tech_doc/IO.md", "README.md", "tech_doc/ARCHITECTURE.md")
pattern = re.compile(r"^<!-- aila-test: ([a-z-]+) -->\n```(?:js|text)\n(.*?)^```$", re.MULTILINE | re.DOTALL)
entries = [entry for path in documents for entry in pattern.findall(Path(path).read_text())]
snippets = dict(entries)
assert len(entries) == len(snippets), "duplicate documentation test name"

with TemporaryDirectory(prefix="aila docs ") as temporary:
    root = Path(temporary)

    def run(name, source, input_bytes=b""):
        path = root / f"{name}.aila"
        image = root / name
        path.write_text(source)
        subprocess.run(["native/aila", "compile", path, image], check=True, timeout=30)
        result = subprocess.run([image], cwd=root, input=input_bytes, capture_output=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr.decode(errors="replace"))
        return result

    (root / "numbers.aila").write_text("export function total() { return 42; }\n")
    (root / "message.txt").write_text("🙂\n")
    (root / "packet.bin").write_bytes(b"ABC")
    (root / "config").write_bytes(b"active")
    suffixes = {
        "nominal": '\nif (latency !== 2) { fail(); }\n',
        "enum": '\ndescribe(Answer.Yes); describe(Answer.No); describe(Answer.Maybe);\n',
        "state": '\nif (snapshot.x !== 42 || Latest.version(VehicleId(7)) !== 2) { fail(); }\n',
        "ownership": '\nif (data !== Bytes("data")) { fail(); }\n',
        "migration": '\nif (sample.tenths !== 190) { fail(); }\n',
        "std-owned-file": '\nif (count !== 3 || packet !== Bytes("ABC") || status !== 0) { fail(); }\n',
        "std-socket": '\nif (boundPort < 1) { fail(); }\n',
        "std-json": '\nif (memory[3100] !== 42 || encoded < 1) { fail(); }\n',
        "io-file": '\nif (count !== 6 || memory[256] !== 97) { fail(); }\n',
        "io-socket": '\nif (receiveOnce(-1, 200, 16) !== -9) { fail(); }\n',
    }
    expected_stdout = {
        "hello": "Привет, Aila!\n",
        "imports": "0",
        "enum": "да\nнет\nвозможно\n",
        "truth": "Требуется проверка\n",
        "record": "4",
        "trace": "7",
        "errors": "Список пуст\n",
        "threads": "Оба потока завершились\n",
        "std-read-bytes": "A",
    }
    packet_examples = {"packet-overview", "packet-architecture"}
    required = set(expected_stdout) | set(suffixes) | packet_examples | {
        "objects", "state-helper", "std-imports", "std-string", "tasks", "text-cursor"
    }
    assert required == snippets.keys(), (required - snippets.keys(), snippets.keys() - required)
    inputs = {
        "trace": run("emit-reading", 'record ReadingV1 schema "sensor.reading" version 1 { measured_at @1: i64 }\n'
                     'trace.write(ReadingV1 { measured_at: 7 });\n').stdout,
        "migration": run("emit-sample", 'record SampleV1 schema "sensor.sample" version 1 { temperature @1: i64 }\n'
                         'trace.write(SampleV1 { temperature: 19 });\n').stdout,
    }

    for name, source in entries:
        if name in packet_examples:
            path = root / f"{name}.aila"
            path.write_text(source)
            replay = subprocess.check_output(
                ["native/aila", "run", path, "examples/packet/late-packet.trace"], text=True, timeout=30
            )
            assert "program: position_stays_fresh PASSED ON TRACE (1 checked)" in replay, (name, replay)
            continue
        if name == "state-helper":
            source = snippets["state"] + "\n" + source + '''
transition replace_fix(fix: Fix)
    reads Latest[fix.vehicle]
    writes Latest[fix.vehicle].{measured_at, x}
{
    store_fix(fix);
}

replace_fix(Fix { vehicle: VehicleId(7), measured_at: MeasuredAt(12), x: 18 });
if (Latest[VehicleId(7)].x !== 18) { fail(); }
'''
        result = run(name, source + suffixes.get(name, ""), inputs.get(name, b""))
        assert result.stdout == expected_stdout.get(name, "").encode(), (name, result.stdout)
        expected_error = {"migration": b"migration sensor.sample@1->2:toTenths\n"}
        assert result.stderr == expected_error.get(name, b""), (name, result.stderr)

print(f"Compiled and ran all {len(entries)} marked documentation snippets.")
PY
