#!/usr/bin/env python3
"""Run the pinned RadixWebUI contracts in a real WebKitGTK window."""

import argparse
import functools
import http.server
import json
import os
import pathlib
import re
import shutil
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
ERP_FIXTURE = pathlib.Path("examples/erp-web-reference")
ERP_LAYOUT_CAPTURE = pathlib.Path(__file__).with_name("fixtures") / "erp-layout-snapshot.js"
ERP_CHECKPOINTS = (
    "country-editor", "vehicles-top", "vehicles-scrolled",
    "vehicles-filtered", "vehicle-documents", "vehicle-saved",
)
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
        details: output.textContent,
        checkpoint: output.dataset.checkpoint
    } : { status: "pending" });
})()
"""


class FixtureHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, _format, *_values):
        pass


def export_fixture(repo, directory, revision, paths):
    command = ["git", "-C", str(repo), "archive", revision, "--", *paths]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as archive:
        with tarfile.open(fileobj=archive.stdout, mode="r|") as files:
            files.extractall(directory, filter="data")
        if archive.wait() != 0:
            raise RuntimeError(f"Could not export {revision} from {repo}.")


def process_tree_rss():
    pending = [os.getpid()]
    visited = set()
    total = 0
    while pending:
        pid = pending.pop()
        if pid in visited:
            continue
        visited.add(pid)
        proc = pathlib.Path("/proc") / str(pid)
        try:
            for line in (proc / "status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1])
                    break
            for thread in (proc / "task").iterdir():
                try:
                    pending.extend(map(int, (thread / "children").read_text().split()))
                except (FileNotFoundError, ProcessLookupError):
                    pass
        except (FileNotFoundError, ProcessLookupError):
            pass
    return total


def check_contract(window, url, name, artifact_dir=None, erp=False, layout_dir=None):
    view = WebKit2.WebView.new_with_context(WebKit2.WebContext.new_ephemeral())
    window.add(view)
    window.show_all()
    loop = GLib.MainLoop()
    duration = 60 if erp else 15
    deadline = time.monotonic() + duration
    started = time.monotonic()
    result = {"status": "timeout", "details": f"No terminal page result in {duration} seconds."}
    loaded = False
    evaluating = False
    cancellable = Gio.Cancellable.new()
    captured = []
    capture_script = ERP_LAYOUT_CAPTURE.read_text(encoding="utf-8") if layout_dir else None
    rss_baseline = process_tree_rss() if erp else 0
    rss_peak = rss_baseline
    next_rss = started

    def loaded_page(_view, stage):
        nonlocal loaded
        loaded = stage == WebKit2.LoadEvent.FINISHED

    def navigation_failed(_view, _stage, _uri, error):
        result.update(status="fail", details=str(error))
        loop.quit()
        return False

    def resume_checkpoint(checkpoint):
        nonlocal evaluating
        evaluating = False
        captured.append(checkpoint)
        view.evaluate_javascript("window.dispatchEvent(new Event('aila-reference-captured'))",
                                 -1, None, None, cancellable, None, None)

    def capture_png(checkpoint):
        view.get_snapshot(WebKit2.SnapshotRegion.VISIBLE, WebKit2.SnapshotOptions.NONE,
                          cancellable, snapshot_ready, checkpoint)

    def layout_ready(webview, job, checkpoint):
        if not loop.is_running():
            return
        try:
            snapshot = json.loads(webview.evaluate_javascript_finish(job).to_string())
            (layout_dir / (checkpoint + ".json")).write_text(
                json.dumps(snapshot, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        except (GLib.Error, OSError, ValueError) as error:
            result.update(status="fail", details=str(error))
            loop.quit()
            return
        if artifact_dir is not None:
            capture_png(checkpoint)
        else:
            resume_checkpoint(checkpoint)

    def snapshot_ready(webview, job, checkpoint):
        if not loop.is_running():
            return
        try:
            filename = checkpoint + ".png"
            surface = webview.get_snapshot_finish(job)
            surface.write_to_png(str(artifact_dir / filename))
        except (GLib.Error, OSError) as error:
            result.update(status="fail", details=str(error))
            loop.quit()
            return
        resume_checkpoint(checkpoint)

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
            return
        checkpoint = observation.get("checkpoint")
        if (artifact_dir is not None or layout_dir is not None) and checkpoint and checkpoint not in captured:
            if not re.fullmatch(r"[a-z][a-z0-9-]*", checkpoint):
                result.update(status="fail", details="Invalid checkpoint name.")
                loop.quit()
                return
            evaluating = True
            if layout_dir is not None:
                view.evaluate_javascript(capture_script, -1, None, None, cancellable, layout_ready, checkpoint)
            else:
                capture_png(checkpoint)

    def poll():
        nonlocal evaluating, next_rss, rss_peak
        now = time.monotonic()
        if erp and now >= next_rss:
            rss_peak = max(rss_peak, process_tree_rss())
            next_rss = now + 0.2
        if now >= deadline:
            loop.quit()
        elif loaded and not evaluating:
            evaluating = True
            view.evaluate_javascript(RESULT_SCRIPT, -1, None, None, cancellable, evaluated, None)
        return GLib.SOURCE_CONTINUE

    view.connect("load-changed", loaded_page)
    view.connect("load-failed", navigation_failed)
    view.load_uri(url)
    poll_source = GLib.timeout_add(25, poll)
    loop.run()
    GLib.source_remove(poll_source)
    cancellable.cancel()
    result["contract"] = name
    result["elapsed_ms"] = round((time.monotonic() - started) * 1000)
    if erp:
        result["rss_baseline_kib"] = rss_baseline
        result["rss_peak_kib"] = max(rss_peak, process_tree_rss())
        result["snapshots"] = [checkpoint + ".png" for checkpoint in captured] if artifact_dir else []
        if layout_dir is not None:
            result["layout_snapshots"] = [checkpoint + ".json" for checkpoint in captured]
        if (artifact_dir or layout_dir) and result["status"] == "pass" and tuple(captured) != ERP_CHECKPOINTS:
            result.update(status="fail", details=f"Unexpected capture sequence: {captured}.")
    view.destroy()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("radix", type=pathlib.Path, help="Local RadixWebUI Git checkout")
    parser.add_argument("--output", type=pathlib.Path, help="Write the JSON report to this file")
    parser.add_argument("--erp-checkout", type=pathlib.Path, help="Run the ERP fixture from this checkout")
    parser.add_argument("--erp-revision", help="Export the ERP fixture from this Git commit")
    parser.add_argument("--artifacts", type=pathlib.Path, help="Capture ERP PNGs in this directory")
    parser.add_argument("--layout-snapshots", type=pathlib.Path, help="Capture live DOM, CSS and geometry at ERP checkpoints")
    parser.add_argument("--viewport", type=int, nargs=2, default=(1200, 800), metavar=("WIDTH", "HEIGHT"))
    options = parser.parse_args()
    if not options.erp_checkout and (options.erp_revision or options.artifacts or options.layout_snapshots):
        parser.error("--erp-revision, --artifacts and --layout-snapshots require --erp-checkout")
    if min(options.viewport) < 1:
        parser.error("--viewport dimensions must be positive")
    if options.artifacts is not None:
        gi.require_foreign("cairo")
        options.artifacts.mkdir(parents=True, exist_ok=True)
    if options.layout_snapshots is not None:
        options.layout_snapshots.mkdir(parents=True, exist_ok=True)
    Gtk.init([])
    window = Gtk.Window()
    window.set_default_size(*options.viewport)
    erp_revision = None
    with tempfile.TemporaryDirectory(prefix="aila-web-reference-") as scratch:
        directory = pathlib.Path(scratch)
        export_fixture(options.radix, directory, RADIX_COMMIT, ("src", "test", "dist", "demos/examples/portal"))
        if options.erp_checkout:
            if options.erp_revision:
                erp_revision = subprocess.check_output(
                    ["git", "-C", str(options.erp_checkout), "rev-parse", options.erp_revision],
                    text=True,
                ).strip()
                export_fixture(options.erp_checkout, directory, erp_revision, (str(ERP_FIXTURE),))
            else:
                erp_revision = "working-tree"
                shutil.copytree(options.erp_checkout / ERP_FIXTURE, directory / ERP_FIXTURE)
        handler = functools.partial(FixtureHandler, directory=directory)
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                if options.erp_checkout:
                    query = "check&capture" if options.artifacts or options.layout_snapshots else "check"
                    url = f"{base}/{ERP_FIXTURE}/index.html?{query}"
                    results = [check_contract(window, url, "erp-directories", options.artifacts,
                                              erp=True, layout_dir=options.layout_snapshots)]
                else:
                    results = [check_contract(window, f"{base}/test/{name}.html", name) for name in CONTRACTS]
            finally:
                server.shutdown()
                thread.join()
    window.destroy()
    version = (WebKit2.get_major_version(), WebKit2.get_minor_version(), WebKit2.get_micro_version())
    evidence = {"radix": RADIX_COMMIT, "webkit": version, "results": results}
    if erp_revision:
        evidence["erp"] = erp_revision
    report = json.dumps(evidence, ensure_ascii=False)
    if options.output is None:
        print(report)
    else:
        options.output.write_text(report + "\n", encoding="utf-8")
    return 0 if all(item["status"] == "pass" for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
