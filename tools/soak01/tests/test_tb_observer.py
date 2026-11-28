import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tb_observer as t  # noqa: E402


def points(timestamps, key="net_mode"):
    return [{"ts": float(x), "key": key, "value": "sta"} for x in timestamps]


class SummarizeTests(unittest.TestCase):
    def test_server_complete_but_device_gap_not_measurable(self):
        out = t.summarize(points(range(0, 600, 60)), 60, 0, 600,
                          ["net_mode"])
        self.assertEqual(out["per_key"]["net_mode"]["received"], 10)
        self.assertEqual(out["per_key"]["net_mode"]["server_status"], "PASS")
        self.assertEqual(out["device_side_gap"], "NOT_MEASURABLE")
        self.assertEqual(out["e2e_gap"], "NOT_MEASURABLE")
        self.assertEqual(out["status"], "NOT_MEASURABLE")

    def test_server_loss_fails_even_without_device_counter(self):
        out = t.summarize(points([0, 120, 180, 240, 300, 360, 420, 480]),
                          60, 0, 600, ["net_mode"])
        self.assertEqual(out["per_key"]["net_mode"]["server_status"], "FAIL")
        self.assertEqual(out["status"], "FAIL")
        self.assertEqual(out["e2e_gap"], "NOT_MEASURABLE")

    def test_head_gap_fails(self):
        out = t.summarize(points(range(360, 601, 60)), 60, 0, 600,
                          ["net_mode"])
        self.assertGreaterEqual(out["per_key"]["net_mode"]["max_gap_s"], 360)
        self.assertEqual(out["status"], "FAIL")

    def test_tail_gap_fails(self):
        out = t.summarize(points(range(0, 241, 60)), 60, 0, 600,
                          ["net_mode"])
        self.assertGreaterEqual(out["per_key"]["net_mode"]["max_gap_s"], 360)
        self.assertEqual(out["status"], "FAIL")

    def test_zero_points_with_full_coverage_fails(self):
        out = t.summarize([], 60, 0, 600, ["net_mode"],
                          coverage={"start": 0, "end": 600,
                                    "truncated": False, "polls": 10,
                                    "errors": 0})
        self.assertEqual(out["per_key"]["net_mode"]["server_status"], "FAIL")
        self.assertEqual(out["status"], "FAIL")

    def test_gap_fails(self):
        out = t.summarize(points([0, 180, 240, 300, 360, 420, 480, 540]),
                          60, 0, 600, ["net_mode"])
        self.assertEqual(out["per_key"]["net_mode"]["max_gap_s"], 180)
        self.assertEqual(out["status"], "FAIL")

    def test_duplicate_points_are_deduplicated(self):
        pts = points(range(0, 600, 60)) + points(range(0, 600, 60))
        out = t.summarize(pts, 60, 0, 600, ["net_mode"])
        self.assertEqual(out["per_key"]["net_mode"]["received"], 10)

    def test_any_key_fail_marks_overall_fail(self):
        pts = points(range(0, 600, 60), "net_mode")
        pts += points([0], "uart_baudrate")
        out = t.summarize(pts, 60, 0, 600, ["net_mode", "uart_baudrate"])
        self.assertEqual(out["status"], "FAIL")

    def test_device_side_gap_not_measurable(self):
        out = t.summarize(points(range(0, 600, 60)), 60, 0, 600,
                          ["net_mode"])
        self.assertEqual(out["device_side_gap"], "NOT_MEASURABLE")
        self.assertEqual(out["e2e_gap"], "NOT_MEASURABLE")
        self.assertIsNotNone(out["server_gap"])

    def test_coverage_missing_is_not_measurable(self):
        out = t.summarize(points(range(0, 600, 60)), 60, 0, 600,
                          ["net_mode"], coverage={})
        self.assertFalse(out["coverage_ok"])
        self.assertEqual(out["status"], "NOT_MEASURABLE")

    def test_coverage_covering_window_still_needs_device_counter(self):
        out = t.summarize(points(range(0, 600, 60)), 60, 0, 600,
                          ["net_mode"],
                          coverage={"start": 0, "end": 600, "truncated": False, "polls": 10, "errors": 0})
        self.assertTrue(out["coverage_ok"])
        self.assertEqual(out["status"], "NOT_MEASURABLE")

    def test_device_counter_enables_three_gaps(self):
        out = t.summarize(points(range(0, 600, 60)), 60, 0, 600,
                          ["net_mode"],
                          coverage={"start": 0, "end": 600, "truncated": False, "polls": 10, "errors": 0},
                          device_publish_count=10)
        self.assertEqual(out["device_side_gap"], 0)
        self.assertEqual(out["e2e_gap"], 0)
        self.assertEqual(out["status"], "PASS")

    def test_coverage_errors_mark_not_measurable(self):
        out = t.summarize(points(range(0, 600, 60)), 60, 0, 600,
                          ["net_mode"],
                          coverage={"start": 0, "end": 600, "truncated": False,
                                    "polls": 10, "errors": 2})
        self.assertFalse(out["coverage_ok"])
        self.assertEqual(out["status"], "NOT_MEASURABLE")

    def test_summarize_jsonl_without_coverage_not_measurable(self):
        import tempfile
        from pathlib import Path
        tmp = tempfile.TemporaryDirectory()
        p = Path(tmp.name) / "tb.jsonl"
        p.write_text("", encoding="utf-8")
        out = t.summarize_jsonl(str(p), 60, 0, 600, ["net_mode"])
        tmp.cleanup()
        self.assertEqual(out["status"], "NOT_MEASURABLE")

    def test_not_measurable_without_period(self):
        out = t.summarize(points([0, 60]), None, 0, 600, ["net_mode"])
        self.assertEqual(out["status"], "NOT_MEASURABLE")

    def test_https_required(self):
        with self.assertRaises(ValueError):
            t.login("http://example.invalid", "u", "p")
        with self.assertRaises(ValueError):
            t.fetch_timeseries("http://example.invalid", "t", "d",
                               ["net_mode"], 0, 1)
        t._require_https("http://example.invalid", allow_http=True)


if __name__ == "__main__":
    unittest.main()
