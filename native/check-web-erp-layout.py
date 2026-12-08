#!/usr/bin/env python3
"""Replay captured ERP markup and CSS through Aila and compare viewport geometry."""

import argparse
import json
import math
from pathlib import Path
import struct
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
FIELDS = ("x", "y", "width", "height", "scrollX", "scrollY")


def aila_string(text):
    return json.dumps(text, ensure_ascii=False)


def binary_file(path, data):
    path.write_text(data, encoding="utf-8")
    return f"readBytes(Bytes({aila_string(str(path))}), {path.stat().st_size + 1})"


def float_literal(value):
    return repr(float(value))


def write_probe(project, cases):
    (project / "src").mkdir(exist_ok=True)
    (project / "aila.toml").write_text(
        '[package]\nname = "erp-layout-probe"\nversion = "0.1.0"\nmode = "safe"\n'
        'trusted-adapters = ["std/bytes", "std/ffi-bytes"]\n\n[dependencies]\n'
        f'web-engine = {{ path = {aila_string(str(ROOT / "packages/web-engine"))} }}\n',
        encoding="utf-8",
    )
    setup = (ROOT / "native/fixtures/erp-layout-probe.aila").read_text(encoding="utf-8")
    calls = []
    for index, (_, state) in enumerate(cases):
        markup = binary_file(project / f"{index}.html", state["markup"])
        css = binary_file(project / f"{index}.css", "\n".join(state["styles"]))
        width, height = state["viewport"]
        scroll_x, scroll_y = map(float_literal, state["viewportScroll"])
        nodes = state["nodes"]
        calls.extend((
            f"function fixture{index}() {{",
            f'    write("fixture {index}\\n");',
            f"    const nodes = new List<ProbeNode>({len(nodes)});",
        ))
        for node in nodes:
            selector = aila_string(f"[data-aila-layout-reference={node['id']}]")
            x, y = map(float_literal, node["scroll"])
            calls.append(f"    (use nodes).append(ProbeNode {{ id: Bytes({selector}), x: {x}, y: {y} }});")
        calls.extend((
            f"    inspect({markup}, {css}, view nodes,",
            f"        ProbeViewport {{ width: {width}, height: {height}, x: {scroll_x}, y: {scroll_y} }});",
            "}",
            f"fixture{index}();",
        ))
    (project / "src/main.aila").write_text(setup + "\n" + "\n".join(calls) + "\n", encoding="utf-8")


def number(bits):
    return struct.unpack("<d", int(bits).to_bytes(8, "little", signed=True))[0]


def comparisons(output, cases, tolerance):
    observations = []
    geometry = {}
    diagnostics = []
    for line in output.splitlines():
        if line.startswith("fixture "):
            if observations or geometry or diagnostics:
                observations.append((geometry, diagnostics))
            geometry = {"layout": False}
            diagnostics = []
        elif line == "layout":
            geometry["layout"] = True
        else:
            fields = line.split("\t")
            key = fields[0]
            if key == "deferred":
                diagnostics.append(dict(zip(("tag", "id", "class", "display", "position", "style"), fields[1:], strict=True)))
            elif len(fields) == 1:
                diagnostics.append({"error": line})
            elif fields[1] != "missing":
                geometry[key] = list(map(number, fields[1:]))
    if geometry or diagnostics:
        observations.append((geometry, diagnostics))

    for (name, state), (geometry, diagnostics) in zip(cases, observations, strict=True):
        expected = {"window": ("viewport scroll", ("scrollX", "scrollY"), state["viewportScroll"])}
        for node in state["nodes"]:
            expected[f"[data-aila-layout-reference={node['id']}]"] = (node["label"], FIELDS, node["rect"] + node["scroll"])
        failures = []
        matched = 0
        for selector, (label, fields, wanted) in expected.items():
            actual = geometry.get(selector)
            if actual is None:
                failures.append({"node": label, "missing": True})
                continue
            for field, aila, webkit in zip(fields, actual, wanted, strict=True):
                if abs(aila - webkit) <= tolerance:
                    matched += 1
                else:
                    failures.append({"node": label, "field": field, "aila": aila, "webkit": webkit})
        yield dict(name=name, viewport=state["viewport"], layout=geometry["layout"], matched=matched,
                   expected=sum(len(values) for _, _, values in expected.values()),
                   diagnostics=diagnostics, differences=failures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshots", type=Path, nargs="+", help="JSON files from --layout-snapshots")
    parser.add_argument("--output", type=Path, required=True, help="Write geometry differences and diagnostics here")
    parser.add_argument("--tolerance", type=float, default=1 / 32, help="Tolerance in CSS pixels")
    parser.add_argument("--project", type=Path, help="Keep the generated test project in this directory")
    args = parser.parse_args()
    if not math.isfinite(args.tolerance) or args.tolerance < 0:
        parser.error("--tolerance must be finite and nonnegative")
    cases = [(p.stem, json.loads(p.read_text(encoding="utf-8"))) for p in args.snapshots]
    artifacts = ROOT / "target/web-engine-reference"
    artifacts.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="erp-layout-", dir=artifacts) as scratch:
        project = (args.project or Path(scratch)).resolve()
        project.mkdir(parents=True, exist_ok=True)
        write_probe(project, cases)
        output = subprocess.check_output(
            [str(ROOT / "native/aila"), "run", "--release", "--manifest-path", str(project / "aila.toml"),
             "--target-dir", str(Path(scratch) / "build")],
            text=True,
        )
        results = list(comparisons(output, cases, args.tolerance))
    args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for result in results:
        description = "layout" if result["layout"] else "deferred"
        print(f'{result["name"]}: {description}, {result["matched"]}/{result["expected"]} matches')
    return 0 if all(r["layout"] and r["matched"] == r["expected"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
