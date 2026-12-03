"""Prepare the frozen compiler used by the differential tests."""

import os
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
REVISION = "80d901583bdfba77a83438831e7d2c27e770f9f6"
SEED = Path("bootstrap/seed/ailac-linux-x86_64")


def prepare_reference(work):
    override = os.environ.get("AILA_REFERENCE_ROOT")
    if override:
        reference = Path(override).resolve(strict=True)
    else:
        reference = work / "reference-tree"
        reference.mkdir()
        try:
            archive = subprocess.check_output(["git", "archive", REVISION], cwd=ROOT, stderr=subprocess.PIPE)
        except subprocess.CalledProcessError as error:
            raise SystemExit(
                f"Cannot extract compiler reference {REVISION}. Set AILA_REFERENCE_ROOT to its verified checkout."
            ) from error
        subprocess.run(["tar", "-xf", "-", "-C", reference], input=archive, check=True)
    checksums = ROOT / "tech_doc/ailac-reference/inputs.sha256"
    subprocess.run(["sha256sum", "--check", "--quiet", checksums], cwd=reference, check=True)
    # Check the expected fingerprint even when a caller supplies the source tree.
    expected = b"b22d6c7a7af7e465ba890bb9159d094fd764eb6dcee9d6525ac9e8a26843503b"
    subprocess.run(["sha256sum", "--check", "--quiet"], cwd=reference, check=True,
                   input=expected + b"  " + os.fsencode(SEED) + b"\n")
    return reference


def copy_reference_seed(work, reference=None):
    if reference is None:
        reference = prepare_reference(work)
    seed = work / "seed"
    shutil.copy2(reference / SEED, seed)
    # Differential source tests compile the same current stdlib with both compilers.
    (work / "stdlib").symlink_to(ROOT / "stdlib", target_is_directory=True)
    return seed
