import subprocess
import sys
import time
import unittest

sys.path.insert(0, "/tmp")
from ble_420ms_pilot2_orchestrator import (  # noqa: E402
    CommandDisconnected,
    CommandTimeout,
    Pilot2Orchestrator,
    PilotConfig,
    cleanup_processes,
)
from ble_420ms_pilot2_policy import (  # noqa: E402
    REQUIRED_MANIFEST_FIELDS,
    missing_manifest_fields,
)


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


class FakeSerial:
    def __init__(self, gen=3, delay_s=0.0, events=None, open_error=None,
                 fault_after_arm=None):
        self.gen = gen
        self.delay_s = delay_s
        self.events = events if events is not None else []
        self.open_error = open_error
        self.fault_after_arm = fault_after_arm
        self.opened = False
        self.open_count = 0
        self.close_count = 0
        self.arm_count = 0
        self.disarm_count = 0
        self.armed = False
        self.operator_expected = False
        self.disconnect_event = None
        self.last_ev = None
        self.wait_count = 0
        self.disarm_after_event = None
        self.fault = None
        self.current_gen = None
        self.session_count = 1
        self.evidence_counts = {
            "update_requested": 0,
            "conn_update_count": 0,
            "ll_timeout_count": 0,
            "wifi_events": [],
        }

    def open(self):
        self.open_count += 1
        if self.open_error:
            raise RuntimeError(self.open_error)
        self.opened = True

    def arm(self):
        self.arm_count += 1
        self.armed = True
        self.fault = None
        if self.fault_after_arm is not None:
            self.fault = dict(self.fault_after_arm)

    def close(self):
        if self.opened:
            self.close_count += 1
            self.events.append("serial.close")
            self.opened = False

    def disarm(self):
        self.disarm_count += 1
        self.disarm_after_event = self.last_ev is not None
        self.armed = False

    def expect_operator_end(self):
        self.operator_expected = True

    def last_disconnect(self):
        return self.last_ev

    def wait_disconnect(self, timeout):
        self.wait_count += 1
        if self.disconnect_event is None:
            return None
        if self.delay_s:
            time.sleep(self.delay_s)
        self.last_ev = self.disconnect_event
        return self.last_ev

    def poll_fault(self):
        return self.fault

    def evidence(self):
        ev = dict(self.evidence_counts)
        ev["session_count"] = self.session_count
        return ev


class FakeBle:
    def __init__(self, serial, gen=3, fail_at=None, timeout_at=None,
                 raise_at=None, disconnect_gen=None, policy_gen=None,
                 device_id="IotHub-65D8", build_sha="dabde5c16",
                 events=None, connect_error=None):
        self.serial = serial
        self.gen = gen
        self.fail_at = fail_at
        self.timeout_at = timeout_at
        self.raise_at = raise_at
        self.disconnect_gen = disconnect_gen
        self.policy_gen = policy_gen
        self.device_id = device_id
        self.build_sha = build_sha
        self.events = events if events is not None else []
        self.connect_error = connect_error
        self.command_calls = 0
        self.close_count = 0
        self.connected = False

    def connect(self):
        if self.connect_error:
            raise RuntimeError(self.connect_error)
        self.connected = True
        self.serial.current_gen = self.gen

    def device_info(self):
        return {"build_sha": self.build_sha, "device_id": self.device_id}

    def policy(self):
        return {
            "gen": self.policy_gen if self.policy_gen is not None else self.gen,
            "status": "preference_unmet",
            "legal": 1,
            "preference_met": 0,
            "itvl_ms": 45,
            "latency": 0,
            "sup_ms": 420,
        }

    def session_generation(self):
        return self.serial.current_gen

    def send_device_info(self, index):
        self.command_calls += 1
        if self.timeout_at is not None and self.command_calls == self.timeout_at:
            raise CommandTimeout("timeout")
        if self.fail_at is not None and self.command_calls == self.fail_at:
            self.serial.last_ev = {"gen": self.gen, "reason": 0x222}
            raise CommandDisconnected("disconnected")
        if self.raise_at is not None and self.command_calls == self.raise_at:
            raise RuntimeError("boom")
        latency = 10.0 + (index % 7)
        tx_mono = 1000.0 + index
        return {"ok": True, "request_id": f"di-{index}",
                "tx_mono": tx_mono,
                "rx_mono": tx_mono + (latency / 1000.0),
                "latency_ms": latency}

    def disconnect(self):
        reason = 0x213 if self.serial.operator_expected else 0x222
        gen = (self.disconnect_gen if self.disconnect_gen is not None
               else self.gen)
        self.serial.disconnect_event = {"gen": gen, "reason": reason}
        self.connected = False

    def close(self):
        self.close_count += 1
        self.events.append("ble.close")
        self.connected = False


class FakeLoad:
    def __init__(self, windows, fence="partial", fault_at_poll=None,
                 extra_windows=None, cleanup_error="", events=None):
        self.queue = list(windows)
        self.fence_spec = fence
        self.fault_at_poll = fault_at_poll
        self.extra_windows = list(extra_windows or [])
        self.cleanup_error = cleanup_error
        self.events = events if events is not None else []
        self.history = []
        self.polls = 0
        self.fault = None
        self.failed_window_added = False
        self.started = False
        self.stopped = False
        self.children = 2
        self.target_ip = None

    def start(self, target_ip=None):
        self.started = True
        self.target_ip = target_ip

    def wait_next_window(self, timeout):
        if not self.queue:
            return None
        w = self.queue.pop(0)
        self.history.append(w)
        return w

    def poll_fault(self):
        self.polls += 1
        if (self.fault_at_poll is not None and
                self.polls >= self.fault_at_poll and self.fault is None):
            self.fault = {"kind": "load_window"}
            if not self.failed_window_added:
                self.history.append({"sent": 900, "elapsed_s": 10.0,
                                     "ok": False, "partial": False})
                self.failed_window_added = True
        return self.fault

    def fence_window(self, timeout):
        if self.fence_spec == "partial":
            w = {"sent": 500, "elapsed_s": 5.0, "ok": False,
                 "partial": True}
        elif isinstance(self.fence_spec, dict):
            w = dict(self.fence_spec)
        else:
            w = None
        if w is not None:
            self.history.append(w)
            if not w.get("partial") and not w.get("ok", True):
                self.fault = {"kind": "load_window"}
        return w

    def snapshot_windows(self):
        return list(self.history) + list(self.extra_windows)

    def stop_and_join(self):
        self.stopped = True
        self.children = 0
        self.events.append("load.stop")
        return self.cleanup_error


def snap(state):
    value = {
        "sta_connected": True,
        "sta_has_ip": True,
        "internet_verified": True,
        "mqtt_connected": True,
        "connected_ssid": "unit-test-ap",
        "sta_ip": "10.0.0.50",
    }
    if state == "UNKNOWN":
        value["sta_has_ip"] = None
    elif state == "INVALID":
        value["internet_verified"] = False
    return value


class FakeWifi:
    def __init__(self, states="OK"):
        if isinstance(states, str):
            states = [states]
        self.states = [snap(s) if isinstance(s, str) else s for s in states]

    def read(self):
        if len(self.states) > 1:
            return self.states.pop(0)
        return self.states[0]


def good_window(sent=1000, elapsed_s=10.0):
    return {"sent": sent, "elapsed_s": elapsed_s, "ok": True,
            "partial": False}


class IntegrationTests(unittest.TestCase):
    def make(self, load_windows, wifi="OK", fail_at=None, timeout_at=None,
             raise_at=None, gen=3, disconnect_gen=None, policy_gen=None,
             device_id="IotHub-65D8", fence="partial", fault_at_poll=None,
             cleanup_error="", commands=600, events=None,
             serial_open_error=None, serial_fault_after_arm=None,
             extra_windows=None, connect_error=None):
        events = events if events is not None else []
        serial = FakeSerial(gen=gen, events=events,
                            open_error=serial_open_error,
                            fault_after_arm=serial_fault_after_arm)
        ble = FakeBle(serial, gen=gen, fail_at=fail_at,
                      timeout_at=timeout_at, raise_at=raise_at,
                      disconnect_gen=disconnect_gen, policy_gen=policy_gen,
                      device_id=device_id, events=events,
                      connect_error=connect_error)
        load = FakeLoad(load_windows, fence=fence,
                        fault_at_poll=fault_at_poll,
                        extra_windows=extra_windows,
                        cleanup_error=cleanup_error, events=events)
        cfg = PilotConfig()
        cfg.commands = commands
        cfg.baseline_timeout_s = 9.0
        cfg.baseline_interval_s = 3.0
        orch = Pilot2Orchestrator(serial, ble, load, FakeWifi(wifi),
                                  FakeClock(), cfg)
        return orch, serial, ble, load

    # --- original 12 scenarios -------------------------------------------
    def test_first_load_window_failure_never_starts_commands(self):
        orch, serial, ble, load = self.make(
            [{"sent": 900, "elapsed_s": 10.0}])
        r = orch.run()
        self.assertEqual(r["primary_status"], "INVALID")
        self.assertEqual(r["primary_reason"], "INVALID_LOAD_DEVIATION")
        self.assertEqual(ble.command_calls, 0)
        self.assertTrue(load.stopped)
        self.assertEqual(load.children, 0)
        self.assertEqual(serial.open_count, 1)
        self.assertEqual(serial.close_count, 1)
        self.assertEqual(r["cleanup_status"], "PASS")
        self.assertTrue(r["load_windows"])

    def test_second_load_window_failure_never_starts_commands(self):
        orch, serial, ble, load = self.make(
            [good_window(), {"sent": 900, "elapsed_s": 10.0}])
        r = orch.run()
        self.assertEqual(r["primary_status"], "INVALID")
        self.assertEqual(ble.command_calls, 0)
        self.assertTrue(load.stopped)
        self.assertEqual(load.children, 0)

    def test_600_success_then_operator_end(self):
        orch, serial, ble, load = self.make(
            [good_window(), good_window()])
        r = orch.run()
        self.assertEqual(r["primary_status"], "PASS")
        self.assertEqual(r["final_status"], "PASS")
        self.assertEqual(ble.command_calls, 600)
        self.assertTrue(serial.operator_expected)
        self.assertEqual(r["disconnect_classification"],
                         "NORMAL_OPERATOR_END")
        self.assertTrue(r["evidence_complete"])
        self.assertTrue(serial.disarm_after_event)
        self.assertEqual(serial.close_count, 1)
        self.assertEqual(ble.close_count, 1)
        self.assertEqual(r["commands_success"], 600)
        self.assertEqual(len(r["latency_samples"]), 600)
        self.assertTrue(r["load_ok"])
        self.assertEqual(r["partial_windows"], 1)
        self.assertEqual(serial.arm_count, 1)
        self.assertEqual(serial.disarm_count, 1)
        self.assertEqual(r["commands_target"], 600)

    def test_natural_disconnect_at_599_not_normal(self):
        orch, serial, ble, load = self.make(
            [good_window(), good_window()], fail_at=599)
        r = orch.run()
        self.assertNotEqual(r["final_status"], "PASS")
        self.assertFalse(serial.operator_expected)
        self.assertEqual(r["disconnect_classification"], "ABNORMAL")
        self.assertTrue(load.stopped)
        self.assertEqual(serial.close_count, 1)
        self.assertEqual(r["commands_completed"], 598)

    def test_late_operator_event_keeps_reader_until_event(self):
        orch, serial, ble, load = self.make(
            [good_window(), good_window()], commands=3)
        serial.delay_s = 0.05
        r = orch.run()
        self.assertEqual(r["final_status"], "PASS")
        self.assertEqual(serial.wait_count, 1)
        self.assertTrue(serial.disarm_after_event)

    def test_generation_mismatch_never_passes(self):
        orch, serial, ble, load = self.make(
            [good_window(), good_window()], disconnect_gen=2, commands=3)
        r = orch.run()
        self.assertNotEqual(r["final_status"], "PASS")
        self.assertEqual(r["disconnect_classification"], "ABNORMAL")

    def test_missing_disconnect_event_is_evidence_incomplete(self):
        orch, serial, ble, load = self.make(
            [good_window(), good_window()], commands=3)
        serial.wait_disconnect = lambda timeout: None
        r = orch.run()
        self.assertNotEqual(r["final_status"], "PASS")
        self.assertEqual(r["disconnect_classification"],
                         "EVIDENCE_INCOMPLETE")
        self.assertFalse(r["evidence_complete"])

    def test_wifi_unknown_blocks_commands(self):
        orch, serial, ble, load = self.make(
            [good_window()], wifi="UNKNOWN")
        r = orch.run()
        self.assertEqual(r["primary_status"], "EVIDENCE_INCOMPLETE")
        self.assertEqual(r["primary_reason"], "WIFI_BASELINE_UNKNOWN")
        self.assertEqual(ble.command_calls, 0)

    def test_exception_cleans_everything(self):
        orch, serial, ble, load = self.make(
            [good_window(), good_window()], raise_at=3, commands=10)
        r = orch.run()
        self.assertNotEqual(r["final_status"], "PASS")
        self.assertTrue(load.stopped)
        self.assertEqual(load.children, 0)
        self.assertEqual(serial.close_count, 1)
        self.assertEqual(ble.close_count, 1)
        self.assertEqual(r["primary_status"], "ABNORMAL")

    def test_manifest_required_fields(self):
        sample = {k: "x" for k in REQUIRED_MANIFEST_FIELDS}
        self.assertEqual(missing_manifest_fields(sample), [])
        del sample["host_bluez_sha256"]
        self.assertEqual(missing_manifest_fields(sample),
                         ["host_bluez_sha256"])

    def test_subprocess_cleanup(self):
        procs = [subprocess.Popen(["sleep", "30"]) for _ in range(2)]
        self.assertEqual(cleanup_processes(procs), "")
        self.assertTrue(all(p.poll() is not None for p in procs))

    def test_no_device_modules_imported(self):
        self.assertNotIn("serial", sys.modules)
        self.assertNotIn("bleak", sys.modules)

    # --- new R1 boundary tests -------------------------------------------
    def test_third_window_failure_stops_at_actual_count(self):
        orch, serial, ble, load = self.make(
            [good_window(), good_window()], fault_at_poll=3, commands=10)
        r = orch.run()
        self.assertEqual(r["primary_status"], "INVALID")
        self.assertEqual(r["primary_reason"], "INVALID_LOAD_DEVIATION")
        self.assertEqual(ble.command_calls, 2)
        self.assertEqual(r["commands_completed"], 2)
        self.assertFalse(serial.operator_expected)
        self.assertFalse(r["load_ok"])
        self.assertTrue(any(not w.get("ok", True)
                            for w in r["load_windows"]))

    def test_final_window_failure_after_600_not_pass(self):
        orch, serial, ble, load = self.make(
            [good_window(), good_window()], commands=5,
            fence={"sent": 900, "elapsed_s": 10.0, "ok": False})
        r = orch.run()
        self.assertEqual(r["primary_status"], "INVALID")
        self.assertEqual(r["primary_reason"], "INVALID_LOAD_DEVIATION")
        self.assertFalse(serial.operator_expected)
        self.assertEqual(ble.command_calls, 5)

    def test_partial_final_window_is_evidence_only(self):
        orch, serial, ble, load = self.make(
            [good_window(980), good_window(1020)], commands=3)
        r = orch.run()
        self.assertEqual(r["final_status"], "PASS")
        self.assertEqual(r["load_min_pps"], 98.0)
        self.assertEqual(r["load_max_pps"], 102.0)
        self.assertEqual(r["partial_windows"], 1)
        self.assertTrue(r["load_ok"])

    def test_cleanup_failure_vetoes_pass_but_keeps_primary(self):
        orch, serial, ble, load = self.make(
            [good_window(), good_window()], commands=3,
            cleanup_error="process_cleanup_failed")
        r = orch.run()
        self.assertEqual(r["primary_status"], "PASS")
        self.assertEqual(r["cleanup_status"], "FAIL")
        self.assertEqual(r["final_status"], "FAIL")
        self.assertTrue(any("process_cleanup_failed" in e
                            for e in r["cleanup_errors"]))
        self.assertEqual(r["primary_reason"], "pilot_valid")

    def test_command_timeout_is_distinct_and_not_retried(self):
        orch, serial, ble, load = self.make(
            [good_window(), good_window()], timeout_at=3, commands=10)
        r = orch.run()
        self.assertEqual(r["primary_status"], "INVALID")
        self.assertEqual(r["primary_reason"], "COMMAND_TIMEOUT")
        self.assertEqual(r["timeouts"], 1)
        self.assertEqual(ble.command_calls, 3)
        self.assertEqual(r["commands_completed"], 2)

    def test_second_session_fault_stops(self):
        orch, serial, ble, load = self.make(
            [good_window(), good_window()], commands=10,
            serial_fault_after_arm={"kind": "second_session"})
        r = orch.run()
        self.assertEqual(r["primary_status"], "ABNORMAL")
        self.assertEqual(r["primary_reason"], "SECOND_SESSION")
        self.assertEqual(ble.command_calls, 0)

    def test_update_request_fault_stops_before_commands(self):
        orch, serial, ble, load = self.make(
            [good_window(), good_window()], commands=10,
            serial_fault_after_arm={"kind": "update_requested"})
        r = orch.run()
        self.assertEqual(r["primary_status"], "INVALID")
        self.assertEqual(r["primary_reason"],
                         "SERIAL_FAULT_UPDATE_REQUESTED")
        self.assertEqual(ble.command_calls, 0)

    def test_baseline_recovers_within_window(self):
        orch, serial, ble, load = self.make(
            [good_window(), good_window()], wifi=["INVALID", "OK"],
            commands=3)
        r = orch.run()
        self.assertEqual(r["final_status"], "PASS")
        self.assertEqual(load.target_ip, "10.0.0.50")
        self.assertNotIn("sta_ip", r["baseline"])
        self.assertNotIn("connected_ssid", r["baseline"])

    def test_baseline_invalid_exhausts_and_stops(self):
        orch, serial, ble, load = self.make(
            [good_window()], wifi="INVALID")
        r = orch.run()
        self.assertEqual(r["primary_status"], "INVALID")
        self.assertEqual(r["primary_reason"], "WIFI_BASELINE_INVALID")
        self.assertEqual(ble.command_calls, 0)

    def test_device_id_mismatch_stops(self):
        orch, serial, ble, load = self.make(
            [good_window()], device_id="OTHER")
        r = orch.run()
        self.assertEqual(r["primary_status"], "INVALID")
        self.assertEqual(r["primary_reason"], "IDENTITY_MISMATCH")
        self.assertEqual(ble.command_calls, 0)

    def test_policy_generation_mismatch_stops(self):
        orch, serial, ble, load = self.make(
            [good_window()], policy_gen=2)
        r = orch.run()
        self.assertEqual(r["primary_status"], "EVIDENCE_INCOMPLETE")
        self.assertEqual(r["primary_reason"], "POLICY_GEN_MISMATCH")
        self.assertEqual(ble.command_calls, 0)

    def test_latency_samples_match_request_ids(self):
        orch, serial, ble, load = self.make(
            [good_window(), good_window()], commands=20)
        r = orch.run()
        samples = r["latency_samples"]
        self.assertEqual(len(samples), 20)
        self.assertEqual([s["seq"] for s in samples], list(range(1, 21)))
        self.assertEqual([s["request_id"] for s in samples],
                         [f"di-{i}" for i in range(20)])
        self.assertEqual(len({s["request_id"] for s in samples}), 20)
        self.assertTrue(all(s["rx_mono"] > s["tx_mono"] for s in samples))
        self.assertIsNotNone(r["p99_ms"])
        self.assertEqual(r["p99_limit_ms"], 100)

    def test_cleanup_order_ble_before_serial(self):
        events = []
        orch, serial, ble, load = self.make(
            [good_window(), good_window()], commands=3, events=events)
        orch.run()
        self.assertLess(events.index("ble.close"),
                        events.index("serial.close"))
        self.assertEqual(events[0], "load.stop")

    def test_post_run_update_request_fails(self):
        orch, serial, ble, load = self.make(
            [good_window(), good_window()], commands=3)
        serial.evidence_counts["update_requested"] = 1
        r = orch.run()
        self.assertEqual(r["primary_status"], "INVALID")
        self.assertEqual(r["primary_reason"], "UPDATE_REQUESTED")

    def test_serial_open_failure_is_evidence_incomplete(self):
        orch, serial, ble, load = self.make(
            [good_window()], serial_open_error="port busy")
        r = orch.run()
        self.assertEqual(r["primary_status"], "EVIDENCE_INCOMPLETE")
        self.assertEqual(r["primary_reason"],
                         "SERIAL_OPEN_FAILED_RuntimeError")
        self.assertEqual(serial.close_count, 0)
        self.assertEqual(ble.command_calls, 0)

    def test_ble_connect_failure_is_abnormal(self):
        orch, serial, ble, load = self.make(
            [good_window()], connect_error="no link")
        r = orch.run()
        self.assertEqual(r["primary_status"], "ABNORMAL")
        self.assertEqual(r["primary_reason"],
                         "BLE_CONNECT_FAILED_RuntimeError")
        self.assertEqual(serial.close_count, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
