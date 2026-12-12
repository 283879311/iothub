import unittest

from ble_420ms_pilot2_orchestrator import (
    CommandDisconnected,
    CommandError,
    CommandTimeout,
)
from ble_420ms_pilot2_runtime_ble import (
    BleSession,
    BleSessionError,
    BleTransportDisconnected,
    BleTransportError,
    BleTransportTimeout,
    WifiProbe,
)

POLICY = {
    "gen": 3,
    "status": "preference_unmet",
    "legal": 1,
    "preference_met": 0,
    "itvl_ms": 45,
    "latency": 0,
    "sup_ms": 420,
}


class FakeSerialSession:
    def __init__(self, gen=3, policy=POLICY):
        self.gen = gen
        self.policy_value = policy

    def current_generation(self):
        return self.gen

    def policy(self):
        return self.policy_value


class FakeBleTransport:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.connect_count = 0
        self.login_args = None
        self.disconnect_count = 0
        self.close_count = 0
        self.requests = []

    def connect(self):
        self.connect_count += 1

    def login(self, username, password):
        self.login_args = (username, password)

    def request(self, cmd, args, timeout, seq):
        self.requests.append((cmd, args, timeout, seq))
        if not self.responses:
            raise BleTransportError("no scripted response")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def disconnect(self):
        self.disconnect_count += 1

    def close(self):
        self.close_count += 1


def response(ok=True, data=None, request_id="r1", tx=100.0, rx=100.01):
    return {
        "ok": ok,
        "data": data if data is not None else {},
        "request_id": request_id,
        "tx_mono": tx,
        "rx_mono": rx,
    }


class BleSessionTests(unittest.TestCase):
    def make(self, responses=None, gen=3, policy=POLICY, timeout=0.5):
        serial = FakeSerialSession(gen, policy)
        transport = FakeBleTransport(responses)
        session = BleSession(transport, serial, "fixture-user", "fixture-only",
                             connect_timeout=timeout)
        return session, transport

    def test_connect_is_single_and_waits_for_policy(self):
        session, transport = self.make()
        session.connect()
        self.assertEqual(transport.connect_count, 1)
        self.assertEqual(transport.login_args, ("fixture-user", "fixture-only"))
        with self.assertRaises(BleSessionError):
            session.connect()

    def test_connect_timeout_without_policy(self):
        session, transport = self.make(gen=None, policy=None, timeout=0.05)
        with self.assertRaises(BleTransportTimeout):
            session.connect()
        self.assertEqual(transport.connect_count, 1)

    def test_device_info(self):
        session, transport = self.make([
            response(data={"device_id": "IotHub-65D8",
                           "build_sha": "dabde5c16"}),
        ])
        session.connect()
        info = session.device_info()
        self.assertEqual(info["device_id"], "IotHub-65D8")
        self.assertEqual(info["build_sha"], "dabde5c16")

    def test_send_device_info_timestamps_and_latency(self):
        session, transport = self.make([
            response(request_id="dev-1", tx=100.0, rx=100.010),
        ])
        session.connect()
        sample = session.send_device_info(7)
        self.assertEqual(sample["request_id"], "dev-1")
        self.assertAlmostEqual(sample["latency_ms"], 10.0, places=6)
        self.assertEqual(transport.requests[0][0], "device.info")
        self.assertEqual(transport.requests[0][2], 2.0)

    def test_timeout_maps_to_command_timeout(self):
        session, transport = self.make([BleTransportTimeout("slow")])
        session.connect()
        with self.assertRaises(CommandTimeout):
            session.send_device_info(0)

    def test_disconnect_maps_to_command_disconnected(self):
        session, transport = self.make(
            [BleTransportDisconnected("gone")])
        session.connect()
        with self.assertRaises(CommandDisconnected):
            session.send_device_info(0)

    def test_other_error_maps_to_command_error(self):
        session, transport = self.make([BleTransportError("bad")])
        session.connect()
        with self.assertRaises(CommandError):
            session.send_device_info(0)

    def test_not_ok_response_maps_to_command_error(self):
        session, transport = self.make([response(ok=False)])
        session.connect()
        with self.assertRaises(CommandError):
            session.send_device_info(0)

    def test_wifi_probe_uses_same_session(self):
        session, transport = self.make([
            response(data={"sta_connected": True, "sta_has_ip": True,
                           "internet_verified": True,
                           "mqtt_connected": True,
                           "connected_ssid": "fixture-ssid",
                           "sta_ip": "192.0.2.50"}),
        ])
        session.connect()
        data = WifiProbe(session).read()
        self.assertTrue(data["internet_verified"])
        self.assertEqual(transport.requests[0][0], "network.status")

    def test_disconnect_and_close(self):
        session, transport = self.make()
        session.connect()
        session.disconnect()
        self.assertEqual(transport.disconnect_count, 1)
        error = session.close()
        self.assertEqual(error, "")
        self.assertEqual(transport.close_count, 1)

    def test_close_without_connect(self):
        session, transport = self.make()
        self.assertEqual(session.close(), "")
        self.assertEqual(transport.close_count, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
