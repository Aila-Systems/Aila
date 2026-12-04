#!/usr/bin/env python3
"""Check the Aila display list through the real Cairo/PangoCairo adapter."""

from pathlib import Path
import struct
import subprocess
import tempfile
import zlib


ROOT = Path(__file__).resolve().parents[1]


def pixels(path: Path, expected):
    data = path.read_bytes()
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    offset = 8
    compressed = bytearray()
    width = height = channels = 0
    while offset < len(data):
        length = struct.unpack_from(">I", data, offset)[0]
        kind = data[offset + 4 : offset + 8]
        chunk = data[offset + 8 : offset + 8 + length]
        offset += length + 12
        if kind == b"IHDR":
            width, height, depth, color, *_ = struct.unpack(">IIBBBBB", chunk)
            assert depth == 8 and color in (2, 6)
            channels = 3 if color == 2 else 4
        elif kind == b"IDAT":
            compressed.extend(chunk)
        elif kind == b"IEND":
            break
    assert (width, height) == expected, (width, height, expected)
    stream = zlib.decompress(compressed)
    stride = width * channels
    previous = bytearray(stride)
    rows = []
    index = 0
    for _ in range(height):
        filtering = stream[index]
        index += 1
        row = bytearray(stream[index : index + stride])
        index += stride
        for column in range(stride):
            left = row[column - channels] if column >= channels else 0
            above = previous[column]
            upper_left = previous[column - channels] if column >= channels else 0
            if filtering == 1:
                row[column] = (row[column] + left) & 255
            elif filtering == 2:
                row[column] = (row[column] + above) & 255
            elif filtering == 3:
                row[column] = (row[column] + (left + above) // 2) & 255
            elif filtering == 4:
                estimate = left + above - upper_left
                distances = (abs(estimate - left), abs(estimate - above), abs(estimate - upper_left))
                chosen = (left, above, upper_left)[distances.index(min(distances))]
                row[column] = (row[column] + chosen) & 255
            else:
                assert filtering == 0
        rows.append(row)
        previous = row
    return channels, rows


def color(channels, rows, x, y):
    return tuple(rows[y][x * channels : x * channels + 3])


def main():
    with tempfile.TemporaryDirectory(prefix="aila-gui-headless-") as temporary:
        directory = Path(temporary)
        for profile in ("debug", "release"):
            for scale, expected in (("100", (480, 240)), ("150", (720, 360))):
                output = directory / f"{profile}-{scale}.png"
                command = [str(ROOT / "native/aila"), "run", "--manifest-path", "packages/gui/aila.toml",
                           "--target-dir", str(directory / "build")]
                if profile == "release":
                    command.append("--release")
                command.extend(("--", str(output)))
                if scale == "150":
                    command.append("--scale-150")
                subprocess.run(command, cwd=ROOT, check=True, capture_output=True, timeout=60)
                channels, rows = pixels(output, expected)
                assert color(channels, rows, 0, 0) == (238, 243, 239)
                if scale == "100":
                    assert color(channels, rows, 100, 180) == (255, 255, 255)
                    assert color(channels, rows, 440, 200) == (214, 226, 217)
                    assert color(channels, rows, 450, 200) == (238, 243, 239)
                    dark_region = ((56, 320), (64, 105))
                else:
                    assert color(channels, rows, 150, 270) == (255, 255, 255)
                    assert color(channels, rows, 660, 300) == (214, 226, 217)
                    assert color(channels, rows, 675, 300) == (238, 243, 239)
                    dark_region = ((84, 480), (96, 158))
                (x0, x1), (y0, y1) = dark_region
                dark = sum(all(component < 100 for component in color(channels, rows, x, y))
                           for y in range(y0, y1) for x in range(x0, x1))
                assert dark > 100, (profile, scale, dark)
                print(f"PASS GUI {profile} {scale}%: {expected[0]}x{expected[1]} Cairo/Pango, clip and text")


if __name__ == "__main__":
    main()
