#!/usr/bin/env python3
"""Verify Aila's bidi levels and visual order using the official UCD tests."""

import argparse
from itertools import chain, islice
from pathlib import Path
import re
import struct
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
REPRESENTATIVES = {
    "L": "a", "R": "א", "AL": "ا", "EN": "1", "ES": "+", "ET": "$", "AN": "١",
    "CS": ",", "NSM": "\u0300", "BN": "\u00ad", "B": "\u2029", "S": "\t", "WS": " ", "ON": "&",
    "LRE": "\u202a", "RLE": "\u202b", "LRO": "\u202d", "RLO": "\u202e", "PDF": "\u202c",
    "LRI": "\u2066", "RLI": "\u2067", "FSI": "\u2068", "PDI": "\u2069",
}
PROBE = """
import { BidiDirection, BidiParagraph } from "std/bidi";
import { appendByte, freeze } from "std/bytes";
import { decodeUtf8 } from "std/string";

function emitWord(value: i64) {
    write(value % 256);
    write(value / 256);
}

let direction = read();
while (direction >= 0) {
    const low = read();
    const high = read();
    if (low < 0 || high < 0) { fail(); }
    const size = low + high * 256;
    let mode = BidiDirection.Auto;
    if (direction === 0) { mode = BidiDirection.LeftToRight; }
    else if (direction === 1) { mode = BidiDirection.RightToLeft; }
    const bytes = Buffer.bytes(size);
    let index = 0;
    while (index < size) {
        const value = read();
        if (value < 0) { fail(); }
        appendByte(use bytes, value);
        index = index + 1;
    }
    const text = decodeUtf8(freeze(give bytes));
    const paragraph = new BidiParagraph(view text, mode);
    const line = paragraph.line(0, paragraph.length());
    write(paragraph.baseLevel());
    emitWord(line.length());
    index = 0;
    while (index < line.length()) {
        let level = line.level(index);
        if (level < 0) { level = 255; }
        write(level);
        index = index + 1;
    }
    emitWord(line.visualCount());
    index = 0;
    while (index < line.visualCount()) {
        emitWord(line.logicalIndex(index));
        index = index + 1;
    }
    direction = read();
}
"""


def parse_levels(text: str) -> bytes:
    return bytes(255 if item == "x" else int(item) for item in text.split())


def character_cases(path: Path):
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        data = line.partition("#")[0].strip()
        if data:
            points, direction, base, levels, order = data.split(";")
            text = "".join(chr(int(point, 16)) for point in points.split()).encode("utf-8")
            yield path.name, number, text, int(direction), int(base), parse_levels(levels), tuple(map(int, order.split()))


def class_cases(path: Path):
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        data = line.partition("#")[0].strip()
        if data.startswith("@Levels:"):
            levels = parse_levels(data.split(":", 1)[1])
        elif data.startswith("@Reorder:"):
            order = tuple(map(int, data.split(":", 1)[1].split()))
        elif data and not data.startswith("@"):
            classes, flags = data.split(";")
            text = "".join(REPRESENTATIVES[kind] for kind in classes.split()).encode("utf-8")
            for flag, direction in ((1, 2), (2, 0), (4, 1)):
                if int(flags, 16) & flag:
                    base = direction if direction < 2 else None
                    yield path.name, number, text, direction, base, levels, order


def verify_batch(program: Path, batch) -> int:
    result = subprocess.run(
        [str(program)], input=b"".join(struct.pack("<BH", mode, len(text)) + text
                                        for _, _, text, mode, _, _, _ in batch),
        capture_output=True, timeout=60, check=True,
    )
    offset = 0
    data = result.stdout
    failures = 0
    for filename, number, text, mode, expected_base, expected_levels, expected_order in batch:
        base, length = struct.unpack_from("<BH", data, offset)
        offset += 3
        levels = data[offset:offset + length]
        offset += length
        count, = struct.unpack_from("<H", data, offset)
        offset += 2
        order = struct.unpack_from(f"<{count}H", data, offset)
        offset += count * 2
        if (expected_base is not None and base != expected_base) or levels != expected_levels or order != expected_order:
            failures += 1
            if failures <= 3:
                print(f"{filename}:{number} direction {mode} {text.decode()!a}: "
                      f"{base}, {list(levels)}, {order} != {expected_base}, {list(expected_levels)}, {expected_order}")
    if offset != len(data):
        raise AssertionError("unexpected data at end of bidi probe response")
    return failures


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ucd", type=Path, help="directory containing BidiTest.txt and BidiCharacterTest.txt")
    args = parser.parse_args()
    characters = args.ucd / "BidiCharacterTest.txt"
    classes = args.ucd / "BidiTest.txt"
    version = re.search(r"BidiCharacterTest-(\d+\.\d+\.\d+)\.txt", characters.read_text(encoding="utf-8").splitlines()[0])[1]
    table = ROOT / "stdlib/src/internal/bidi-properties.aila"
    if (f"from Unicode {version}." not in table.read_text(encoding="utf-8").splitlines()[0]
            or not classes.read_text(encoding="utf-8").startswith(f"# BidiTest-{version}.txt")):
        raise ValueError(f"{args.ucd} bidi test versions must match the generated table")
    vectors = chain(character_cases(characters), class_cases(classes))
    with tempfile.TemporaryDirectory(prefix="aila-bidi-") as temporary:
        package = Path(temporary)
        (package / "src").mkdir()
        (package / "src/main.aila").write_text(PROBE, encoding="utf-8")
        manifest = package / "aila.toml"
        manifest.write_text('[package]\nname = "bidi-check"\nversion = "0.1.0"\nmode = "safe"\n')
        subprocess.run(
            [str(ROOT / "native/aila"), "build", "--manifest-path", str(manifest)],
            cwd=ROOT, check=True, timeout=120,
        )
        program = package / "target/debug/bidi-check"
        total = 0
        failures = 0
        while batch := list(islice(vectors, 8192)):
            failures += verify_batch(program, batch)
            total += len(batch)
    if failures:
        raise AssertionError(f"{failures} of {total} cases differ from Unicode {version}")
    print(f"PASS Unicode {version}: {total} bidi cases")


if __name__ == "__main__":
    main()
