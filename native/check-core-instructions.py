"""Check the generated Core table and exercise invalid table definitions."""

import runpy
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

root = Path(__file__).resolve().parents[1]
generator = root / "ailac/tools/generate_core.py"
subprocess.run([sys.executable, generator, "--check"], cwd=root, check=True)
load_catalog = runpy.run_path(str(generator))["load_catalog"]
rows = (root / "ailac/spec/core.tsv").read_text().splitlines()
with TemporaryDirectory(prefix="aila-core-table-") as directory:
    fixture = Path(directory) / "instructions.tsv"
    duplicate = rows[1]
    fixture.write_text("\n".join([*rows, duplicate, ""]))
    try:
        load_catalog(fixture)
    except ValueError as error:
        assert "invalid or repeated opcode" in str(error), error
    else:
        raise AssertionError("a repeated opcode was accepted")

    columns = rows[1].split("\t")
    columns[2] = "unknown-role"
    fixture.write_text("\n".join([rows[0], "\t".join(columns), ""]))
    try:
        load_catalog(fixture)
    except ValueError as error:
        assert "invalid operand layout" in str(error), error
    else:
        raise AssertionError("an invalid operand role was accepted")

print("Core instruction definitions and rejection of duplicate opcodes and invalid roles verified.")
