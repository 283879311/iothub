import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tb_observer as t  # noqa: E402


class SummarizeTests(unittest.TestCase):
    def points(self, timestamps, key="net_mode"):
        return [{"ts": float(x), "key": key, "value": "sta"} for x in timestamps]

    def test_complete_pass(self):
        pts = self.points(range(0, 600, 60))
        out = t.summarize(pts, 60, 0, 600, ["net_mode"])
        self.assertEqual(out["expected"], 10)
        self.assertEqual(out["per_key"]["net_mode"]["received"], 10)
        self.assertEqual(out["status"], "PASS")

    def test_loss_fail(self):
        pts = self.points([0, 120, 180, 240, 300, 360, 420, 480])
        out = t.summarize(pts, 60, 0, 600, ["net_mode"])
        self.assertEqual(out["per_key"]["net_mode"]["received"], 8)
        self.assertEqual(out["status"], "FAIL")

    def test_gap_fail(self):
        pts = self.points([0, 180, 240, 300, 360, 420, 480, 540])
        out = t.summarize(pts, 60, 0, 600, ["net_mode"])
        self.assertEqual(out["per_key"]["net_mode"]["max_gap_s"], 180)
        self.assertEqual(out["status"], "FAIL")

    def test_not_measurable_without_period(self):
        out = t.summarize(self.points([0, 60]), None, 0, 600, ["net_mode"])
        self.assertEqual(out["status"], "NOT_MEASURABLE")

    def test_duplicate_points_are_deduplicated(self):
        pts = self.points(range(0, 600, 60)) + self.points(range(0, 600, 60))
        out = t.summarize(pts, 60, 0, 600, ["net_mode"])
        self.assertEqual(out["per_key"]["net_mode"]["received"], 10)
        self.assertEqual(out["status"], "PASS")

    def test_any_key_fail_marks_overall_fail(self):
        pts = self.points(range(0, 600, 60), "net_mode")
        pts += self.points([0], "uart_baudrate")
        out = t.summarize(pts, 60, 0, 600, ["net_mode", "uart_baudrate"])
        self.assertEqual(out["status"], "FAIL")

    def test_device_side_gap_not_measurable(self):
        out = t.summarize(self.points(range(0, 600, 60)), 60, 0, 600,
                          ["net_mode"])
        self.assertEqual(out["device_side_gap"], "NOT_MEASURABLE")
        self.assertIsNotNone(out["server_gap"])
        self.assertIsNotNone(out["e2e_gap"])


if __name__ == "__main__":
    unittest.main()
