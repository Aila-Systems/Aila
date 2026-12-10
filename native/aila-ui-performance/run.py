#!/usr/bin/env python3
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
DEMO = "examples/aila-ui-demo"


def fail(message, status=1):
    print(message, file=sys.stderr)
    raise SystemExit(status)


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def git(*args):
    return subprocess.check_output(["git", "-C", ROOT, *args], text=True).strip()


def prerequisites(host, browser):
    commands = ["kwin_wayland", "Xvfb", "Xwayland", "xvfb-run", "xauth", "dbus-run-session", "xdotool", "timeout"]
    modules = ["PIL"]
    if host in ("browser", "both"):
        commands.append(browser)
        modules.append("websocket")
    for name in commands:
        if not shutil.which(name):
            fail(f"SKIP Aila UI performance (missing {name})", 77)
    for name in modules:
        try:
            __import__(name)
        except ImportError:
            fail(f"SKIP Aila UI performance (missing Python module {name})", 77)
    for library in ("libX11.so.6", "libXtst.so.6"):
        try:
            ctypes.CDLL(library)
        except OSError:
            fail(f"SKIP Aila UI performance (missing {library})", 77)


def archive(revision, work):
    source = work / "source"
    source.mkdir()
    with subprocess.Popen(["git", "-C", ROOT, "archive", revision], stdout=subprocess.PIPE) as stream:
        with stream.stdout:
            subprocess.run(["tar", "-xf", "-", "-C", source], stdin=stream.stdout, check=True)
        if stream.wait() != 0:
            fail(f"Could not archive source revision {revision}")
    return source


def build(source, work, gtk_program, host):
    aila = ROOT / "native/aila"
    server, wasm = None, None
    with (work / "build.log").open("w") as log:
        try:
            if gtk_program is None or host in ("browser", "both"):
                subprocess.run([aila, "build", "--release", "--manifest-path", f"{DEMO}/aila.toml",
                                "--target-dir", work / "build"], cwd=source, stdout=log,
                               stderr=subprocess.STDOUT, check=True)
                server = (work / "build/release/aila-ui-demo").resolve(strict=True)
            if host in ("browser", "both"):
                wasm = work / "demo.wasm"
                subprocess.run([aila, "compile", f"{DEMO}/src/browser-actions.aila", wasm,
                                "--target", "wasm32-unknown-unknown"], cwd=source, stdout=log,
                               stderr=subprocess.STDOUT, check=True)
        except subprocess.CalledProcessError:
            fail(f"Aila UI catalog build failed. See {work / 'build.log'}")
    return gtk_program or server, server, wasm


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def isolated_session(config_path, work, display, output):
    local_env = dict(os.environ, LIBGL_ALWAYS_SOFTWARE="1", AILA_UI_PERF_CONFIG=str(config_path))
    for directory in ("config", "cache", "data", "state"):
        folder = work / directory
        folder.mkdir(mode=0o700)
        local_env[f"XDG_{directory.upper()}_HOME"] = str(folder)

    selection = ["-n", str(display)] if display else ["-a"]
    width, height = output
    check = f'"{sys.executable}" -B "{HERE / "check.py"}"'
    kwin = [
        "kwin_wayland", "--socket", "aila-wm-performance", "--width", str(width), "--height", str(height),
        "--xwayland", "--no-lockscreen", "--no-kactivities", "--inputmethod", "/usr/bin/true",
        "--exit-with-session", check,
    ]
    command = [
        "timeout", "360s", ROOT / "native/xvfb-gui.sh", *selection, "-s", f"-screen 0 {width + 130}x{height + 120}x24",
        "sh", "-c",
        'export QT_QPA_PLATFORM=xcb AILA_PARITY_OUTER_DISPLAY="$DISPLAY"; exec "$@" --x11-display "$DISPLAY"',
        "sh", *kwin,
    ]
    with (work / "compositor.log").open("w") as log:
        result = subprocess.run(command, env=local_env, stdout=log, stderr=subprocess.STDOUT)
    return result.returncode


def arguments():
    parser = argparse.ArgumentParser(prog="native/check-aila-ui-performance.sh",
                                     description="Measure correctly displayed catalog frames in isolated GTK and Chromium windows.")
    parser.add_argument("--ref", help="Build and use a Git snapshot instead of the working tree")
    parser.add_argument("--host", choices=("both", "gtk", "browser"), default="both")
    parser.add_argument("--launch", action="store_true", help="Measure fresh and repeat catalogue process launches only")
    parser.add_argument("--samples", type=positive_int, default=5, help="timed trials per scenario, default 5")
    parser.add_argument("--scale", type=int, choices=(100, 150, 200), default=200,
                        help="physical output scale for the same catalog, default 200")
    parser.add_argument("--gtk-program", type=Path, help="Use this prebuilt GTK catalog binary")
    parser.add_argument("--reference", type=Path, help="Require sampled GTK pixels to match this control PNG")
    parser.add_argument("--browser", default=os.environ.get("AILA_CHROMIUM", "chromium-browser"))
    parser.add_argument("--display", type=positive_int, default=os.environ.get("AILA_UI_X_DISPLAY") or None,
                        help="Xvfb display number, default first available")
    args = parser.parse_args()
    if args.host == "browser" and (args.gtk_program or args.reference):
        parser.error("--gtk-program and --reference apply to GTK")
    if args.launch and args.reference:
        parser.error("--launch calibrates its own initial-frame images and cannot use --reference")
    for field in ("gtk_program", "reference"):
        path = getattr(args, field)
        if path:
            if not path.is_file() or (field == "gtk_program" and not os.access(path, os.X_OK)):
                parser.error(f"Cannot use {path}")
            setattr(args, field, path.resolve())
    return args


def main():
    args = arguments()
    prerequisites(args.host, args.browser)
    target = ROOT / "target/aila-ui-work"
    target.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="performance.", dir=target))
    print(f"Aila UI performance evidence: {work}", flush=True)
    revision = git("rev-parse", "--verify", "--end-of-options", f"{args.ref or 'HEAD'}^{{commit}}")
    source = archive(revision, work) if args.ref else ROOT
    gtk_program, server, wasm = build(source, work, args.gtk_program, args.host)
    scale = args.scale / 100
    output = [1920 * args.scale // 100, 1080 * args.scale // 100]
    config = {
        "output": str(work), "source": str(source), "host": args.host, "samples": args.samples,
        "gtk_program": str(gtk_program) if args.host != "browser" else None,
        "server": str(server) if args.host != "gtk" else None, "wasm": str(wasm) if wasm else None,
        "reference": str(args.reference) if args.reference else None, "browser": args.browser,
        "scale": scale, "output_physical": output, "launch": args.launch,
    }
    config_path = work / "run.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    provenance = {
        "revision": revision, "working_tree": not bool(args.ref),
        "working_tree_status": git("status", "--short") if not args.ref else None,
        "output_physical": output, "scale": scale, "software_renderer": True,
        "gtk_sha256": sha256(gtk_program) if args.host != "browser" else None,
        "gtk_native_sha256": {file.name: sha256(file) for file in sorted(gtk_program.parent.glob("*.so"))}
        if args.host != "browser" else {},
        "server_sha256": sha256(server) if args.host != "gtk" else None,
        "wasm_sha256": sha256(wasm) if wasm else None,
        "browser_version": subprocess.check_output([args.browser, "--version"], text=True).strip()
        if args.host != "gtk" else None,
    }
    (work / "provenance.json").write_text(json.dumps(provenance, indent=2) + "\n")
    outcome = isolated_session(config_path, work, args.display, output)
    if outcome != 0 or not (work / "complete").is_file():
        fail(f"Aila UI performance run ended before all checks passed. See {work / 'compositor.log'}")
    print(f"PASS benchmark. See {work / 'compositor.log'}")


if __name__ == "__main__":
    main()
