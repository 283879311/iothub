import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import soak01_runner as r  # noqa: E402


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


def sample(now, uptime=None, free=40000, largest=34000, mqtt=True,
           firmware="1.3-8ccef54", build_sha="c467c449e",
           device_id="IotHub-65D8", partition="ota_0"):
    return {
        "device_id": device_id,
        "firmware": firmware,
        "build_sha": build_sha,
        "uptime_ms": int(now * 1000 + 100000) if uptime is None else uptime,
        "reset_reason": "poweron",
        "partition_label": partition,
        "ota_state": "valid",
        "free_heap": free,
        "largest": largest,
        "mqtt_connected": mqtt,
        "mqtt_last_error": "",
        "net_mode": "sta",
        "mode_present": False,
    }


def cfg(**over):
    base = dict(baseline_s=120, baseline_max_s=600, soak_s=120,
                interval_s=60, max_sample_gap_s=120,
                free_normal_kb=30, largest_normal_kb=24,
                free_stop_kb=8, largest_stop_kb=6,
                mqtt_max_disconnects=1, mqtt_recovery_s=60)
    base.update(over)
    return r.Config(**base)


class RunnerTests(unittest.TestCase):
    def run_with(self, session_fn, telemetry=None, params=None, serial=None):
        clock = FakeClock()
        tmp = tempfile.TemporaryDirectory()
        serial_path = Path(tmp.name) / "serial.log"
        serial_path.write_text("", encoding="utf-8")
        if serial:
            serial_path.write_text(serial, encoding="utf-8")
        tail = r.SerialTail(serial_path)
        telemetry_fn = telemetry or (lambda ws, we: {"status": "PASS"})
        runner = r.Runner(params or cfg(), session_fn, tail, clock, tmp.name,
                          telemetry_fn)
        summary = runner.run()
        tmp.cleanup()
        return summary, clock, None, None

    def test_steady_pass(self):
        def sess(now):
            return sample(now)
        summary, clock, _, _ = self.run_with(sess)
        self.assertEqual(summary["verdict"], "PASS")
        self.assertEqual(summary["window_start"], 120.0)
        self.assertEqual(summary["window_end"], 240.0)

    def test_baseline_reset_restarts(self):
        state = {"reset": False}

        def sess(now):
            if now == 60 and not state["reset"]:
                state["reset"] = True
                return sample(now, uptime=500)
            return sample(now)
        summary, _, _, _ = self.run_with(sess)
        self.assertGreaterEqual(summary["baseline_restarts"], 1)
        self.assertEqual(summary["verdict"], "PASS")

    def test_window_uptime_decrease_fails(self):
        def sess(now):
            if now == 120:
                return sample(now, uptime=500)
            return sample(now)
        summary, _, _, _ = self.run_with(sess, params=cfg(baseline_s=60))
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "uptime_decrease")

    def test_three_consecutive_failures(self):
        def sess(now):
            if now >= 120:
                raise RuntimeError("ble down")
            return sample(now)
        summary, _, _, _ = self.run_with(sess, params=cfg(baseline_s=60))
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "consecutive_session_failures")

    def test_resource_stop(self):
        def sess(now):
            if now == 120:
                return sample(now, free=4000)
            return sample(now)
        summary, _, _, _ = self.run_with(sess, params=cfg(baseline_s=60))
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "resource_stop")

    def test_baseline_resource_blocked(self):
        def sess(now):
            return sample(now, free=20000)
        summary, _, _, _ = self.run_with(sess)
        self.assertEqual(summary["verdict"], "BLOCKED")
        self.assertEqual(summary["reason"], "baseline_resource_below_normal")

    def test_identity_mismatch(self):
        def sess(now):
            return sample(now, firmware="1.3-956afcd")
        summary, _, _, _ = self.run_with(sess)
        self.assertEqual(summary["verdict"], "BLOCKED")

    def test_telemetry_not_measurable(self):
        def sess(now):
            return sample(now)
        summary, _, _, _ = self.run_with(
            sess, telemetry=lambda ws, we: {"status": "NOT_MEASURABLE"})
        self.assertEqual(summary["verdict"], "PASS_WITH_GAPS")
        self.assertEqual(summary["reason"], "telemetry_not_measurable")

    def test_telemetry_fail(self):
        def sess(now):
            return sample(now)
        summary, _, _, _ = self.run_with(
            sess, telemetry=lambda ws, we: {"status": "FAIL"})
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "telemetry_fail")

    def test_mqtt_disconnect_count(self):
        def sess(now):
            mqtt = not (now in (120, 240))
            return sample(now, mqtt=mqtt)
        summary, _, _, _ = self.run_with(
            sess, params=cfg(baseline_s=60, soak_s=240))
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "mqtt_disconnect_count")

    def test_serial_reset_in_baseline_restarts(self):
        clock = FakeClock()
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "serial.log"
        path.write_text("", encoding="utf-8")
        state = {"done": False}

        def sess(now):
            if now == 60 and not state["done"]:
                with path.open("a", encoding="utf-8") as f:
                    f.write("rst:0x1 (POWERON_RESET)\n")
                state["done"] = True
            return sample(now)
        runner = r.Runner(cfg(), sess, r.SerialTail(path), clock, tmp.name,
                          lambda ws, we: {"status": "PASS"})
        summary = runner.run()
        tmp.cleanup()
        self.assertGreaterEqual(summary["baseline_restarts"], 1)
        self.assertEqual(summary["verdict"], "PASS")

    def test_serial_reset_in_window_fails(self):
        clock = FakeClock()
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "serial.log"
        path.write_text("", encoding="utf-8")
        state = {"done": False}

        def sess(now):
            if now == 120 and not state["done"]:
                with path.open("a", encoding="utf-8") as f:
                    f.write("rst:0x3 (SW_RESET)\n")
                state["done"] = True
            return sample(now)
        runner = r.Runner(cfg(baseline_s=60), sess, r.SerialTail(path), clock,
                          tmp.name, lambda ws, we: {"status": "PASS"})
        summary = runner.run()
        tmp.cleanup()
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "reset_in_window")

    def test_sample_gap(self):
        clock = FakeClock()

        def sess(now):
            if now == 60:
                clock.t += 500
            return sample(now)
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "serial.log"
        path.write_text("", encoding="utf-8")
        runner = r.Runner(cfg(baseline_s=600), sess, r.SerialTail(path), clock,
                          tmp.name, lambda ws, we: {"status": "PASS"})
        summary = runner.run()
        tmp.cleanup()
        self.assertEqual(summary["verdict"], "INCOMPLETE")
        self.assertEqual(summary["reason"], "sample_gap")


if __name__ == "__main__":
    unittest.main()
