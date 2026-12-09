#!/usr/bin/env python3
"""Compare CSS-themed Aila scenes in headless PNG and live GTK windows."""

import os
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]

CAPTURE = r"""
set -eu
program=$1
window_mode=$2
theme=$3
work=$4
width=$5
height=$6
"$program" "$window_mode" "$theme" > "$work/out" 2> "$work/err" &
pid=$!
trap 'kill "$pid" 2>/dev/null || :; wait "$pid" 2>/dev/null || :' EXIT
window=$(timeout 8s xdotool search --sync --onlyvisible --name '^Aila form$')
compare_frame() {
    expected=$1
    attempt=0
    while [ "$attempt" -lt 50 ]; do
        import -window "$window" "$work/current.png"
        magick "$work/current.png" -depth 8 rgba:- > "$work/current.rgba"
        if cmp -s "$work/current.rgba" "$work/$expected.rgba"; then return; fi
        attempt=$((attempt + 1))
        sleep 0.1
    done
    printf 'CSS frame does not match %s\n' "$expected" >&2
    cat "$work/err" >&2
    exit 1
}
compare_frame wide
xdotool windowsize "$window" "$width" "$height"
compare_frame narrow
xdotool windowfocus --sync "$window"
xdotool key --delay 100 Tab Tab Tab Return
compare_frame popup
xdotool key Escape Escape
wait "$pid"
trap - EXIT
"""


def run(*args, environment=None):
    result = subprocess.run(
        args, cwd=ROOT, capture_output=True, timeout=60, env=environment,
    )
    if result.returncode:
        raise RuntimeError(
            f"{args[0]} returned {result.returncode}\n"
            f"{result.stdout.decode(errors='replace')}"
            f"{result.stderr.decode(errors='replace')}"
        )
    return result.stdout


def rgba(path):
    return run("magick", path, "-depth", "8", "rgba:-")


def pixel(frame, width, x, y):
    offset = (y * width + x) * 4
    return tuple(frame[offset:offset + 4])


def main():
    environment = os.environ.copy()
    environment.pop("DISPLAY", None)
    environment.pop("WAYLAND_DISPLAY", None)
    environment.update(GDK_BACKEND="x11", GDK_SCALE="1")
    target = ROOT / "target"
    target.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aila-gui-css-", dir=target) as directory:
        work = Path(directory)
        build = work / "build"
        run(ROOT / "native/aila", "build", "--manifest-path", "examples/gui-form/aila.toml", "--target-dir", build)
        gui = build / "debug/gui-form"
        theme = work / "custom.css"
        baseline = (ROOT / "packages/gui/theme/default.css").read_text()
        custom = baseline.replace("--surface: #ffffff;", "--surface: #dce8f0;")
        custom = custom.replace("--row-height: 36px;", "--row-height: 42px;")
        custom += """
button { background: linear-gradient(to right, #a03000 0%, #ffc000 100%);
         border-width: 2px; }
text-field { background: radial-gradient(circle closest-side, #ffffff 0%, #006b70 100%);
             font-family: "DejaVu Sans"; font-weight: 600; font-size: 19px; padding: 18px; }
"""
        theme.write_text(custom)
        for percent in (100, 150):
            capture = work / str(percent)
            capture.mkdir()
            suffix = "" if percent == 100 else "-150"
            width = 400 * percent // 100
            height = 360 * percent // 100
            for state in ("wide", "narrow", "popup"):
                output = capture / f"{state}.png"
                run(gui, output, f"--form-{state}{suffix}", theme, environment=environment)
                (capture / f"{state}.rgba").write_bytes(rgba(output))
            wide = (capture / "wide.rgba").read_bytes()
            assert len(wide) == width * 2 * height * 4

            def sample(x, y):
                return pixel(wide, width * 2, x * percent // 100, y * percent // 100)

            assert sample(400, 4) == (220, 232, 240, 255)
            assert sample(5, 95) != sample(134, 95), "linear gradient missing"
            assert sample(200, 130) != sample(485, 130), "radial gradient missing"
            assert sample(200, 130) == (0, 107, 112, 255), "wrong radial gradient boundary"

            run(ROOT / "native/xvfb-gui.sh", "-a", "-s", "-screen 0 1600x1000x24", "sh", "-c",
                CAPTURE, "sh", gui, f"--form-window{suffix}", theme, capture,
                str(width), str(height), environment=environment)
            assert (capture / "err").read_bytes() == b""
            assert b"FORM CLOSED" in (capture / "out").read_bytes()
            print(f"PASS CSS {percent}%: palette, linear/radial gradients, exact wide/narrow/popup frames")

        broken = work / "bad.css"
        broken.write_text("button { color: #000000; }\nunknown { color: #ffffff; }\n")
        result = subprocess.run((gui, work / "bad.png", "--form-wide", broken), cwd=ROOT,
                                env=environment, capture_output=True, timeout=10)
        assert result.returncode != 0
        assert f"{broken}:2: unsupported CSS selector".encode() in result.stderr
        assert not (work / "bad.png").exists()
        print("PASS CSS diagnostics: source path and declaration line")


if __name__ == "__main__":
    main()
