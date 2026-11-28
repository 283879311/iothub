"""Host tests for the read-only 15-minute REST precheck (no TB, no BLE)."""

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "tools" / "review"))
import c152_rest_observer as rest  # noqa: E402
import c152_policy as policy  # noqa: E402
import c152_rest_precheck as pc  # noqa: E402

NOW = 1_790_000_000.0
VALUES = {"net_mode": "sta", "uart_baudrate": "115200",
          "sta_has_ip": "true"}


def dense_series(now, count=91, cadence=10.0, last_age=5.0):
    last = now - last_age
    stamps = [last - i * cadence for i in range(count)]
    return {k: [{"ts": int(t * 1000), "value": v} for t in stamps]
            for k, v in VALUES.items()}


def span_series(now, start_ago, end_ago, cadence=10.0):
    stamps = []
    t = now - start_ago
    while t <= now - end_ago:
        stamps.append(t)
        t += cadence
    return {k: [{"ts": int(x * 1000), "value": v} for x in stamps]
            for k, v in VALUES.items()}


class FakeObserver:
    token = "secret-jwt-must-not-leak"

    def __init__(self, series=None, auth=None, tenant=403, device=None,
                 start_error=None, auth_error=None, tenant_error=None,
                 device_error=None, series_error=None):
        self.series = series if series is not None else dense_series(NOW)
        self.auth = auth if auth is not None else {
            "authority": "CUSTOMER_USER", "customerId": {"id": "c1"}}
        self.tenant = tenant
        self.device = device if device is not None else {
            "id": {"id": "dev-uuid"}, "name": "IotHub-65D8"}
        self.start_error = start_error
        self.auth_error = auth_error
        self.tenant_error = tenant_error
        self.device_error = device_error
        self.series_error = series_error
        self.series_calls = 0

    async def start(self):
        if self.start_error:
            raise self.start_error

    async def fetch_auth_user(self):
        if self.auth_error:
            raise self.auth_error
        return self.auth

    async def probe_tenant_devices(self):
        if self.tenant_error:
            raise self.tenant_error
        return self.tenant

    async def fetch_device(self):
        if self.device_error:
            raise self.device_error
        return self.device

    async def fetch_series(self, keys, start_ms, end_ms):
        self.series_calls += 1
        if self.series_error:
            raise self.series_error
        return self.series


def run_precheck(observer, **over):
    kwargs = dict(window_s=900.0, max_gap_s=30.0, max_age_s=30.0,
                  min_samples=60, now_fn=lambda: NOW)
    kwargs.update(over)
    import asyncio
    return asyncio.run(pc.run_precheck(observer, "dev-uuid", "IotHub-65D8",
                                       **kwargs))


class PassTests(unittest.TestCase):
    def test_pass_and_metrics(self):
        result = run_precheck(FakeObserver())
        self.assertEqual((result["verdict"], result["reason"]),
                         ("PASS", "precheck_ok"))
        self.assertEqual(result["mode"], "rest_precheck")
        for key in VALUES:
            item = result["series"][key]
            self.assertTrue(item["enough"])
            self.assertTrue(item["continuity"])
            self.assertLessEqual(abs(item["offset_s"]), 30.0)
        self.assertEqual(result["tenant_probe"]["status"], 403)
        self.assertEqual(result["auth"]["authority"], "CUSTOMER_USER")
        self.assertIn("latest telemetry sample", result["offset_basis"])

    def test_token_not_in_result(self):
        result = run_precheck(FakeObserver())
        text = json.dumps(result)
        self.assertNotIn("secret-jwt-must-not-leak", text)
        self.assertNotIn("token", text.lower())

    def test_no_retry(self):
        obs = FakeObserver(
            series_error=rest.ObserverError("server"))
        result = run_precheck(obs)
        self.assertEqual((result["verdict"], result["reason"]),
                         ("STOP", "observer_server"))
        self.assertEqual(obs.series_calls, 1)

    def test_query_wall_is_captured_after_identity_checks(self):
        calls = {"n": 0}

        def now_fn():
            calls["n"] += 1
            return NOW + 100.0 * calls["n"]

        # series is aligned to the second now_fn() call (query_wall=NOW+200)
        result = run_precheck(
            FakeObserver(series=dense_series(NOW + 200)), now_fn=now_fn)
        self.assertEqual((result["verdict"], result["reason"]),
                         ("PASS", "precheck_ok"))
        self.assertEqual(result["timing"]["query_wall"], NOW + 200.0)
        self.assertEqual(result["timing"]["pre_query_elapsed_s"], 100.0)
        self.assertAlmostEqual(result["series"]["net_mode"]["offset_s"], 5.0,
                               places=3)

    def test_out_of_window_samples_filtered(self):
        series = dense_series(NOW)
        for key in series:
            series[key].append({"ts": int((NOW - 2000.0) * 1000),
                                "value": VALUES[key]})
            series[key].append({"ts": int((NOW + 100.0) * 1000),
                                "value": VALUES[key]})
        result = run_precheck(FakeObserver(series=series))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("PASS", "precheck_ok"))
        for key in VALUES:
            self.assertEqual(result["series"][key]["n"], 90)


class TelemetryTests(unittest.TestCase):
    def test_insufficient_samples(self):
        result = run_precheck(FakeObserver(series=dense_series(NOW, count=40)))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("FAIL", "precheck_insufficient_samples"))

    def test_gap_exceeded(self):
        series = dense_series(NOW)
        # remove samples to create a 60 s gap in every key
        for key in series:
            series[key] = [p for p in series[key]
                           if not (p["ts"] > int((NOW - 500) * 1000)
                                   and p["ts"] < int((NOW - 440) * 1000))]
        result = run_precheck(FakeObserver(series=series))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("FAIL", "precheck_continuity"))
        self.assertEqual(result["series"]["net_mode"]["reason"],
                         "gap_exceeded")

    def test_head_gap_exceeded(self):
        # first sample 60 s after the window start; last sample fresh
        series = span_series(NOW, start_ago=840.0, end_ago=5.0)
        result = run_precheck(FakeObserver(series=series))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["series"]["net_mode"]["reason"],
                         "head_gap_exceeded")

    def test_tail_age_exceeded(self):
        result = run_precheck(FakeObserver(
            series=dense_series(NOW, count=91, last_age=60.0)))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["series"]["net_mode"]["reason"],
                         "tail_age_exceeded")

    def test_coverage_short(self):
        # head gap fires first at default thresholds; coverage is also short
        series = span_series(NOW, start_ago=305.0, end_ago=5.0, cadence=5.0)
        result = run_precheck(FakeObserver(series=series))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["series"]["net_mode"]["reason"],
                         "head_gap_exceeded")
        self.assertLess(result["series"]["net_mode"]["coverage_ratio"], 0.9)

    def test_coverage_metric_with_relaxed_head_thresholds(self):
        series, _ = policy.parse_series(
            span_series(NOW, start_ago=305.0, end_ago=5.0, cadence=5.0))
        checks = pc.analyze_series(series, NOW, 900.0, 600.0, 600.0, 60)
        self.assertEqual(checks["net_mode"]["reason"], "coverage_short")

    def test_offset_recorded_per_key(self):
        result = run_precheck(FakeObserver())
        offsets = {k: v["offset_s"] for k, v in result["series"].items()}
        self.assertEqual(set(offsets), set(VALUES))
        self.assertTrue(all(abs(v - 5.0) < 0.01 for v in offsets.values()))


class AccountTests(unittest.TestCase):
    def test_authority_mismatch(self):
        result = run_precheck(FakeObserver(
            auth={"authority": "TENANT_ADMIN", "customerId": {"id": "c1"}}))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("STOP", "precheck_authority"))

    def test_tenant_200_is_unexpected_scope(self):
        result = run_precheck(FakeObserver(tenant=200))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("STOP", "account_scope_unexpected"))

    def test_tenant_429_is_observer_error(self):
        result = run_precheck(FakeObserver(
            tenant_error=rest.ObserverError("rate_limited")))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("STOP", "observer_rate_limited"))

    def test_auth_401(self):
        result = run_precheck(FakeObserver(
            start_error=rest.ObserverError("auth")))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("STOP", "observer_auth"))


class IdentityTests(unittest.TestCase):
    def test_device_not_found(self):
        result = run_precheck(FakeObserver(
            device_error=rest.ObserverError("not_found")))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("STOP", "observer_not_found"))

    def test_name_mismatch(self):
        result = run_precheck(FakeObserver(
            device={"id": {"id": "dev-uuid"}, "name": "Other"}))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("STOP", "observer_identity_mismatch"))
        self.assertIn("rest_device_name_mismatch",
                      result["identity_errors"])

    def test_uuid_mismatch(self):
        result = run_precheck(FakeObserver(
            device={"id": {"id": "other"}, "name": "IotHub-65D8"}))
        self.assertEqual((result["verdict"], result["reason"]),
                         ("STOP", "observer_identity_mismatch"))


if __name__ == "__main__":
    unittest.main()
