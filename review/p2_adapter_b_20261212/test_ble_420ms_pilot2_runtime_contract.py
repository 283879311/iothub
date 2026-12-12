import os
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
    def __init__(self, responses, on_disconnect=None):
        self.responses = list(responses)
        self.on_disconnect = on_disconnect
        self.connect_count = 0
        self.disconnect_count = 0
        self.close_count = 0

    def connect(self):
        self.connect_count += 1

    def login(self, username, password):
        pass

    def request(self, cmd, args, timeout, seq):
        return self.responses.pop(0)

    def disconnect(self):
        self.disconnect_count += 1
        if self.on_disconnect:
            self.on_disconnect()

    def close(self):
        self.close_count += 1


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds

    def advance(self, seconds):
        self.t += seconds


class FakePingRunner:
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
        time.sleep(0.005)
        self.clock.advance(5.0)
        return "500 packets transmitted, 500 received, 0% packet loss\n"

    def signal(self, handle, sig):
        pass

    def kill(self, handle):
        pass


def ble_response(data, request_id="r", tx=100.0, rx=100.01):
    return {"ok": True, "data": data, "request_id": request_id,
            "tx_mono": tx, "rx_mono": rx}


class RuntimeContractTests(unittest.TestCase):
    def test_orchestrator_with_fake_runtime_passes(self):
        tmp = tempfile.TemporaryDirectory()
        serial_transport = FakeSerialTransport()
        serial_transport.feed(SESSION + CENTRAL + POLICY)
        serial = SerialSession(serial_transport,
                               log_path=os.path.join(tmp.name, "serial.log"),
                               boot_wait_s=0.0, reader_poll_s=0.01)
        ble_transport = FakeBleTransport([
            ble_response({"device_id": "IotHub-65D8",
                          "build_sha": "dabde5c16"}),
            ble_response({"sta_connected": True, "sta_has_ip": True,
                          "internet_verified": True, "mqtt_connected": True,
                          "connected_ssid": "fixture-ssid",
                          "sta_ip": "192.0.2.50"}),
            ble_response({}, request_id="cmd-1"),
            ble_response({}, request_id="cmd-2"),
            ble_response({}, request_id="cmd-3"),
        ], on_disconnect=lambda: serial_transport.feed(DISCONNECT))
        ble = BleSession(ble_transport, serial, "fixture-user", "fixture-only")
        load_clock = FakeClock()
        load = LoadSession(FakePingRunner(load_clock), clock=load_clock)
        wifi = WifiProbe(ble)
        cfg = PilotConfig()
        cfg.commands = 3
        cfg.baseline_timeout_s = 9.0
        cfg.baseline_interval_s = 3.0
        cfg.final_fence_timeout_s = 1.0
        cfg.disconnect_timeout_s = 1.0
        orch = Pilot2Orchestrator(serial, ble, load, wifi, FakeClock(), cfg)
        try:
            result = orch.run()
        finally:
            tmp.cleanup()
        self.assertEqual(result["final_status"], "PASS")
        self.assertEqual(result["commands_success"], 3)
        self.assertTrue(result["load_gate_complete"])
        self.assertTrue(result["load_snapshot_complete"])
        self.assertTrue(result["load_ok"])
        self.assertEqual(serial_transport.opened, 1)
        self.assertEqual(serial_transport.closed, 1)
        self.assertEqual(ble_transport.connect_count, 1)
        self.assertEqual(ble_transport.close_count, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
