#!/usr/bin/env python3
import argparse
import csv
import ctypes
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
WARMUP_FRAMES = 8
DEFAULT_FRAMES = 32
MAX_MEASURED_FRAMES = 4096
SAMPLE_COLUMNS = (
    "frame", "total_ms", "layout_ms", "input_ms", "scene_ms", "shaping_ms",
    "raster_ms", "present_ms", "visible", "created",
)


def versioned_libraries():
    gtk = ctypes.CDLL("libgtk-3.so.0")
    gtk_version = ".".join(str(getattr(gtk, f"gtk_get_{part}_version")())
                           for part in ("major", "minor", "micro"))
    harfbuzz = ctypes.CDLL("libharfbuzz.so.0")
    harfbuzz.hb_version_string.restype = ctypes.c_char_p
    fontconfig = ctypes.CDLL("libfontconfig.so.1")
    fc = fontconfig.FcGetVersion()
    return {
        "gtk": gtk_version,
        "harfbuzz": harfbuzz.hb_version_string().decode(),
        "fontconfig": f"{fc // 10000}.{fc // 100 % 100}.{fc % 100}",
    }


def cpu_model():
    for row in Path("/proc/cpuinfo").read_text().splitlines():
        name, _, value = row.partition(":")
        if name.strip() == "model name":
            return value.strip()
    return platform.machine()


def quantiles(values):
    ordered = sorted(values)
    return {"p50": statistics.median(ordered), "p95": ordered[math.ceil(len(ordered) * 0.95) - 1]}


def read_samples(lines, frames):
    reader = csv.DictReader(lines, delimiter="\t")
    if reader.fieldnames != list(SAMPLE_COLUMNS):
        raise ValueError(f"Unexpected frame columns {reader.fieldnames}")
    samples = [{key: int(row[key]) for key in SAMPLE_COLUMNS} for row in reader]
    if [row["frame"] for row in samples] != list(range(1, frames + 1)):
        raise ValueError(f"Expected {frames} measured frames")
    for row in samples:
        phases = ("layout_ms", "input_ms", "scene_ms", "raster_ms", "present_ms")
        if (min(row.values()) < 0 or row["total_ms"] != sum(row[part] for part in phases)
                or row["shaping_ms"] > row["scene_ms"]
                or not row["visible"] <= row["created"] <= row["visible"] + 4):
            raise ValueError(f"Unexpected frame or row counts {row}")
    return samples


def resident_kib(pid_file):
    pid = int(pid_file.read_text())
    try:
        mappings = Path(f"/proc/{pid}/smaps_rollup").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return None
    for row in mappings.splitlines():
        if row.startswith("Rss:"):
            return int(row.split()[1])
    return None


def measure(binary, directory, count, scale, environment, frames=DEFAULT_FRAMES, forward=False, framed=False):
    rss = directory / "rss.txt"
    pid_file = directory / "process.pid"
    option = "--measure" if scale == 100 else "--measure-150"
    timeout = max(120, (frames + WARMUP_FRAMES) // 2)
    command = ["timeout", f"{timeout}s", ROOT / "native/xvfb-gui.sh", "-a", "-s", "-screen 0 1600x1000x24",
               "/usr/bin/time", "-f", "%M", "-o", str(rss),
               "sh", "-c", 'printf "%s\\n" "$$" > "$1"; shift; exec "$@"', "sh", str(pid_file),
               str(binary), option, str(count), str(frames)]
    if forward:
        command.append("--forward")
    if framed:
        command.append("--framed")
    lines = []
    resident_samples = []
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, env=environment) as run:
        for line in run.stdout:
            frame = len(lines)
            lines.append(line)
            if frame == 1 or (frame > 0 and frame % 32 == 0 and frame < frames):
                resident = resident_kib(pid_file)
                if resident is not None:
                    resident_samples.append({"measured_frame": frame, "rss_kib": resident})
        if status := run.wait():
            raise subprocess.CalledProcessError(status, command)
    samples = read_samples(lines, frames)
    return {
        "records": count,
        "scale_percent": scale,
        "peak_rss_kib": int(rss.read_text()),
        "resident_samples_source": "/proc/<pid>/smaps_rollup",
        "resident_samples": resident_samples,
        "milliseconds": {phase: quantiles([row[phase] for row in samples])
                         for phase in SAMPLE_COLUMNS[1:8]},
        "visible_rows": sorted({row["visible"] for row in samples}),
        "created_rows": sorted({row["created"] for row in samples}),
        "sample_values": [[row[column] for column in SAMPLE_COLUMNS] for row in samples],
    }


def main():
    parser = argparse.ArgumentParser(description="Measure frame phases in the live Aila purchases journal.")
    parser.add_argument("--output", type=Path, help="Record the raw samples and summary in a JSON file.")
    parser.add_argument("--frames", type=int, default=DEFAULT_FRAMES,
                        help="Number of measured frames per run, after warmup.")
    parser.add_argument("--forward", action="store_true", help="Page Down through the journal and restart at the top after the last row.")
    parser.add_argument("--framed", action="store_true", help="Include the window title bar and its controls in the frames.")
    args = parser.parse_args()
    if not 1 <= args.frames <= MAX_MEASURED_FRAMES:
        parser.error(f"--frames must be between 1 and {MAX_MEASURED_FRAMES}")
    environment = os.environ.copy()
    environment.pop("WAYLAND_DISPLAY", None)
    environment.update(GDK_BACKEND="x11", GDK_SCALE="1")
    font = subprocess.check_output(["fc-match", "-f", "%{family}\n", "Sans"], text=True).strip()
    compiler = Path(environment.get("AILAC", ROOT / "target/native/ailac"))
    with compiler.open("rb") as stream:
        compiler_sha = hashlib.file_digest(stream, "sha256").hexdigest()
    with tempfile.TemporaryDirectory(prefix="aila-purchases-measure-") as work:
        directory = Path(work)
        target = directory / "build"
        subprocess.run(["native/aila", "build", "--release", "--manifest-path",
                        "examples/gui-purchases/aila.toml", "--target-dir", str(target)],
                       cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
        binary = target / "release" / "gui-purchases"
        cases = []
        for scale in (100, 150):
            small = measure(binary, directory, 32, scale, environment, args.frames, args.forward, args.framed)
            large = measure(binary, directory, 10000, scale, environment, args.frames, args.forward, args.framed)
            if (not args.forward and (small["visible_rows"] != large["visible_rows"]
                                      or small["created_rows"] != large["created_rows"])):
                raise ValueError(f"Grid materialized a different number of rows at {scale}%")
            cases.extend((small, large))
    data = {
        "platform": platform.platform(),
        "cpu": cpu_model(),
        "libraries": versioned_libraries(),
        "display": "Xvfb X11, 1600x1000x24, GDK_SCALE=1",
        "window_logical_pixels": [900, 572 if args.framed else 540],
        "window_chrome": args.framed,
        "font": font,
        "theme": "Compact, Sans",
        "build": "release",
        "compiler_sha256": compiler_sha,
        "scenario": ("Page Down through the journal; Home after the last row" if args.forward
                     else "Alternating Page Down and Page Up") + ", relayout and draw; GDK pump included in present",
        "warmup_frames": WARMUP_FRAMES,
        "measured_frames": args.frames,
        "quantiles": "p50 median; p95 nearest rank",
        "sample_columns": SAMPLE_COLUMNS,
        "cases": cases,
    }
    report = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if args.output is None:
        print(report, end="")
    else:
        args.output.write_text(report)


if __name__ == "__main__":
    main()
