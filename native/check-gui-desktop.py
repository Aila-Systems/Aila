#!/usr/bin/env python3
"""Check Aila's desktop adapter against an isolated D-Bus tray and notification host."""

import argparse
from pathlib import Path
import os
import shutil
import subprocess
import sys
import time


WATCHER = "org.kde.StatusNotifierWatcher"
NOTIFICATIONS = "org.freedesktop.Notifications"
NOTIFICATION_PATH = "/org/freedesktop/Notifications"
MENU = "com.canonical.dbusmenu"


def run_fixture(program, output, actions):
    from gi.repository import Gio, GLib

    loop = GLib.MainLoop()
    connection = Gio.bus_get_sync(Gio.BusType.SESSION)
    def call(service, path, interface, method, parameters, reply):
        return connection.call_sync(service, path, interface, method, parameters,
            GLib.VariantType.new(reply), Gio.DBusCallFlags.NONE, 1500)

    for name in (WATCHER, NOTIFICATIONS):
        reply = call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
            "RequestName", GLib.Variant("(su)", (name, 4)), "(u)")
        assert reply.unpack() == (1,), name

    tray = Gio.DBusNodeInfo.new_for_xml("""<node>
      <interface name="org.kde.StatusNotifierWatcher">
        <method name="RegisterStatusNotifierItem"><arg type="s" direction="in"/></method>
      </interface>
    </node>""")
    notifications = Gio.DBusNodeInfo.new_for_xml("""<node>
      <interface name="org.freedesktop.Notifications">
        <method name="GetCapabilities"><arg type="as" direction="out"/></method>
        <method name="Notify">
          <arg type="s" direction="in"/><arg type="u" direction="in"/>
          <arg type="s" direction="in"/><arg type="s" direction="in"/>
          <arg type="s" direction="in"/><arg type="as" direction="in"/>
          <arg type="a{sv}" direction="in"/><arg type="i" direction="in"/>
          <arg type="u" direction="out"/>
        </method>
        <method name="CloseNotification"><arg type="u" direction="in"/></method>
      </interface>
    </node>""")

    tray_item = None
    delivered = False
    closed = False
    exercised = False
    notice = 25
    def dispatch(bus, sender, path, interface, method, arguments, invocation):
        nonlocal tray_item, delivered, closed
        if method == "RegisterStatusNotifierItem":
            tray_item = (sender, arguments.unpack()[0])
            assert tray_item[1] == "/StatusNotifierItem", tray_item
            invocation.return_value(None)
        elif method == "GetCapabilities":
            capabilities = ["body", "body-markup", "actions"] if actions else ["body"]
            invocation.return_value(GLib.Variant("(as)", (capabilities,)))
        elif method == "Notify":
            app, replaces, icon, title, body, buttons, hints, timeout = arguments.unpack()
            assert app == "Aila UI Desktop Fixture" and replaces == 0
            assert title == "Проверка уведомления Aila UI" and timeout == 15000
            assert body == ("Тестовая &lt;отправка&gt;" if actions else "Тестовая <отправка>")
            assert buttons == (["aila", "Тестовое действие"] if actions else [])
            delivered = True
            invocation.return_value(GLib.Variant("(u)", (notice,)))
        elif method == "CloseNotification":
            assert arguments.unpack() == (notice,)
            closed = True
            invocation.return_value(None)

    connection.register_object("/StatusNotifierWatcher", tray.interfaces[0], dispatch)
    connection.register_object(NOTIFICATION_PATH, notifications.interfaces[0], dispatch)
    log = output / ("with-actions.log" if actions else "without-actions.log")
    with log.open("w") as records:
        process = subprocess.Popen([program], stdout=records, stderr=subprocess.STDOUT,
            env={**os.environ, "GDK_BACKEND": "x11", "G_DEBUG": "fatal-warnings"})
        deadline = time.monotonic() + 10
        errors = []

        def exercise():
            nonlocal exercised
            try:
                if tray_item and delivered and not exercised:
                    peer, path = tray_item
                    result = call(peer, path, "org.freedesktop.DBus.Properties", "Get",
                        GLib.Variant("(ss)", ("org.kde.StatusNotifierItem", "Menu")), "(v)")
                    menu_path, = result.unpack()
                    reply = call(peer, menu_path, MENU, "GetLayout",
                        GLib.Variant("(iias)", (0, -1, [])), "(u(ia{sv}av))")
                    revision, (identifier, props, children) = reply.unpack()
                    assert revision == 1 and identifier == 0 and props["children-display"] == "submenu"
                    assert [(child[0], child[1]["label"]) for child in children] == [
                        (1, "Показать окно"), (2, "Тестовая команда"), (3, "Выход")]
                    if actions:
                        signal = GLib.Variant("(us)", (notice, "aila"))
                        connection.emit_signal(None, NOTIFICATION_PATH, NOTIFICATIONS, "ActionInvoked", signal)
                        connection.emit_signal(None, NOTIFICATION_PATH, NOTIFICATIONS, "ActionInvoked", signal)
                    events = [(item, "clicked", GLib.Variant("i", 0), 0) for item in (1, 2, 3)]
                    result = call(peer, menu_path, MENU, "EventGroup",
                        GLib.Variant("(a(isvu))", (events,)), "(ai)")
                    assert result.unpack() == ([],)
                    exercised = True
                if process.poll() is not None and closed:
                    loop.quit()
                    return False
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"desktop fixture timed out\n{log.read_text()}")
            except Exception as error:
                errors.append(error)
                loop.quit()
                return False
            return True

        GLib.timeout_add(25, exercise)
        try:
            loop.run()
            if errors:
                raise errors[0]
            assert process.wait(timeout=2) == 0, log.read_text()
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)

    expected = ["DESKTOP READY"]
    if actions:
        expected.append("NOTICE ACTION")
    expected += ["TRAY RESTORE", "TRAY COMMAND", "TRAY EXIT", "DESKTOP CLOSED"]
    assert log.read_text().splitlines() == expected, log.read_text()
    assert exercised and delivered and closed
    print(f"PASS GUI desktop adapter with{'out' if not actions else ''} notification action support")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("program", nargs="?", type=lambda value: Path(value).resolve())
    parser.add_argument("--isolated", choices=("actions", "plain"), help=argparse.SUPPRESS)
    root = Path(__file__).resolve().parents[1]
    parser.add_argument("--output", type=lambda value: Path(value).resolve(),
        default=root / "target/aila-ui/desktop/probe")
    args = parser.parse_args()
    try:
        import gi
    except ModuleNotFoundError:
        print("SKIP GUI desktop (missing PyGObject)", file=sys.stderr)
        return 77
    args.output.mkdir(parents=True, exist_ok=True)
    if args.program is None:
        fixture = args.output / "fixture"
        source = fixture / "src"
        source.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / "native/fixtures/gui-desktop.aila", source / "main.aila")
        dependency = os.path.relpath(root / "packages/gui", fixture)
        manifest = fixture / "aila.toml"
        manifest.write_text(
            '[package]\nname = "aila-desktop-fixture"\nversion = "0.1.0"\nmode = "safe"\n'
            'trusted-adapters = ["std/bytes", "std/ffi-bytes"]\n\n[dependencies]\n'
            f'gui = {{ path = "{dependency}" }}\n'
        )
        build = args.output / "build"
        subprocess.run([root / "native/aila", "build", "--manifest-path", manifest,
            "--target-dir", build], cwd=root, check=True)
        args.program = build / "debug/aila-desktop-fixture"
    if args.isolated:
        run_fixture(args.program, args.output, args.isolated == "actions")
        return 0
    for mode in ("actions", "plain"):
        result = subprocess.run([root / "native/xvfb-gui.sh", "-a", sys.executable, "-B", __file__,
            args.program, "--output", args.output, "--isolated", mode])
        if result.returncode:
            return result.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
