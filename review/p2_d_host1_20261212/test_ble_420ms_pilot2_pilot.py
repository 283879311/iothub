import json
import os
import tempfile
import threading
import unittest

from test_ble_420ms_pilot2_c_integration import (
    CENTRAL,
    DISCONNECT,
    POLICY,
    SESSION,
    FakeClock,
    FakeSerialTransport,
    GoodPingRunner,
    StubbornPingRunner,
)

from ble_420ms_pilot2_pilot import PilotRunConfig, PilotRunner
from ble_420ms_pilot2_runtime import RuntimeBundle
from ble_420ms_pilot2_runtime_ble import (
    BleSession,
    BleTransportError,
    BleTransportTimeout,
    WifiProbe,
)
from ble_420ms_pilot2_runtime_load import LoadSession
from ble_420ms_pilot2_runtime_serial import SerialSession


class PilotBleTransport:
    def __init__(self, serial_transport, mode="ok", feed_disconnect=True,
                 on_wifi=None):
        self.serial_transport = serial_transport
        self.mode = mode
        self.feed_disconnect = feed_disconnect
        self.on_wifi = on_wifi
        self.identity_sent = False
        self.command_count = 0
        self.connect_count = 0
        self.close_count = 0

    def connect(self):
        self.connect_count += 1

    def login(self, username, password):
        pass

    def request(self, cmd, args, timeout, seq):
        if cmd == "device.info" and not self.identity_sent:
            self.identity_sent = True
            return self._response({"device_id": "IotHub-65D8",
                                   "build_sha": "dabde5c16"},
                                  request_id="identity", seq=seq)
        if cmd == "network.status":
            if self.on_wifi is not None:
                self.on_wifi()
            return self._response({
                "sta_connected": True,
                "sta_has_ip": True,
                "internet_verified": True,
                "mqtt_connected": True,
                "connected_ssid": "fixture-ssid",
                "sta_ip": "192.0.2.50",
            }, request_id="wifi", seq=seq)
        self.command_count += 1
        if self.mode == "error":
            raise BleTransportError("injected command error")
        if self.mode == "timeout":
            raise BleTransportTimeout("injected command timeout")
        return self._response({}, request_id=f"cmd-{seq}", seq=seq)

    def disconnect(self):
        if self.feed_disconnect:
            self.serial_transport.feed(DISCONNECT)

    def close(self):
        self.close_count += 1

    @staticmethod
    def _response(data, request_id, seq, tx=100.0, rx=100.01):
        return {
            "ok": True,
            "data": data,
            "request_id": request_id,
            "tx_mono": tx,
            "rx_mono": rx,
        }


class CleanupErrorLoad:
    def __init__(self, inner):
        self.inner = inner

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def stop_and_join(self):
        return "load_worker_join_timeout"


class PilotRunnerTests(unittest.TestCase):
    def make(self, mode="ok", commands=3, stubborn=False, on_wifi=None,
             serial_log_override=None, fence_timeout=11.0):
        tmp = tempfile.TemporaryDirectory()
        serial_transport = FakeSerialTransport()
        serial_transport.feed(SESSION + CENTRAL + POLICY)
        serial_log = os.path.join(tmp.name, "serial.log")
        serial = SerialSession(
            serial_transport, log_path=serial_log, boot_wait_s=0.0,
            reader_poll_s=0.01)
        ble_transport = PilotBleTransport(
            serial_transport, mode=mode, on_wifi=on_wifi)
        ble = BleSession(ble_transport, serial, "fixture-user",
                         "fixture-only")
        load_clock = FakeClock()
        runner = (StubbornPingRunner(load_clock) if stubborn
                  else GoodPingRunner(load_clock))
        load = LoadSession(runner, clock=load_clock,
                           stop_join_timeout_s=0.1,
                           stop_kill_timeout_s=0.2,
                           partial_timeout=0.05)
        wifi = WifiProbe(ble)
        runtime = RuntimeBundle(serial=serial, ble=ble, load=load,
                                wifi=wifi)
        bluez = os.path.join(tmp.name, "main.conf")
        with open(bluez, "w", encoding="utf-8") as handle:
            handle.write("[General]\n")
        harness = os.path.join(tmp.name, "harness.py")
        with open(harness, "w", encoding="utf-8") as handle:
            handle.write("# harness\n")
        cfg = PilotRunConfig(
            run_dir=os.path.join(tmp.name, "run"),
            serial_log_path=(serial_log_override
                             if serial_log_override is not None
                             else serial_log),
            host_bluez_path=bluez,
            harness_files=(("harness.py", harness),),
            commands=commands,
            interval_s=1.0,
            final_fence_timeout_s=fence_timeout,
        )
        return runtime, cfg, load, tmp

    def test_success_writes_complete_manifest(self):
        runtime, cfg, load, tmp = self.make(commands=600)
        try:
            result = PilotRunner(runtime, cfg, FakeClock()).run()
            self.assertEqual(result["orchestrator"]["final_status"], "PASS")
            self.assertEqual(result["runner_status"], "PASS")
            self.assertTrue(result["manifest_ok"])
            self.assertTrue(result["manifest_verified"])
            self.assertEqual(result["missing_fields"], [])
            self.assertFalse(result["pilot_authorized"])
            self.assertFalse(result["threshold_frozen"])
            with open(result["manifest_path"], encoding="utf-8") as handle:
                manifest = json.load(handle)
            self.assertEqual(manifest["manifest_sha256"],
                             result["manifest_sha256"])
            self.assertNotEqual(manifest["serial_sha256"], "")
            self.assertNotEqual(manifest["ping_sha256"], "")
            self.assertNotEqual(manifest["script_sha256"], "")
            self.assertEqual([w["window"] for w in manifest["load_windows"][:2]],
                             [1, 2])
            self.assertEqual(manifest["commands_success"], 600)
            self.assertIsNotNone(manifest["p99_limit_ms"])
        finally:
            tmp.cleanup()

    def test_startup_failure_manifest_not_pass(self):
        holder = {}

        def fail_arm():
            holder["serial"]._error = "injected serial error"

        runtime, cfg, load, tmp = self.make(on_wifi=fail_arm)
        holder["serial"] = runtime.serial
        try:
            result = PilotRunner(runtime, cfg, FakeClock()).run()
            self.assertEqual(result["orchestrator"]["primary_status"],
                             "EVIDENCE_INCOMPLETE")
            self.assertTrue(
                result["orchestrator"]["primary_reason"].startswith(
                    "SERIAL_ARM_FAILED_"))
            self.assertNotEqual(result["runner_status"], "PASS")
            self.assertEqual(result["orchestrator"]["commands_completed"], 0)
        finally:
            tmp.cleanup()

    def test_execution_error_manifest_not_pass(self):
        runtime, cfg, load, tmp = self.make(mode="error")
        try:
            result = PilotRunner(runtime, cfg, FakeClock()).run()
            self.assertEqual(result["orchestrator"]["primary_status"],
                             "ABNORMAL")
            self.assertEqual(result["orchestrator"]["primary_reason"],
                             "COMMAND_ERROR")
            self.assertNotEqual(result["runner_status"], "PASS")
        finally:
            tmp.cleanup()

    def test_command_timeout_manifest_not_pass(self):
        runtime, cfg, load, tmp = self.make(mode="timeout")
        try:
            result = PilotRunner(runtime, cfg, FakeClock()).run()
            self.assertEqual(result["orchestrator"]["primary_status"],
                             "INVALID")
            self.assertEqual(result["orchestrator"]["primary_reason"],
                             "COMMAND_TIMEOUT")
            self.assertNotEqual(result["runner_status"], "PASS")
        finally:
            tmp.cleanup()

    def test_cleanup_failure_manifest_not_pass(self):
        runtime, cfg, load, tmp = self.make(stubborn=True,
                                            fence_timeout=0.2)
        try:
            result = PilotRunner(runtime, cfg, FakeClock()).run()
            self.assertEqual(result["orchestrator"]["final_status"], "FAIL")
            self.assertEqual(result["orchestrator"]["cleanup_status"],
                             "FAIL")
            self.assertTrue(any(
                "load_worker_join_timeout" in error
                for error in result["orchestrator"]["cleanup_errors"]))
            self.assertNotEqual(result["runner_status"], "PASS")
            self.assertFalse(load._store.frozen)
            with open(result["manifest_path"], encoding="utf-8") as handle:
                manifest = json.load(handle)
            self.assertEqual(manifest["cleanup_status"], "FAIL")
        finally:
            load._runner.release.set()
            load._thread.join(timeout=1.0)
            tmp.cleanup()

    def test_cleanup_failure_never_overrides_primary_pass(self):
        runtime, cfg, load, tmp = self.make(commands=600)
        runtime.load = CleanupErrorLoad(load)
        try:
            result = PilotRunner(runtime, cfg, FakeClock()).run()
            self.assertEqual(result["orchestrator"]["primary_status"], "PASS")
            self.assertEqual(result["orchestrator"]["cleanup_status"], "FAIL")
            self.assertEqual(result["orchestrator"]["final_status"], "FAIL")
            self.assertEqual(result["runner_status"], "FAIL")
            self.assertEqual(result["pilot_verdict"], "FAIL")
            with open(result["manifest_path"], encoding="utf-8") as handle:
                manifest = json.load(handle)
            self.assertEqual(manifest["cleanup_status"], "FAIL")
        finally:
            load.stop_and_join()
            tmp.cleanup()

    def test_evidence_incomplete_manifest_not_pass(self):
        runtime, cfg, load, tmp = self.make(
            serial_log_override="/nonexistent/pilot-serial.log")
        try:
            result = PilotRunner(runtime, cfg, FakeClock()).run()
            self.assertFalse(result["manifest_ok"])
            self.assertEqual(result["runner_status"], "EVIDENCE_INCOMPLETE")
            self.assertEqual(result["pilot_verdict"], "FAIL")
            with open(result["manifest_path"], encoding="utf-8") as handle:
                manifest = json.load(handle)
            self.assertEqual(manifest["serial_sha256"], "")
            self.assertFalse(manifest["evidence_complete"])
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main(verbosity=2)
