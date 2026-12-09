import os
from pathlib import Path
import re
import subprocess
import sys
import time

from PIL import Image, ImageChops


PRESENTED = re.compile(r"AILA_GUI_PRESENT (\d+) (\d+)")


def command(*args):
    return subprocess.check_output(args, timeout=8, text=True).strip()


def wait_for(predicate, label):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.025)
    raise RuntimeError(f"Timed out waiting for {label}")


def cpu_seconds(process):
    fields = Path(f"/proc/{process.pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def check_window(program, work):
    trace = work / "gtk.log"

    def frames():
        return [tuple(map(int, size)) for size in PRESENTED.findall(trace.read_text())]

    def capture(window, name):
        destination = work / f"{name}.png"
        command("import", "-window", window, str(destination))
        with Image.open(destination) as image:
            return image.convert("RGB")

    with trace.open("wb") as error, (work / "app.out").open("wb") as output:
        process = subprocess.Popen([program, "--window"], stdout=output, stderr=error, env={
            **os.environ, "GDK_BACKEND": "x11", "GDK_SCALE": "2", "AILA_GUI_TRACE_PRESENT": "1",
        })
        try:
            window = command("xdotool", "search", "--sync", "--onlyvisible", "--name", "^Aila UI$")
            wait_for(lambda: frames() and frames()[-1] == (1360, 1480), "the first 2× frame")
            command("xdotool", "mousemove", "--window", window, "340", "620")
            started = time.monotonic()
            command("xdotool", "windowsize", "--sync", window, "3450", "1300")
            wait_for(lambda: frames() and frames()[-1] == (3450, 1300), "the full resized frame")
            print(f"PASS 3450×1300 frame in {1000 * (time.monotonic() - started):.0f} ms")
            time.sleep(0.25)
            before = capture(window, "before")
            if before.size != (3450, 1300) or before.getpixel((3420, 1270)) == (0, 0, 0):
                raise RuntimeError("The resized client did not receive a full frame")

            old_count = len(frames())
            old_cpu = cpu_seconds(process)
            time.sleep(2)
            idle_cpu = cpu_seconds(process) - old_cpu
            if len(frames()) != old_count or idle_cpu >= 0.4:
                raise RuntimeError(f"Redraw while idle: {len(frames()) - old_count} frames, {idle_cpu:.3f}s CPU")
            print(f"PASS 2 seconds idle, zero frames, {idle_cpu:.3f}s CPU")

            command("xdotool", "click", "5")
            wait_for(lambda: len(frames()) > old_count, "scroll down")
            time.sleep(0.1)
            scrolled = capture(window, "scrolled")
            expected = before.crop((22, 360, 800, 1100))
            actual = scrolled.crop((22, 280, 800, 1020))
            if ImageChops.difference(expected, actual).getbbox() is not None:
                raise RuntimeError("One wheel step did not move the page by 80 physical pixels")
            old_count = len(frames())
            command("xdotool", "click", "4")
            wait_for(lambda: len(frames()) > old_count, "scroll back to the top")
            time.sleep(0.1)
            restored = capture(window, "restored")
            if ImageChops.difference(before, restored).getbbox() is not None:
                raise RuntimeError("Scrolling back did not restore the original frame")
            old_count = len(frames())
            command("xdotool", "click", "4")
            time.sleep(0.35)
            if len(frames()) != old_count:
                raise RuntimeError("Scrolling past the top produced a redundant frame")
            print("PASS 40 logical pixels per wheel step, exact scroll restoration and no frame at the edge")
        finally:
            process.terminate()
            process.wait(timeout=8)


if __name__ == "__main__":
    check_window(sys.argv[1], Path(sys.argv[2]))
