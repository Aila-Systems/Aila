#!/usr/bin/env python3
import argparse
import json
import math
from pathlib import Path
import statistics


CASES = ("maximize", "restore", "command", "table-click", "wheel", "wheel-burst", "page-wheel",
         "theme-dark", "theme-light", "popup-open", "popup-close")
OPTIONAL_CASES = ("restore", "page-wheel", "theme-dark", "theme-light", "popup-open", "popup-close")


def summary(entry):
    latency = sorted(sample["ms"] for sample in entry)
    return statistics.median(latency), latency[math.ceil(.95 * len(latency)) - 1]


def duplex(paths):
    entries = [(name, json.loads(path.read_text())) for name, path in paths]
    cases = tuple(case for case in CASES if case not in OPTIONAL_CASES or any(case in entry for _, entry in entries))
    scales = {entry.get("scale", 2) for _, entry in entries}
    if len(scales) != 1:
        raise SystemExit(f"Cannot compare runs with different scales: {sorted(scales)}")
    sizes = {tuple(entry["maximized_geometry"][2:]) for _, entry in entries}
    if len(sizes) != 1:
        raise SystemExit(f"Cannot compare runs with different maximized client sizes: {sorted(sizes)}")
    print("| Scenario | " + " | ".join(name for name, _ in entries) + " |")
    print("|" + "|".join("---" for _ in range(len(entries) + 1)) + "|")
    for case in cases:
        cells = []
        for _, entry in entries:
            samples = entry.get(case) or []
            if not samples:
                cells.append("pending")
                continue
            median, high = summary(samples)
            cpu = statistics.median(sample["cpu_ms"] for sample in samples)
            maximum = max(sample["rss_mib"] for sample in samples)
            cells.append(f"{median:.1f} / {high:.1f} ms, CPU {cpu:.0f} ms, RSS {maximum:.1f} MiB ({len(samples)})")
        print(f"| {case} | " + " | ".join(cells) + " |")
    for name, entry in entries:
        print()
        print(name, entry["status"], entry["initial_geometry"], entry["maximized_geometry"])
        print("idle after maximize", entry["idle"])
        if "idle-after" in entry:
            print("idle after workload", entry["idle-after"])
        if entry.get("wheel-burst"):
            first = statistics.median(sample["first_change_ms"] for sample in entry["wheel-burst"])
            remaining = statistics.median(sample["ms"] - sample["first_change_ms"] for sample in entry["wheel-burst"])
            print(f"wheel burst median first motion {first:.1f} ms, median remaining {remaining:.1f} ms")
        distances = sorted({sample["scroll_css_px"] for sample in entry.get("page-wheel", ()) if "scroll_css_px" in sample})
        if distances:
            print("page wheel distance", ", ".join(f"{distance:g}" for distance in distances), "CSS px per detent")

    chrome = entries[1][1]
    for name, entry in entries[::2]:
        print()
        print(f"{name} vs 0.85 × Chromium p50/p95")
        for case in cases:
            if entry.get(case) and chrome.get(case):
                limits = [value * .85 for value in summary(chrome[case])]
                values = summary(entry[case])
                verdict = "PASS" if all(value <= limit for value, limit in zip(values, limits)) else "FAIL"
                print(f"{case:12} {verdict} {values[0]:.1f}/{values[1]:.1f} ms, limits {limits[0]:.1f}/{limits[1]:.1f}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--worker", type=Path)
    args = parser.parse_args()
    paths = [("GTK control", args.baseline / "gtk.json"), ("Chromium control", args.baseline / "browser.json")]
    if args.worker:
        paths.append(("GTK worker", args.worker / "gtk.json"))
    duplex(paths)


if __name__ == "__main__":
    main()
