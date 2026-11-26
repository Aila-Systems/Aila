from pathlib import Path
import os
import stat
import struct
import subprocess
import sys
import tempfile
import warnings
import zipfile


program = Path(sys.argv[1]).resolve()


def write_zip(path, entries):
    with zipfile.ZipFile(path, mode="w") as archive:
        for item, payload, compression in entries:
            archive.writestr(item, payload, compress_type=compression)


def run(path, target, expanded_limit, archive_limit=None):
    options = [program, path, target, str(expanded_limit)]
    if archive_limit is not None:
        options.append(str(archive_limit))
    return subprocess.run(options, capture_output=True, timeout=20)


def expect_failure(result, explanation):
    assert result.returncode == 2, (result.returncode, result.stdout, result.stderr)
    assert result.stdout == b"" and explanation in result.stderr, result


def stored(name, data):
    return name, data, zipfile.ZIP_STORED


def deflated(name, data):
    return name, data, zipfile.ZIP_DEFLATED


def stored_member_offset(path, member_name):
    with zipfile.ZipFile(path) as archive:
        return archive.getinfo(member_name).header_offset


def assert_empty(directory):
    assert list(directory.iterdir()) == [], list(directory.iterdir())


with tempfile.TemporaryDirectory(prefix="ailang-zip-flat-") as directory:
    root = Path(directory)
    target = root / "target"
    target.mkdir()
    archive = root / "archive.zip"
    outside = root / "outside.txt"
    outside.write_bytes(b"outside sentinel")
    payload = (bytes(range(256)) + b"\0\xff" + "тест\n".encode()) * 384
    entries = [stored("note.txt", b"hello"), deflated("данные.bin", payload), deflated("empty", b"")]
    exact = len(payload) + 5

    write_zip(archive, entries)
    result = run(archive, target, exact, archive.stat().st_size)
    assert result.returncode == 0 and result.stderr == b"", result
    assert result.stdout == f"3 files, {exact} bytes\n".encode()
    assert {path.name: path.read_bytes() for path in target.iterdir()} == {
        "note.txt": b"hello", "данные.bin": payload, "empty": b"",
    }
    for path in target.iterdir():
        path.unlink()

    result = run(archive, target, exact - 1)
    expect_failure(result, b"ZIP expanded limit exceeded")
    assert_empty(target)
    result = run(archive, target, exact, archive.stat().st_size - 1)
    expect_failure(result, b"ZIP archive or entry-count limit exceeded")
    assert_empty(target)

    for bad_name in ("../outside.txt", str(outside), "nested/file", r"C:\outside.txt",
                     r"..\outside.txt", ".", ".."):
        write_zip(archive, [stored("valid-first", b"not published"), stored(bad_name, b"trap")])
        result = run(archive, target, 1024)
        expect_failure(result, b"unsafe ZIP member name")
        assert outside.read_bytes() == b"outside sentinel"
        assert_empty(target)

    for kind in (stat.S_IFLNK, stat.S_IFIFO, stat.S_IFCHR, stat.S_IFDIR):
        entry = zipfile.ZipInfo("typed-member")
        entry.create_system = 3
        entry.external_attr = (kind | 0o700) << 16
        write_zip(archive, [stored("valid-first", b"unpublished"), stored(entry, b"../outside.txt")])
        result = run(archive, target, 1024)
        expect_failure(result, b"unsupported ZIP member")
        assert_empty(target)
        assert outside.read_bytes() == b"outside sentinel"

    symlink = target / "destination-link"
    symlink.symlink_to(outside)
    write_zip(archive, [stored("valid-first", b"unpublished"), deflated(symlink.name, b"wrong")])
    result = run(archive, target, 1024)
    expect_failure(result, b"destination is a symbolic link")
    assert symlink.is_symlink() and outside.read_bytes() == b"outside sentinel"
    assert list(target.iterdir()) == [symlink]
    symlink.unlink()

    hardlink = target / "hardlink"
    os.link(outside, hardlink)
    write_zip(archive, [stored("valid-first", b"unpublished"), stored(hardlink.name, b"wrong")])
    result = run(archive, target, 1024)
    expect_failure(result, b"existing destination")
    assert outside.read_bytes() == hardlink.read_bytes() == b"outside sentinel"
    assert list(target.iterdir()) == [hardlink]
    hardlink.unlink()

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        write_zip(archive, [stored("same", b"one"), stored("same", b"two")])
    expect_failure(run(archive, target, 10), b"duplicate ZIP member")
    assert_empty(target)

    for member in (stored("second", b"bad CRC"), deflated("second", payload)):
        write_zip(archive, [stored("valid-first", b"unpublished"), member])
        offset = stored_member_offset(archive, "second")
        corrupt = bytearray(archive.read_bytes())
        name_size, extra_size = struct.unpack_from("<HH", corrupt, offset + 26)
        corrupt[offset + 30 + name_size + extra_size] ^= 1
        archive.write_bytes(corrupt)
        expect_failure(run(archive, target, len(payload) + 1024), b"damaged ZIP")
        assert_empty(target)

    write_zip(archive, [stored("valid-first", b"unchanged")])
    offset = stored_member_offset(archive, "valid-first")
    corrupt = bytearray(archive.read_bytes())
    corrupt[offset + 30] = ord("x")
    archive.write_bytes(corrupt)
    expect_failure(run(archive, target, 1024), b"damaged ZIP")
    assert_empty(target)

    write_zip(archive, [stored("valid-first", b"unchanged")])
    corrupt = bytearray(archive.read_bytes())
    struct.pack_into("<I", corrupt, len(corrupt) - 6, 0xFFFFFFFF)
    archive.write_bytes(corrupt)
    expect_failure(run(archive, target, 1024), b"damaged ZIP")
    assert_empty(target)

    write_zip(archive, [deflated("excess", b"x" * (256 * 1024))])
    expect_failure(run(archive, target, 4096), b"ZIP expanded limit exceeded")
    assert_empty(target)

    write_zip(archive, [stored(str(index), b"") for index in range(129)])
    expect_failure(run(archive, target, 0), b"ZIP archive or entry-count limit exceeded")
    assert_empty(target)

print("PASS zip-flat: exact limits, atomic output, path/link/type rejection, bad CRC and expansion caps")
