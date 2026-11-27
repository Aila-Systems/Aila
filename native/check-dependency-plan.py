"""Check that a dependency plan preserves the paths used to resolve imports."""

import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

compiler = Path(os.environ.get("AILANGC", "target/native/ailangc")).resolve()


def run(source, option, cwd):
    completed = subprocess.run([compiler, option, source], cwd=cwd, capture_output=True, timeout=45, check=True)
    return completed.stdout.split(b"\0")


def plan(source, cwd):
    signature, generated, *fields = run(source, "--dependency-plan", cwd)
    assert signature == b"AILDEP\x01" and generated == b"none"
    paths = []
    while fields and fields[0] != b"files":
        if fields[0] == b"path":
            _, lookup, code, destination, *fields = fields
            paths.append((Path(os.fsdecode(lookup)), int(code), Path(os.fsdecode(destination))))
        elif fields[0] == b"mode":
            _, lookup, code, *fields = fields
            assert lookup and int(code) >= -4095
        else:
            raise AssertionError(fields[:4])
    return paths, fields[1:]


with TemporaryDirectory(prefix="ailang dependency plan данные ") as temporary:
    root = Path(temporary)
    entry = root / "main.ail"
    entry.write_text('import { value } from "./alias.ail";\nwrite(value());\n')
    first = root / "first.ail"
    second = root / "second.ail"
    first.write_text("export function value() { return 65; }\n")
    second.write_text("export function value() { return 66; }\n")
    alias = root / "alias.ail"
    alias.symlink_to(first.name)

    for resolved in (first, second):
        paths, files = plan(entry, root)
        assert (alias, len(os.fsencode(resolved)), resolved) in paths, paths
        assert os.fsencode(resolved) in files
        assert os.fsencode(alias) not in files
        assert files == run(entry, "--dependencies", root)
        if resolved == first:
            alias.unlink()
            alias.symlink_to(second.name)
print("Dependency plans record import resolution, while the plain dependency list remains unchanged.")
