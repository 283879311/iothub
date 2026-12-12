import math
import unittest
from unittest import mock

from d05_run import BoundedLoadSession
from ble_420ms_pilot2_runtime_load import LoadSession


class RunnerIntegrationTests(unittest.TestCase):
    def test_bounded_session_records_explicit_window_times(self):
        fake = {"window": 1, "sent": 1000}
        with mock.patch.object(LoadSession, "_run_window", return_value=fake):
            load = BoundedLoadSession(ping_runner=object())
            result = load._run_window()
        self.assertEqual(result, fake)
        self.assertEqual(len(load.window_times), 1)
        start, end = load.window_times[0]
        self.assertTrue(math.isfinite(start))
        self.assertTrue(math.isfinite(end))
        self.assertGreaterEqual(end, start)

    def test_bounded_session_records_boundary_on_exception(self):
        with mock.patch.object(LoadSession, "_run_window",
                               side_effect=RuntimeError("boom")):
            load = BoundedLoadSession(ping_runner=object())
            with self.assertRaises(RuntimeError):
                load._run_window()
        self.assertEqual(len(load.window_times), 1)
        self.assertGreaterEqual(load.window_times[0][1],
                                load.window_times[0][0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
