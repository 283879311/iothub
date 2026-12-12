import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from d05_run import BoundedLoadSession
from d05_window_policy import run_windows
from ble_420ms_pilot2_runtime_load import LoadSession


class FakeClock:
    def __init__(self):
        self.value = 0.0

    def monotonic(self):
        value = self.value
        self.value += 10.0
        return value


def valid_window(index):
    return {
        "window": index,
        "sent": 1000,
        "recv": 1000,
        "elapsed_s": 10.0,
        "loss_pct": 0.0,
        "pps": 100.0,
        "ok": True,
        "partial": False,
        "processes": [
            {"sent": 500, "recv": 500, "elapsed_s": 10.0},
            {"sent": 500, "recv": 500, "elapsed_s": 10.0},
        ],
    }


class RunnerIntegrationTests(unittest.TestCase):
    def test_start_worker_wait_and_run_windows_handoff(self):
        counter = {"index": 0}

        def fake_window():
            counter["index"] += 1
            return valid_window(counter["index"])

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(LoadSession, "_run_window",
                                   side_effect=fake_window):
                load = BoundedLoadSession(ping_runner=object(),
                                          clock=FakeClock())
                load.start("192.0.2.1")
                try:
                    summary = run_windows(
                        load, tmp, window_times=load.window_times)
                finally:
                    errors = load.stop_and_join()
            self.assertEqual(errors, "")
            self.assertEqual(summary["status"], "PASS")
            self.assertGreaterEqual(len(load.window_times), 3)
            for index in (1, 2, 3):
                rec = json.loads(
                    (Path(tmp) / f"d05_window_{index:02d}.json").read_text())
                self.assertEqual(rec["status"], "PASS")
                self.assertEqual(rec["window_start_mono"],
                                 load.window_times[index - 1][0])
                self.assertEqual(rec["window_end_mono"],
                                 load.window_times[index - 1][1])
                for proc in rec["processes"]:
                    self.assertEqual(proc["loss_pct"], 0.0)
                    self.assertEqual(proc["loss_pct_source"],
                                     "DERIVED_FROM_SENT_RECV")
            self.assertEqual(
                [w["failure_reason"] for w in summary["windows"]],
                [None, None, None])

    def test_worker_exception_leaves_missing_and_not_reached_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(LoadSession, "_run_window",
                                   side_effect=RuntimeError("boom")):
                load = BoundedLoadSession(ping_runner=object(),
                                          clock=FakeClock())
                load.start("192.0.2.1")
                try:
                    summary = run_windows(
                        load, tmp, window_count=3,
                        wait_timeout=0.1, window_times=load.window_times)
                finally:
                    errors = load.stop_and_join()
            self.assertEqual(summary["status"], "FAIL")
            by_id = {w["window"]: w for w in summary["windows"]}
            self.assertEqual(by_id[1]["failure_reason"], "WINDOW_MISSING")
            self.assertEqual(by_id[2]["failure_reason"], "WINDOW_NOT_REACHED")
            self.assertEqual(by_id[3]["failure_reason"], "WINDOW_NOT_REACHED")
            for index in (1, 2, 3):
                self.assertTrue(
                    (Path(tmp) / f"d05_window_{index:02d}.json").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
