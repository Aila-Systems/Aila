"""Shared file runtime fixtures for Linux backends."""


def check_linux_files(invoke, compiler, runner, target, root, source, image):
    source.write_text("""\
if (argument(1, 10000) <= 0 || argument(2, 15000) <= 0) { fail(); }
inputFrom(10000);
outputTo(15000);
let byte = read();
while (byte >= 0) { write(byte); byte = read(); }
if (argument(3, 20000) >= 0) { fail(); }
""")
    invoke(compiler, source, "-o", image, "--target", target)
    if runner:
        source_file = root / "вход binary"
        output_file = root / "выход binary"
        source_file.write_bytes(bytes(range(256)) * 32)
        completed = invoke(runner, image, source_file, output_file)
        assert not completed.stdout and not completed.stderr
        assert output_file.read_bytes() == source_file.read_bytes()
        source_file.write_bytes(b"changed")
        interrupted = invoke(runner, image, source_file, output_file, "reject", status=2)
        assert not interrupted.stdout and output_file.read_bytes() != b"changed"
        missing = invoke(runner, image, root / "missing", output_file, status=2)
        assert missing.stderr == b"cannot open file\n", missing
        assert output_file.read_bytes() == bytes(range(256)) * 32

    source.write_text("""\
import { directoryOpen, fileAppend, fileClose, fileCreateIn, fileLock, fileMode,
    fileOpen, fileRenameIn, fileReplace, fileSetMode, fileSize, fileSync, fileTruncate,
    pathMode, pathRemove, pathRename, regularFileOpen } from "std/fs";
import { fileRead, fileWrite, fileWriteAll } from "std/io";

if (argument(1, 1000) < 1 || argument(2, 5000) < 1 || argument(3, 9000) < 1
    || argument(4, 13000) < 1 || argument(5, 17000) < 1) { fail(); }
if (fileOpen(9000) !== -40 || pathMode(9000) / 4096 % 16 !== 8) { fail(); }
const input = regularFileOpen(5000);
const directory = directoryOpen(1000);
if (input < 0 || directory < 0 || fileMode(directory) / 4096 % 16 !== 4
    || fileSize(input) !== 8195 || fileMode(input) / 4096 % 16 !== 8) { fail(); }

copyBytes(21000, "запись.tmp\\0");
copyBytes(22000, "публикация.bin\\0");
copyBytes(23000, "отказ.tmp\\0");
const output = fileCreateIn(directory, 21000);
if (output < 0 || fileCreateIn(directory, 21000) !== -17 || fileLock(output) !== 0) { fail(); }
const buffer = 25000;
let count = fileRead(input, buffer, 4096);
let total = 0;
while (count > 0) {
    if (fileWriteAll(output, buffer, count) !== 0) { fail(); }
    total = total + count;
    count = fileRead(input, buffer, 4096);
}
if (count !== 0 || total !== 8195 || fileClose(input) !== 0 || fileSetMode(output, 384) !== 0
    || fileSync(output) !== 0 || fileClose(output) !== 0 || fileRenameIn(directory, 21000, 22000) !== 0) { fail(); }

memory[buffer] = 256;
if (fileReplace(1000, 22000, 23000, buffer, 1) !== -22) { fail(); }
const append = fileAppend(13000);
memory[buffer] = 33;
if (append < 0 || fileWrite(append, buffer, 1) !== 1 || fileSize(append) !== 8196
    || fileTruncate(append, 8195) !== 0 || fileClose(append) !== 0 || fileClose(directory) !== 0) { fail(); }
if (pathRename(13000, 17000) !== 0 || pathRemove(13000) !== -2) { fail(); }
""")
    for profile in ("debug", "release"):
        flags = ("--release",) if profile == "release" else ()
        invoke(compiler, source, "-o", image, "--target", target, *flags)
        if runner:
            files = root / f"файлы {profile}"
            files.mkdir()
            source_file = files / "вход binary"
            symlink = files / "ссылка"
            published = files / "публикация.bin"
            final = files / "готово binary"
            payload = bytes(range(256)) * 32 + b"\0\xfe\xff"
            source_file.write_bytes(payload)
            symlink.symlink_to(source_file)
            completed = invoke(runner, image, files, source_file, symlink, published, final)
            assert not completed.stdout and not completed.stderr
            assert final.read_bytes() == payload and final.stat().st_mode & 0o777 == 0o600
            assert not published.exists() and not list(files.glob("*.tmp"))
        print(f"{target} {profile} file API BUILT {'RUN PASS' if runner else 'RUN BLOCKED (no runner)'}")


def check_linux_ownership(invoke, compiler, runner, target, root, source, image, ownership):
    (root / "packet.bin").write_bytes(b"007:042:120:055\n\0")
    (root / "empty.bin").touch()
    source.write_text("""\
import { close, openAppend, openCreate, writeBytes } from "std/bytes";
const first = openCreate(Bytes("двоичная запись"));
const original = Bytes("A\\0");
if (writeBytes(use first, original, 0, 2) !== 2 || close(give first) !== 0) { fail(); }
const second = openAppend(Bytes("двоичная запись"));
const appended = Bytes("B");
if (writeBytes(use second, appended, 0, 1) !== 1 || close(give second) !== 0) { fail(); }
""")
    for profile in ("debug", "release"):
        flags = ("--release",) if profile == "release" else ()
        for fixture, expected in (
            (ownership / "owned-bytes.aila", b"bounded packet ok\n"),
            (ownership / "ownership.aila", b"ownership flow ok\n"),
            (source, b""),
        ):
            invoke(compiler, fixture, "-o", image, "--target", target, *flags)
            if runner:
                completed = invoke(runner, image, cwd=root)
                assert completed.stdout == expected and not completed.stderr, completed
        if runner:
            written = root / "двоичная запись"
            assert written.read_bytes() == b"A\0B"
            written.unlink()
        print(f"{target} {profile} ownership BUILT {'RUN PASS' if runner else 'RUN BLOCKED (no runner)'}")
