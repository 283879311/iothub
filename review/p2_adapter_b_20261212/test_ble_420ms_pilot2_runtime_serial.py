import os
import tempfile
import threading
import time
import unittest

from ble_420ms_pilot2_runtime_serial import (
    SerialSession,
    SerialSessionError,
)

SESSION = "session begin gen=3 conn=1\n"
CENTRAL = ("central connected (gen=3 conn=1) "
           "peer_ota=02:00:00:00:00:01 type=0\n")
POLICY = ("conn params policy: gen=3 status=preference_unmet legal=1 "
          "preference_met=0 itvl=45ms lat=0 sup=420ms -> accept, "
          "skip update request\n")
UPDATE = "update request gen=3 requested=1 rc=0\n"
CONN_UPDATE = "conn update (gen=3 status=0x0 status_sem=0)\n"
DISCONNECT = "central disconnected (gen=3 reason=0x213)\n"


class FakeSerialTransport:
    def __init__(self):
        self._chunks = []
        self._cond = threading.Condition()
        self.opened = 0
        self.closed = 0
        self.error = None
        self.pending_count_override = None
        self.read_gate = threading.Event()
        self.read_gate.set()
        self.read_blocked = threading.Event()

    def open(self):
        self.opened += 1

    def close(self):
        self.closed += 1

    def feed(self, text):
        with self._cond:
            self._chunks.append(text.encode("utf-8"))
            self._cond.notify_all()

    def pending(self):
        if self.pending_count_override is not None:
            return self.pending_count_override
        with self._cond:
            return len(self._chunks)

    def read(self, size, timeout):
        with self._cond:
            if self.error is not None:
                raise self.error
            if not self._chunks:
                self._cond.wait(timeout)
                if not self._chunks:
                    return b""
        if not self.read_gate.is_set():
            self.read_blocked.set()
            self.read_gate.wait(1.0)
        with self._cond:
            return self._chunks.pop(0)


def wait_until(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class SerialSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log_path = os.path.join(self.tmp.name, "serial.log")
        self.transport = FakeSerialTransport()
        self.session = SerialSession(
            self.transport, log_path=self.log_path, boot_wait_s=0.0,
            reader_poll_s=0.01)
        self.session.open()

    def tearDown(self):
        self.session.close()
        self.tmp.cleanup()

    def feed_session(self):
        self.transport.feed(SESSION + CENTRAL + POLICY)

    def test_open_is_single_attempt(self):
        self.assertEqual(self.transport.opened, 1)
        with self.assertRaises(SerialSessionError):
            self.session.open()

    def test_generation_and_policy_available_before_arm(self):
        self.feed_session()
        self.assertTrue(wait_until(
            lambda: self.session.current_generation() == 3))
        policy = self.session.policy()
        self.assertEqual(policy["gen"], 3)
        self.session.arm()
        self.assertEqual(self.session.current_generation(), 3)

    def test_pre_arm_counts_are_excluded(self):
        self.feed_session()
        self.transport.feed(UPDATE)
        self.transport.feed("ESP-ROM:esp32 v3.1\n")
        self.assertTrue(wait_until(
            lambda: self.session.evidence()["update_requested"] == 1))
        self.session.arm()
        evidence = self.session.evidence()
        self.assertEqual(evidence["update_requested"], 0)
        self.assertEqual(evidence["reset_count"], 0)
        self.assertIsNone(self.session.poll_fault())
        self.transport.feed(UPDATE)
        self.assertTrue(wait_until(
            lambda: (self.session.poll_fault() or {}).get("kind") ==
            "update_requested"))
        self.assertEqual(self.session.evidence()["update_requested"], 1)

    def test_conn_update_and_ll_timeout_mapping(self):
        self.feed_session()
        self.session.arm()
        self.transport.feed(CONN_UPDATE)
        self.assertTrue(wait_until(
            lambda: (self.session.poll_fault() or {}).get("kind") ==
            "conn_update"))
        self.transport.feed("central disconnected (gen=3 reason=0x222)\n")
        self.assertTrue(wait_until(
            lambda: self.session.evidence()["ll_timeout_count"] == 1))

    def test_wait_disconnect_after_arm(self):
        self.feed_session()
        self.session.arm()
        self.transport.feed(DISCONNECT)
        event = self.session.wait_disconnect(1.0)
        self.assertIsNotNone(event)
        self.assertEqual(event["gen"], 3)
        self.assertEqual(event["reason"], 0x213)

    def test_pre_arm_disconnect_is_excluded(self):
        self.feed_session()
        self.transport.feed(DISCONNECT)
        self.assertTrue(wait_until(
            lambda: self.session.last_disconnect() is None))
        self.session.arm()
        self.assertIsNone(self.session.last_disconnect())
        self.assertIsNone(self.session.wait_disconnect(0.2))

    def test_wifi_events_are_campaign_scoped(self):
        self.feed_session()
        self.transport.feed("STA disconnected: reason=8\n")
        self.assertTrue(wait_until(
            lambda: len(self.session.evidence()["wifi_events"]) == 1))
        self.session.arm()
        self.assertEqual(self.session.evidence()["wifi_events"], [])
        self.transport.feed("netcheck fail stage=internet\n")
        self.assertTrue(wait_until(
            lambda: len(self.session.evidence()["wifi_events"]) == 1))
        self.assertEqual(self.session.poll_fault()["kind"], "wifi_event")

    def test_second_session_fault(self):
        self.feed_session()
        self.session.arm()
        self.transport.feed("session begin gen=4 conn=2\n")
        self.assertTrue(wait_until(
            lambda: self.session.evidence()["session_count"] == 2))
        self.assertEqual(self.session.poll_fault()["kind"], "second_session")

    def test_reader_error_maps_to_serial_fault(self):
        self.transport.error = RuntimeError("usb gone")
        self.assertTrue(wait_until(
            lambda: (self.session.poll_fault() or {}).get("kind") ==
            "serial_error"))

    def test_arm_barrier_timeout_raises(self):
        self.transport.pending_count_override = 1
        self.session._arm_timeout_s = 0.05
        with self.assertRaises(SerialSessionError):
            self.session.arm()

    def test_arm_waits_for_inflight_reader(self):
        self.transport.read_gate.clear()
        self.transport.feed(SESSION + UPDATE)
        self.assertTrue(self.transport.read_blocked.wait(1.0))
        arm_result = []

        def run_arm():
            try:
                self.session.arm()
                arm_result.append(None)
            except Exception as exc:  # noqa: BLE001
                arm_result.append(exc)

        thread = threading.Thread(target=run_arm)
        thread.start()
        time.sleep(0.05)
        self.assertTrue(thread.is_alive())
        self.transport.read_gate.set()
        thread.join(timeout=1.0)
        self.assertFalse(thread.is_alive())
        self.assertEqual(arm_result, [None])
        self.assertEqual(self.session.evidence()["update_requested"], 0)
        self.assertIsNone(self.session.poll_fault())

    def test_arm_fails_after_reader_error(self):
        self.transport.error = RuntimeError("usb gone")
        self.assertTrue(wait_until(
            lambda: (self.session.poll_fault() or {}).get("kind") ==
            "serial_error"))
        with self.assertRaises(SerialSessionError):
            self.session.arm()
        self.assertIsNone(self.session._arm_mono)

    def test_arm_fails_after_log_write_error(self):
        self.session._log.close()
        self.transport.feed(SESSION)
        self.assertTrue(wait_until(
            lambda: (self.session.poll_fault() or {}).get("kind") ==
            "serial_error"))
        with self.assertRaises(SerialSessionError):
            self.session.arm()
        self.assertIsNone(self.session._arm_mono)

    def test_pre_arm_sessions_do_not_fault(self):
        self.transport.feed("session begin gen=3 conn=1\n")
        self.transport.feed("session begin gen=4 conn=2\n")
        self.assertTrue(wait_until(
            lambda: self.session.current_generation() == 4))
        self.session.arm()
        self.assertEqual(self.session.evidence()["session_count"], 1)
        self.assertIsNone(self.session.poll_fault())

    def test_close_flushes_log_and_closes_transport(self):
        self.feed_session()
        self.assertTrue(wait_until(
            lambda: self.session.current_generation() == 3))
        error = self.session.close()
        self.assertEqual(error, "")
        self.assertEqual(self.transport.closed, 1)
        self.assertGreater(os.path.getsize(self.log_path), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
