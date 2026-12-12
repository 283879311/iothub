import json
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from d05_window_policy import (
    evaluate_window,
    finalize_summary,
    run_windows,
    summarize,
)


def proc(sent=500, recv=500, loss=0.0):
    return {"sent": sent, "recv": recv, "loss_pct": loss, "elapsed_s": 10.0}


def evaluated(index=1):
    return evaluate_window(window(index), index, start_mono=0.0,
                           end_mono=10.0)


def window(index=1, *, sent=1000, recv=1000, elapsed=10.0,
           processes=None, partial=False):
    return {
        "window": index,
        "sent": sent,
        "recv": recv,
        "elapsed_s": elapsed,
        "pps": sent / elapsed if elapsed else 0.0,
        "partial": partial,
        "processes": processes if processes is not None
        else [proc(), proc()],
    }


class FakeLoad:
    def __init__(self, windows, times):
        self.windows = list(windows)
        self.window_times = list(times)

    def wait_next_window(self, timeout):
        if not self.windows:
            return None
        return self.windows.pop(0)


class WindowPolicyTests(unittest.TestCase):
    def run_fake(self, windows, times=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        if times is None:
            times = [(i * 20.0, i * 20.0 + float(w.get("elapsed_s") or 1.0))
                     for i, w in enumerate(windows, 1)]
        load = FakeLoad(windows, times)
        summary = run_windows(load, tmp.name,
                              window_times=load.window_times)
        return Path(tmp.name), summary

    def test_failed_window_is_saved_with_full_stats(self):
        path, summary = self.run_fake([window(elapsed=1000 / 74.54)])
        record = json.loads((path / "d05_window_01.json").read_text())
        self.assertEqual(record["status"], "FAIL")
        self.assertEqual(record["failure_reason"], "PPS_OUT_OF_RANGE")
        self.assertAlmostEqual(record["pps"], 74.54, places=2)
        self.assertEqual(record["sent"], 1000)
        self.assertEqual(len(record["processes"]), 2)
        self.assertIsNotNone(record["window_start_mono"])
        self.assertIsNotNone(record["window_end_mono"])
        self.assertEqual(summary["status"], "FAIL")
        by_id = {w["window"]: w for w in summary["windows"]}
        self.assertEqual(by_id[2]["status"], "NOT_RUN")
        self.assertEqual(by_id[3]["status"], "NOT_RUN")
        for index in (2, 3):
            rec = json.loads(
                (path / f"d05_window_{index:02d}.json").read_text())
            self.assertEqual(rec["status"], "NOT_RUN")
            self.assertEqual(rec["failure_reason"], "WINDOW_NOT_REACHED")
            self.assertEqual(rec, by_id[index])

    def test_all_windows_pass(self):
        path, summary = self.run_fake([
            window(1), window(2), window(3),
        ])
        self.assertEqual(summary["status"], "PASS")
        for index in (1, 2, 3):
            record = json.loads(
                (path / f"d05_window_{index:02d}.json").read_text())
            self.assertEqual(record["status"], "PASS")
            self.assertEqual(record["pps"], 100.0)

    def test_process_count_must_be_two(self):
        path, summary = self.run_fake([
            window(processes=[proc()]),
        ])
        record = json.loads((path / "d05_window_01.json").read_text())
        self.assertEqual(record["status"], "FAIL")
        self.assertIn("PROCESS_COUNT_NOT_2", record["reasons"])
        self.assertEqual(summary["status"], "FAIL")

    def test_aggregate_must_match_processes(self):
        path, summary = self.run_fake([
            window(sent=999, processes=[proc(), proc()]),
        ])
        record = json.loads((path / "d05_window_01.json").read_text())
        self.assertEqual(record["status"], "FAIL")
        self.assertIn("AGGREGATE_SENT_MISMATCH", record["reasons"])

    def test_partial_missing_or_true_is_rejected(self):
        for value in ("missing", True):
            item = window()
            if value == "missing":
                del item["partial"]
            else:
                item["partial"] = True
            path, summary = self.run_fake([item])
            record = json.loads((path / "d05_window_01.json").read_text())
            self.assertEqual(record["status"], "FAIL")
            self.assertIn("PARTIAL_MISSING_OR_TRUE", record["reasons"])

    def test_missing_loss_is_derived_with_source(self):
        proc_a = proc()
        del proc_a["loss_pct"]
        path, summary = self.run_fake([
            window(processes=[proc_a, proc()]),
        ])
        record = json.loads((path / "d05_window_01.json").read_text())
        self.assertEqual(record["status"], "PASS")
        self.assertEqual(record["processes"][0]["loss_pct"], 0.0)
        self.assertEqual(record["processes"][0]["loss_pct_source"],
                         "DERIVED_FROM_SENT_RECV")

    def test_missing_loss_with_invalid_recv_fails_closed(self):
        proc_a = {"sent": 500, "recv": 600, "elapsed_s": 10.0}
        path, summary = self.run_fake([
            window(processes=[proc_a, proc()]),
        ])
        record = json.loads((path / "d05_window_01.json").read_text())
        self.assertEqual(record["status"], "FAIL")
        self.assertIn("PROCESS_RECV_RANGE", record["reasons"])
        self.assertIsNone(record["processes"][0]["loss_pct"])

    def test_process_loss_inconsistent_rejected(self):
        path, summary = self.run_fake([
            window(processes=[proc(loss=50.0), proc()]),
        ])
        record = json.loads((path / "d05_window_01.json").read_text())
        self.assertEqual(record["status"], "FAIL")
        self.assertIn("PROCESS_LOSS_INCONSISTENT", record["reasons"])

    def test_missing_window_marks_not_run_and_fails(self):
        path, summary = self.run_fake([window(1), window(2)])
        # FakeLoad returns None for window 3 after two items.
        self.assertEqual(summary["status"], "FAIL")
        by_id = {w["window"]: w for w in summary["windows"]}
        self.assertEqual(by_id[3]["status"], "NOT_RUN")
        self.assertEqual(by_id[3]["failure_reason"], "WINDOW_MISSING")
        rec = json.loads((path / "d05_window_03.json").read_text())
        self.assertEqual(rec["failure_reason"], "WINDOW_MISSING")

    def test_cleanup_failure_cannot_pass(self):
        summary = summarize([evaluated(1), evaluated(2), evaluated(3)],
                            cleanup_errors=["load_worker_join_timeout"])
        self.assertEqual(summary["status"], "FAIL")
        self.assertFalse(summary["status"] == "PASS")

    def test_ble_close_error_cannot_pass(self):
        summary = summarize([evaluated(1), evaluated(2), evaluated(3)],
                            ble_close_error="disconnect_timeout")
        self.assertEqual(summary["status"], "FAIL")

    def test_run_error_cannot_pass(self):
        summary = summarize([evaluated(1), evaluated(2), evaluated(3)],
                            run_error="POST_LOAD_COMMAND_FAILED")
        self.assertEqual(summary["status"], "FAIL")
        self.assertEqual(summary["run_error"], "POST_LOAD_COMMAND_FAILED")

    def test_finalize_cleanup_marks_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            summary = {"status": "PASS", "window_count": 3,
                       "windows": [evaluated(1), evaluated(2), evaluated(3)]}
            final = finalize_summary(tmp, summary,
                                     cleanup_errors=["cleanup_failed"])
            self.assertEqual(final["status"], "FAIL")
            self.assertEqual(final["cleanup_errors"], ["cleanup_failed"])

    def test_window_write_failure_cannot_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            load = FakeLoad([window(1)], [(0.0, 10.0)])
            with mock.patch(
                    "d05_window_policy.write_window_record",
                    side_effect=OSError("disk full")):
                summary = run_windows(load, tmp,
                                      window_times=load.window_times)
            self.assertEqual(summary["status"], "FAIL")
            self.assertEqual(summary["windows"][0]["failure_reason"],
                             "WINDOW_WRITE_FAILED")
            self.assertIn("WINDOW_WRITE_FAILED",
                          summary["windows"][0]["reasons"])

    def test_nonfinite_loss_elapsed_and_time_rejected(self):
        for label, item, times in (
            ("loss", window(processes=[proc(loss=float("nan")), proc()]),
             [(0.0, 10.0)]),
            ("elapsed", window(elapsed=float("nan")), [(0.0, 10.0)]),
            ("time", window(), [(float("nan"), 10.0)]),
        ):
            path, summary = self.run_fake([item], times)
            record = json.loads((path / "d05_window_01.json").read_text())
            self.assertEqual(record["status"], "FAIL", label)
            self.assertIn("PROCESS_LOSS_NONFINITE", record["reasons"]) if                 label == "loss" else None
            self.assertEqual(summary["status"], "FAIL")

    def test_window_time_missing_rejected(self):
        path, summary = self.run_fake([window()], times=[])
        record = json.loads((path / "d05_window_01.json").read_text())
        self.assertEqual(record["status"], "FAIL")
        self.assertIn("WINDOW_TIME_MISSING", record["reasons"])
        self.assertEqual(summary["status"], "FAIL")

    def test_not_run_write_failure_is_classified(self):
        import d05_window_policy as policy
        real_write = policy.write_window_record
        with tempfile.TemporaryDirectory() as tmp:
            load = FakeLoad([window(1)], [(0.0, 10.0)])

            def fail_not_run(out_dir, record):
                if record["status"] == "NOT_RUN":
                    raise OSError("disk full")
                return real_write(out_dir, record)

            with mock.patch("d05_window_policy.write_window_record",
                            side_effect=fail_not_run):
                summary = run_windows(load, tmp,
                                      window_times=load.window_times)
            self.assertEqual(summary["status"], "FAIL")
            by_id = {w["window"]: w for w in summary["windows"]}
            self.assertEqual(by_id[2]["failure_reason"],
                             "WINDOW_WRITE_FAILED")

    def test_no_tmp_files_left(self):
        path, _ = self.run_fake([window(1), window(2), window(3)])
        self.assertEqual(list(path.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
