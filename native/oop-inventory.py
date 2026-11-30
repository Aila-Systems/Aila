#!/usr/bin/env python3
"""List the AIL program inputs in a checkout or an unpacked release."""

import argparse
import csv
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tomllib


HEREDOC = re.compile(r"""<<(-?)\s*['"]?([A-Z][A-Z0-9_]*)\b""")
FENCE = re.compile(r"^\s*```(\w*)\s*$")
AIL_TEXT = re.compile(
    r"\b(?:function|transition|property|record|enum|class|protocol)\s+[A-Za-z_]\w*"
    r"|\b(?:state|memory)\s*(?:\[|\w+\[)|\b(?:write|copyBytes|fail)\("
    r"|\b(?:import|export)\s*\{|\b(?:let|const)\s+\w+\s*="
)
FRAGMENT_SOURCE = re.compile(r"\.aila\b|\b(?:source|fixture|schema|template|program)\b", re.I)
SCRIPT_ASSERTION = re.compile(r"^\s*(?:grep|reject|if not records)\b")
SCRIPT_EMITTER = re.compile(r"^\s*(?:printf|sed|print|record)\b|(?:= b?['\"]|\.write_text\(|\.append\()")
DOC_VERIFIER = re.compile(r"^\s*<!-- aila-test: ([a-z-]+) -->\s*$")

TEXT_FIXTURES = {
    "compiler/tests/fixtures/expressions.txt": ("tokens", "native/aila test -p ailac"),
    "compiler/tests/fixtures/nominal-call.txt": ("aila", "native/aila test -p ailac"),
    "examples/maybe/reactivity-cases.txt": ("aila", "sh native/check-maybe.sh"),
    "tools/format/tests/fixtures/tokens.txt": ("tokens", "native/aila test -p aila-fmt"),
    "tools/rule-text/fixtures/lexer-input.txt": ("tokens", "native/aila test -p rule-text"),
}
POLICY = {
    "examples/monitor/policy.aila": "probe",
    "examples/packet/position.aila": "packet",
    "examples/packet/position-regression.aila": "packet",
    "examples/position.aila": "packet",
    "examples/position-regression.aila": "packet",
    "examples/probe-policy/policy.aila": "probe",
    "examples/probe-policy/policy-earlier.aila": "probe",
    "tools/packet/fixtures/position.aila": "packet",
    "tools/probe/fixtures/policy.aila": "probe",
}
REFERENCE_DOCS = {
    "README.md",
    "README.ru.md",
    "README.zh-CN.md",
    "tech_doc/Aila-ownership-memory-v0.1.md",
    "tech_doc/ARCHITECTURE.md",
    "tech_doc/BUILD_BACKLOG.md",
}
DOC_COMMANDS = {"ffi-safe": "sh native/check-safe-ffi.sh", "ffi-raw": "sh native/check-ffi.sh"}


def source_paths(root):
    if (root / ".git").exists():
        data = subprocess.check_output(["git", "-C", str(root), "ls-files", "-z"])
        return sorted(Path(name) for name in data.decode().split("\0") if name)
    return sorted(
        path.relative_to(root)
        for path in root.rglob("*")
        if path.is_file() and {"target", ".git"}.isdisjoint(path.relative_to(root).parts)
    )


def owner(path, packages):
    return next((packages[parent] for parent in path.parents if parent in packages), "workspace")


def row(source, package, dialect, role, origin, acceptance, status="covered"):
    return (source, package, dialect, role, origin, status, acceptance)


def standalone(path, package, root):
    name = path.as_posix()
    if name in TEXT_FIXTURES:
        dialect, acceptance = TEXT_FIXTURES[name]
        return row(name, package, dialect, "fixture", "", acceptance)
    core_input = name == "bootstrap/compiler.aila" or name.startswith("examples/core/")
    dialect = POLICY.get(name, "core" if core_input else "aila")
    if (root / path).is_symlink():
        return row(name, package, dialect, "entry-alias", (root / path).readlink().as_posix(),
                   "sh native/check-examples.sh")
    if name == "bootstrap/compiler.aila":
        return row(name, package, dialect, "bootstrap-reference", "", "sh native/check-core.sh", "pinned")
    if dialect != "aila":
        return row(name, package, dialect, "dialect-fixture", "", "sh native/check-examples.sh")
    if name == "native/measure-state-memory.aila":
        return row(name, package, dialect, "benchmark", "", "sh native/measure-state-memory.sh")
    if name in {"examples/maybe/emit-trace.aila", "examples/maybe/history.aila",
                "examples/maybe/replay.aila", "examples/maybe/report-routes.aila"}:
        return row(name, package, dialect, "standalone", "", "sh native/check-maybe.sh")
    if path.parts[:2] == ("tests", "native"):
        return row(name, package, dialect, "native-fixture", "", "sh native/check-all.sh --require-live")
    if "tests" in path.parts and package != "workspace":
        return row(name, package, dialect, "package-test", "", f"native/aila test -p {package}")
    if "src" in path.parts and package != "workspace":
        return row(name, package, dialect, "unit", "", "sh native/check-all.sh --require-live")
    return row(name, package, dialect, "standalone", "", "sh native/check-examples.sh")


def script_rows(path, package, text):
    lines = text.splitlines()
    acceptance = f"sh {path}"
    if path == "tests/native/properties.py":
        acceptance = "sh native/check-properties.sh"
    if path.startswith("examples/") and Path(path).name == "build.sh":
        acceptance = "sh native/check-examples.sh --require-live"
    index = 0
    while index < len(lines):
        line = lines[index]
        marker = HEREDOC.search(line) if Path(path).suffix == ".sh" or path == "native/aila" else None
        start = index + 1
        index += 1
        if marker:
            delimiter = marker[2]
            block = []
            while index < len(lines) and lines[index].strip() != delimiter:
                block.append(lines[index])
                index += 1
            index += 1
            script = "\n".join(block)
            if delimiter in {"AIL", "AILA", "POLICY", "CORE"} or (
                delimiter in {"PY", "EOF"} and AIL_TEXT.search(script)
            ):
                dialect = {"POLICY": "policy", "CORE": "core"}.get(delimiter, "aila")
                role = "embedded-emitter" if delimiter == "PY" else "embedded-fixture"
                yield row(f"{path}:{start + 1}", package, dialect, role, path, acceptance)
        elif AIL_TEXT.search(line) and (FRAGMENT_SOURCE.search(line) or path == "tests/native/properties.py"):
            if SCRIPT_ASSERTION.search(line):
                continue
            verified = SCRIPT_EMITTER.search(line)
            role = "inline-test-source" if verified else "inline-source-candidate"
            yield row(f"{path}:{start}", package, "aila", role, path, acceptance, "tested" if verified else "review")


def documentation_rows(path, package, text):
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        opening = FENCE.fullmatch(lines[index])
        if not opening or opening[1] not in {"aila", "js", "text"}:
            index += 1
            continue
        start = index
        index += 1
        content = []
        while index < len(lines) and not re.fullmatch(r"\s*```\s*", lines[index]):
            content.append(lines[index])
            index += 1
        index += 1
        program = "\n".join(content)
        dialect = "packet" if re.search(r"^\s*rule\b.*\bon Packet\b", program, re.MULTILINE) else "aila"
        if opening[1] in {"aila", "js"} or AIL_TEXT.search(program) or dialect == "packet":
            marked = DOC_VERIFIER.fullmatch(lines[start - 1]) if start else None
            if marked:
                acceptance = DOC_COMMANDS.get(marked[1], "sh native/check-doc-examples.sh")
                status = "tested"
            elif path == "tech_doc/BACKLOG-OOP.md":
                acceptance = "sh native/check-object-api.sh"
                status = "tested"
            elif path in REFERENCE_DOCS and dialect != "packet":
                acceptance = "documentation review"
                status = "reference"
            else:
                acceptance = "review"
                status = "review"
            yield row(f"{path}:{start + 2}", package, dialect, "doc-snippet", path, acceptance, status)


def inventory(root):
    paths = source_paths(root)
    manifests = {}
    packages = {}
    for path in paths:
        if path.name == "aila.toml":
            manifest = tomllib.loads((root / path).read_text())
            if "package" in manifest:
                packages[path.parent] = manifest["package"]["name"]
                manifests[path] = manifest

    for path in paths:
        name = path.as_posix()
        package = owner(path, packages)
        if path.suffix == ".aila" or name in TEXT_FIXTURES:
            yield standalone(path, package, root)
        elif path.suffix in {".sh", ".py"} or name == "native/aila":
            yield from script_rows(name, package, (root / path).read_text())
        elif path.suffix == ".md":
            yield from documentation_rows(name, package, (root / path).read_text())
        if path in manifests:
            for config in manifests[path].get("generate", {}).values():
                origin = (path.parent / config["tool"]).as_posix()
                result = path.parent / "target" / "generated" / config["output"]
                yield row(result.as_posix(), package, "aila", "generated", origin,
                          f"native/aila build -p {package}")
        if name == "tools/build/src/main.aila":
            yield row("new/src/main.aila", "aila-build", "aila", "generated-template", name,
                      "sh native/check-build.sh")
            yield row("new/src/lib.aila", "aila-build", "aila", "generated-template", name,
                      "sh native/check-build.sh")
        if name == "bootstrap/transition/sources.tar.gz":
            with tarfile.open(root / path, "r:gz") as snapshot:
                for member in snapshot.getmembers():
                    if member.isfile() and member.name.endswith(".ail"):
                        archived = Path(member.name)
                        yield row(f"{name}!/{archived}", owner(archived, packages), "aila", "bootstrap-reference",
                                  name, "sh bootstrap/build-transition.sh", "pinned")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", type=Path, default=Path("."))
    parser.add_argument("--require-reviewed", action="store_true")
    arguments = parser.parse_args()
    rows = sorted(inventory(arguments.root))
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    writer.writerow(("source", "package", "dialect", "role", "origin", "status", "acceptance"))
    writer.writerows(rows)
    if arguments.require_reviewed:
        pending = [source for source, _, _, _, _, status, _ in rows if status == "review"]
        if pending:
            parser.exit(1, "Review these inputs:\n" + "\n".join(pending) + "\n")


if __name__ == "__main__":
    main()
