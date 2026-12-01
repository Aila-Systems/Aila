"""Verify the textual Core assembler and formatter on the selected native target."""

import argparse
import csv
import struct
from pathlib import Path
from tempfile import TemporaryDirectory

from check_core import FIELDS, HEADER, ROOT, VALID_WORDS, expect, run


def build_tools(work, compiler, profile, target):
    flags = ("--release",) if profile == "release" else ()
    if target:
        flags += ("--target", target)
    suffix = ".exe" if target == "x86_64-pc-windows-msvc" else ""
    tools = ROOT.parent / "tools"
    products = []
    for package in ("core-assembler", "format"):
        binary = work / (package + suffix)
        expect(run(compiler, "--package", "--manifest-path", tools / package / "aila.toml",
                   "-o", binary, *flags), 0)
        products.append(binary)
    return products


def check_assembler(work, command, compiler, reference):
    with (ROOT / "spec/core.tsv").open(newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    lines = ["rule entry"]
    expected = bytearray(HEADER)
    for row in rows:
        if row["assembly"] != "text":
            continue
        words = [VALID_WORDS[row[field]] for field in FIELDS]
        operands = ["entry" if row[field] == "target" else str(value)
                    for field, value in zip(FIELDS, words) if row[field] != "unused"]
        lines.append(" ".join((row["name"], *operands)))
        expected.extend(struct.pack("<IIII", int(row["opcode"]), *words))
    text = ("\r\n".join(lines) + "\r\n").encode()
    assembled = run(*command, input=text)
    expect(assembled, 0, stdout=expected)
    if reference:
        expect(run(reference, input=text), 0, stdout=expected)
    image = work / "all-mnemonics.alc"
    image.write_bytes(assembled.stdout)
    expect(run(compiler, "core", "check", image), 0)

    errors = (
        (b"", b"line 1: invalid Core instruction count"),
        (b"\nrule start\nrule start\nhalt\n", b"line 3: duplicate Core rule"),
        (b"halt\njmp\nmissing\n", b"line 2: unknown Core rule"),
        (b"jmp end\nhalt\nrule end\n", b"line 1: Core rule points past the program"),
        (b"lit 64 0\nhalt\n", b"line 1: invalid Core operand"),
        (b"lit 0 4294967296\nhalt\n", b"line 1: invalid Core token"),
        (b"rule n12345678\nhalt\n", b"line 1: invalid Core token"),
        (b"jmp 0\nhalt\n", b"line 1: invalid Core operand"),
        (b"recordio 1 0\nhalt\n", b"line 1: unknown Core instruction"),
        (b"heap_eq 1 0 entry\nrule entry\nhalt\n", b"line 1: unknown Core instruction"),
    )
    for text, message in errors:
        expect(run(*command, input=text), 2, message)
        if reference:
            expect(run(reference, input=text), 2, message)
    for text in (b"ubound 0 0 7\nhalt\n", b"ibound 0 0 64\nhalt\n"):
        expect(run(*command, input=text), 2, b"line 1: invalid Core operand")

    last = 70_000
    labels = "".join(f"rule r{index}\njmp r{index + 1}\n" for index in range(last))
    growing = f"{labels}rule r{last}\nhalt\n".encode()
    expected = HEADER + b"".join(struct.pack("<IIII", 11, index, 0, 0) for index in range(1, last + 1))
    expected += struct.pack("<IIII", 0, 0, 0, 0)
    expect(run(*command, input=growing), 0, stdout=expected)
    if reference:
        expect(run(reference, input=growing), 0, stdout=expected)
    print(f"textual Core: {len(lines) - 1} mnemonics, {last} forward targets and diagnostic cases PASS", flush=True)


def check_formatter(work, command):
    source = work / "input с пробелами.aila"
    cases = (
        ("script", "function  f(){return  4;}\n", "function f() { return 4; }\n"),
        ("core", "# note\n rule entry lit 0 65\nwrite  0  halt\n",
         "# note\nrule entry\n  lit 0 65\n  write 0\n  halt\n"),
        ("packet", " rule fresh on Packet\ngiven packet.measured_at > position.measured_at\n replace position with packet\n"
         "property no_stale on Packet\nrequire after.measured_at >= before.measured_at\n",
         "rule fresh on Packet\n  given packet.measured_at > position.measured_at\n  replace position with packet\n"
         "\nproperty no_stale on Packet\n  require after.measured_at >= before.measured_at\n"),
        ("probe", " rule outage on Probe\n given before.status == Up\n and probe.failures >= 3\n"
         " replace status with Down\n emit IncidentOpened\n"
         "property opens_once on Probe\ngiven emitted.incident == IncidentOpened\nrequire before.status == Up\n",
         "rule outage on Probe\n  given before.status == Up\n  and probe.failures >= 3\n"
         "  replace status with Down\n  emit IncidentOpened\n"
         "\nproperty opens_once on Probe\n  given emitted.incident == IncidentOpened\n  require before.status == Up\n"),
    )
    for dialect, text, expected in cases:
        source.write_text(text)
        expect(run(*command, "auto", source.name, source.name, cwd=work), 0, stdout=expected.encode())
        source.write_text(expected)
        expect(run(*command, dialect, source.name, source.name, cwd=work), 0, stdout=expected.encode())
    source.write_text("jmp missing\nhalt\n")
    expect(run(*command, "core", source.name, "<stdin>", cwd=work), 2, b"<stdin>:1: unknown Core rule")
    print("formatter: all four dialects, repeated formatting and source diagnostic PASS", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--profile", choices=("debug", "release"), default="release")
    parser.add_argument("--target")
    parser.add_argument("--runner", type=Path)
    parser.add_argument("--reference-assembler", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve()
    runner = (args.runner.resolve(),) if args.runner else ()
    reference = args.reference_assembler.resolve() if args.reference_assembler else None
    with TemporaryDirectory(prefix="ailac-assembly-tools-") as directory:
        work = Path(directory)
        assembler, formatter = build_tools(work, compiler, args.profile, args.target)
        check_assembler(work, (*runner, assembler), compiler, reference)
        check_formatter(work, (*runner, formatter))


if __name__ == "__main__":
    main()
