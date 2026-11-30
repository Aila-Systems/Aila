"""Check the generated Core table and exercise invalid table definitions."""

import runpy
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

root = Path(__file__).resolve().parents[1]
generator = root / "native/generate-core-instructions.py"
subprocess.run([sys.executable, generator, "--check"], cwd=root, check=True)
load_table = runpy.run_path(str(generator))["load_table"]
rows = (root / "compiler/core-instructions.tsv").read_text().splitlines()
with TemporaryDirectory(prefix="aila-core-table-") as directory:
    fixture = Path(directory) / "instructions.tsv"
    duplicate = rows[1]
    fixture.write_text("\n".join([*rows, duplicate, ""]))
    try:
        load_table(fixture)
    except ValueError as error:
        assert "repeated or invalid Core instruction" in str(error), error
    else:
        raise AssertionError("a repeated opcode was accepted")

    name, *rest = rows[1].split("\t")
    rest[1] = "rX-"
    fixture.write_text("\n".join([rows[0], "\t".join((name, *rest)), ""]))
    try:
        load_table(fixture)
    except ValueError as error:
        assert "invalid operand roles" in str(error), error
    else:
        raise AssertionError("an invalid operand role was accepted")

print("Core instruction definitions and rejection of duplicate opcodes and invalid roles verified.")
