"""Check undeclared generator inputs and the distinct local and release failure paths."""

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

cli = Path(__file__).resolve().with_name("ailang")


with TemporaryDirectory(prefix="ailang audit данные ") as directory:
    root = Path(directory)
    source = root / "src"
    source.mkdir()
    manifest = root / "ailang.toml"
    original = (
        '[package]\nname = "audit-style"\nversion = "0.1.0"\nmode = "raw"\n'
        '[generate.style]\ntool = "src/generate.ail"\noutput = "style.ail"\n'
    )
    manifest.write_text(original)
    (source / "main.ail").write_text('import { style } from "generated/style.ail";\nwrite(style());\n')
    generator = source / "generate.ail"
    reader = """\
import { fileAppend, fileClose } from "std/fs";
import { fileWriteAll, writeI64 } from "std/io";
copyBytes(128, "style alias\\0");
inputFrom(128);
const value = read();
copyBytes(128, "runs\\0");
const log = fileAppend(128);
if (log < 0 || fileWriteAll(log, 256, copyBytes(256, "x")) < 0 || fileClose(log) < 0) { fail(); }
write("export function style() { return ");
writeI64(256, value);
write("; }\\n");
"""
    generator.write_text(reader)
    style = root / "style данные.txt"
    style.write_text("A")
    (root / "style alias").symlink_to(style.name)

    def invoke(output, *arguments, status=0):
        result = subprocess.run(
            [cli, "build", "--diagnostics=json", "--manifest-path", manifest, "--target-dir", output, *arguments],
            capture_output=True, text=True, timeout=45,
        )
        assert result.returncode == status, (result.args, result)
        return [json.loads(line) for line in result.stderr.splitlines() if line.startswith("{")]

    fallback = root / "fallback"
    missing = ("--generator-tracer", root / "missing strace")
    for previous in (b"x", b"xx"):
        issues = invoke(fallback, *missing, "--release")
        assert issues[0]["code"] == "BUILD008" and issues[0]["severity"] == "warning", issues
        assert (root / "runs").read_bytes() == previous
    assert not list((fallback / ".ailang-cache").rglob("style.ail"))
    assert subprocess.check_output([fallback / "release/audit-style"], timeout=10) == b"A"
    release_failure = invoke(root / "strict-missing", *missing, "--release", "--verify-generator-inputs", status=2)
    assert release_failure[0]["code"] == "BUILD008" and release_failure[0]["severity"] == "error", release_failure
    assert (root / "runs").read_bytes() == b"xx"

    strict = root / "strict"
    options = ("--release", "--verify-generator-inputs")
    initial = invoke(strict, *options, status=2)
    if initial[0]["code"] == "BUILD008":
        print("Local fallback verified. Linux syscall tracing unavailable for the audited cases.")
    else:
        for value, result in (("A", initial), ("B", None)):
            style.write_text(value)
            if result is None:
                result = invoke(strict, *options, status=2)
            assert (result[0]["code"], result[0]["path"]) == ("BUILD007", str(style)), result
            assert not (strict / "release/audit-style").exists()
            assert not list((strict / ".ailang-cache").rglob("style.ail"))

        manifest.write_text(original + f'inputs = ["{style.name}"]\n')
        assert not invoke(strict, *options)
        binary = strict / "release/audit-style"
        incremental = binary.read_bytes()
        assert subprocess.check_output([binary], timeout=10) == b"B"
        count = (root / "runs").read_bytes()
        assert not invoke(strict, *options)
        assert (root / "runs").read_bytes() == count
        assert not invoke(root / "clean", *options)
        assert (root / "clean/release/audit-style").read_bytes() == incremental

        adapter_reader = reader.replace("style alias", style.name).replace(
            "import { fileAppend, fileClose }", "import { fileAppend, fileClose, fileOpen }"
        ).replace(
            "import { fileWriteAll, writeI64 }", "import { fileRead, fileWriteAll, writeI64 }"
        ).replace(
            "inputFrom(128);\nconst value = read();",
            "const input = fileOpen(128);\n"
            "if (input < 0 || fileRead(input, 256, 1) !== 1 || fileClose(input) !== 0) { fail(); }\n"
            "const value = memory[256];",
        )
        generator.write_text(adapter_reader)
        manifest.write_text(original)
        issues = invoke(strict, *options, status=2)
        assert (issues[0]["code"], issues[0]["path"]) == ("BUILD007", str(style)), issues
        assert binary.read_bytes() == incremental
        manifest.write_text(original + f'inputs = ["{style.name}"]\n')
        assert not invoke(strict, *options)
        assert subprocess.check_output([binary], timeout=10) == b"B"
        incremental = binary.read_bytes()

        generator.write_text(
            'import { directoryChange } from "std/fs";\n'
            'copyBytes(1024, ".\\0");\n'
            'if (directoryChange(1024) < 0) { fail(); }\n' + reader
        )
        unsupported = root / "unsupported"
        for _ in range(2):
            issues = invoke(unsupported, "--release")
            assert issues[0]["code"] == "BUILD008" and issues[0]["severity"] == "warning", issues
        assert not list((unsupported / ".ailang-cache").rglob("style.ail"))
        assert subprocess.check_output([unsupported / "release/audit-style"], timeout=10) == b"B"
        issues = invoke(strict, *options, status=2)
        assert issues[0]["code"] == "BUILD008" and binary.read_bytes() == incremental
        print("The tracer resolves aliases, diagnoses undeclared reads and validates the declared input cache.")
