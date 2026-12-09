#!/usr/bin/env python3
"""Unit coverage for the Countries benchmark protocol and statistics."""

import io
import json
import os
from pathlib import Path
import runpy
import tempfile
import unittest


benchmark = runpy.run_path(str(Path(__file__).with_name("measure-web-country-input.py")))
Benchmark = benchmark["Benchmark"]
profile = benchmark["profile"]
quantiles = benchmark["quantiles"]
scheduled = benchmark["scheduled"]
UP_PROFILE = "PROFILE Up 568 352 22 14 2 4 2 799744 1024\n"
CLICK_PROFILE = "PROFILE click 568 352 20 12 3 4 1 799744 1024\n"


class LiveProcess:
    def poll(self):
        return None


class ProtocolTest(unittest.TestCase):
    def runner(self, lines, output=None):
        instance = Benchmark(LiveProcess(), io.BytesIO(lines.encode("utf-8")), None,
                             output, 100, (568, 352), None)
        instance.phase = "measured"
        instance.cycle = 1
        return instance

    def test_profile_and_event_are_paired(self):
        instance = self.runner(UP_PROFILE + "EVENT Up canceled\n" + CLICK_PROFILE + "EVENT click canceled\n")
        self.assertTrue(instance.wait("EVENT Up canceled", "Up", "key-up"))
        self.assertEqual(instance.profile_rows[0]["total_ms"], 22)
        self.assertEqual(instance.profile_rows[0]["action"], "key-up")
        self.assertTrue(instance.wait("EVENT click canceled", "click", allow_noop=True))
        self.assertEqual(len(instance.events), 2)
        self.assertTrue(instance.events[1]["changed"])

    def test_noop_is_counted_without_latency(self):
        instance = self.runner("EVENT wheel default\n")
        self.assertFalse(instance.wait("EVENT wheel default", "wheel", "wheel-up", allow_noop=True))
        self.assertEqual(instance.profile_rows, [])
        self.assertEqual(instance.noop[("measured", "wheel-up")], 1)
        self.assertFalse(instance.events[0]["changed"])

    def test_unexpected_or_duplicate_protocol_output_fails(self):
        bad_outputs = (
            UP_PROFILE + "EVENT Down canceled\n",
            UP_PROFILE + UP_PROFILE + "EVENT Up canceled\n",
            "EVENT Up canceled\n",
            CLICK_PROFILE + "EVENT Up canceled\n",
            UP_PROFILE.replace("568 352", "852 352").replace("799744", "1199616") + "EVENT Up canceled\n",
        )
        for output in bad_outputs:
            with self.subTest(output=output), self.assertRaises(RuntimeError):
                self.runner(output).wait("EVENT Up canceled", "Up")

    def test_rejects_bad_profile_data(self):
        bad_profiles = (
            "PROFILE Up",
            UP_PROFILE.replace("22 14", "nan 14"),
            UP_PROFILE.replace("22 14", "-1 14"),
            UP_PROFILE.replace("799744", "799745"),
            UP_PROFILE.replace("1024", "-1"),
        )
        for line in bad_profiles:
            with self.subTest(line=line), self.assertRaises(RuntimeError):
                profile(line)

    def test_summary_excludes_warmup_and_keeps_failures(self):
        default_output = benchmark["ROOT"] / "target/web14-runner-test"
        target = Path(os.environ.get("AILA_WEB14_TEST_OUTPUT", default_output))
        target.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target) as directory:
            output = Path(directory)
            instance = self.runner(UP_PROFILE + "EVENT Up canceled\n", output)
            self.assertTrue(instance.wait("EVENT Up canceled", "Up", "key-up"))
            instance.profile_rows.append({**instance.profile_rows[0], "phase": "warmup", "total_ms": 500})
            instance.summarize("intentional failure")
            summary = json.loads((output / "summary.json").read_text())
            self.assertEqual(summary["status"], "FAIL")
            self.assertEqual(summary["error"], "intentional failure")
            self.assertEqual(summary["timings"][0]["samples"], 1)
            self.assertEqual(summary["timings"][0]["total_ms"], {"p50": 22, "p95": 22})
            self.assertIn("measured,1,key-up", (output / "events.csv").read_text())

    def test_resize_reopen_schedules_and_percentile_definition(self):
        self.assertTrue(scheduled(6, 3))
        self.assertFalse(scheduled(7, 3))
        self.assertFalse(scheduled(6, 0))
        self.assertEqual(quantiles(list(range(20))), {"p50": 9.5, "p95": 18})
        self.assertEqual(quantiles([1.0, 100.0]), {"p50": 50.5, "p95": 100.0})


if __name__ == "__main__":
    unittest.main()
