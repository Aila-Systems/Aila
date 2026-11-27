"""Check Mach-O layout and exercise the same arm64 text via a POSIX ABI fixture."""

import argparse
import json
import os
import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from linux_files import check_linux_files, check_linux_ownership
from linux_process import check_linux_process

project = Path(__file__).resolve().parent.parent
target = "aarch64-apple-darwin"
runtime = project / "stdlib/native/darwin-arm64.c"


def invoke(*command, status=0, cwd=None, stdin=None, env=None):
    result = subprocess.run(command, capture_output=True, timeout=100, cwd=cwd, input=stdin, env=env)
    assert result.returncode == status, (command, result)
    return result


def text_and_relocation(image):
    data = image.read_bytes()
    magic, cpu, subtype, file_type, commands, command_bytes, _, _ = struct.unpack_from("<8I", data)
    assert (magic, cpu, subtype, file_type) == (0xFEEDFACF, 0x0100000C, 0, 1)
    position = 32
    for _ in range(commands):
        kind, size = struct.unpack_from("<II", data, position)
        if kind == 0x19:
            section = position + 72
            assert data[section:section + 6] == b"__text"
            length, start, alignment, table, count = struct.unpack_from("<Q4I", data, section + 40)
            assert alignment == 2 and count == 1
            address, relocation = struct.unpack_from("<2I", data, table)
            assert relocation == 0x2D000001 and address + 4 < length
            assert struct.unpack_from("<I", data, start + address) == (0x94000000,)
            assert start >= 32 + command_bytes and table == start + length
            return data[start:table], address
        position += size
    raise AssertionError("Mach-O is missing its text segment")


def linux_link(options, work, image, text, branch):
    raw = work / "instructions.bin"
    raw.write_bytes(text)
    name = json.dumps(str(raw), ensure_ascii=False)
    assembly = work / "entry.S"
    assembly.write_text(
        ".text\n.p2align 2\n.globl ailang_darwin_start\n"
        ".type ailang_darwin_start,%function\nailang_darwin_start:\n"
        f".incbin {name}, 0, {branch}\nbl ailang_darwin_syscall\n"
        f'.incbin {name}, {branch + 4}\n.section .note.GNU-stack,"",%progbits\n'
    )
    invoke(options.linux_cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", runtime, assembly, "-o", image)


def check_executable(image):
    data = image.read_bytes()
    magic, cpu, _, file_type, commands = struct.unpack_from("<5I", data)
    assert (magic, cpu, file_type) == (0xFEEDFACF, 0x0100000C, 2)
    position = 32
    kinds = set()
    for _ in range(commands):
        kind, size = struct.unpack_from("<II", data, position)
        kinds.add(kind)
        position += size
    assert {0xE, 0x1D, 0x80000028}.issubset(kinds)  # DYLINKER, CODE_SIGNATURE, MAIN
    assert b"/usr/lib/libSystem.B.dylib\0" in data


def check_native_driver(options, compiler, work, hello):
    sdk = work / "SDK для macOS"
    sdk.mkdir()
    (sdk / "stdlib").symlink_to(project / "stdlib", target_is_directory=True)
    driver = sdk / "ailangc"
    obj = sdk / "driver.o"
    invoke(compiler, "--emit-object", "--target", target, "--package",
           "--manifest-path", project / "compiler/ailang.toml", "-o", obj)
    text, branch = text_and_relocation(obj)
    linux_link(options, work, driver, text, branch)
    environment = dict(os.environ, DARWIN_ZIG=str(Path(options.zig).resolve()), QEMU_LD_PREFIX=options.sysroot)
    environment["ZIG_GLOBAL_CACHE_DIR"] = str(work / "zig-cache")

    def native(*arguments, status=0, stdin=None):
        return invoke("sh", project / "native/with-linux-emulation.sh", "aarch64", options.qemu,
                      driver, *arguments, status=status, stdin=stdin, env=environment)

    output = work / "привет Mac"
    native(hello, "-o", output)
    check_executable(output)
    original = output.read_bytes()
    broken = work / "broken.ail"
    broken.write_text("missingFunction();\n")
    rejected = native(broken, "-o", output, status=2)
    assert b"unknown function" in rejected.stderr and output.read_bytes() == original
    output.write_bytes(native(hello, "--target", target, "-o", "-").stdout)
    check_executable(output)
    output.write_bytes(native(stdin=hello.read_bytes()).stdout)
    check_executable(output)
    print("The Darwin compiler driver preserved prior output and linked both named and streamed artifacts.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path(os.environ.get("AILANGC", "target/native/ailangc")))
    parser.add_argument("--linux-cc", required=True)
    parser.add_argument("--qemu", required=True)
    parser.add_argument("--sysroot", required=True)
    parser.add_argument("--clang", default="clang")
    parser.add_argument("--macho-linker", required=True)
    parser.add_argument("--zig", help="also check the native compiler driver with actual Darwin libc")
    options = parser.parse_args()
    compiler = options.compiler.resolve()

    with TemporaryDirectory(prefix="ailang darwin данные ") as directory:
        work = Path(directory)
        obj = work / "program.o"
        image = work / "program"
        label = "Darwin arm64 text with Linux POSIX fixture"

        def build(source, output, *flags):
            invoke(compiler, "--emit-object", "--target", target, source, "-o", obj, *flags)
            text, branch = text_and_relocation(obj)
            linux_link(options, work, output, text, branch)

        def run(_runner, output, *arguments, status=0, cwd=None):
            return invoke(options.qemu, "-L", options.sysroot, output, *arguments, status=status, cwd=cwd)

        def fixture(command, *arguments, status=0, cwd=None):
            if command == compiler:
                source, flag, output, target_flag, selected, *profile = arguments
                assert (flag, target_flag, selected) == ("-o", "--target", label)
                build(source, output, *profile)
                return None
            return run(command, *arguments, status=status, cwd=cwd)

        hello = project / "examples/script/hello.ail"
        for profile in ((), ("--release",)):
            build(hello, image, *profile)
            assert run(None, image).stdout == "Привет, AILang!\n".encode()

        # This stub checks the actual Mach-O relocations and load commands.
        # The runtime checks above use the full implementation on QEMU.
        stub = work / "link-fixture.c"
        stub.write_text(
            "extern void ailang_darwin_start(const void *, void *);\n"
            "long long ailang_darwin_syscall(long long a, long long b, long long c, long long d,"
            " long long e, long long f, long long number) { return a+b+c+d+e+f+number; }\n"
            "int main(void) { ailang_darwin_start(0, 0); return 2; }\n"
        )
        stub_obj = work / "fixture.o"
        invoke(options.clang, "--target=arm64-apple-macos11", "-c", stub, "-o", stub_obj)
        tbd = work / "libSystem.tbd"
        tbd.write_text("--- !tapi-tbd\ntbd-version: 4\ntargets: [ arm64-macos ]\n"
                       "install-name: /usr/lib/libSystem.B.dylib\n...\n")
        macho = work / "linked-macho"
        invoke(options.macho_linker, "-arch", "arm64", "-platform_version", "macos", "11.0", "11.0",
               "-adhoc_codesign", "-e", "_main", obj, stub_obj, tbd, "-o", macho)
        check_executable(macho)
        print("Mach-O arm64 object and executable layout passed.")

        source = work / "fixture.ail"
        source.write_text(
            'import { executablePath } from "std/os/macos/path";\n'
            "const count = executablePath(5000, 4096);\n"
            "if (count <= 0 || memory[5000 + count] !== 0) { fail(); }\n"
            "let index = 0;\n"
            "while (index < count) { write(memory[5000 + index]); index = index + 1; }\n"
        )
        build(source, image)
        from_path = invoke(options.qemu, "-0", "ailang", "-L", options.sysroot, image, cwd="/")
        assert from_path.stdout.decode() == str(image.resolve()), from_path

        check_linux_files(fixture, compiler, options.qemu, label, work, source, image)
        check_linux_ownership(fixture, compiler, options.qemu, label, work, source, image,
                              project / "tests/native")
        check_linux_process(fixture, compiler, options.qemu, label, work, source, image)
        print(f"{label} passed under QEMU.")
        if options.zig:
            check_native_driver(options, compiler, work, hello)


if __name__ == "__main__":
    main()
