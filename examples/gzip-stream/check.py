import gzip
import hashlib
import os
from pathlib import Path
import resource
import select
import subprocess
import sys
import tempfile
import zlib


program = Path(sys.argv[1]).resolve()


def run(arguments, data, **options):
    return subprocess.run(
        [program, *map(str, arguments)], input=data, capture_output=True, timeout=20, **options
    )


def succeeded(result):
    assert result.returncode == 0 and result.stderr == b"", (result.returncode, result.stderr)
    return result.stdout


def failed(result, diagnostic):
    assert result.returncode == 2 and diagnostic in result.stderr, (result.returncode, result.stderr)
    return result.stdout


payload = (bytes(range(256)) + "ёж, кот\n".encode()) * 24
empty = gzip.compress(b"", mtime=0)
for block in (1, 7, 16384):
    encoded = succeeded(run(["compress", len(payload), len(payload), block], payload))
    assert gzip.decompress(encoded) == payload
    assert succeeded(run(["compress", len(payload), len(encoded), block], payload)) == encoded
    assert succeeded(run(["decompress", len(encoded), len(payload), block], encoded)) == payload

    members = empty + encoded + gzip.compress(b"last\n", mtime=0) + empty
    assert succeeded(run(["decompress", len(members), len(payload) + 5, block], members)) == payload + b"last\n"
    assert succeeded(run(["decompress", len(empty), 0, block], empty)) == b""
    assert gzip.decompress(succeeded(run(["compress", 0, len(empty), block], b""))) == b""

    observed = succeeded(run(["digest", len(payload), block], payload))
    expected = f"crc32 {zlib.crc32(payload):08x}\nsha256 {hashlib.sha256(payload).hexdigest()}\n".encode()
    assert observed == expected, observed

    crc_damage = encoded[:-8] + bytes([encoded[-8] ^ 1]) + encoded[-7:]
    for invalid in (b"", encoded[:-1], crc_damage, encoded + b"x"):
        failed(run(["decompress", len(invalid), len(payload), block], invalid), b"invalid gzip stream")
    failed(run(["decompress", len(encoded) - 1, len(payload), block], encoded), b"input limit exceeded")
    output = failed(run(["decompress", len(encoded), len(payload) - 1, block], encoded), b"output limit exceeded")
    assert len(output) <= len(payload) - 1 and payload.startswith(output), len(output)

bomb = gzip.compress(b"x" * (256 * 1024), mtime=0)
output = failed(run(["decompress", len(bomb), 1024], bomb), b"output limit exceeded")
assert len(output) <= 1024 and output == b"x" * len(output)


def limit_address_space():
    limit = 64 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))


with subprocess.Popen(
    [program, "decompress", str(len(bomb)), str(256 * 1024)], stdin=subprocess.PIPE,
    stdout=subprocess.PIPE, stderr=subprocess.PIPE, preexec_fn=limit_address_space,
) as child:
    try:
        child.stdin.write(bomb[:-8])
        child.stdin.flush()
        ready = select.select([child.stdout], [], [], 10)[0]
        assert ready, "decoded output must arrive before the checksum and EOF"
        first = os.read(child.stdout.fileno(), 4096)
        assert first and first == b"x" * len(first)
        tail, diagnostic = child.communicate(bomb[-8:], timeout=10)
        assert child.returncode == 0 and not diagnostic, (child.returncode, diagnostic)
        assert len(tail) + len(first) == 256 * 1024 and tail == b"x" * len(tail)
    finally:
        if child.poll() is None:
            child.kill()

with tempfile.TemporaryDirectory(prefix="ailang-gzip-stream-") as directory:
    base = Path(directory)
    output_directory = base / "output"
    output_directory.mkdir()
    content = b"names are metadata"
    compressed = gzip.compress(content, mtime=0)
    assert compressed[3] == 0
    named = compressed[:3] + b"\x08" + compressed[4:10] + b"../outside.txt\x00" + compressed[10:]
    assert succeeded(run(["decompress", len(named), len(content)], named, cwd=output_directory)) == content
    assert sorted(base.iterdir()) == [output_directory]
    assert list(output_directory.iterdir()) == []

print("PASS gzip-stream: exact limits, 64 MiB streaming, CRC rejection, no path extraction, CRC32 and SHA-256")
