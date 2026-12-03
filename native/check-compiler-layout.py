"""Verify the safe package boundary of the compiler."""

import os
import subprocess
import tomllib
from pathlib import Path

root = Path(__file__).resolve().parents[1]
manifest = root / "ailac/aila.toml"
with manifest.open("rb") as source:
    package = tomllib.load(source)["package"]
if package.get("mode") != "safe":
    raise SystemExit("The ailac package must use safe mode.")
compiler = os.environ.get("AILAC", str(root / "target/native/ailac"))
subprocess.run([compiler, "--check", "--package", "--manifest-path", manifest], cwd=root, check=True)
print("The compiler package passes its safe-mode boundary checks.")
