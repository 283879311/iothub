import signal
import time
import unittest

from ble_420ms_pilot2_runtime_load import LoadSession


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


class FakePingRunner:
    def __init__(self, pairs, clock, advance_per_wait=5.0,
                 wait_sleep=0.01):
        self.pairs = list(pairs)
        self.clock = clock
        self.advance_per_wait = advance_per_wait
        self.wait_sleep = wait_sleep
        self.commands = []
        self.signals = []
        self.killed = []
        self.next_handle = 0

    def start(self, command):
        handle = self.next_handle
        self.next_handle += 1
        self.commands.append(list(command))
        return handle

    def wait(self, handle, timeout):
        time.sleep(self.wait_sleep)
        window = min(handle // 2, len(self.pairs) - 1)
        output = self.pairs[window][handle % 2]
        self.clock.advance(self.advance_per_wait)
        return output

    def signal(self, handle, sig):
        self.signals.append((handle, sig))

    def kill(self, handle):
        self.killed.append(handle)


def good_output(sent=500):
    return f"{sent} packets transmitted, {sent} received, 0% packet loss\n"


def wait_until(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return False


class LoadSessionTests(unittest.TestCase):
    def make(self, pairs, advance=5.0):
        clock = FakeClock()
        runner = FakePingRunner(pairs, clock, advance_per_wait=advance)
        session = LoadSession(runner, clock=clock, window_seconds=10.0)
        return session, runner, clock

    def test_complete_windows_are_1_based_and_gated(self):
        session, runner, clock = self.make([
            (good_output(), good_output()),
            (good_output(), good_output()),
            (good_output(), good_output()),
        ])
        session.start("192.0.2.50")
        first = session.wait_next_window(1.0)
        second = session.wait_next_window(1.0)
        self.assertEqual(first["window"], 1)
        self.assertEqual(second["window"], 2)
        self.assertTrue(first["ok"])
        self.assertFalse(first["partial"])
        self.assertEqual(first["sent"], 1000)
        self.assertTrue(99.0 <= first["pps"] <= 101.0)
        self.assertEqual(runner.commands[0][0], "ping")
        self.assertIn("500", runner.commands[0])
        self.assertIn("0.019", runner.commands[0])
        self.assertIn("1400", runner.commands[0])
        self.assertEqual(runner.commands[0][-1], "192.0.2.50")
        last = session.fence_window(1.0)
        self.assertIsNotNone(last)
        self.assertTrue(session._store.frozen)
        windows = session.published_windows()
        self.assertEqual([w["window"] for w in windows[:2]], [1, 2])
        self.assertEqual(session.snapshot_windows(), windows)
        version = session.window_version()
        session.published_windows()
        session.snapshot_windows()
        self.assertEqual(session.window_version(), version)
        self.assertEqual(session.stop_and_join(), "")

    def test_failed_complete_window_sets_fault(self):
        session, runner, clock = self.make(
            [(good_output(), good_output())], advance=6.0)
        session.start("192.0.2.50")
        window = session.wait_next_window(1.0)
        self.assertIsNotNone(window)
        self.assertFalse(window["ok"])
        self.assertFalse(window["partial"])
        self.assertTrue(wait_until(
            lambda: session.poll_fault() is not None))
        self.assertEqual(session.poll_fault()["kind"], "load_window")
        self.assertEqual(session.stop_and_join(), "")

    def test_partial_window_is_marked_and_faulted(self):
        session, runner, clock = self.make([
            (good_output(250), good_output(250)),
        ])
        session.start("192.0.2.50")
        self.assertTrue(wait_until(
            lambda: session.poll_fault() is not None))
        windows = session.published_windows()
        self.assertTrue(windows[0]["partial"])
        self.assertFalse(windows[0]["ok"])
        self.assertEqual(session.stop_and_join(), "")

    def test_wait_next_window_timeout(self):
        session, runner, clock = self.make([
            (good_output(), good_output()),
        ])
        self.assertIsNone(session.wait_next_window(0.05))
        self.assertEqual(session.stop_and_join(), "")

    def test_fence_freezes_store_and_is_read_only(self):
        session, runner, clock = self.make([
            (good_output(), good_output()),
            (good_output(), good_output()),
        ])
        session.start("192.0.2.50")
        self.assertIsNotNone(session.wait_next_window(1.0))
        last = session.fence_window(1.0)
        self.assertIsNotNone(last)
        self.assertTrue(session._store.frozen)
        before = session.snapshot_windows()
        before[0]["sent"] = 1
        self.assertEqual(session.snapshot_windows()[0]["sent"], 1000)
        self.assertEqual(session.stop_and_join(), "")
        with self.assertRaises(Exception):
            session._store.publish(dict(before[0]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
