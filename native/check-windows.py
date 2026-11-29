"""Exercise Win64 PE generation and optional execution with an explicit runner."""

import json
import os
import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

compiler = os.environ.get("AILANGC", "target/native/ailangc")
runner = os.environ.get("AILANG_WINDOWS_RUNNER")
target = "x86_64-pc-windows-msvc"
cli = Path(__file__).resolve().with_name("ailang")


def invoke(*arguments, stdin=b"", status=0, cwd=None):
    result = subprocess.run(arguments, input=stdin, capture_output=True, timeout=55, cwd=cwd)
    assert result.returncode == status, (arguments, result)
    return result


def is_amd64_pe(image):
    with image.open("rb") as file:
        header = file.read(512)
    if header[:2] != b"MZ":
        return False
    address, = struct.unpack_from("<I", header, 60)
    if not (
        header[address:address + 4] == b"PE\0\0"
        and struct.unpack_from("<H", header, address + 4) == (0x8664,)
        and struct.unpack_from("<H", header, address + 24) == (0x20B,)
    ):
        return False
    count, = struct.unpack_from("<H", header, address + 6)
    optional_size, = struct.unpack_from("<H", header, address + 20)
    optional = address + 24
    alignment, = struct.unpack_from("<I", header, optional + 32)
    image_size, header_size = struct.unpack_from("<II", header, optional + 56)
    next_rva = (header_size + alignment - 1) // alignment * alignment
    first_section = optional + optional_size
    for entry in range(first_section, first_section + count * 40, 40):
        virtual_size, rva, raw_size = struct.unpack_from("<III", header, entry + 8)
        if rva != next_rva:
            return False
        size = max(virtual_size, raw_size)
        next_rva = rva + (size + alignment - 1) // alignment * alignment
    return count > 0 and next_rva == image_size


with TemporaryDirectory(prefix="ailang win64 данные ") as temporary:
    root = Path(temporary)
    program = root / "echo.ail"
    program.write_text("""\
function fib(n) {
    if (n < 2) { return n; }
    return fib(n - 1) + fib(n - 2);
}
if (fib(10) !== 55 || -65537 / 65536 !== -1 || -65537 % 65536 !== -1) { fail(); }
memory[500] = 20;
if (atomicAdd(500, 22) !== 20 || atomicSwap(500, -1) !== 42 || memory[500] !== -1) { fail(); }
let byte = read();
while (byte >= 0) {
    memory[1048575] = byte;
    write(memory[1048575]);
    byte = read();
}
writeError("PE marker\\n");
""")
    payload = bytes(range(256)) * 257
    image = root / "binary.exe"
    for profile in ("debug", "release"):
        flags = ("--release",) if profile == "release" else ()
        invoke(compiler, program, "-o", image, "--target", target, *flags)
        assert is_amd64_pe(image)
        if runner:
            completed = invoke(runner, image, stdin=payload)
            assert completed.stdout == payload and completed.stderr == b"PE marker\n", completed
        print(f"{target} {profile} BUILT {'RUN PASS' if runner else 'RUN BLOCKED (no runner)'}")

    program.write_text("""\
memory[500] = 77;
if (argument(0, 1000) < 1 || argument(-1, 500) !== -1 || argument(4, 500) !== -1
    || memory[500] !== 77 || argument(3, 1048575) !== 0 || memory[1048575] !== 0) { fail(); }
let index = 1;
while (index < 4) {
    const count = argument(index, 5000);
    if (count < 0 || memory[5000 + count] !== 0) { fail(); }
    let byte = 0;
    while (byte < count) { write(memory[5000 + byte]); byte = byte + 1; }
    write("\\n");
    index = index + 1;
}
""")
    arguments = ("путь с пробелом 😀", 'quote" then slash\\', "")
    for profile in ("debug", "release"):
        flags = ("--release",) if profile == "release" else ()
        invoke(compiler, program, "-o", image, "--target", target, *flags)
        if runner:
            completed = invoke(runner, image, *arguments)
            expected = ("\n".join(arguments) + "\n").encode()
            assert completed.stdout == expected and not completed.stderr, completed

    original = image.read_bytes()
    program.write_text("function worker() { return 42; }\nconst task = spawn worker();\n")
    rejected = invoke(compiler, program, "-o", image, "--target", target, "--diagnostics=json", status=2)
    assert not rejected.stdout and json.loads(rejected.stderr)["code"] == "TARGET006", rejected
    assert image.read_bytes() == original

    program.write_text('write("discard this"); fail();\n')
    invoke(compiler, program, "-o", image, "--target", target)
    if runner:
        failure = invoke(runner, image, status=2)
        assert not failure.stdout and failure.stderr == b"program rejected its input (fail)\n", failure

    program.write_text("argument(1, 1048575);\n")
    invoke(compiler, program, "-o", image, "--target", target)
    if runner:
        failure = invoke(runner, image, "nonempty argument", status=2)
        assert not failure.stdout and failure.stderr == b"memory address out of range\n", failure

    program.write_text("""\
if (argument(1, 1000) < 1 || argument(2, 5000) < 1 || argument(3, 9000) < 1) { fail(); }
inputFrom(1000);
if (read() !== 65) { fail(); }
inputFrom(5000);
outputTo(9000);
memory[13000] = 255;
memory[13001] = 0;
try { outputTo(13000); fail(); } catch (reason) { if (reason !== -1018) { throw reason; } }
let byte = read();
while (byte >= 0) { write(byte); byte = read(); }
if (argument(4, 17000) >= 0) { fail(); }
""")
    first = root / "первый файл"
    second = root / "вход 🚀"
    destination = root / "выход с пробелом"
    first.write_bytes(b"AB")
    payload = bytes(range(256)) * 129
    for profile in ("debug", "release"):
        flags = ("--release",) if profile == "release" else ()
        invoke(compiler, program, "-o", image, "--target", target, *flags)
        if runner:
            configured = os.path.abspath(runner) if "/" in runner else runner
            files = (first.name, second.name, destination.name)
            second.write_bytes(payload)
            completed = invoke(configured, image, *files, cwd=root)
            assert not completed.stdout and not completed.stderr, completed
            assert destination.read_bytes() == payload

            second.write_bytes(b"new input")
            failed = invoke(configured, image, *files, "abort", status=2, cwd=root)
            assert not failed.stdout and failed.stderr == b"program rejected its input (fail)\n", failed
            missing = invoke(configured, image, "несуществующий файл", *files[1:], status=2, cwd=root)
            assert not missing.stdout and missing.stderr == b"cannot open file\n", missing
            assert destination.read_bytes() == payload

    program.write_text("""\
record Value { number: i64 }
function interrupted() { throw -65537; }
function recover(value) {
    try { interrupted(); } catch (reason) {
        if (reason !== -65537) { fail(); }
        return value;
    }
    return 0;
}
let count = 0;
while (count < 1024) {
    const sample = Value { number: count };
    if (recover(sample.number) !== count) { fail(); }
    count = count + 1;
}
const minimum = 2147483648 * 65536 * 65536;
throw minimum;
""")
    invoke(compiler, program, "-o", image, "--target", target)
    if runner:
        failure = invoke(runner, image, status=2)
        assert not failure.stdout and failure.stderr == b"uncaught exception: -9223372036854775808\n", failure

    program.write_text("""\
import { appendBytes, bufferLength, freeze } from "std/bytes";
function exhaust(take buffer: Buffer<Byte>) { exhaust(give buffer); }
function pass(take buffer: Buffer<Byte>) -> Buffer<Byte> { return give buffer; }
const first = Buffer.bytes(1);
try { exhaust(give first); fail(); }
catch (error) { if (error !== -1003) { fail(); } }
const second = Buffer.bytes(3);
appendBytes(use second, Bytes("AB"));
const moved = pass(give second);
try { appendBytes(use moved, Bytes("CD")); fail(); }
catch (error) { if (error !== -2101 || bufferLength(use moved) !== 2) { fail(); } }
appendBytes(use moved, Bytes("C"));
if (freeze(give moved) !== Bytes("ABC")) { fail(); }
if (linuxIo(56, 0, 4, 0) !== 0 || linuxIo(58, 0, 3, -45000) !== 0
    || linuxIo(56, 0, 8192, 0) !== 0 || linuxIo(57, 0, 3, 0) !== -45000
    || linuxIo(57, 0, 8191, 0) !== 0 || linuxIo(57, 0, 8192, 0) !== -22
    || linuxIo(56, 15, 1, 0) !== -22 || linuxIo(57, 14, 0, 0) !== -22) { fail(); }
memory[200] = 14;
memory[201] = 9;
memory[202] = 0;
if (linuxIo(56, 200) !== 0 || linuxIo(57, 200) !== -22) { fail(); }
memory[201] = 8;
memory[202] = 42;
if (linuxIo(58, 200) !== 0 || linuxIo(57, 200) !== 42
    || linuxIo(57, 0, 8, 0) !== 0 || linuxIo(57, -1) !== -22) { fail(); }
write("ownership ok\\n");
""")
    for profile in ("debug", "release"):
        flags = ("--release",) if profile == "release" else ()
        invoke(compiler, program, "-o", image, "--target", target, *flags)
        if runner:
            completed = invoke(runner, image)
            assert completed.stdout == b"ownership ok\n" and not completed.stderr, completed
        print(f"{target} {profile} ownership BUILT {'RUN PASS' if runner else 'RUN BLOCKED (no runner)'}")

    call_frames = cli.parent.parent / "tests/native/release-call-frames.ail"
    invoke(compiler, call_frames, "-o", image, "--target", target, "--release")
    if runner:
        completed = invoke(runner, image)
        assert completed.stdout == b"nested throw and ownership ok\n" and not completed.stderr, completed
    print(f"{target} release call frames BUILT {'RUN PASS' if runner else 'RUN BLOCKED (no runner)'}")

    scalar_result = cli.parent.parent / "tests/native/release-scalar-result.ail"
    invoke(compiler, scalar_result, "-o", image, "--target", target, "--release")
    if runner:
        completed = invoke(runner, image)
        assert completed.stdout == b"scalar results ok\n" and not completed.stderr, completed
    print(f"{target} release scalar result BUILT {'RUN PASS' if runner else 'RUN BLOCKED (no runner)'}")

    memory_copy = cli.parent.parent / "stdlib/tests/memory-copy.ail"
    invoke(compiler, memory_copy, "-o", image, "--target", target, "--release")
    if runner:
        completed = invoke(runner, image)
        assert not completed.stdout and not completed.stderr, completed
    print(f"{target} release cell copy BUILT {'RUN PASS' if runner else 'RUN BLOCKED (no runner)'}")

    program.write_text("""\
import { portableWindowsPath } from "std/os/windows/path";
const folder = 10000;
const file = 15000;
const result = 20000;
const suffix = 25000;
const name = copyBytes(file, "данные ✨.bin\\0");
copyBytes(folder, ".\\0");
if (linuxIo(42, folder, 0, 0) / 4096 !== 4 || linuxIo(42, file, 0, 0) / 4096 !== 8
    || linuxIo(42, -1, 0, 0) !== -22 || linuxIo(41, result, -1, 0) !== -22
    || linuxIo(102, file, result, 1) !== -36) { fail(); }
const count = linuxIo(102, file, result, 4096);
const pathSize = portableWindowsPath(result, count, 4096);
if (pathSize < name + 4 || memory[result] !== 47 || memory[result + pathSize - 1] !== 0
    || linuxIo(42, result, 0, 0) / 4096 !== 8) { fail(); }
let index = 0;
while (index < name) {
    if (memory[result + pathSize - name + index] !== memory[file + index]) { fail(); }
    index = index + 1;
}
const cwd = linuxIo(41, result, 4096, 0);
if (portableWindowsPath(result, cwd, 4096) < 4 || memory[result] !== 47) { fail(); }
const executable = linuxIo(103, result, 4096, 0);
if (portableWindowsPath(result, executable, 4096) < 4 || memory[result] !== 47) { fail(); }
copyBytes(suffix, "отсутствует\\0");
if (linuxIo(42, suffix, 0, 0) !== -2 || linuxIo(102, suffix, result, 4096) !== -2) { fail(); }
write("paths ok\\n");
""")
    (root / "данные ✨.bin").touch()
    invoke(compiler, program, "-o", image, "--target", target)
    if runner:
        completed = invoke(runner, image, cwd=root)
        assert completed.stdout == b"paths ok\n" and not completed.stderr, completed

    program.write_text("""\
import { directoryOpen, fileClose, fileCreate, fileMode, fileOpen, fileSize,
    fileSync, regularFileOpen } from "std/fs";
import { fileRead, fileWrite, fileWriteAll } from "std/io";
const path = 10000;
const buffer = 20000;
copyBytes(path, "файл с пробелом.bin\\0");
const output = fileCreate(path);
if (output < 0 || fileCreate(path) !== -17 || linuxIo(52, 0, 0, 0) <= 0) { fail(); }
let index = 0;
while (index < 4096) {
    memory[buffer + index] = index % 256;
    index = index + 1;
}
if (fileWriteAll(output, buffer, 4096) !== 0 || fileSize(output) !== 4096) { fail(); }
memory[buffer] = 256;
if (fileWrite(output, buffer, 1) !== -22 || fileSize(output) !== 4096
    || fileSync(output) !== 0 || fileClose(output) !== 0) { fail(); }
const input = regularFileOpen(path);
if (input < 0 || fileRead(input, buffer, 4096) !== 4096
    || fileRead(input, buffer, 1) !== 0 || fileClose(input) !== 0) { fail(); }
index = 0;
while (index < 4096) {
    if (memory[buffer + index] !== index % 256) { fail(); }
    index = index + 1;
}
copyBytes(15000, ".\\0");
const directory = directoryOpen(15000);
if (directory < 0 || fileMode(directory) / 4096 !== 4 || fileClose(directory) !== 0
    || directoryOpen(path) !== -20 || fileClose(-1) !== -9
    || fileOpen(-1) !== -22 || fileOpen(40000) !== -22) { fail(); }
write("file descriptors ok\\n");
""")
    for profile in ("debug", "release"):
        flags = ("--release",) if profile == "release" else ()
        invoke(compiler, program, "-o", image, "--target", target, *flags)
        if runner:
            completed = invoke(runner, image, cwd=root)
            assert completed.stdout == b"file descriptors ok\n" and not completed.stderr, completed
            created = root / "файл с пробелом.bin"
            assert created.read_bytes() == bytes(range(256)) * 16
            created.unlink()

    program.write_text("""\
import { currentDirectory, directoryChange, directoryCreate, directoryRemove, fileAppend,
    fileClose, fileCreate, fileLock, fileSize, fileTruncate, fileWaitLock, pathRemove, pathRename } from "std/fs";
import { fileWrite } from "std/io";
import { monotonicMillis, realtimeMillis } from "std/time";
const before = monotonicMillis();
if (before < 0 || realtimeMillis() < 1500000000 * 1000) { fail(); }
copyBytes(10000, "рабочий каталог\\0");
copyBytes(15000, "публикация.bin\\0");
copyBytes(20000, "запись.tmp\\0");
copyBytes(25000, "..\\0");
if (directoryCreate(10000, 448) !== 0 || directoryChange(10000) !== 0
    || currentDirectory(30000, 4096) < 4 || memory[30000] !== 47) { fail(); }
const original = fileCreate(15000);
const replacement = fileCreate(20000);
if (original < 0 || replacement < 0) { fail(); }
copyBytes(35000, "ABC");
copyBytes(36000, "OLD");
if (fileWrite(original, 36000, 3) !== 3 || fileClose(original) !== 0
    || fileWrite(replacement, 35000, 3) !== 3 || fileTruncate(replacement, 2) !== 0
    || fileSize(replacement) !== 2 || fileClose(replacement) !== 0
    || pathRename(20000, 15000) !== 0 || pathRemove(20000) !== -2) { fail(); }
const first = fileAppend(15000);
const second = fileAppend(15000);
if (first < 0 || second < 0 || fileLock(first) !== 0 || fileLock(second) !== -11
    || fileClose(first) !== 0 || fileWaitLock(second) !== 0
    || fileWrite(second, 35002, 1) !== 1 || fileSize(second) !== 3 || fileClose(second) !== 0) { fail(); }
if (directoryChange(25000) !== 0 || directoryRemove(10000) !== -39 || monotonicMillis() < before) { fail(); }
write("file publication ok\\n");
""")
    for profile in ("debug", "release"):
        flags = ("--release",) if profile == "release" else ()
        invoke(compiler, program, "-o", image, "--target", target, *flags)
        if runner:
            completed = invoke(runner, image, cwd=root)
            assert completed.stdout == b"file publication ok\n" and not completed.stderr, completed
            fixture = root / "рабочий каталог"
            output = fixture / "публикация.bin"
            assert output.read_bytes() == b"ABC"
            output.unlink()
            fixture.rmdir()

    (root / "src").mkdir()
    (root / "tests").mkdir()
    manifest = root / "ailang.toml"
    manifest.write_text('[package]\nname = "windows-probe"\nversion = "0.1.0"\nmode = "raw"\n')
    (root / "src/main.ail").write_text(
        '#[if target=windows] write("Windows branch\\n"); #[else] fail(); #[endif]\n'
    )
    (root / "tests/arithmetic.ail").write_text("if (-7 % 3 !== -1) { fail(); }\n")
    flags = ("--manifest-path", manifest, "--target", target, "--release")
    planned = invoke(cli, "plan", *flags)
    steps = json.loads(planned.stdout)["steps"]
    assert steps[-1]["outputs"][0].endswith("/windows-probe.exe")
    assert steps[-2]["outputs"] == ["stage/program.exe"]
    invoke(cli, "build", *flags)
    assert is_amd64_pe(root / "target" / target / "release/windows-probe.exe")
    ffi_root = root / "ffi"
    ffi_root.mkdir()
    ffi_manifest = cli.parent.parent / "examples/gtk/ailang.toml"
    ffi = invoke(cli, "build", "--manifest-path", ffi_manifest, "--target", target,
                 "--target-dir", ffi_root, "--diagnostics=json", status=2)
    assert any(line.startswith(b"{") and json.loads(line)["code"] == "TARGET006"
               for line in ffi.stderr.splitlines()), ffi
    assert not list(ffi_root.rglob("*.so"))
    if runner:
        completed = invoke(cli, "run", *flags, "--runner", runner)
        assert completed.stdout == b"Windows branch\n", completed
        tested = invoke(cli, "test", *flags, "--runner", runner, "--json")
        records = [json.loads(line) for line in tested.stderr.splitlines()]
        assert [(row["type"], row.get("status")) for row in records] == [
            ("test_build", "built"), ("test", "passed"), ("test_summary", None)
        ]
        assert records[1]["runner"] == runner and records[2]["passed"] == 1
