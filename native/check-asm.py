"""Check x86-64 asm expansion and diagnostics on both executable targets."""

import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

root = Path(__file__).resolve().parents[1]
compiler = os.environ.get("AILAC", str(root / "target/native/ailac"))
windows_runner = os.environ.get("AILA_WINDOWS_RUNNER")
targets = (
    ("x86_64-unknown-linux-gnu", ()),
    ("x86_64-pc-windows-msvc", (windows_runner,) if windows_runner else None),
)
diagnostics = (
    ("!#unknown\n!#unknown\n", "ASM001", 1, 1),
    ("!#asm invalidcpu\n!#asm\n", "ASM002", 1, 7),
    ("function test() {\n    !#asm\n}\n", "ASM003", 2, 5),
    ("!#asm\n    nop\n!#asm\n", "ASM004", 2, 5),
    ("!#asm\n    xor r16d, eax\n!#asm\n", "ASM005", 2, 9),
    ("!#asm\n    mov r8, 2147483648\n!#asm\n", "ASM006", 2, 13),
    ("!#asm\n    mov eax, -2147483649\n!#asm\n", "ASM006", 2, 14),
    ("!#asm\n    xor eax, eax xor eax, eax\n!#asm\n", "ASM007", 2, 18),
    (
        "function emitX86AsmImmediate(word, count, value: i64, width, line, column) {\n"
        "    write(value);\n"
        "}\n"
        "!#asm x86_64\n"
        '    mov r8, ${Bytes("wrong")}\n'
        "!#asm\n",
        "TYPE001", 5, 15,
    ),
)


def invoke(*arguments, status=0):
    result = subprocess.run(arguments, cwd=root, capture_output=True, timeout=60)
    assert result.returncode == status, (arguments, result.returncode, result.stderr)
    return result


with TemporaryDirectory(prefix="aila-asm-") as directory:
    work = Path(directory)
    source = root / "compiler/tests/asm-emission.aila"
    other_targets = root / "compiler/tests/asm-targets.aila"
    invalid = work / "invalid.aila"
    overflow_line = next(
        line for line, text in enumerate(source.read_text().splitlines(), 1)
        if "mov r8, ${immediate()}" in text
    )
    for target, runner in targets:
        for index, (text, code, line, column) in enumerate(diagnostics, 1):
            invalid.write_text(text)
            result = invoke(compiler, "--target", target, "--check", "--diagnostics=json", invalid, status=2)
            assert not result.stdout, result.stdout
            diagnostic = json.loads(result.stderr)
            assert diagnostic["code"] == code, (target, index, diagnostic)
            assert diagnostic["path"] == str(invalid), diagnostic
            assert diagnostic["range"]["start"] == {"line": line, "column": column}, diagnostic

        image = work / ("emission" if not target.endswith("msvc") else "emission.exe")
        for profile in ((), ("--release",)):
            invoke(compiler, "--target", target, "--manifest-path", root / "compiler/aila.toml",
                   source, "-o", image, *profile)
            other_image = image.with_name("asm-targets" + image.suffix)
            invoke(compiler, "--target", target, "--manifest-path", root / "compiler/aila.toml",
                   other_targets, "-o", other_image, *profile)
            if runner is None:
                continue
            invoke(*runner, image)
            overflow = invoke(*runner, image, "overflow", status=2)
            assert not overflow.stdout
            expected = f"asm:{overflow_line}:17: ASM006 immediate out of range".encode()
            assert expected in overflow.stderr, overflow.stderr
            invoke(*runner, other_image)
        print(f"{target}: diagnostics and debug/release builds PASS, "
              f"execution {'PASS' if runner is not None else 'NOT_RUN (no runner)'}")
