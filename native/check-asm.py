"""Check asm expansion and diagnostics on both x86-64 executable targets."""

import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "ailac/tests"))

from check_asm import check_asm

compiler = os.environ.get("AILAC", str(root / "target/native/ailac"))
windows_runner = os.environ.get("AILA_WINDOWS_RUNNER")
targets = (
    ("x86_64-unknown-linux-gnu", ()),
    ("x86_64-pc-windows-msvc", (windows_runner,) if windows_runner else None),
)
with TemporaryDirectory(prefix="aila-asm-") as directory:
    work = Path(directory)
    for target, runner in targets:
        for profile in ("debug", "release"):
            check_asm(profile, work, compiler, target=("--target", target), runner=runner)
