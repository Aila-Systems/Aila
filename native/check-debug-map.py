"""Verify the Linux x86-64 source map against real execution under GDB."""
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent.parent
COMPILER = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "target" / "native" / "ailangc"


def run(*argv):
    completed = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert completed.returncode == 0, completed
    return completed.stdout


with TemporaryDirectory(prefix="ailang отладка ") as directory:
    work = Path(directory)
    src = work / "src"
    src.mkdir()
    manifest = work / "ailang.toml"
    manifest.write_text('[package]\nname = "debug-fixture"\nversion = "0.1.0"\n')
    main = src / "main.ail"
    source = src / "imported.ail"
    main.write_text('import { double } from "./imported.ail";\nconst result = double(21);\nwrite(result);\n')
    source.write_text(
        "export function double(input: i64) -> i64 {\n"
        "    const copied: i64 = input;\n"
        "    const result: i64 = copied * 2;\n"
        "    return result;\n"
        "}\n"
    )
    image = work / "image"
    sidecar = work / "program.json"
    run(COMPILER, "--package", "--manifest-path", manifest, "--debug-map", sidecar, "-o", image)
    debug = json.loads(sidecar.read_text())
    assert debug["schemaVersion"] == 1 and debug["target"] == "x86_64-unknown-linux-gnu"
    assert run(image) == "*"
    points = {(item["file"], item["line"]): item for item in debug["points"]}
    before = points[str(source), 3]
    after = points[str(source), 4]
    assert before["function"] == "double" and after["function"] == "double"
    assert [item["name"] for item in before["locals"]] == ["input", "copied"]
    assert [item["name"] for item in after["locals"]] == ["input", "copied", "result"]

    def read_local(point, index):
        return f"p *(long long*)($r12 + {point['locals'][index]['slot'] * 8})"

    output = run("gdb", "-nx", "-batch", "-iex", "set debuginfod enabled off",
                 "-ex", "set startup-with-shell off",
                 "-ex", f"break *{before['address']:#x}", "-ex", "run",
                 "-ex", read_local(before, 1),
                 "-ex", "p/x *(long long*)($rbp - 8)",
                 "-ex", f"tbreak *{after['address']:#x}", "-ex", "continue",
                 "-ex", read_local(after, 2), "-ex", "continue", image)
    assert "$1 = 21" in output and "$3 = 42" in output and "exited normally" in output, output
    assert f'$2 = {debug["calls"][0]["address"]:#x}' in output, output

print("Linux x86-64 debug map, imported breakpoint, native frame and live values verified")
