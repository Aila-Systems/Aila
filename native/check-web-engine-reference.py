#!/usr/bin/env python3
"""Run the pinned RadixWebUI contracts in a real WebKitGTK window."""

import argparse
import functools
import http.server
import json
import pathlib
import subprocess
import tarfile
import tempfile
import threading
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gio, GLib, Gtk, WebKit2


RADIX_COMMIT = "2201760de2f96682fec84219de8bf18f0379f4ee"
CONTRACTS = (
    "portal-descriptor-manager",
    "portal-document-manager",
    "workspace-state",
    "workspace-stress-100",
)
RESULT_SCRIPT = """
(() => {
    const output = document.querySelector('[data-result]');
    return JSON.stringify(output ? {
        status: output.dataset.result,
        details: output.textContent
    } : { status: "pending" });
})()
"""


class FixtureHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, _format, *_values):
        pass


def export_fixture(repo, directory):
    command = [
        "git", "-C", str(repo), "archive", RADIX_COMMIT,
        "src", "test", "dist", "demos/examples/portal",
    ]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as archive:
        with tarfile.open(fileobj=archive.stdout, mode="r|") as files:
            files.extractall(directory, filter="data")
        if archive.wait() != 0:
            raise RuntimeError("Could not export the pinned RadixWebUI source.")


def check_contract(window, base, name):
    view = WebKit2.WebView.new_with_context(WebKit2.WebContext.new_ephemeral())
    window.add(view)
    window.show_all()
    loop = GLib.MainLoop()
    deadline = time.monotonic() + 15
    started = time.monotonic()
    result = {"status": "timeout", "details": "No terminal page result in 15 seconds."}
    loaded = False
    evaluating = False
    cancellable = Gio.Cancellable.new()

    def loaded_page(_view, stage):
        nonlocal loaded
        loaded = stage == WebKit2.LoadEvent.FINISHED

    def navigation_failed(_view, _stage, _uri, error):
        result.update(status="fail", details=str(error))
        loop.quit()
        return False

    def evaluated(webview, job, _data):
        nonlocal evaluating
        evaluating = False
        if not loop.is_running():
            return
        try:
            observation = json.loads(webview.evaluate_javascript_finish(job).to_string())
        except (GLib.Error, ValueError) as error:
            observation = {"status": "fail", "details": str(error)}
        if observation["status"] in ("pass", "fail"):
            result.update(observation)
            loop.quit()

    def poll():
        nonlocal evaluating
        if time.monotonic() >= deadline:
            loop.quit()
        elif loaded and not evaluating:
            evaluating = True
            view.evaluate_javascript(RESULT_SCRIPT, -1, None, None, cancellable, evaluated, None)
        return GLib.SOURCE_CONTINUE

    view.connect("load-changed", loaded_page)
    view.connect("load-failed", navigation_failed)
    view.load_uri(f"{base}/test/{name}.html")
    poll_source = GLib.timeout_add(25, poll)
    loop.run()
    GLib.source_remove(poll_source)
    cancellable.cancel()
    result["contract"] = name
    result["elapsed_ms"] = round((time.monotonic() - started) * 1000)
    view.destroy()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("radix", type=pathlib.Path, help="Local RadixWebUI Git checkout")
    parser.add_argument("--output", type=pathlib.Path, help="Write the JSON report to this file")
    options = parser.parse_args()
    Gtk.init([])
    window = Gtk.Window()
    window.set_default_size(1200, 800)
    with tempfile.TemporaryDirectory(prefix="aila-web-reference-") as directory:
        export_fixture(options.radix, directory)
        handler = functools.partial(FixtureHandler, directory=directory)
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                results = [check_contract(window, base, name) for name in CONTRACTS]
            finally:
                server.shutdown()
                thread.join()
    window.destroy()
    version = (WebKit2.get_major_version(), WebKit2.get_minor_version(), WebKit2.get_micro_version())
    report = json.dumps({"radix": RADIX_COMMIT, "webkit": version, "results": results}, ensure_ascii=False)
    if options.output is None:
        print(report)
    else:
        options.output.write_text(report + "\n", encoding="utf-8")
    return 0 if all(item["status"] == "pass" for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
