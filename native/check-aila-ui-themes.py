#!/usr/bin/env python3
"""Verify theme switching in the live GTK catalog under the isolated X server."""

import os
from pathlib import Path
import select
import subprocess
import sys
import time
from typing import NamedTuple

from PIL import Image, ImageChops


class Theme(NamedTuple):
    name: str
    header_x: int
    modal_choice: tuple[int, int]
    surface: str
    panel: str
    selection: str
    focus: str


THEMES = (
    Theme("w7", 40, (889, 194), "f0f0f0", "ffffff", "c3e3fb", "3c7fb1"),
    Theme("w10-light", 113, (958, 194), "f0f0f0", "ffffff", "cee7fb", "005ba1"),
    Theme("w10-dark", 220, (1080, 194), "1d1d1d", "272727", "244e78", "86c3ff"),
    Theme("w11-light", 319, (1175, 194), "edf2fb", "fcfdff", "d9e8ff", "235bc2"),
    Theme("w11-dark", 431, (910, 220), "232836", "303647", "465e91", "86c3ff"),
    Theme("halo-light", 531, (1010, 220), "e7ebf2", "ffffff", "d7e3f5", "3b5998"),
    Theme("halo-dark", 630, (1126, 220), "252831", "303542", "435781", "86c3ff"),
    Theme("blue", 723, (1210, 220), "eaf1f6", "ffffff", "dbe8f3", "245c94"),
    Theme("gtk4", 789, (898, 249), "f3f4f4", "ffffff", "dceaff", "285dbb"),
    Theme("kde", 849, (955, 249), "eaf0f4", "ffffff", "cceaf8", "12618f"),
    Theme("macos", 905, (1022, 249), "f0f1f3", "fdfdfd", "d7e8ff", "135cbe"),
)
CLIPBOARD = Path(__file__).with_name("check-gui-clipboard.py")
EXTRA_HEIGHT = 100
CLIPBOARD_SENTINEL = "Unrelated clipboard"


def tint(rgb):
    return bytes(round(.52 * color + .48 * overlay) for color, overlay in
                 zip(bytes.fromhex(rgb), (15, 23, 42))).hex()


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

    def wait_field_focus(self):
        bounds = (28, 252, 300, 275)
        self.xdo("mousemove", 2193, 1492)
        self.xdo("windowfocus", "--sync", self.window)
        self.click(66, 264)
        for _ in range(10):
            image = self.capture("ordinary-focus")
            if self.has_color(image, "3c7fb1", bounds):
                return
            time.sleep(.25)
        for _ in range(8):
            self.key("Tab")
            for _ in range(3):
                image = self.capture("ordinary-focus")
                if self.has_color(image, "3c7fb1", bounds):
                    return
                time.sleep(.25)
        raise AssertionError("name field never received keyboard focus")

    def expect_clipboard(self, expected):
        environment = dict(os.environ, GDK_BACKEND="x11")
        with subprocess.Popen([sys.executable, "-B", str(CLIPBOARD), "--own", CLIPBOARD_SENTINEL],
                              stdout=subprocess.PIPE, text=True, env=environment) as owner:
            try:
                ready, _, _ = select.select([owner.stdout], [], [], 5)
                assert ready and owner.stdout.readline().strip() == "READY", "standalone clipboard owner"
                self.key("ctrl+c")
                deadline = time.monotonic() + 10
                while True:
                    actual = subprocess.check_output(
                        [sys.executable, "-B", str(CLIPBOARD), "--read"], text=True, timeout=8, env=environment
                    ).removesuffix("\n")
                    if actual != CLIPBOARD_SENTINEL:
                        assert actual == expected, (actual, expected)
                        return
                    assert time.monotonic() < deadline, ("clipboard stayed with test owner", expected)
                    time.sleep(.20)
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

    def has_color(self, image, rgb, edges, tolerance=0):
        crop = self.crop(image, *edges)
        colors = crop.getcolors(crop.width * crop.height)
        expected = tuple(bytes.fromhex(rgb))
        return any(count >= self.px(7) and max(abs(a - b) for a, b in zip(actual, expected)) <= tolerance
                   for count, actual in colors)

    def has_error_border(self, image):
        crop = self.crop(image, 665, 210, 1240, 465)
        return any(count >= self.px(20) and red - green > 35 and red - blue > 35
                   for count, (red, green, blue) in crop.getcolors(crop.width * crop.height))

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
        for theme in THEMES:
            self.click(theme.header_x, 82)
            self.move(960, 104)
            appearance = self.wait_color(theme.name, 8, 151, theme.surface,
                                         None if theme.name == "w7" else reference)
            self.check_catalog_colors(theme, appearance)
            if theme.name != "w7":
                self.click(38, 82)
                self.wait_color(f"{theme.name}-restored", 8, 151, "f0f0f0", appearance)
            print(f"PASS GTK {self.scale}% {theme.name} table selection, disabled control, validation and modeless popup",
                  flush=True)

    def check_catalog_colors(self, theme, image):
        disabled = "f4f4f4" if theme.name == "w7" else theme.surface
        assert self.has_error_border(image), (theme.name, "invalid field")
        assert self.has_color(image, disabled, (212, 145, 275, 198)), (theme.name, "disabled button")
        assert self.has_color(image, theme.selection, (310, 805, 730, 967)), (theme.name, "selected table row")
        assert self.has_color(image, theme.selection, (34, 610, 415, 790)), (theme.name, "navigation selection")
        assert self.color(image, 1277, 147) == tuple(bytes.fromhex(theme.panel)), (theme.name, "modeless panel")

    def modal_cycle(self, original):
        for theme in THEMES:
            self.click(*theme.modal_choice)
            self.move(960, 56)
            image = self.wait_color(f"modal-{theme.name}", 8, 151, tint(theme.surface),
                                    None if theme.name == "w7" else original)
            assert self.has_color(image, theme.focus, (945, 151, 1100, 191)), (theme.name, "modal focus")
            assert self.has_color(image, tint(theme.focus), (94, 411 + EXTRA_HEIGHT, 360, 663 + EXTRA_HEIGHT), 2), (
                theme.name, "active MDI card behind modal"
            )
            assert self.color(image, 1264, 145) == tuple(bytes.fromhex(theme.panel)), (theme.name, "modal panel")
            if theme.name != "w7":
                self.click(889, 203)
                self.move(960, 56)
                self.wait_region(f"modal-{theme.name}-restored", original, 856, 92, 1276, 249)
            print(f"PASS GTK {self.scale}% {theme.name} modal selector, focused action and visible MDI", flush=True)

    def check(self, phase):
        self.xdo("windowsize", "--sync", self.window, self.px(1300), self.px(880 + EXTRA_HEIGHT))
        self.xdo("windowfocus", "--sync", self.window)
        subprocess.run(["xset", "r", "off"], check=True, timeout=5)
        time.sleep(2)
        self.wait_color("startup", 8, 151, "f0f0f0")
        self.wait_field_focus()
        self.key("ctrl+a", *"Ordinary", "space", *"draft")
        self.key("ctrl+a")
        self.capture("ordinary-draft")
        self.expect_clipboard("Ordinary draft")
        self.click(712, 264)
        self.key("ctrl+a", "BackSpace")
        self.click(690, 462)
        self.click(650, 850)
        self.scroll_page(5)
        time.sleep(2)
        self.click(87, 320 + EXTRA_HEIGHT)
        self.drag(90, 430 + EXTRA_HEIGHT, 140, 452 + EXTRA_HEIGHT)
        self.drag(401, 668 + EXTRA_HEIGHT, 351, 623 + EXTRA_HEIGHT)
        self.click(141, 570 + EXTRA_HEIGHT)
        self.draft(140, 502 + EXTRA_HEIGHT, "MDI draft")
        self.key("End", "shift+Left", "shift+Left", "shift+Left", "shift+Left", "shift+Left")
        self.capture("mdi-edited")
        self.expect_clipboard("draft")
        unscrolled = self.capture("workspace-unscrolled")
        self.move(152, 590 + EXTRA_HEIGHT)
        self.xdo("click", 5)
        self.move(960, 104)
        before = self.wait_region("workspace-before", unscrolled,
                                  130, 570 + EXTRA_HEIGHT, 336, 617 + EXTRA_HEIGHT, changed=True)
        self.go_top()
        if phase == "main":
            self.cycle()
        self.expect_clipboard("draft")

        self.scroll_page(5)
        self.move(960, 104)
        self.wait_region("workspace-after", before, 28, 401 + EXTRA_HEIGHT, 539, 719 + EXTRA_HEIGHT)
        if phase == "modal":
            self.click(1070, 137)
            self.wait_color("modal-open", 8, 151, "848891")
            self.key("Tab")
            self.move(960, 56)
            initial = self.wait_color("modal-w7-before", 1008, 160, "3c7fb1")
            self.modal_cycle(initial)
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
    program, directory, factor, phase = sys.argv[1:]
    assert phase in ("main", "modal"), phase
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
            GtkCatalog(process, window[0], work, int(factor)).check(phase)
            assert process.wait(timeout=8) == 0
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)


if __name__ == "__main__":
    main()
