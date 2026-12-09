#!/usr/bin/env python3
"""Verify theme switching in the live GTK catalog under the isolated X server."""

import os
from pathlib import Path
import select
import subprocess
import sys
import time

from PIL import Image, ImageChops


THEMES = (
    ("w7", 40, "f0f0f0"), ("w10-light", 113, "f0f0f0"),
    ("w10-dark", 220, "1d1d1d"), ("w11-light", 319, "edf2fb"),
    ("w11-dark", 431, "232836"), ("halo-light", 531, "e7ebf2"),
    ("halo-dark", 630, "252831"), ("blue", 723, "eaf1f6"),
    ("gtk4", 789, "f3f4f4"), ("kde", 849, "eaf0f4"), ("macos", 905, "f0f1f3"),
)
CLIPBOARD = Path(__file__).with_name("check-gui-clipboard.py")


class GtkCatalog:
    def __init__(self, process, window, work, scale):
        self.process = process
        self.window = window
        self.work = work
        self.scale = scale

    def px(self, value):
        return (value * self.scale + 50) // 100

    def xdo(self, *args):
        subprocess.run(["xdotool", *(str(arg) for arg in args)], check=True, timeout=10)

    def move(self, x, y):
        self.xdo("mousemove", "--window", self.window, self.px(x), self.px(y))

    def click(self, x, y):
        self.move(x, y)
        time.sleep(.45)
        self.xdo("mousedown", 1)
        time.sleep(.35)
        self.xdo("mouseup", 1)
        time.sleep(.85)

    def key(self, *keys):
        for key in keys:
            self.xdo("key", "--delay", 30, key)
            time.sleep(.50)

    def drag(self, from_x, from_y, to_x, to_y):
        self.move(from_x, from_y)
        self.xdo("mousedown", 1)
        time.sleep(.55)
        self.move(to_x, to_y)
        time.sleep(.55)
        self.xdo("mouseup", 1)
        time.sleep(.65)

    def draft(self, x, y, value):
        self.click(x, y)
        self.key("ctrl+a")
        self.key(*(letter if letter != " " else "space" for letter in value))

    def expect_clipboard(self, expected):
        with subprocess.Popen([sys.executable, "-B", str(CLIPBOARD), "--own", "Unrelated clipboard"],
                              stdout=subprocess.PIPE, text=True) as owner:
            try:
                ready, _, _ = select.select([owner.stdout], [], [], 5)
                assert ready and owner.stdout.readline().strip() == "READY", "standalone clipboard owner"
                self.key("ctrl+c")
                subprocess.run([sys.executable, "-B", str(CLIPBOARD), expected], check=True, timeout=8)
            finally:
                owner.terminate()

    def capture(self, phase):
        assert self.process.poll() is None, f"GTK exited during {phase}"
        path = self.work / f"{phase}.png"
        subprocess.run(["import", "-window", self.window, str(path)], check=True, timeout=8)
        with Image.open(path) as image:
            return image.convert("RGB")

    def color(self, image, x, y):
        return image.getpixel((self.px(x), self.px(y)))

    def wait_color(self, phase, x, y, rgb, previous=None):
        expected = tuple(bytes.fromhex(rgb))
        deadline = time.monotonic() + 10
        while True:
            image = self.capture(phase)
            actual = self.color(image, x, y)
            changed = previous is None or ImageChops.difference(
                self.crop(previous, 18, 210, 630, 448), self.crop(image, 18, 210, 630, 448)
            ).getbbox() is not None
            if max(abs(a - b) for a, b in zip(actual, expected)) <= 2 and changed:
                return image
            assert time.monotonic() < deadline, (phase, actual, expected)
            time.sleep(.18)

    def crop(self, image, *edges):
        return image.crop(tuple(map(self.px, edges)))

    def wait_region(self, phase, expected, *edges, changed=False):
        baseline = self.crop(expected, *edges)
        deadline = time.monotonic() + 8
        while True:
            image = self.capture(phase)
            delta = ImageChops.difference(baseline, self.crop(image, *edges)).getbbox()
            if (delta is not None) == changed:
                return image
            assert time.monotonic() < deadline, (phase, delta, edges)
            time.sleep(.20)

    def scroll_page(self, button):
        self.move(1293, 600)
        self.xdo("click", "--repeat", 90, "--delay", 30, button)

    def go_top(self):
        self.scroll_page(4)
        self.wait_color("at-top", 8, 151, "f0f0f0")

    def cycle(self):
        reference = self.wait_color("ready", 8, 151, "f0f0f0")
        for theme, x, rgb in THEMES:
            self.click(x, 82)
            self.move(960, 104)
            appearance = self.wait_color(theme, 8, 151, rgb, None if theme == "w7" else reference)
            if theme != "w7":
                self.click(38, 82)
                self.wait_color(f"{theme}-restored", 8, 151, "f0f0f0", appearance)
            print(f"PASS GTK {self.scale}% {theme} with modeless popup and unsaved MDI card", flush=True)

    def check(self):
        self.xdo("windowsize", "--sync", self.window, self.px(1300), self.px(880))
        self.xdo("windowfocus", "--sync", self.window)
        subprocess.run(["xset", "r", "off"], check=True, timeout=5)
        time.sleep(2)
        self.wait_color("startup", 8, 151, "f0f0f0")
        self.draft(66, 264, "Ordinary draft")
        self.key("ctrl+a")
        self.capture("ordinary-draft")
        self.expect_clipboard("Ordinary draft")
        self.scroll_page(5)
        time.sleep(2)
        self.click(87, 320)
        self.drag(90, 430, 140, 452)
        self.drag(401, 668, 351, 623)
        self.click(141, 570)
        self.draft(140, 502, "MDI draft")
        self.key("End", "shift+Left", "shift+Left", "shift+Left", "shift+Left", "shift+Left")
        self.expect_clipboard("draft")
        self.move(152, 590)
        self.xdo("click", 5)
        time.sleep(.65)
        self.move(960, 104)
        before = self.capture("workspace-before")
        self.go_top()
        self.cycle()
        self.expect_clipboard("draft")

        self.scroll_page(5)
        self.move(960, 104)
        self.wait_region("workspace-after", before, 28, 401, 539, 719)
        self.click(1070, 137)
        self.wait_color("modal-open", 8, 151, "848891")
        self.key("Tab")
        self.move(960, 56)
        initial = self.wait_color("modal-w7-before", 1008, 160, "3c7fb1")
        self.click(1090, 197)
        self.move(960, 56)
        dark = self.wait_color("modal-dark", 8, 151, "161a23")
        assert self.color(initial, 1264, 97) != self.color(dark, 1264, 97)
        self.click(888, 197)
        self.move(960, 56)
        self.wait_color("modal-w7-after", 8, 151, "848891")
        self.wait_region("modal-w7-verified", initial, 856, 92, 1276, 249)
        self.key("space")
        self.move(960, 56)
        self.wait_color("after-modal-cancel", 8, 151, "f0f0f0")
        self.go_top()
        self.click(66, 264)
        self.key("ctrl+a")
        self.expect_clipboard("Ordinary draft")
        self.move(960, 104)
        baseline = self.capture("command-before")
        self.click(103, 166)
        self.move(960, 104)
        self.wait_region("command-after", baseline, 27, 180, 214, 199, changed=True)
        self.click(103, 166)
        self.move(960, 104)
        self.wait_region("command-again", baseline, 27, 180, 214, 199)
        self.key("Escape", "Escape")
        print(f"PASS GTK {self.scale}% workspace/popup repaint, draft selection, geometry and command", flush=True)


def main():
    program, directory, factor = sys.argv[1:]
    work = Path(directory)
    work.mkdir()
    mode = "--window" if factor == "100" else "--window-150"
    environment = dict(os.environ, GDK_BACKEND="x11", GDK_SCALE="1", LC_ALL="C.UTF-8",
                       GTK_IM_MODULE="gtk-im-context-simple", XMODIFIERS="@im=none")
    with (work / "gtk.err").open("wb") as error, (work / "gtk.out").open("wb") as output:
        process = subprocess.Popen([program, mode], stderr=error, stdout=output, env=environment)
        try:
            window = subprocess.check_output(
                ["xdotool", "search", "--sync", "--onlyvisible", "--pid", str(process.pid), "--name", "^Aila UI$"],
                timeout=12, text=True,
            ).splitlines()
            assert len(window) == 1, window
            GtkCatalog(process, window[0], work, int(factor)).check()
            assert process.wait(timeout=8) == 0
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)


if __name__ == "__main__":
    main()
