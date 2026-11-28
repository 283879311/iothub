#!/usr/bin/env python3
"""Read-only ThingsBoard telemetry observer for SOAK-01 (Rev.2).

REST only; never opens an MQTT session and never writes attributes/telemetry.
All cross-process evidence times are Unix seconds. Credentials come from
TB_USER / TB_PASSWORD and are not written to output files.
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path


def _require_https(base_url, allow_http=False):
    if base_url.startswith("https://"):
        return
    if allow_http and base_url.startswith("http://"):
        return
    raise ValueError("HTTPS is required; use --allow-http only for local tests")


def summarize(points, period_s, window_start, window_end, keys,
              max_loss_pct=1.0, max_gap_periods=2.0,
              coverage=None, device_publish_count=None):
    """Summarize telemetry points in a Unix-second window.

    Three gaps are kept distinct:
    - device_side_gap: expected - device successful publishes (needs a counter)
    - server_gap:      expected - TB received points
    - e2e_gap:         measurable only when the device publish count exists;
                       otherwise it must stay NOT_MEASURABLE.
    """
    out = {
        "status": "NOT_MEASURABLE",
        "period_s": period_s,
        "expected": None,
        "per_key": {},
        "device_side_gap": "NOT_MEASURABLE",
        "server_gap": None,
        "e2e_gap": "NOT_MEASURABLE",
        "coverage_ok": coverage is None,
        "coverage": coverage,
    }
    if coverage is not None:
        try:
            out["coverage_ok"] = (
                float(coverage["start"]) <= float(window_start)
                and float(coverage["end"]) >= float(window_end)
                and not coverage.get("truncated", False)
                and coverage.get("errors", 0) == 0
                and coverage.get("polls", 0) > 0
            )
        except (KeyError, TypeError, ValueError):
            out["coverage_ok"] = False
    if not period_s or period_s <= 0 or window_end <= window_start:
        return out
    expected = int((window_end - window_start) / period_s)
    if expected <= 0 or not keys:
        return out

    by_key = {k: set() for k in keys}
    for p in points:
        key = p.get("key")
        ts = p.get("ts")
        if key in by_key and ts is not None and window_start <= float(ts) <= window_end:
            by_key[key].add(float(ts))

    for key, ts_set in by_key.items():
        ts_list = sorted(ts_set)
        gaps = [b - a for a, b in zip(ts_list, ts_list[1:])]
        boundary = []
        if ts_list:
            boundary.append(ts_list[0] - window_start)
            boundary.append(window_end - ts_list[-1])
        max_gap = max(gaps + boundary) if (gaps or boundary) else None
        received = len(ts_list)
        loss = max(0.0, (expected - received) / expected * 100.0)
        if received == 0:
            server_status = "FAIL" if out["coverage_ok"] else "NOT_MEASURABLE"
        elif loss > max_loss_pct or (max_gap is not None
                                     and max_gap > max_gap_periods * period_s):
            server_status = "FAIL"
        else:
            server_status = "PASS"
        out["per_key"][key] = {
            "received": received,
            "loss_pct": round(loss, 3),
            "max_gap_s": max_gap,
            "server_status": server_status,
        }

    primary = keys[0]
    pk = out["per_key"][primary]
    out["expected"] = expected
    out["server_gap"] = max(0, expected - pk["received"])
    if device_publish_count is None:
        out["device_side_gap"] = "NOT_MEASURABLE"
        out["e2e_gap"] = "NOT_MEASURABLE"
    else:
        out["device_side_gap"] = expected - int(device_publish_count)
        out["e2e_gap"] = expected - pk["received"]

    if not out["coverage_ok"]:
        out["status"] = "NOT_MEASURABLE"
        return out
    statuses = [v["server_status"] for v in out["per_key"].values()]
    if "FAIL" in statuses:
        out["status"] = "FAIL"
    elif "NOT_MEASURABLE" in statuses:
        out["status"] = "NOT_MEASURABLE"
    elif device_publish_count is None:
        out["status"] = "NOT_MEASURABLE"
    else:
        out["status"] = "PASS"
    return out


def summarize_jsonl(path, period_s, window_start, window_end, keys,
                    max_loss_pct=1.0, max_gap_periods=2.0,
                    coverage_path=None, device_publish_count=None):
    points = []
    p = Path(path)
    if p.exists():
        with p.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    points.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    coverage = None
    if coverage_path:
        cp = Path(coverage_path)
        if cp.exists():
            try:
                coverage = json.loads(cp.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                coverage = {}
        else:
            coverage = {}
    else:
        coverage = {}
    return summarize(points, period_s, window_start, window_end, keys,
                     max_loss_pct, max_gap_periods, coverage,
                     device_publish_count)


def _post_json(url, payload, token=None):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def login(base_url, username, password, allow_http=False):
    _require_https(base_url, allow_http)
    obj = _post_json(base_url.rstrip("/") + "/api/auth/login",
                     {"username": username, "password": password})
    token = obj.get("token")
    if not token:
        raise RuntimeError("TB login did not return token")
    return token


def fetch_timeseries(base_url, token, device_id, keys, start_ts, end_ts,
                     limit=100000, allow_http=False):
    _require_https(base_url, allow_http)
    query = urllib.parse.urlencode({
        "keys": ",".join(keys),
        "startTs": int(start_ts * 1000),
        "endTs": int(end_ts * 1000),
        "limit": limit,
    })
    url = (base_url.rstrip("/")
           + "/api/plugins/telemetry/DEVICE/" + device_id
           + "/values/timeseries?" + query)
    req = urllib.request.Request(url)
    req.add_header("X-Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def append_points(out_path, payload):
    with Path(out_path).open("a", encoding="utf-8") as f:
        for key, samples in payload.items():
            for s in samples:
                f.write(json.dumps({
                    "ts": float(s["ts"]) / 1000.0,
                    "key": key,
                    "value": s.get("value"),
                }, ensure_ascii=False) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--device-id", required=True)
    ap.add_argument("--keys", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--coverage-out", required=True)
    ap.add_argument("--interval", type=float, default=10.0)
    ap.add_argument("--duration", type=float, default=21600.0)
    ap.add_argument("--allow-http", action="store_true")
    ns = ap.parse_args()
    user = os.environ.get("TB_USER")
    password = os.environ.get("TB_PASSWORD")
    if not user or not password:
        raise SystemExit("TB_USER/TB_PASSWORD required")
    keys = [k.strip() for k in ns.keys.split(",") if k.strip()]
    Path(ns.out).parent.mkdir(parents=True, exist_ok=True)
    token = login(ns.base_url, user, password, ns.allow_http)
    start = time.time()
    end = start + ns.duration
    polls = errors = 0
    truncated = False
    try:
        while time.time() < end:
            now = time.time()
            try:
                payload = fetch_timeseries(
                    ns.base_url, token, ns.device_id, keys,
                    max(start, now - 300), now, allow_http=ns.allow_http)
                append_points(ns.out, payload)
                polls += 1
                for samples in payload.values():
                    if len(samples) >= 100000:
                        truncated = True
            except Exception:
                errors += 1
            time.sleep(ns.interval)
    finally:
        coverage = {
            "start": start,
            "end": time.time(),
            "keys": keys,
            "polls": polls,
            "errors": errors,
            "truncated": truncated,
        }
        Path(ns.coverage_out).write_text(
            json.dumps(coverage, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")


if __name__ == "__main__":
    main()
