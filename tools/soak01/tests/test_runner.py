import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import soak01_runner as r  # noqa: E402
import soak01_cli as cli  # noqa: E402


from support import FakeClock, FakeProc, sample, cfg, telemetry_pass


class RunnerTests(unittest.TestCase):
    def run_with(self, session_fn, telemetry=None, params=None,
                 serial_lines=None, capture=None, clock=None):
        clock = clock or FakeClock()
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "serial.log"
        path.write_text("".join(serial_lines or []), encoding="utf-8")
        runner = r.Runner(params or cfg(), session_fn, r.SerialTail(path),
                          clock, tmp.name, telemetry or telemetry_pass,
                          capture)
        summary = runner.run()
        tmp.cleanup()
        return summary, clock

    def test_steady_pass(self):
        summary, clock = self.run_with(lambda now, deadline=None: sample(now))
        self.assertEqual(summary["verdict"], "PASS")
        self.assertEqual(summary["window_start_mono"], 120.0)
        self.assertEqual(summary["window_start_wall"], 1_700_000_120.0)
        self.assertEqual(summary["failed_sessions"], 0)

    def test_dual_clock_window_uses_wall_time(self):
        clock = FakeClock(mono0=5_000_000.0, wall0=1_600_000_000.0)
        seen = {}

        def telemetry(ws, we):
            seen["ws"], seen["we"] = ws, we
            return telemetry_pass()

        summary, _ = self.run_with(lambda now, deadline=None: sample(now),
                                   telemetry=telemetry, clock=clock)
        self.assertEqual(seen["ws"], 1_600_000_120.0)
        self.assertEqual(seen["we"], 1_600_000_240.0)
        self.assertEqual(summary["window_start_mono"], 5_000_120.0)

    def test_baseline_uptime_reset_restarts(self):
        state = {"reset": False}

        def sess(now, deadline=None):
            if now == 60 and not state["reset"]:
                state["reset"] = True
                return sample(now, uptime=500)
            return sample(now)
        summary, _ = self.run_with(sess)
        self.assertGreaterEqual(summary["baseline_restarts"], 1)
        self.assertEqual(summary["verdict"], "PASS")

    def test_serial_reset_baseline_restarts(self):
        tmp_path = {}

        def sess(now, deadline=None):
            if now == 60 and "done" not in tmp_path:
                tmp_path["done"] = True
                with open(tmp_path["path"], "a", encoding="utf-8") as f:
                    f.write("rst:0x1 (POWERON_RESET)\n")
            return sample(now)
        clock = FakeClock()
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "serial.log"
        path.write_text("", encoding="utf-8")
        tmp_path["path"] = str(path)
        runner = r.Runner(cfg(), sess, r.SerialTail(path), clock, tmp.name,
                          telemetry_pass)
        summary = runner.run()
        tmp.cleanup()
        self.assertGreaterEqual(summary["baseline_restarts"], 1)
        self.assertEqual(summary["verdict"], "PASS")

    def test_window_uptime_drop_fails(self):
        def sess(now, deadline=None):
            if now == 120:
                return sample(now, uptime=500)
            return sample(now)
        summary, _ = self.run_with(sess, params=cfg(baseline_s=60))
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "reset_in_window")

    def test_reset_reason_change_fails(self):
        def sess(now, deadline=None):
            if now == 120:
                return sample(now, reset_reason="sw")
            return sample(now)
        summary, _ = self.run_with(sess, params=cfg(baseline_s=60))
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "reset_in_window")

    def test_serial_reset_window_fails(self):
        state = {"done": False}

        def sess(now, deadline=None):
            if now == 120 and not state["done"]:
                state["done"] = True
                with open(state["path"], "a", encoding="utf-8") as f:
                    f.write("rst:0x3 (SW_RESET)\n")
            return sample(now)
        clock = FakeClock()
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "serial.log"
        path.write_text("", encoding="utf-8")
        state["path"] = str(path)
        runner = r.Runner(cfg(baseline_s=60), sess, r.SerialTail(path), clock,
                          tmp.name, telemetry_pass)
        summary = runner.run()
        tmp.cleanup()
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "reset_in_window")

    def test_total_failed_sessions_boundary(self):
        def sess(now, deadline=None):
            if (120 <= now < 126 or 240 <= now < 250
                    or 360 <= now < 380):
                raise r.SessionError("connect", "refused")
            return sample(now)
        summary, _ = self.run_with(
            sess, params=cfg(baseline_s=60, soak_s=600, ble_recovery_s=90, serial_stall_s=600))
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "session_failure_limit")
        self.assertEqual(summary["failed_sessions"], 3)

    def test_consecutive_failures(self):
        def sess(now, deadline=None):
            if now >= 120:
                raise r.SessionError("read", "timeout")
            return sample(now)
        summary, _ = self.run_with(
            sess, params=cfg(baseline_s=60, max_consecutive_failures=1))
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "session_failure_limit")

    def test_ble_recovery_timeout(self):
        def sess(now, deadline=None):
            if 120 <= now < 160:
                raise r.SessionError("login", "bad credentials")
            return sample(now)
        summary, _ = self.run_with(
            sess, params=cfg(baseline_s=60, soak_s=600, serial_stall_s=600))
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "ble_recovery_timeout")
        self.assertEqual(summary["ble_last_failure_stage"], "login")

    def test_ble_failure_stage_recorded(self):
        def sess(now, deadline=None):
            if now == 120:
                raise r.SessionError("login", "bad credentials")
            return sample(now)
        summary, _ = self.run_with(
            sess, params=cfg(baseline_s=60, soak_s=600, ble_recovery_s=90))
        self.assertEqual(summary["ble_failure_stages"], ["login"])

    def test_ble_recovery_success_records_actual_time(self):
        def sess(now, deadline=None):
            if 120 <= now < 121:
                raise r.SessionError("login", "bad", {"connect": 10, "login": 20})
            return sample(now)
        summary, _ = self.run_with(
            sess, params=cfg(baseline_s=60, soak_s=600, serial_stall_s=1200))
        self.assertEqual(summary["verdict"], "PASS")
        self.assertAlmostEqual(summary["ble_recovery_max_s"], 3.0)
        self.assertEqual(summary["failed_sessions"], 1)
        self.assertEqual(summary["ble_failure_stages"], ["login"])
        self.assertEqual(summary["ble_last_failure_stage"], "login")
        self.assertEqual(summary["ble_failure_stage_ms"][0]["login"], 20)

    def test_wall_clock_jump_uses_actual_end(self):
        clock = FakeClock()

        def sess(now, deadline=None):
            if now == 180:
                clock.jump_wall(100)
            return sample(now)
        clock_ref = clock

        def telemetry(ws, we):
            self.assertEqual(we, clock_ref.wall())
            return telemetry_pass()

        summary, _ = self.run_with(
            sess, telemetry=telemetry, clock=clock_ref,
            params=cfg(baseline_s=60, soak_s=120))
        self.assertEqual(summary["window_end_wall"], 1_700_000_280.0)

    def test_mqtt_interval_recorded(self):
        def sess(now, deadline=None):
            return sample(now, mqtt=(now != 120))
        summary, _ = self.run_with(
            sess, params=cfg(baseline_s=60, soak_s=240))
        self.assertEqual(summary["verdict"], "PASS")
        self.assertEqual(len(summary["mqtt_intervals"]), 1)
        interval = summary["mqtt_intervals"][0]
        self.assertTrue(interval["recovered"])
        self.assertEqual(interval["duration_s"], 60)

    def test_serial_mqtt_disconnect_count(self):
        state = {"path": None}

        def sess(now, deadline=None):
            if now in (120, 240):
                with open(state["path"], "a", encoding="utf-8") as f:
                    f.write("MQTT_EVENT_DISCONNECTED\n")
                    f.write("MQTT_EVENT_CONNECTED\n")
            return sample(now)
        clock = FakeClock()
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "serial.log"
        path.write_text("", encoding="utf-8")
        state["path"] = str(path)
        runner = r.Runner(cfg(baseline_s=60, soak_s=240), sess,
                          r.SerialTail(path), clock, tmp.name, telemetry_pass)
        summary = runner.run()
        tmp.cleanup()
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "mqtt_disconnect_count")
        self.assertEqual(summary["serial_mqtt_disconnects"], 2)

    def test_telemetry_summary_exception(self):
        def telemetry(ws, we):
            raise RuntimeError("tb file unreadable")
        summary, _ = self.run_with(lambda now, deadline=None: sample(now), telemetry=telemetry)
        self.assertEqual(summary["verdict"], "PASS_WITH_GAPS")
        self.assertEqual(summary["telemetry"]["status"], "NOT_MEASURABLE")
        self.assertIn("tb file unreadable", summary["telemetry"]["error"])

    def test_stop_capture_terminates(self):
        proc = FakeProc(exit_code=None)
        cli._stop_capture(proc)
        self.assertTrue(proc.terminated)

    def test_recovery_budget_starts_at_failure_detection(self):
        clock = FakeClock()
        seen = {}

        def sess(now, deadline=None):
            if now == 120:
                clock.advance(25)
                raise r.SessionError("connect", "slow failure")
            if deadline is not None:
                seen["deadline"] = deadline
            return sample(now)
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "serial.log"
        path.write_text("", encoding="utf-8")
        runner = r.Runner(cfg(baseline_s=60, soak_s=600, serial_stall_s=1200),
                          sess, r.SerialTail(path), clock, tmp.name,
                          telemetry_pass)
        summary = runner.run()
        tmp.cleanup()
        self.assertEqual(summary["verdict"], "PASS")
        self.assertAlmostEqual(summary["ble_recovery_max_s"], 3.0)
        self.assertEqual(summary["failed_sessions"], 1)
        self.assertEqual(seen["deadline"], 175.0)
        self.assertGreaterEqual(summary["window_failed_samples"], 1)

    def test_retry_crosses_deadline_fails(self):
        clock = FakeClock()

        def sess(now, deadline=None):
            if now == 120:
                raise r.SessionError("read", "first")
            if now == 123:
                clock.advance(35)
                return sample(now)
            return sample(now)
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "serial.log"
        path.write_text("", encoding="utf-8")
        runner = r.Runner(cfg(baseline_s=60, soak_s=600, serial_stall_s=1200),
                          sess, r.SerialTail(path), clock, tmp.name,
                          telemetry_pass)
        summary = runner.run()
        tmp.cleanup()
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "ble_recovery_timeout")

    def test_recovery_exactly_30s_allowed(self):
        def sess(now, deadline=None):
            if 120 <= now < 150:
                raise r.SessionError("read", "not yet")
            return sample(now)
        summary, _ = self.run_with(
            sess, params=cfg(baseline_s=60, soak_s=600, serial_stall_s=1200))
        self.assertEqual(summary["verdict"], "PASS")
        self.assertAlmostEqual(summary["ble_recovery_max_s"], 30.0)

    def test_early_stop_records_actual_window_end(self):
        def sess(now, deadline=None):
            if now == 120:
                return sample(now, free=4000)
            return sample(now)
        summary, _ = self.run_with(
            sess, params=cfg(baseline_s=60, soak_s=120))
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertFalse(summary["window_complete"])
        self.assertEqual(summary["window_end_wall_planned"], 1_700_000_180.0)
        self.assertEqual(summary["window_end_wall_actual"], 1_700_000_120.0)
        self.assertEqual(summary["telemetry"]["status"], "NOT_MEASURABLE")

    def test_mqtt_timeout_window_incomplete(self):
        def sess(now, deadline=None):
            return sample(now, mqtt=(now < 120))
        summary, _ = self.run_with(
            sess, params=cfg(baseline_s=60, soak_s=600, serial_stall_s=1200))
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "mqtt_recovery_timeout")
        self.assertFalse(summary["window_complete"])
        self.assertEqual(summary["telemetry"]["status"], "NOT_MEASURABLE")

    def test_ble_timeout_window_incomplete(self):
        def sess(now, deadline=None):
            if now >= 120:
                raise r.SessionError("login", "down")
            return sample(now)
        summary, _ = self.run_with(
            sess, params=cfg(baseline_s=60, soak_s=600, serial_stall_s=1200))
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertFalse(summary["window_complete"])
        self.assertEqual(summary["telemetry"]["status"], "NOT_MEASURABLE")

    def test_unknown_interval_count(self):
        self.assertEqual(r.count_unknown(60, 300, 60, 3), 1)
        self.assertEqual(r.count_unknown(60, 300, 60, 4), 0)
        self.assertEqual(r.count_unknown(60, 300, 60, 0), 4)

    def test_window_stats_combination(self):
        samples = [
            {"ts_mono": 60},
            {"ts_mono": 120, "error": "failed"},
            {"ts_mono": 240},
            {"ts_mono": 360},
        ]
        stats = r.window_stats(samples, 60, 300, 60)
        self.assertEqual(stats["valid_samples"], 2)
        self.assertEqual(stats["failed_samples"], 1)
        self.assertEqual(stats["unknown_intervals"], 2)

    def test_remaining_budget_exact(self):
        import soak01_io as io
        self.assertIsNone(io.remaining_budget(None))
        self.assertAlmostEqual(io.remaining_budget(10.0, 9.95), 0.05)
        self.assertEqual(io.remaining_budget(10.0, 10.0), 0.0)
        self.assertLess(io.remaining_budget(10.0, 10.1), 0.0)

    def test_deadline_remaining_raises_before_ble_call(self):
        import soak01_io as io
        self.assertAlmostEqual(io.deadline_remaining(10.0, 9.95), 0.05)
        with self.assertRaises(io.SessionError):
            io.deadline_remaining(10.0, 10.0)
        with self.assertRaises(io.SessionError):
            io.deadline_remaining(10.0, 10.1)

    def test_runner_window_stats_failed_and_unknown(self):
        clock = FakeClock()

        def sess(now, deadline=None):
            if now == 120:
                raise r.SessionError("read", "failed sample")
            if now == 183:
                clock.advance(60)
            return sample(now)
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "serial.log"
        path.write_text("", encoding="utf-8")
        runner = r.Runner(cfg(baseline_s=60, soak_s=240, serial_stall_s=1200),
                          sess, r.SerialTail(path), clock, tmp.name,
                          telemetry_pass)
        summary = runner.run()
        tmp.cleanup()
        self.assertTrue(summary["window_complete"])
        self.assertEqual(summary["window_failed_samples"], 1)
        self.assertEqual(summary["mqtt_unknown_intervals"], 1)

    def test_mqtt_unrecovered_interval_closed(self):
        def sess(now, deadline=None):
            return sample(now, mqtt=(now < 120))
        summary, _ = self.run_with(
            sess, params=cfg(baseline_s=60, soak_s=120))
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "mqtt_down_at_end")
        interval = summary["mqtt_intervals"][0]
        self.assertFalse(interval["recovered"])
        self.assertIsNotNone(interval["end_mono"])
        self.assertEqual(interval["duration_s"], 60)

    def test_stage_timings_failure_stages(self):
        import soak01_io as io
        connect = io.stage_timings(10.0, None, None, 10.5, "connect")
        self.assertEqual(connect["connect"], 500.0)
        self.assertIsNone(connect["login"])
        login = io.stage_timings(10.0, 10.2, None, 10.7, "login")
        self.assertAlmostEqual(login["login"], 500.0)
        self.assertIsNone(login["read"])
        read = io.stage_timings(10.0, 10.2, 10.4, 11.0, "read")
        self.assertAlmostEqual(read["read"], 600.0)

    def test_resource_stop(self):
        def sess(now, deadline=None):
            if now == 120:
                return sample(now, free=4000)
            return sample(now)
        summary, _ = self.run_with(sess, params=cfg(baseline_s=60))
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "resource_stop")

    def test_resource_warning_recorded(self):
        def sess(now, deadline=None):
            if now == 120:
                return sample(now, free=25000, largest=25000)
            return sample(now)
        summary, _ = self.run_with(sess, params=cfg(baseline_s=60))
        self.assertEqual(summary["verdict"], "PASS")
        self.assertEqual(summary["resource_warnings"], 1)

    def test_baseline_resource_blocked(self):
        summary, _ = self.run_with(lambda now, deadline=None: sample(now, free=20000))
        self.assertEqual(summary["verdict"], "BLOCKED")
        self.assertEqual(summary["reason"], "baseline_resource_below_normal")

    def test_identity_mismatch(self):
        summary, _ = self.run_with(
            lambda now, deadline=None: sample(now, firmware="1.3-956afcd"))
        self.assertEqual(summary["verdict"], "BLOCKED")
        self.assertIn("identity", summary["reason"])

    def test_ota_state_identity(self):
        summary, _ = self.run_with(lambda now, deadline=None: sample(now, ota_state="aborted"))
        self.assertEqual(summary["verdict"], "BLOCKED")
        self.assertIn("identity", summary["reason"])

    def test_telemetry_not_measurable(self):
        summary, _ = self.run_with(
            lambda now, deadline=None: sample(now),
            telemetry=lambda ws, we: {"status": "NOT_MEASURABLE"})
        self.assertEqual(summary["verdict"], "PASS_WITH_GAPS")
        self.assertEqual(summary["reason"], "telemetry_not_measurable")

    def test_telemetry_pass_but_gaps_not_measurable(self):
        summary, _ = self.run_with(
            lambda now, deadline=None: sample(now),
            telemetry=lambda ws, we: {
                "status": "PASS", "device_side_gap": "NOT_MEASURABLE",
                "e2e_gap": "NOT_MEASURABLE"})
        self.assertEqual(summary["verdict"], "PASS_WITH_GAPS")

    def test_telemetry_fail(self):
        summary, _ = self.run_with(
            lambda now, deadline=None: sample(now),
            telemetry=lambda ws, we: {"status": "FAIL"})
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "telemetry_fail")

    def test_mqtt_disconnect_count(self):
        def sess(now, deadline=None):
            return sample(now, mqtt=not (now in (120, 240)))
        summary, _ = self.run_with(
            sess, params=cfg(baseline_s=60, soak_s=240))
        self.assertEqual(summary["verdict"], "FAIL")
        self.assertEqual(summary["reason"], "mqtt_disconnect_count")

    def test_mqtt_last_error_suspected(self):
        def sess(now, deadline=None):
            err = "transport" if now == 120 else ""
            return sample(now, mqtt_last_error=err)
        summary, _ = self.run_with(sess, params=cfg(baseline_s=60))
        self.assertEqual(summary["verdict"], "PASS")
        self.assertGreaterEqual(summary["mqtt_suspected"], 1)
        self.assertEqual(summary["mqtt_confirmed_disconnects"], 0)

    def test_serial_mqtt_events_used(self):
        state = {"done": False}

        def sess(now, deadline=None):
            if now == 120 and not state["done"]:
                state["done"] = True
                with open(state["path"], "a", encoding="utf-8") as f:
                    f.write("MQTT_EVENT_DISCONNECTED\n")
                    f.write("MQTT_EVENT_CONNECTED\n")
            return sample(now)
        clock = FakeClock()
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "serial.log"
        path.write_text("", encoding="utf-8")
        state["path"] = str(path)
        runner = r.Runner(cfg(baseline_s=60), sess, r.SerialTail(path), clock,
                          tmp.name, telemetry_pass)
        summary = runner.run()
        tmp.cleanup()
        self.assertEqual(summary["serial_mqtt_disconnects"], 1)
        self.assertEqual(summary["serial_mqtt_connects"], 1)

    def test_capture_exited(self):
        summary, _ = self.run_with(lambda now, deadline=None: sample(now),
                                   capture=FakeProc(exit_code=1))
        self.assertEqual(summary["verdict"], "INCOMPLETE")
        self.assertEqual(summary["reason"], "capture_exited")

    def test_serial_stall(self):
        summary, _ = self.run_with(
            lambda now, deadline=None: sample(now),
            params=cfg(baseline_s=60, soak_s=180, serial_stall_s=60))
        self.assertEqual(summary["verdict"], "INCOMPLETE")
        self.assertEqual(summary["reason"], "serial_stall")

    def test_sample_gap(self):
        clock = FakeClock()

        def sess(now, deadline=None):
            if now == 60:
                clock.advance(500)
            return sample(now)
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "serial.log"
        path.write_text("", encoding="utf-8")
        runner = r.Runner(cfg(baseline_s=600), sess, r.SerialTail(path), clock,
                          tmp.name, telemetry_pass)
        summary = runner.run()
        tmp.cleanup()
        self.assertEqual(summary["verdict"], "INCOMPLETE")
        self.assertEqual(summary["reason"], "sample_gap")

    def test_request_stop(self):
        clock = FakeClock()
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "serial.log"
        path.write_text("", encoding="utf-8")
        runner = r.Runner(cfg(), lambda now, deadline=None: sample(now), r.SerialTail(path),
                          clock, tmp.name, telemetry_pass)
        runner.request_stop("sigterm")
        summary = runner.run()
        tmp.cleanup()
        self.assertEqual(summary["verdict"], "INCOMPLETE")
        self.assertEqual(summary["reason"], "sigterm")

    def test_evidence_write_failure(self):
        clock = FakeClock()
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "serial.log"
        path.write_text("", encoding="utf-8")
        runner = r.Runner(cfg(), lambda now, deadline=None: sample(now), r.SerialTail(path),
                          clock, tmp.name, telemetry_pass)

        def fail(*_args):
            raise OSError("disk full")
        runner._write_evidence = fail
        summary = runner.run()
        tmp.cleanup()
        self.assertEqual(summary["verdict"], "INCOMPLETE")
        self.assertEqual(summary["reason"], "evidence_write_failed")


if __name__ == "__main__":
    unittest.main()
