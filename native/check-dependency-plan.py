"""Check that a dependency plan preserves the paths used to resolve imports."""

import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

compiler = Path(os.environ.get("AILAC", "target/native/ailac")).resolve()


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


with TemporaryDirectory(prefix="aila dependency plan данные ") as temporary:
    root = Path(temporary)
    entry = root / "main.aila"
    entry.write_text('import { value } from "./alias.aila";\nwrite(value());\n')
    first = root / "first.aila"
    second = root / "second.aila"
    first.write_text("export function value() { return 65; }\n")
    second.write_text("export function value() { return 66; }\n")
    alias = root / "alias.aila"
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

cli = Path(__file__).resolve().with_name("aila")

with TemporaryDirectory(prefix="aila plan cache данные ") as temporary:
    root = Path(temporary)
    source = root / "src"
    source.mkdir()
    manifest = root / "aila.toml"
    manifest.write_text('[package]\nname = "probe"\nversion = "0.1.0"\nmode = "raw"\n')
    (source / "main.aila").write_text('import { value } from "./alias.aila";\nwrite(value());\n')
    (source / "first.aila").write_text("export function value() { return 65; }\n")
    second = source / "second.aila"
    normal = "export function value() { return 66; }\n"
    second.write_text(normal)
    alias = source / "alias.aila"
    alias.symlink_to("first.aila")
    output = root / "target"
    image = output / "debug/probe"

    def build(output_dir=output, expected_status=0):
        result = subprocess.run(
            [cli, "build", "--manifest-path", manifest, "--target-dir", output_dir, "--timings", "--diagnostics=json"],
            capture_output=True, timeout=45,
        )
        assert result.returncode == expected_status, result
        return {row.get("phase") for line in result.stderr.splitlines()
                if line.startswith(b"{") and (row := json.loads(line)).get("kind") == "timing"}

    assert "dependencies" in build()
    first_inode = image.stat().st_ino
    warm = build()
    assert "validate-dependency-plan" in warm and "dependencies" not in warm
    assert image.stat().st_ino == first_inode

    alias.unlink()
    alias.symlink_to("second.aila")
    assert "dependencies" in build()
    assert subprocess.check_output([image], timeout=10) == b"B"
    good = image.read_bytes()
    clean = root / "clean"
    build(clean)
    assert (clean / "debug/probe").read_bytes() == good

    second.write_text("export function value(required) { return required; }\n")
    build(expected_status=2)
    assert image.read_bytes() == good
    second.write_text(normal)

    saved = output / "debug/.probe.dependency-plan"
    saved.write_bytes(b"invalid dependency plan\0")
    assert "dependencies" in build()
    assert saved.read_bytes().startswith(b"AILDEP\x01\0")
    assert image.read_bytes() == good
    assert "dependencies" not in build()
    library = source / "lib.aila"
    library.write_text("export function independent() { return 1; }\n")
    assert "dependencies" in build()
    assert "dependencies" not in build()
    library_plan = output / "debug/.probe.library-dependency-plan"
    assert library_plan.read_bytes().startswith(b"AILDEP\x01\0")

    for invalid in ("const invalid = ;\n", 'export function invalid() -> u8 { return true; }\n'):
        library.write_text(invalid)
        build(expected_status=2)
        assert image.read_bytes() == good

    library.unlink()
    assert "dependencies" in build()
    assert not library_plan.exists()
    assert "dependencies" not in build()

    manifest.write_text(manifest.read_text() + '\n[generate.dynamic]\ntool = "src/produce.aila"\noutput = "dynamic.aila"\n')
    (source / "main.aila").write_text('import { value } from "generated/dynamic.aila";\nwrite(value());\n')
    generator = source / "produce.aila"
    for value in (65, 66):
        unit = f"export function value() {{ return {value}; }}\n"
        generator.write_text(f"write({json.dumps(unit)});\n")
        assert "dependencies" in build()
        assert subprocess.check_output([image], timeout=10) == bytes([value])
        inode = image.stat().st_ino
        warm = build()
        assert "validate-dependency-plan" in warm and "dependencies" not in warm
        assert image.stat().st_ino == inode

print("Validated plans reuse generated units and recover from retargeted imports, invalid libraries and corrupt caches.")
