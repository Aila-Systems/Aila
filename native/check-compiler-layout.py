"""Enforce ownership of the compiler state migrated by the robustness backlog."""

import re
import runpy
from pathlib import Path

root = Path(__file__).resolve().parents[1]
src = root / "compiler/src"
inventory = runpy.run_path(str(root / "native/compiler-layout-inventory.py"))
accesses = inventory["accesses"]
blank = inventory["blank"]
trivia = inventory["TRIVIA"]


def owner_violation(path, operation, operand):
    compact = operand.replace(" ", "")
    if operation.startswith("memory-"):
        if (path.parts[:2] == ("codegen", "x86-64") and compact in {"0", "1", "2", "5", "216"}
                and path.name != "encoding.aila"):
            return "use the x86-64 emission state interface"
        if compact == "39" and path.name != "frontend-storage.aila":
            return "use the syntax cursor interface"
    if operation in ("arenaRead", "arenaWrite") and compact in {"6", "7"}:
        if path.name != "frontend-storage.aila":
            return "use the owner of the frontend or syntax table"
    return None


errors = []
for file in sorted(src.rglob("*.aila")):
    path = file.relative_to(src)
    source = trivia.sub(blank, file.read_text())
    for position, operation, operand in accesses(source):
        violation = owner_violation(path, operation, operand)
        if violation:
            errors.append(f"{file}:{source.count(chr(10), 0, position) + 1}: {violation}")
    if file.name != "storage.aila" and re.search(r"\b981000\b", source):
        errors.append(f"{file}: use the compiler arena owner for capacity")

if errors:
    raise SystemExit("\n".join(errors))
print("x86-64 state, arena capacity and frontend storage have one owner each.")
