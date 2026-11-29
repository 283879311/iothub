import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import soak01_cli as cli  # noqa: E402


class FakeProc:
    def __init__(self, exit_code=None, terminate_exits=False,
                 terminate_raises=False, second_wait_raises=False):
        self.exit_code = exit_code
        self.terminate_exits = terminate_exits
        self.terminate_raises = terminate_raises
        self.second_wait_raises = second_wait_raises
        self.terminated = False
        self.killed = False
        self.wait_calls = 0

    def poll(self):
        return self.exit_code

    def terminate(self):
        if self.terminate_raises:
            raise RuntimeError("terminate failed")
        self.terminated = True
        if self.terminate_exits:
            self.exit_code = 0

    def wait(self, timeout=None):
        self.wait_calls += 1
        if self.wait_calls == 1 and not self.terminate_exits:
            raise subprocess.TimeoutExpired("capture", timeout)
        if self.second_wait_raises and self.wait_calls >= 2:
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


class MainLifecycleTests(unittest.TestCase):
    def test_runner_constructor_exception_cleans_capture(self):
        tmp = tempfile.TemporaryDirectory()
        proc = FakeProc(exit_code=None, terminate_exits=True)
        argv = ["soak01_cli.py", "--out-dir", tmp.name,
                "--serial-port", "/dev/fake"]
        with mock.patch.object(cli, "start_capture", return_value=proc), \
                mock.patch.object(cli, "Runner",
                                  side_effect=RuntimeError("ctor")), \
                mock.patch.object(sys, "argv", argv):
            with self.assertRaises(RuntimeError):
                cli.main()
        tmp.cleanup()
        self.assertTrue(proc.terminated)

    def test_cleanup_exception_does_not_mask_original(self):
        tmp = tempfile.TemporaryDirectory()
        proc = FakeProc(exit_code=None, terminate_raises=True)
        argv = ["soak01_cli.py", "--out-dir", tmp.name,
                "--serial-port", "/dev/fake"]

        class BadRunner:
            def __init__(self, *args, **kwargs):
                pass

            def request_stop(self, _reason):
                pass

            def run(self):
                raise RuntimeError("original failure")

        with mock.patch.object(cli, "start_capture", return_value=proc), \
                mock.patch.object(cli, "P0BleBackend", return_value=object()), \
                mock.patch.object(cli, "Runner", BadRunner), \
                mock.patch.object(sys, "argv", argv):
            with self.assertRaisesRegex(RuntimeError, "original failure"):
                cli.main()
        tmp.cleanup()

    def test_stop_capture_kill_wait_exception_is_swallowed(self):
        proc = FakeProc(exit_code=None, terminate_exits=False,
                        second_wait_raises=True)
        cli._stop_capture(proc)
        self.assertTrue(proc.killed)
        self.assertEqual(proc.wait_calls, 2)

    def test_runner_init_exception_cleans_capture(self):
        tmp = tempfile.TemporaryDirectory()
        proc = FakeProc(exit_code=None, terminate_exits=True)
        argv = ["soak01_cli.py", "--out-dir", tmp.name,
                "--serial-port", "/dev/fake"]
        with mock.patch.object(cli, "start_capture", return_value=proc), \
                mock.patch.object(cli, "P0BleBackend",
                                  side_effect=RuntimeError("init")), \
                mock.patch.object(sys, "argv", argv):
            with self.assertRaises(RuntimeError):
                cli.main()
        tmp.cleanup()
        self.assertTrue(proc.terminated)

    def test_runner_execution_exception_cleans_capture(self):
        tmp = tempfile.TemporaryDirectory()
        proc = FakeProc(exit_code=None, terminate_exits=True)
        argv = ["soak01_cli.py", "--out-dir", tmp.name,
                "--serial-port", "/dev/fake"]

        class BadRunner:
            def __init__(self, *args, **kwargs):
                pass

            def request_stop(self, _reason):
                pass

            def run(self):
                raise RuntimeError("run failed")

        with mock.patch.object(cli, "start_capture", return_value=proc), \
                mock.patch.object(cli, "P0BleBackend", return_value=object()), \
                mock.patch.object(cli, "Runner", BadRunner), \
                mock.patch.object(sys, "argv", argv):
            with self.assertRaises(RuntimeError):
                cli.main()
        tmp.cleanup()
        self.assertTrue(proc.terminated)

    def test_main_start_capture_exit_propagates(self):
        tmp = tempfile.TemporaryDirectory()
        argv = ["soak01_cli.py", "--out-dir", tmp.name,
                "--serial-port", "/dev/fake"]
        with mock.patch.object(cli, "start_capture",
                               side_effect=SystemExit("no log")), \
                mock.patch.object(sys, "argv", argv):
            with self.assertRaises(SystemExit):
                cli.main()
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
