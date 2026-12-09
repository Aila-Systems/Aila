#!/usr/bin/env python3
"""Decode Aila's own RGBA PNG output at 100% and 150%."""

from pathlib import Path
import struct
import subprocess
import tempfile
import zlib


ROOT = Path(__file__).resolve().parents[1]


def pixels(path: Path, expected: tuple[int, int]) -> bytes:
    png = path.read_bytes()
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    offset = 8
    compressed = bytearray()
    dimensions = None
    ended = False
    while offset < len(png):
        assert offset + 12 <= len(png)
        length = struct.unpack_from(">I", png, offset)[0]
        kind = png[offset + 4 : offset + 8]
        payload = png[offset + 8 : offset + 8 + length]
        assert len(payload) == length
        checksum = struct.unpack_from(">I", png, offset + 8 + length)[0]
        assert zlib.crc32(kind + payload) == checksum, kind
        offset += length + 12
        if kind == b"IHDR":
            width, height, depth, color, compression, filtering, interlace = struct.unpack(
                ">IIBBBBB", payload
            )
            assert (width, height) == expected
            assert (depth, color, compression, filtering, interlace) == (8, 6, 0, 0, 0)
            dimensions = (width, height)
        elif kind == b"IDAT":
            compressed.extend(payload)
        elif kind == b"IEND":
            ended = True
            break
    assert ended and offset == len(png) and dimensions == expected
    width, height = dimensions
    raw = zlib.decompress(compressed)
    stride = width * 4 + 1
    assert len(raw) == stride * height
    assert all(raw[row * stride] == 0 for row in range(height))
    return raw


def color(raw: bytes, width: int, x: int, y: int) -> tuple[int, ...]:
    offset = y * (width * 4 + 1) + 1 + x * 4
    return tuple(raw[offset : offset + 4])


def main() -> None:
    target = ROOT / "target"
    target.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aila-gui-raster-", dir=target) as temporary:
        directory = Path(temporary)
        for mode, fixture, size, background, border, center in (
            ("--native-raster", "raster-100.png", (64, 48), (0, 0), (8, 8), (32, 24)),
            ("--native-raster-150", "raster-150.png", (96, 72), (0, 0), (12, 12), (48, 36)),
        ):
            outputs = [directory / f"{mode[2:]}-first.png", directory / f"{mode[2:]}-repeat.png"]
            for output in outputs:
                subprocess.run(
                    [str(ROOT / "native/aila"), "run", "--manifest-path", "packages/graphics/aila.toml", "--target-dir", str(directory / "build"),
                     "--", str(output), mode],
                    cwd=ROOT, check=True, capture_output=True, timeout=60,
                )
            assert outputs[0].read_bytes() == outputs[1].read_bytes()
            assert outputs[0].read_bytes() == (ROOT / "packages/graphics/fixtures" / fixture).read_bytes()
            raw = pixels(outputs[0], size)
            assert color(raw, size[0], *background) == (238, 243, 239, 255)
            assert color(raw, size[0], *border) == (28, 54, 72, 255)
            assert color(raw, size[0], *center)[3] == 255
            assert color(raw, size[0], *center) != color(raw, size[0], *background)
            print(f"PASS Aila raster PNG {size[0]}x{size[1]}: CRC, zlib, pixels, repeatability")

        for mode, size, scale in (
            ("--native-text", (240, 96), 1.0),
            ("--native-text-150", (360, 144), 1.5),
        ):
            outputs = [directory / f"{mode[2:]}-first.png", directory / f"{mode[2:]}-repeat.png"]
            for output in outputs:
                subprocess.run(
                    [str(ROOT / "native/aila"), "run", "--manifest-path", "packages/graphics/aila.toml", "--target-dir", str(directory / "build"),
                     "--", str(output), mode],
                    cwd=ROOT, check=True, capture_output=True, timeout=60,
                )
            assert outputs[0].read_bytes() == outputs[1].read_bytes()
            raw = pixels(outputs[0], size)
            assert color(raw, size[0], 0, 0) == (238, 243, 239, 255)
            for top, bottom in ((15, 42), (45, 74)):
                ink_pixels = sum(
                    color(raw, size[0], x, y) == (28, 54, 72, 255)
                    for y in range(int(top * scale), int(bottom * scale))
                    for x in range(int(16 * scale), int(210 * scale))
                )
                assert ink_pixels > 10, (mode, top, ink_pixels)
            print(f"PASS Aila text PNG {size[0]}x{size[1]}: CRC, two lines, repeatability")


if __name__ == "__main__":
    main()
