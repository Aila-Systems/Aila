#!/usr/bin/env python3
"""Compare Aila HTML parser results with tree fixtures from a local WPT checkout."""

import argparse
from collections import Counter
from dataclasses import dataclass
from difflib import unified_diff
import json
from pathlib import Path
import re
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SECTION = re.compile(
    r"^#(data|description|errors|new-errors|errors-new|script-on|script-off|document-fragment|document)$",
    re.MULTILINE,
)
CONTEXT_NAMESPACES = {"html": "Html", "svg": "Svg", "math": "MathMl", "mathml": "MathMl"}


@dataclass(frozen=True)
class Case:
    name: str
    source: str
    expected: str
    context: str | None
    scripting: bool


def load_cases(path):
    text = path.read_bytes().decode("utf-8")
    matches = list(SECTION.finditer(text))
    case = {}
    for index, match in enumerate(matches):
        section = match[1]
        if section in ("data", "description") and "data" in case:
            yield case
            case = {}
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        content = text[match.end():end].removeprefix("\n").removesuffix("\n")
        if section == "document":
            content = content.rstrip("\n")
        case[section] = content
    if "data" in case:
        yield case


def read_cases(paths):
    for path in paths:
        for index, case in enumerate(load_cases(path), 1):
            context = case.get("document-fragment")
            if context is None and ("script-on" in case or "script-off" in case):
                continue
            yield Case(
                f"{path.stem}-{index:03}", case["data"], "#document\n" + case["document"],
                context, "script-off" not in case,
            )


def argument(value):
    return f"Bytes({json.dumps(value, ensure_ascii=False)})"


def run_parser(cases):
    artifacts = ROOT / "target/web-engine-reference"
    artifacts.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aila-html-parser-", dir=artifacts) as temporary:
        project = Path(temporary)
        (project / "src").mkdir()
        (project / "aila.toml").write_text(
            '[package]\nname = "html-parser-probe"\nversion = "0.1.0"\nmode = "safe"\n'
            'trusted-adapters = ["std/bytes", "std/ffi-bytes"]\n\n[dependencies]\n'
            f'web-engine = {{ path = {json.dumps(str(ROOT / "packages/web-engine"))} }}\n'
        )
        calls = []
        for case in cases:
            path = project / f"{case.name}.html"
            source = case.source.encode("utf-8")
            path.write_bytes(source)
            source_argument = f"readBytes({argument(str(path))}, {len(source) + 1})"
            calls.append(f"write({json.dumps(case.name + chr(10))});")
            if case.context is None:
                calls.append(f"documentCase({source_argument});")
            else:
                parts = case.context.split()
                prefix, name = ("html", parts[0]) if len(parts) == 1 else parts
                namespace = CONTEXT_NAMESPACES[prefix]
                scripting = "true" if case.scripting else "false"
                calls.append(f"fragmentCase({source_argument}, DomNamespace.{namespace}, {argument(name)}, {scripting});")
        probe = (ROOT / "native/fixtures/html-parser-probe.aila").read_text()
        (project / "src/main.aila").write_text(probe + "\n" + "\n".join(calls) + "\n")
        result = subprocess.run(
            [str(ROOT / "native/aila"), "run", "--release", "--manifest-path", str(project / "aila.toml")],
            capture_output=True, check=False, text=True, encoding="utf-8",
        )
        if result.returncode:
            raise SystemExit(result.stderr + result.stdout)
        return result.stdout


def decode(value):
    return bytes.fromhex(value).decode("utf-8")


def render_node(line, depth):
    kind, name, value, system, *attrs = line.split("\t")
    if depth == 0:
        return ["#document"]
    prefix = "|" + " " * (2 * depth - 1)
    name, value, system = map(decode, (name, value, system))
    if kind == "F-":
        return [prefix + "content"]
    if kind == "C-":
        return [f"{prefix}<!-- {value} -->"]
    if kind == "T-":
        return [f'{prefix}"{value}"']
    if kind == "Y-":
        ids = f' "{value}" "{system}"' if value or system else ""
        return [f"{prefix}<!DOCTYPE {name}{ids}>"]
    if kind[0] != "E":
        raise ValueError(f"Unknown DOM node: {line}")
    namespace_prefix = {"h": "", "m": "math ", "s": "svg "}[kind[1]]
    attributes = []
    for attr in attrs:
        namespace, encoded = attr[0], attr[1:]
        qualified_name, attr_value = map(decode, encoded.split("=", 1))
        if namespace != "-":
            attr_prefix = {"l": "xlink", "n": "xmlns", "x": "xml"}[namespace]
            qualified_name = attr_prefix + " " + qualified_name.split(":")[-1]
        attributes.append((qualified_name, attr_value))
    return [f"{prefix}<{namespace_prefix}{name}>"] + [
        f'{prefix}  {key}="{attr_value}"' for key, attr_value in sorted(attributes)
    ]


def render_cases(output):
    trees = {}
    depth = 0
    for line in output.split("\n"):
        if not line:
            continue
        if line == "-":
            depth -= 1
        elif "\t" in line:
            lines.extend(render_node(line, depth))
            depth += 1
        else:
            if depth != 0 or line in trees:
                raise ValueError(f"Malformed tree stream at {line}")
            lines = trees[line] = []
    if depth != 0:
        raise ValueError("Unclosed tree in parser output")
    return {name: "\n".join(lines) for name, lines in trees.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wpt_data", type=Path, nargs="+", help="WPT html/syntax/parsing/resources/*.dat files")
    parser.add_argument("--diffs", type=int, default=8, help="maximum number of printed diffs")
    args = parser.parse_args()
    cases = list(read_cases(args.wpt_data))
    if not cases:
        raise SystemExit("No parser cases found")
    results = render_cases(run_parser(cases))
    if set(results) != {case.name for case in cases}:
        raise SystemExit("Tree output does not match the selected cases")
    failed = Counter()
    totals = Counter()
    for case in cases:
        suite = case.name.rsplit("-", 1)[0]
        totals[suite] += 1
        actual = results[case.name]
        if actual != case.expected:
            if sum(failed.values()) < args.diffs:
                print("\n".join(unified_diff(
                    case.expected.split("\n"), actual.split("\n"), case.name, "Aila", lineterm="",
                )))
            failed[suite] += 1
    for suite, total in totals.items():
        print(f"{suite}: {total - failed[suite]}/{total}")
    print(f"Total: {len(cases) - sum(failed.values())}/{len(cases)}")
    return bool(failed)


if __name__ == "__main__":
    raise SystemExit(main())
