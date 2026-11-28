import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import soak01_cli as cli  # noqa: E402


class FakeProc:
    def __init__(self, exit_code=None, terminate_exits=False):
        self.exit_code = exit_code
        self.terminate_exits = terminate_exits
        self.terminated = False
        self.killed = False
        self.wait_calls = 0

    def poll(self):
        return self.exit_code

    def terminate(self):
        self.terminated = True
        if self.terminate_exits:
            self.exit_code = 0

    def wait(self, timeout=None):
        self.wait_calls += 1
        if self.wait_calls == 1 and not self.terminate_exits:
            raise subprocess.TimeoutExpired("capture", timeout)
        return self.exit_code

    def kill(self):
        self.killed = True
        self.exit_code = -9


class CaptureLifecycleTests(unittest.TestCase):
    def test_log_appears(self):
        tmp = tempfile.TemporaryDirectory()
        log = Path(tmp.name) / "serial.log"
        log.write_text("", encoding="utf-8")
        proc = FakeProc(exit_code=None)
        out = cli.start_capture("PORT", log, "/repo",
                                popen=lambda _args: proc, sleep=lambda _s: None,
                                attempts=1)
        tmp.cleanup()
        self.assertIs(out, proc)

    def test_no_log_times_out(self):
        tmp = tempfile.TemporaryDirectory()
        log = Path(tmp.name) / "serial.log"
        proc = FakeProc(exit_code=None)
        with self.assertRaises(SystemExit):
            cli.start_capture("PORT", log, "/repo",
                              popen=lambda _args: proc, sleep=lambda _s: None,
                              attempts=1)
        tmp.cleanup()
        self.assertTrue(proc.terminated)

    def test_early_exit(self):
        tmp = tempfile.TemporaryDirectory()
        log = Path(tmp.name) / "serial.log"
        proc = FakeProc(exit_code=3)
        with self.assertRaises(SystemExit):
            cli.start_capture("PORT", log, "/repo",
                              popen=lambda _args: proc, sleep=lambda _s: None,
                              attempts=1)
        tmp.cleanup()
        self.assertGreaterEqual(proc.wait_calls, 1)

    def test_stop_capture_kill_then_wait(self):
        proc = FakeProc(exit_code=None, terminate_exits=False)
        cli._stop_capture(proc)
        self.assertTrue(proc.terminated)
        self.assertTrue(proc.killed)
        self.assertEqual(proc.wait_calls, 2)


if __name__ == "__main__":
    unittest.main()
