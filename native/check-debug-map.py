"""Verify the Linux x86-64 source map against real execution under GDB."""
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent.parent
COMPILER = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "target" / "native" / "ailac"


def run(*argv):
    completed = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert completed.returncode == 0, completed
    return completed.stdout


with TemporaryDirectory(prefix="aila отладка ") as directory:
    work = Path(directory)
    src = work / "src"
    src.mkdir()
    manifest = work / "aila.toml"
    manifest.write_text('[package]\nname = "debug-fixture"\nversion = "0.1.0"\n')
    main = src / "main.aila"
    source = src / "imported.aila"
    main.write_text('import { double } from "./imported.aila";\nconst result = double(21);\nwrite(result);\n')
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
    assert debug["frameLayout"] == "core-slots"
    assert run(image) == "*"
    points = {(item["file"], item["line"]): item for item in debug["points"]}
    before = points[str(source), 3]
    after = points[str(source), 4]
    assert before["function"] == "double" and after["function"] == "double"
    assert [item["name"] for item in before["locals"]] == ["input", "copied"]
    assert [item["name"] for item in after["locals"]] == ["input", "copied", "result"]

    def read_local(point, index):
        return f"p *(long long*)($r15 + {point['locals'][index]['slot'] * 8})"

    output = run("gdb", "-nx", "-batch", "-iex", "set debuginfod enabled off",
                 "-ex", "set startup-with-shell off",
                 "-ex", f"break *{before['address']:#x}", "-ex", "run",
                 "-ex", read_local(before, 1),
                 "-ex", f"p/x *(long long*)($rsp + {before['returnOffset']})",
                 "-ex", f"tbreak *{after['address']:#x}", "-ex", "continue",
                 "-ex", read_local(after, 2), "-ex", "continue", image)
    assert "$1 = 21" in output and "$3 = 42" in output and "exited normally" in output, output
    assert f'$2 = {debug["calls"][0]["address"]:#x}' in output, output

    main.write_text('import { outer } from "./imported.aila";\nconst initial = 20;\nwrite(outer(initial));\n')
    source.write_text(
        'function child(input: i64) -> i64 {\n'
        '    const doubled = input * 2;\n'
        '    try {\n'
        '        const local = doubled + 1;\n'
        '        return local;\n'
        '    } catch (problem) { return problem; }\n'
        '}\n'
        'export function outer(input: i64) -> i64 {\n'
        '    const changed = input + 1;\n'
        '    try {\n'
        '        const result = child(changed);\n'
        '        return result;\n'
        '    } catch (reason) { return reason; }\n'
        '}\n'
    )
    args = [COMPILER, "--package", "--manifest-path", manifest]
    run(*args, "--debug-map", sidecar, "-o", image)
    debug = json.loads(sidecar.read_text())
    assert run(image) == "+"
    points = {(item["file"], item["line"]): item for item in debug["points"]}
    child = points[str(source), 5]
    outer = points[str(source), 11]
    entry = points[str(main), 3]
    inner_call = next(call for call in debug["calls"] if outer["address"] <= call["caller"] < points[str(source), 12]["address"])
    outer_call = next(call for call in debug["calls"] if entry["address"] <= call["caller"] < child["address"])
    assert child["returnOffset"] > 0 and outer["returnOffset"] > 0
    assert [local["name"] for local in child["locals"]] == ["input", "doubled", "local"]
    assert [local["name"] for local in outer["locals"]] == ["input", "changed"]
    assert [local["name"] for local in points[str(source), 6]["locals"]] == ["input", "doubled", "problem"]
    output = run("gdb", "-nx", "-batch", "-iex", "set debuginfod enabled off",
                 "-ex", "set startup-with-shell off",
                 "-ex", f"break *{child['address']:#x}", "-ex", "run",
                 "-ex", read_local(child, 2),
                 "-ex", f"set $inner = $rsp + {child['returnOffset']}",
                 "-ex", "p/x *(unsigned long long*)$inner",
                 "-ex", f"p *(long long*)($inner + {inner_call['savedOffset'] + outer['locals'][1]['slot'] * 8})",
                 "-ex", f"set $outer = $inner + {inner_call['stackBytes'] + outer['returnOffset']}",
                 "-ex", "p/x *(unsigned long long*)$outer",
                 "-ex", f"p *(long long*)($outer + {outer_call['savedOffset'] + entry['locals'][0]['slot'] * 8})",
                 "-ex", "continue", image)
    assert "$1 = 43" in output and "$3 = 21" in output and "$5 = 20" in output, output
    assert f'$2 = {inner_call["address"]:#x}' in output and f'$4 = {outer_call["address"]:#x}' in output, output

    before = (image.read_bytes(), sidecar.read_bytes(), main.read_bytes())
    for rejected in (["--debug-map", f"{work}/./image"],
                     ["--debug-map", main],
                     ["--debug-map", sidecar, "--release"],
                     ["--debug-map", sidecar, "--target", "aarch64-unknown-linux-gnu"]):
        result = subprocess.run([*args, *rejected, "-o", image], cwd=ROOT, capture_output=True, timeout=30)
        assert result.returncode == 2, result
        assert before == (image.read_bytes(), sidecar.read_bytes(), main.read_bytes())

print("Linux x86-64 debug map, imported breakpoints, nested native frames and live values verified")
