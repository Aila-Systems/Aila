#!/usr/bin/env python3
"""Verify Aila's UTF-8 byte boundaries against GraphemeBreakTest.txt."""

import argparse
from pathlib import Path
import re
import struct
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PROBE = """
import { GraphemeBoundaries } from "std/grapheme";
import { appendByte, freeze } from "std/bytes";
import { decodeUtf8 } from "std/string";

function emitU16(value: i64) {
    write(value % 256);
    write(value / 256);
}

let first = read();
while (first >= 0) {
    const high = read();
    if (high < 0) { fail(); }
    const size = first + high * 256;
    const input = Buffer.bytes(size);
    let index = 0;
    while (index < size) {
        const byte = read();
        if (byte < 0) { fail(); }
        appendByte(use input, byte);
        index = index + 1;
    }
    const text = decodeUtf8(freeze(give input));
    const boundaries = new GraphemeBoundaries(view text);
    emitU16(boundaries.count() + 1);
    index = 0;
    while (index <= boundaries.count()) {
        emitU16(boundaries.at(index));
        index = index + 1;
    }
    first = read();
}
"""


def cases(lines):
    yield 0, b"", [0]
    for line_number, line in enumerate(lines, 1):
        body = line.partition("#")[0].split()
        if not body:
            continue
        text = bytearray()
        boundaries = []
        for token in body:
            if token == "÷":
                boundaries.append(len(text))
            elif token != "×":
                text.extend(chr(int(token, 16)).encode("utf-8"))
        yield line_number, bytes(text), boundaries


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    args = parser.parse_args()
    lines = args.corpus.read_text(encoding="utf-8").splitlines()
    version = re.search(r"GraphemeBreakTest-(\d+\.\d+\.\d+)\.txt", lines[0])[1]
    table = ROOT / "stdlib/src/internal/grapheme-properties.aila"
    if f"from Unicode {version}." not in table.read_text(encoding="utf-8").splitlines()[0]:
        raise ValueError(f"{args.corpus} version does not match the generated tables")
    vectors = list(cases(lines))

    with tempfile.TemporaryDirectory(prefix="aila-graphemes-") as work:
        package = Path(work)
        (package / "src").mkdir()
        (package / "src/main.aila").write_text(PROBE, encoding="utf-8")
        manifest = package / "aila.toml"
        manifest.write_text('[package]\nname = "grapheme-check"\nversion = "0.1.0"\nmode = "safe"\n')
        subprocess.run(
            [str(ROOT / "native/aila"), "build", "--manifest-path", str(manifest)],
            cwd=ROOT, check=True, timeout=120,
        )
        result = subprocess.run(
            [str(package / "target/debug/grapheme-check")],
            input=b"".join(struct.pack("<H", len(data)) + data for _, data, _ in vectors),
            capture_output=True, timeout=60,
        )
        if result.returncode:
            raise RuntimeError(f"Aila probe failed with {result.returncode}: {result.stderr.decode()}")
        response = result.stdout
    offset = 0
    for number, data, expected in vectors:
        count, = struct.unpack_from("<H", response, offset)
        actual = list(struct.unpack_from(f"<{count}H", response, offset + 2))
        if actual != expected:
            raise AssertionError(f"{args.corpus}:{number} {data!r}: {actual} != {expected}")
        offset += 2 + count * 2
    if offset != len(response):
        raise AssertionError("unexpected data at end of grapheme probe response")
    print(f"PASS Unicode {version}: {len(vectors) - 1} official cases plus empty UTF-8 input")


if __name__ == "__main__":
    main()
