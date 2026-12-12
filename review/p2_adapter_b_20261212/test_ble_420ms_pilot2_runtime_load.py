import signal
import threading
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


class BlockingPingRunner:
    def __init__(self, clock, sig_releases=False,
                 output="0 packets transmitted, 0 received\n"):
        self.clock = clock
        self.sig_releases = sig_releases
        self.output = output
        self.release = threading.Event()
        self.waiting = threading.Event()
        self.signals = 0
        self.kills = 0
        self.next_handle = 0

    def start(self, command):
        handle = self.next_handle
        self.next_handle += 1
        return handle

    def wait(self, handle, timeout):
        self.waiting.set()
        self.release.wait(timeout)
        self.clock.advance(1.0)
        return self.output

    def signal(self, handle, sig):
        self.signals += 1
        if self.sig_releases:
            self.release.set()

    def kill(self, handle):
        self.kills += 1
        self.release.set()


class UnkillablePingRunner(BlockingPingRunner):
    def __init__(self, clock):
        super().__init__(clock, sig_releases=False)

    def kill(self, handle):
        self.kills += 1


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


    def test_fence_timeout_returns_none_without_freezing(self):
        clock = FakeClock()
        runner = BlockingPingRunner(clock, sig_releases=False)
        session = LoadSession(
            runner, clock=clock, partial_timeout=0.05,
            stop_join_timeout_s=0.2, stop_kill_timeout_s=0.5)
        session.start("192.0.2.50")
        self.assertTrue(runner.waiting.wait(1.0))
        self.assertIsNone(session.fence_window(0.05))
        self.assertFalse(session._store.frozen)
        self.assertTrue(session._thread.is_alive())
        self.assertEqual(session.stop_and_join(), "")
        self.assertTrue(session._store.frozen)
        self.assertFalse(session._thread.is_alive())

    def test_fence_partial_converges_and_freezes(self):
        clock = FakeClock()
        runner = BlockingPingRunner(
            clock, sig_releases=True,
            output="250 packets transmitted, 250 received, 0% packet loss\n")
        session = LoadSession(
            runner, clock=clock, partial_timeout=0.5,
            stop_join_timeout_s=0.5, stop_kill_timeout_s=0.5)
        session.start("192.0.2.50")
        self.assertTrue(runner.waiting.wait(1.0))
        final = session.fence_window(0.05)
        self.assertIsNotNone(final)
        self.assertTrue(final["partial"])
        self.assertTrue(session._store.frozen)
        self.assertEqual(session.stop_and_join(), "")


    def test_stop_join_timeout_does_not_freeze(self):
        clock = FakeClock()
        runner = UnkillablePingRunner(clock)
        session = LoadSession(
            runner, clock=clock, partial_timeout=0.05,
            stop_join_timeout_s=0.1, stop_kill_timeout_s=0.2)
        session.start("192.0.2.50")
        self.assertTrue(runner.waiting.wait(1.0))
        error = session.stop_and_join()
        self.assertIn("load_worker_join_timeout", error)
        self.assertFalse(session._store.frozen)
        self.assertTrue(session._thread.is_alive())
        runner.release.set()
        session._thread.join(timeout=1.0)
        self.assertFalse(session._thread.is_alive())
        self.assertEqual(session.stop_and_join(), "")
        self.assertTrue(session._store.frozen)


if __name__ == "__main__":
    unittest.main(verbosity=2)
