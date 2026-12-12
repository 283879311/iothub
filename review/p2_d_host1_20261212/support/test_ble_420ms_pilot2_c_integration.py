import os
import sys
import tempfile
import threading
import time
import unittest

from ble_420ms_pilot2_orchestrator import Pilot2Orchestrator, PilotConfig
from ble_420ms_pilot2_runtime_ble import BleSession, WifiProbe
from ble_420ms_pilot2_runtime_load import LoadSession
from ble_420ms_pilot2_runtime_serial import SerialSession

SESSION = "session begin gen=3 conn=1\n"
CENTRAL = ("central connected (gen=3 conn=1) "
           "peer_ota=02:00:00:00:00:01 type=0\n")
POLICY = ("conn params policy: gen=3 status=preference_unmet legal=1 "
          "preference_met=0 itvl=45ms lat=0 sup=420ms -> accept, "
          "skip update request\n")
DISCONNECT = "central disconnected (gen=3 reason=0x213)\n"
GOOD_PING = "500 packets transmitted, 500 received, 0% packet loss\n"


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds

    def advance(self, seconds):
        self.t += seconds


class FakeSerialTransport:
    def __init__(self):
        self._chunks = []
        self._cond = threading.Condition()
        self.opened = 0
        self.closed = 0

    def open(self):
        self.opened += 1

    def close(self):
        self.closed += 1

    def feed(self, text):
        with self._cond:
            self._chunks.append(text.encode("utf-8"))
            self._cond.notify_all()

    def pending(self):
        with self._cond:
            return len(self._chunks)

    def read(self, size, timeout):
        with self._cond:
            if not self._chunks:
                self._cond.wait(timeout)
                if not self._chunks:
                    return b""
            return self._chunks.pop(0)


class FakeBleTransport:
    def __init__(self, serial_transport, on_wifi=None):
        self.serial_transport = serial_transport
        self.on_wifi = on_wifi
        self.identity_sent = False
        self.command_count = 0
        self.connect_count = 0
        self.disconnect_count = 0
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
                "sta_connected": True, "sta_has_ip": True,
                "internet_verified": True, "mqtt_connected": True,
                "connected_ssid": "fixture-ssid",
                "sta_ip": "192.0.2.50",
            }, request_id="wifi", seq=seq)
        self.command_count += 1
        return self._response({}, request_id=f"cmd-{seq}", seq=seq)

    def disconnect(self):
        self.disconnect_count += 1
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


class GoodPingRunner:
    def __init__(self, clock):
        self.clock = clock
        self.commands = []
        self.next_handle = 0

    def start(self, command):
        handle = self.next_handle
        self.next_handle += 1
        self.commands.append(list(command))
        return handle

    def wait(self, handle, timeout):
        time.sleep(0.002)
        self.clock.advance(5.0)
        return GOOD_PING

    def signal(self, handle, sig):
        pass

    def kill(self, handle):
        pass


class StubbornPingRunner:
    """First four waits (two windows) succeed, then wait blocks forever."""

    def __init__(self, clock):
        self.clock = clock
        self.calls = 0
        self.release = threading.Event()
        self.waiting = threading.Event()
        self.signals = 0
        self.kills = 0

    def start(self, command):
        return self.calls

    def wait(self, handle, timeout):
        self.calls += 1
        if self.calls <= 4:
            self.clock.advance(5.0)
            return GOOD_PING
        self.waiting.set()
        self.release.wait(timeout)
        self.clock.advance(1.0)
        return "0 packets transmitted, 0 received\n"

    def signal(self, handle, sig):
        self.signals += 1

    def kill(self, handle):
        self.kills += 1


class CIntegrationTests(unittest.TestCase):
    def make_runtime(self, commands=600, on_wifi=None, ping_runner=None,
                     fence_timeout=1.0):
        tmp = tempfile.TemporaryDirectory()
        serial_transport = FakeSerialTransport()
        serial_transport.feed(SESSION + CENTRAL + POLICY)
        serial = SerialSession(
            serial_transport,
            log_path=os.path.join(tmp.name, "serial.log"),
            boot_wait_s=0.0, reader_poll_s=0.01)
        ble_transport = FakeBleTransport(serial_transport, on_wifi=on_wifi)
        ble = BleSession(ble_transport, serial, "fixture-user",
                         "fixture-only")
        load_clock = FakeClock()
        if ping_runner is None:
            runner = GoodPingRunner(load_clock)
            runner_clock = load_clock
        else:
            runner = ping_runner
            runner_clock = getattr(runner, "clock", load_clock)
        load = LoadSession(runner, clock=runner_clock,
                           stop_join_timeout_s=0.1,
                           stop_kill_timeout_s=0.2,
                           partial_timeout=0.05)
        wifi = WifiProbe(ble)
        cfg = PilotConfig()
        cfg.commands = commands
        cfg.baseline_timeout_s = 9.0
        cfg.baseline_interval_s = 3.0
        cfg.final_fence_timeout_s = fence_timeout
        cfg.disconnect_timeout_s = 1.0
        orch = Pilot2Orchestrator(serial, ble, load, wifi, FakeClock(), cfg)
        return orch, serial, serial_transport, ble, ble_transport, load, tmp

    def test_full_600_command_flow_passes(self):
        orch, serial, serial_transport, ble, ble_transport, load, tmp = (
            self.make_runtime(commands=600))
        try:
            result = orch.run()
            self.assertEqual(result["final_status"], "PASS")
            self.assertEqual(result["commands_success"], 600)
            self.assertEqual(result["commands_completed"], 600)
            self.assertEqual(len(result["latency_samples"]), 600)
            ids = [s["request_id"] for s in result["latency_samples"]]
            self.assertEqual(len(set(ids)), 600)
            self.assertTrue(result["load_gate_complete"])
            self.assertTrue(result["load_snapshot_complete"])
            self.assertTrue(result["load_ok"])
            self.assertEqual(result["cleanup_status"], "PASS")
            self.assertEqual(serial.current_generation(), 3)
            self.assertEqual(serial.policy()["gen"], 3)
            windows = load.published_windows()
            self.assertEqual([w["window"] for w in windows[:2]], [1, 2])
            self.assertEqual(load.snapshot_windows(), windows)
            version = load.window_version()
            load.published_windows()
            load.snapshot_windows()
            self.assertEqual(load.window_version(), version)
            self.assertEqual(serial_transport.opened, 1)
            self.assertEqual(serial_transport.closed, 1)
            self.assertEqual(ble_transport.connect_count, 1)
            self.assertEqual(ble_transport.close_count, 1)
        finally:
            tmp.cleanup()

    def test_serial_arm_failure_never_passes(self):
        holder = {}

        def fail_arm():
            holder["serial"]._error = "injected serial reader error"

        orch, serial, serial_transport, ble, ble_transport, load, tmp = (
            self.make_runtime(commands=5, on_wifi=fail_arm))
        holder["serial"] = serial
        try:
            result = orch.run()
            self.assertEqual(result["primary_status"],
                             "EVIDENCE_INCOMPLETE")
            self.assertTrue(result["primary_reason"].startswith(
                "SERIAL_ARM_FAILED_"))
            self.assertEqual(result["final_status"], "FAIL")
            self.assertEqual(result["commands_completed"], 0)
            self.assertEqual(load.window_version(), 0)
            self.assertEqual(result["cleanup_status"], "PASS")
        finally:
            tmp.cleanup()

    def test_load_worker_join_timeout_never_passes(self):
        load_clock = FakeClock()
        stubborn = StubbornPingRunner(load_clock)
        orch, serial, serial_transport, ble, ble_transport, load, tmp = (
            self.make_runtime(commands=3, ping_runner=stubborn,
                              fence_timeout=0.2))
        try:
            result = orch.run()
            self.assertEqual(result["final_status"], "FAIL")
            self.assertEqual(result["cleanup_status"], "FAIL")
            self.assertTrue(any("load_worker_join_timeout" in error
                                for error in result["cleanup_errors"]))
            self.assertFalse(load._store.frozen)
        finally:
            stubborn.release.set()
            load._thread.join(timeout=1.0)
            tmp.cleanup()

    def test_no_real_device_modules_imported(self):
        self.assertNotIn("serial", sys.modules)
        self.assertNotIn("bleak", sys.modules)


if __name__ == "__main__":
    unittest.main(verbosity=2)
