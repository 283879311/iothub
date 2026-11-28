"""Host tests for the C15-2 preflight-only (zero-write) path."""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "tools" / "review"))
import c152_rest_observer as rest  # noqa: E402
import c152_telemetry_rest as r  # noqa: E402
from test_c152_runner import (Clock, FakeObserver, FakeSess,  # noqa: E402
                              READY, make_handler, run)


VALUES = {"net_mode": "sta", "uart_baudrate": "115200",
          "sta_has_ip": "true"}


def dense_baseline(clock, shared, count=12, gap_s=10.0, last_age_s=10.0):
    last = clock.wall - last_age_s
    return {key: [{"ts": int((last - i * gap_s) * 1000), "value": value}
                  for i in range(count)]
            for key, value in VALUES.items()}


def make_preflight(handler=None, observer=None, baseline=None):
    clock = Clock()
    shared = {}
    sess = FakeSess(clock, shared, handler or make_handler())
    obs = observer or FakeObserver(clock, shared,
                                   baseline=baseline or dense_baseline)
    deps = r.Deps(sess, obs, clock.time, clock.now, clock.sleep)
    return deps, sess, obs


class PreflightPassTests(unittest.TestCase):
    def test_pass_is_zero_write(self):
        deps, sess, obs = make_preflight()
        result = run(r.run_preflight(deps))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("PASS", "preflight_ok"))
        self.assertEqual(result["mode"], "preflight_only")
        self.assertEqual(result["write_count"], 0)
        self.assertEqual(sess.writes, 0)
        self.assertNotIn("network.tryconnect", sess.cmds)
        self.assertTrue(obs.started)
        self.assertIn("cadence", result["preflight"])
        self.assertIn("baseline_age_s", result["preflight"])


class PreflightFailureTests(unittest.TestCase):
    def test_identity_mismatch_blocks_before_observer(self):
        deps, sess, obs = make_preflight(make_handler(
            identity={"device_id": "Other", "firmware": "x",
                      "build_sha": "y"}))
        result = run(r.run_preflight(deps))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("STOP", "identity"))
        self.assertEqual(sess.writes, 0)
        self.assertFalse(obs.started)

    def test_readiness_failure(self):
        def handler(req, clock, shared):
            if req["cmd"] == "device.status" and req["id"].startswith("ready"):
                return {"ok": True,
                        "data": {"network": dict(READY, trial={"state": "busy"})}}
            return make_handler()(req, clock, shared)

        deps, sess, _ = make_preflight(handler)
        result = run(r.run_preflight(deps))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("STOP", "readiness"))
        self.assertEqual(sess.writes, 0)

    def test_rest_name_mismatch(self):
        clock = Clock()
        shared = {}
        sess = FakeSess(clock, shared, make_handler())
        obs = FakeObserver(clock, shared,
                           device={"id": {"id": "dev-uuid"}, "name": "Other"})
        deps = r.Deps(sess, obs, clock.time, clock.now, clock.sleep)
        result = run(r.run_preflight(deps))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("STOP", "observer_identity_mismatch"))
        self.assertEqual(sess.writes, 0)

    def test_rest_uuid_404_is_observer_not_found(self):
        clock = Clock()
        shared = {}
        sess = FakeSess(clock, shared, make_handler())
        obs = FakeObserver(clock, shared,
                           device_error=rest.ObserverError("not_found"))
        deps = r.Deps(sess, obs, clock.time, clock.now, clock.sleep)
        result = run(r.run_preflight(deps))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("STOP", "observer_not_found"))
        self.assertEqual(sess.writes, 0)

    def test_rest_auth_failure(self):
        clock = Clock()
        shared = {}
        sess = FakeSess(clock, shared, make_handler())
        obs = FakeObserver(clock, shared,
                           start_error=rest.ObserverError("auth"))
        deps = r.Deps(sess, obs, clock.time, clock.now, clock.sleep)
        result = run(r.run_preflight(deps))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("STOP", "observer_auth"))
        self.assertEqual(sess.writes, 0)

    def test_baseline_missing(self):
        clock = Clock()
        shared = {}
        sess = FakeSess(clock, shared, make_handler())
        obs = FakeObserver(clock, shared, baseline=lambda c, s: {})
        deps = r.Deps(sess, obs, clock.time, clock.now, clock.sleep)
        result = run(r.run_preflight(deps))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("NOT_COVERED", "baseline_missing_net_mode"))
        self.assertEqual(sess.writes, 0)

    def test_status_inconsistent(self):
        def handler(req, clock, shared):
            if req["cmd"] == "network.status":
                return {"ok": True, "data": dict(READY, sta_has_ip=False)}
            return make_handler()(req, clock, shared)

        deps, sess, _ = make_preflight(handler)
        result = run(r.run_preflight(deps))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("FAIL", "status_inconsistent"))
        self.assertEqual(sess.writes, 0)

    def test_attributes_missing(self):
        clock = Clock()
        shared = {}
        sess = FakeSess(clock, shared, make_handler())
        obs = FakeObserver(clock, shared, baseline=dense_baseline,
                           attrs=lambda c, s: [])
        deps = r.Deps(sess, obs, clock.time, clock.now, clock.sleep)
        result = run(r.run_preflight(deps))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("FAIL", "attributes_inconsistent"))
        self.assertEqual(sess.writes, 0)

    def test_cadence_gap_exceeded(self):
        def gappy(clock, shared):
            last = clock.wall - 10.0
            offsets = [0, 10, 20, 60, 70, 80, 90, 100, 110, 120, 130, 140]
            return {key: [{"ts": int((last - off) * 1000), "value": value}
                          for off in offsets]
                    for key, value in VALUES.items()}

        deps, sess, _ = make_preflight(baseline=gappy)
        result = run(r.run_preflight(deps))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("FAIL", "preflight_cadence"))
        self.assertIn("net_mode:gap_exceeded",
                      result["preflight"]["cadence_errors"])
        self.assertEqual(sess.writes, 0)

    def test_cadence_insufficient_samples(self):
        def sparse(clock, shared):
            return dense_baseline(clock, shared, count=3)

        deps, sess, _ = make_preflight(baseline=sparse)
        result = run(r.run_preflight(deps))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("FAIL", "preflight_cadence"))
        self.assertIn("net_mode:insufficient_samples",
                      result["preflight"]["cadence_errors"])
        self.assertEqual(sess.writes, 0)

    def test_no_tryconnect_ever_sent(self):
        deps, sess, _ = make_preflight()
        run(r.run_preflight(deps))
        self.assertNotIn("tc1-", " ".join(sess.ids))
        self.assertEqual(sess.writes, 0)


if __name__ == "__main__":
    unittest.main()
