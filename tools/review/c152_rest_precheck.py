#!/usr/bin/env python3
"""C15-2 read-only REST precheck: 15-minute telemetry continuity + account scope.

No BLE, no MQTT, no device commands, no writes. Only:

  POST /api/auth/login          (authentication)
  GET  /api/auth/user
  GET  /api/tenant/devices?pageSize=1&page=0   (expects 403)
  GET  /api/device/{uuid}
  GET  .../values/timeseries

Password/JWT/Authorization headers and full auth responses are never written
to the result file. Offsets are per key, based on the latest telemetry sample,
and are not a clock-drift calibration.

Usage:
  IOTHUB_TB_USER=... IOTHUB_TB_PASSWORD=... \
  IOTHUB_TB_REST_BASE=... IOTHUB_TB_DEVICE_ID=... IOTHUB_TB_DEVICE_NAME=... \
  python3 tools/review/c152_rest_precheck.py --out /tmp/c152_rest_precheck.json

Exit codes: 0 PASS, 1 FAIL, 2 NOT_COVERED, 3 STOP.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import c152_policy as policy  # noqa: E402
import c152_rest_observer as rest  # noqa: E402

DEFAULT_WINDOW_S = 900.0
DEFAULT_MAX_GAP_S = 30.0
DEFAULT_MAX_AGE_S = 30.0
DEFAULT_MIN_SAMPLES = 60
MIN_COVERAGE_RATIO = 0.9
EXPECT_TENANT_STATUS = 403


def analyze_series(series: dict, now: float, window_s: float,
                   max_gap_s: float, max_age_s: float,
                   min_samples: int) -> dict:
    """Per-key sample count / continuity / offset metrics.

    `enough` and `continuity` are reported separately:
    - enough:    n >= min_samples
    - continuity: head gap, tail age, inter-sample gap, span coverage
    `offset_s` is host_now - latest_ts (includes sampling delay; not a drift
    calibration).
    """
    window_start = now - window_s
    out: dict[str, dict] = {}
    for key in policy.TELEMETRY_KEYS:
        ts_list = [s["ts"] for s in series.get(key, [])]
        n = len(ts_list)
        entry = {
            "n": n,
            "first_ts": ts_list[0] if ts_list else None,
            "last_ts": ts_list[-1] if ts_list else None,
            "enough": n >= min_samples,
            "continuity": False,
        }
        if n == 0:
            entry.update({"reason": "no_samples"})
            out[key] = entry
            continue
        first, last = ts_list[0], ts_list[-1]
        gaps = [b - a for a, b in zip(ts_list, ts_list[1:])]
        max_gap = max(gaps) if gaps else 0.0
        span = last - first
        coverage = span / window_s if window_s > 0 else 0.0
        head_gap = first - window_start
        tail_age = now - last
        reasons = []
        if max_gap > max_gap_s:
            reasons.append("gap_exceeded")
        if head_gap > max_gap_s:
            reasons.append("head_gap_exceeded")
        if tail_age > max_age_s or tail_age < 0:
            reasons.append("tail_age_exceeded")
        if coverage < MIN_COVERAGE_RATIO:
            reasons.append("coverage_short")
        entry.update({
            "span_s": round(span, 3),
            "coverage_ratio": round(coverage, 3),
            "head_gap_s": round(head_gap, 3),
            "tail_age_s": round(tail_age, 3),
            "max_gap_s": round(max_gap, 3),
            "offset_s": round(tail_age, 3),
            "continuity": not reasons,
            "reason": reasons[0] if reasons else None,
        })
        out[key] = entry
    return out


async def run_precheck(observer, expected_uuid: str, expected_name: str,
                       *, window_s: float = DEFAULT_WINDOW_S,
                       max_gap_s: float = DEFAULT_MAX_GAP_S,
                       max_age_s: float = DEFAULT_MAX_AGE_S,
                       min_samples: int = DEFAULT_MIN_SAMPLES,
                       expect_authority: str = "CUSTOMER_USER",
                       now_fn=time.time) -> dict:
    result: dict = {
        "mode": "rest_precheck",
        "verdict": "STOP",
        "reason": "unfinished",
        "window_s": window_s,
        "offset_basis": "latest telemetry sample; includes sampling delay; "
                        "not a clock-drift calibration",
    }
    started_at = now_fn()
    try:
        await observer.start()
        user = await observer.fetch_auth_user()
        authority = user.get("authority")
        result["auth"] = {"authority": authority,
                          "has_customerId": bool(user.get("customerId"))}
        if authority != expect_authority:
            result.update(verdict="STOP", reason="precheck_authority")
            return result

        tenant_status = await observer.probe_tenant_devices()
        result["tenant_probe"] = {"status": tenant_status,
                                  "expected": EXPECT_TENANT_STATUS}
        if tenant_status != EXPECT_TENANT_STATUS:
            result.update(verdict="STOP", reason="account_scope_unexpected")
            return result

        device = await observer.fetch_device()
        result["device"] = {
            "id": (device.get("id") or {}).get("id"),
            "name": device.get("name"),
        }
        identity_errors = policy.rest_identity_errors(
            device, expected_uuid, expected_name)
        if identity_errors:
            result["identity_errors"] = identity_errors
            result.update(verdict="STOP",
                          reason="observer_identity_mismatch")
            return result

        # P12: query_wall is captured immediately before the timeseries call;
        # the same value defines startTs/endTs, head/tail, coverage and offset.
        query_wall = now_fn()
        window_start = query_wall - window_s
        window_end = query_wall + policy.CLOCK_SKEW_S
        result["timing"] = {
            "precheck_started": started_at,
            "query_wall": query_wall,
            "pre_query_elapsed_s": round(query_wall - started_at, 3),
            "window_start": window_start,
            "window_end": window_end,
        }
        raw = await observer.fetch_series(
            policy.TELEMETRY_KEYS,
            int(window_start * 1000),
            int(window_end * 1000))
        series, protocol_errors = policy.parse_series(raw)
        if protocol_errors:
            raise rest.ObserverError("protocol", protocol_errors[0])
        series, _dropped = policy.drop_future(series, query_wall)
        # Client-side window filter: out-of-window samples must not affect
        # coverage/head/tail metrics.
        series = policy.filter_window(series, window_start, window_end)

        checks = analyze_series(series, query_wall, window_s, max_gap_s,
                                max_age_s, min_samples)
        result["series"] = checks
        if any(not item["enough"] for item in checks.values()):
            result.update(verdict="FAIL",
                          reason="precheck_insufficient_samples")
        elif any(not item["continuity"] for item in checks.values()):
            result.update(verdict="FAIL", reason="precheck_continuity")
        elif any(item["offset_s"] is not None
                 and abs(item["offset_s"]) > max_age_s
                 for item in checks.values()):
            result.update(verdict="FAIL", reason="precheck_offset")
        else:
            result.update(verdict="PASS", reason="precheck_ok")
        return result
    except rest.ObserverError as exc:
        result["observer"] = {"state": "error",
                              "error": {"code": exc.code,
                                        "detail": exc.detail}}
        result.update(verdict="STOP", reason="observer_" + exc.code)
        return result
    except Exception as exc:  # noqa: BLE001
        result.update(verdict="STOP", reason="exception",
                      detail="%s: %s" % (type(exc).__name__, exc))
        return result


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rest-base",
                        default=os.environ.get("IOTHUB_TB_REST_BASE"))
    parser.add_argument("--device-id",
                        default=os.environ.get("IOTHUB_TB_DEVICE_ID"))
    parser.add_argument("--tb-device-name",
                        default=os.environ.get("IOTHUB_TB_DEVICE_NAME"))
    parser.add_argument("--window-s", type=float, default=DEFAULT_WINDOW_S)
    parser.add_argument("--max-gap-s", type=float, default=DEFAULT_MAX_GAP_S)
    parser.add_argument("--max-age-s", type=float, default=DEFAULT_MAX_AGE_S)
    parser.add_argument("--min-samples", type=int, default=DEFAULT_MIN_SAMPLES)
    parser.add_argument("--out", default="/tmp/c152_rest_precheck.json")
    args = parser.parse_args()

    user = os.environ.get("IOTHUB_TB_USER")
    password = os.environ.get("IOTHUB_TB_PASSWORD")
    if not user or not password or not args.rest_base or not args.device_id \
            or not args.tb_device_name:
        print("REFUSE: TB REST env/args missing "
              "(IOTHUB_TB_USER/IOTHUB_TB_PASSWORD/REST_BASE/DEVICE_ID/"
              "DEVICE_NAME)")
        return 3

    transport = rest.UrllibTransport(args.rest_base, timeout=10.0)
    observer = rest.TbRestObserver(transport, args.device_id, user, password)
    result = await run_precheck(
        observer, args.device_id, args.tb_device_name,
        window_s=args.window_s, max_gap_s=args.max_gap_s,
        max_age_s=args.max_age_s, min_samples=args.min_samples)
    Path(args.out).write_text(
        json.dumps(result, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8")
    print(json.dumps({"verdict": result.get("verdict"),
                      "reason": result.get("reason")}, ensure_ascii=False))
    return policy.exit_code(result.get("verdict", "STOP"))


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
