#!/usr/bin/env python3
"""Compare GPU packets from the current purchases scene with its software PNG."""

import argparse
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CASES = (
    ("", (900, 540), (900, 572)),
    ("", (3840, 2128), (3840, 2160)),
    ("-150", (900, 540), (1350, 858)),
    ("-150", (2560, 1408), (3840, 2160)),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", default="surfaceless", help="EGL device index or surfaceless")
    args = parser.parse_args()
    environment = os.environ.copy()
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "DBUS_SESSION_BUS_ADDRESS"):
        environment.pop(name, None)
    environment.update(GDK_BACKEND="invalid", GTK_USE_PORTAL="0")
    pixels = runpy.run_path(str(ROOT / "native/check-gui-headless.py"))["pixels"]

    def run(command):
        subprocess.run(command, cwd=ROOT, env=environment, timeout=60, check=True)

    with tempfile.TemporaryDirectory(prefix="aila-gpu-purchases-") as directory:
        output = Path(directory)
        checker = output / "check-atlas"
        flags = subprocess.check_output(
            ["pkg-config", "--cflags", "--libs", "egl", "glesv2"], text=True
        ).split()
        run([*shlex.split(environment.get("CC", "cc")), "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
             "native/check-gui-gpu-atlas.c", "packages/gui/native/gpu-atlas.c", *flags, "-o", checker])
        build = output / "build"
        run([ROOT / "native/aila", "build", "--release", "--manifest-path", "examples/gui-purchases/aila.toml",
             "--target-dir", build])
        program = build / "release/gui-purchases"
        for index, (suffix, dimensions, expected) in enumerate(CASES):
            packet = output / f"{index}.bin"
            png = output / f"{index}.png"
            rgba = output / f"{index}.rgba"
            size = tuple(map(str, dimensions))
            run([program, f"--gpu-packet{suffix}", packet, *size])
            run([program, f"--png{suffix}", png, *size])
            _, rows = pixels(png, expected)
            rgba.write_bytes(b"".join(rows))
            run([checker, args.device, packet, rgba])


if __name__ == "__main__":
    main()
