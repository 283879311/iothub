#!/usr/bin/env python3
"""SOAK-01 runner (outside repository).

Responsibilities:
- start serial capture once (if asked), tail its log; never open the port itself
- 10-minute baseline; reset inside baseline restarts the full baseline
- 6-hour window; reset/uptime decrease inside the window stops immediately
- BLE session every 60 s (connect/login/read/disconnect)
- telemetry summary from the read-only TB REST observer (no MQTT)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

RESET_RE = re.compile(
    r"rst:0x|Guru Meditation|abort\(\)|assert failed|task_wdt|Task watchdog|panic",
    re.IGNORECASE,
)


@dataclass
class Config:
    baseline_s: float = 600
    baseline_max_s: float = 1800
    soak_s: float = 21600
    interval_s: float = 60
    max_sample_gap_s: float = 120
    free_normal_kb: float = 30
    largest_normal_kb: float = 24
    free_stop_kb: float = 8
    largest_stop_kb: float = 6
    max_failed_sessions: int = 3
    max_consecutive_failures: int = 3
    mqtt_max_disconnects: int = 1
    mqtt_recovery_s: float = 60
    telemetry_e2e_max_loss_pct: float = 1.0
    telemetry_max_gap_periods: float = 2.0
    telemetry_period_s: float | None = None
    telemetry_keys: list | None = None
    expected_device_id: str = "IotHub-65D8"
    expected_firmware: str = "1.3-8ccef54"
    expected_build_sha: str = "c467c449e"
    expected_partition: str = "ota_0"


def load_config(path, overrides=None):
    data = {}
    if path:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    if overrides:
        data.update({k: v for k, v in overrides.items() if v is not None})
    fields = Config.__dataclass_fields__
    return Config(**{k: v for k, v in data.items() if k in fields})


class StopTest(Exception):
    def __init__(self, verdict, reason):
        super().__init__(reason)
        self.verdict = verdict
        self.reason = reason


class SerialTail:
    """Tail a capture_serial.py log without opening the serial port."""

    def __init__(self, path):
        self.path = Path(path)
        self.pos = 0
        self.buf = ""

    def poll(self):
        if not self.path.exists():
            return []
        with self.path.open("rb") as f:
            f.seek(self.pos)
            chunk = f.read()
            self.pos = f.tell()
        if not chunk:
            return []
        self.buf += chunk.decode("utf-8", errors="replace")
        lines = self.buf.splitlines(keepends=True)
        self.buf = ""
        if lines and not lines[-1].endswith(("\n", "\r")):
            self.buf = lines.pop()
        return [line.strip() for line in lines if RESET_RE.search(line)]


class P0BleBackend:
    """Production BLE backend; imported lazily so host tests need no bleak."""

    def __init__(self, repo_root, address):
        self.repo_root = Path(repo_root)
        self.address = address

    def __call__(self, _now):
        return asyncio.run(self._sample())

    async def _sample(self):
        sys.path.insert(0, str(self.repo_root / "tools" / "ble_p0"))
        from p0_acceptance import Session  # noqa: E402

        user = os.environ.get("IOTHUB_BLE_USER")
        password = os.environ.get("IOTHUB_BLE_PASSWORD")
        if not user or not password:
            raise RuntimeError("IOTHUB_BLE_USER/PASSWORD required")
        sess = Session(cli=None, address=self.address, username=user,
                       password=password)
        try:
            await sess._connect_once(login_retries=1)
            info = await sess.v1("device.info", {}, timeout=15, token=False)
            st = await sess.v1("device.status", {}, timeout=20)
            ns = await sess.v1("network.status", {}, timeout=15)
        finally:
            await sess.close()

        def data(obj):
            raw = obj.obj or {}
            return raw.get("data", raw)

        di, ds, nst = data(info), data(st), data(ns)
        part = ds.get("partition") if isinstance(ds.get("partition"), dict) else {}
        heap = ds.get("heap") if isinstance(ds.get("heap"), dict) else {}
        return {
            "device_id": di.get("device_id"),
            "firmware": di.get("firmware"),
            "build_sha": di.get("build_sha"),
            "uptime_ms": ds.get("uptime_ms"),
            "reset_reason": ds.get("reset_reason"),
            "partition_label": part.get("label"),
            "ota_state": part.get("ota_state"),
            "free_heap": heap.get("free"),
            "largest": heap.get("largest"),
            "mqtt_connected": nst.get("mqtt_connected"),
            "mqtt_last_error": nst.get("mqtt_last_error"),
            "net_mode": nst.get("net_mode"),
            "mode_present": "mode" in nst,
        }


class Runner:
    def __init__(self, cfg, session_fn, serial_tail, clock, out_dir,
                 telemetry_fn=None):
        self.cfg = cfg
        self.session_fn = session_fn
        self.serial_tail = serial_tail
        self.clock = clock
        self.out_dir = Path(out_dir)
        self.telemetry_fn = telemetry_fn

    def run(self):
        cfg = self.cfg
        self.out_dir.mkdir(parents=True, exist_ok=True)
        samples, events = [], []
        phase = "BASELINE"
        start_ts = self.clock.now()
        baseline_start = start_ts
        window_start = window_end = None
        last_uptime = last_sample_ts = None
        failed_total = failed_consec = 0
        mqtt_down_since = None
        mqtt_count = 0
        baseline_restarts = 0
        reset_count = 0
        verdict = reason = None
        max_iter = int((cfg.baseline_max_s + cfg.soak_s) / cfg.interval_s) + 100

        try:
            for _ in range(max_iter):
                now = self.clock.now()
                if (last_sample_ts is not None
                        and now - last_sample_ts > cfg.max_sample_gap_s):
                    raise StopTest("INCOMPLETE", "sample_gap")
                if phase == "BASELINE" and now - baseline_start > cfg.baseline_max_s:
                    raise StopTest("BLOCKED", "baseline_timeout")

                for line in self.serial_tail.poll():
                    reset_count += 1
                    events.append({"ts": now, "kind": "serial_reset", "line": line})
                    if phase == "BASELINE":
                        baseline_start = now
                        baseline_restarts += 1
                        last_uptime = None
                        events.append({"ts": now, "kind": "baseline_restart"})
                    else:
                        raise StopTest("FAIL", "reset_in_window")

                try:
                    sample = dict(self.session_fn(now))
                    failed_consec = 0
                except Exception as exc:  # noqa: BLE001
                    failed_total += 1
                    failed_consec += 1
                    samples.append({"ts": now, "error": f"{type(exc).__name__}: {exc}"})
                    last_sample_ts = now
                    events.append({"ts": now, "kind": "session_failure",
                                   "error": str(exc)})
                    limit = (cfg.max_consecutive_failures if phase == "BASELINE"
                             else min(cfg.max_consecutive_failures,
                                      cfg.max_failed_sessions))
                    if failed_consec >= limit:
                        raise StopTest(
                            "BLOCKED" if phase == "BASELINE" else "FAIL",
                            "consecutive_session_failures")
                    self.clock.sleep(cfg.interval_s)
                    continue

                sample["ts"] = now
                samples.append(sample)
                last_sample_ts = now
                if phase == "SOAK" and failed_total > cfg.max_failed_sessions:
                    raise StopTest("FAIL", "failed_sessions_exceeded")

                bad = []
                if sample.get("device_id") != cfg.expected_device_id:
                    bad.append("device_id")
                if sample.get("firmware") != cfg.expected_firmware:
                    bad.append("firmware")
                if sample.get("build_sha") != cfg.expected_build_sha:
                    bad.append("build_sha")
                if sample.get("partition_label") != cfg.expected_partition:
                    bad.append("partition")
                if bad:
                    raise StopTest(
                        "BLOCKED" if phase == "BASELINE" else "FAIL",
                        "identity:" + ",".join(bad))

                uptime = sample.get("uptime_ms")
                if (uptime is not None and last_uptime is not None
                        and uptime < last_uptime - 1000):
                    if phase == "BASELINE":
                        baseline_start = now
                        baseline_restarts += 1
                        last_uptime = uptime
                        events.append({"ts": now, "kind": "baseline_restart"})
                        self.clock.sleep(cfg.interval_s)
                        continue
                    raise StopTest("FAIL", "uptime_decrease")
                if uptime is not None:
                    last_uptime = uptime

                free_heap = sample.get("free_heap")
                largest = sample.get("largest")

                if phase == "BASELINE":
                    if (free_heap is None or largest is None
                            or free_heap < cfg.free_normal_kb * 1024
                            or largest < cfg.largest_normal_kb * 1024):
                        raise StopTest("BLOCKED", "baseline_resource_below_normal")
                    if (now - baseline_start >= cfg.baseline_s
                            and sample.get("mqtt_connected") is True):
                        phase = "SOAK"
                        window_start = sample["ts"]
                        window_end = window_start + cfg.soak_s
                        events.append({"ts": now, "kind": "window_start",
                                       "window_start": window_start})
                else:
                    if (free_heap is None or largest is None
                            or free_heap < cfg.free_stop_kb * 1024
                            or largest < cfg.largest_stop_kb * 1024):
                        raise StopTest("FAIL", "resource_stop")

                    if sample.get("mqtt_connected") is True:
                        if mqtt_down_since is not None:
                            duration = now - mqtt_down_since
                            events.append({"ts": now, "kind": "mqtt_recovered",
                                           "duration_s": duration})
                            if duration > cfg.mqtt_recovery_s:
                                raise StopTest("FAIL", "mqtt_recovery_timeout")
                            mqtt_down_since = None
                    else:
                        if mqtt_down_since is None:
                            mqtt_down_since = now
                            mqtt_count += 1
                            events.append({"ts": now, "kind": "mqtt_down"})
                            if mqtt_count > cfg.mqtt_max_disconnects:
                                raise StopTest("FAIL", "mqtt_disconnect_count")
                        elif now - mqtt_down_since > cfg.mqtt_recovery_s:
                            raise StopTest("FAIL", "mqtt_recovery_timeout")

                    if now >= window_end:
                        if mqtt_down_since is not None:
                            raise StopTest("FAIL", "mqtt_down_at_end")
                        break
                self.clock.sleep(cfg.interval_s)
            else:
                raise StopTest("INCOMPLETE", "iteration_limit")
        except StopTest as exc:
            verdict, reason = exc.verdict, exc.reason
        except KeyboardInterrupt:
            verdict, reason = "INCOMPLETE", "interrupted"

        telemetry = {"status": "NOT_MEASURABLE"}
        if window_start is not None and self.telemetry_fn is not None:
            telemetry = self.telemetry_fn(window_start, window_end)
        if verdict is None:
            tstat = telemetry.get("status")
            if tstat == "PASS":
                verdict, reason = "PASS", "window_complete"
            elif tstat == "FAIL":
                verdict, reason = "FAIL", "telemetry_fail"
            else:
                verdict, reason = "PASS_WITH_GAPS", "telemetry_not_measurable"

        summary = {
            "verdict": verdict,
            "reason": reason,
            "phase_reached": phase,
            "start_ts": start_ts,
            "end_ts": self.clock.now(),
            "window_start": window_start,
            "window_end": window_end,
            "samples": len(samples),
            "failed_sessions": failed_total,
            "baseline_restarts": baseline_restarts,
            "reset_count": reset_count,
            "mqtt_disconnects": mqtt_count,
            "telemetry": telemetry,
            "config": asdict(cfg),
        }
        (self.out_dir / "samples.jsonl").write_text(
            "".join(json.dumps(s, ensure_ascii=False) + "\n" for s in samples),
            encoding="utf-8")
        (self.out_dir / "events.jsonl").write_text(
            "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events),
            encoding="utf-8")
        (self.out_dir / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        return summary


class RealClock:
    now = staticmethod(time.monotonic)
    sleep = staticmethod(time.sleep)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--params", default=str(Path(__file__).with_name("params.json")))
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--serial-log")
    ap.add_argument("--serial-port")
    ap.add_argument("--tb-jsonl")
    ap.add_argument("--repo-root", default="/home/tc/esp/workspace/iothub")
    ap.add_argument("--addr", default="10:97:BD:D3:65:DA")
    ns = ap.parse_args()

    cfg = load_config(ns.params)
    out = Path(ns.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    capture = None
    if ns.serial_log:
        serial_log = Path(ns.serial_log)
    elif ns.serial_port:
        serial_log = out / "serial_soak.log"
        capture = subprocess.Popen([
            sys.executable, str(Path(ns.repo_root) / "tools" / "capture_serial.py"),
            ns.serial_port, str(serial_log)])
        for _ in range(40):
            if serial_log.exists():
                break
            if capture.poll() is not None:
                raise SystemExit("serial capture exited before opening the port")
            time.sleep(0.25)
        else:
            raise SystemExit("serial capture did not create its log in 10s")
    else:
        raise SystemExit("--serial-log or --serial-port required")

    telemetry_fn = None
    if ns.tb_jsonl:
        sys.path.insert(0, str(Path(__file__).parent))
        import tb_observer

        def telemetry_fn(ws, we):
            return tb_observer.summarize_jsonl(
                ns.tb_jsonl, cfg.telemetry_period_s, ws, we,
                cfg.telemetry_keys or [],
                cfg.telemetry_e2e_max_loss_pct,
                cfg.telemetry_max_gap_periods)

    backend = P0BleBackend(ns.repo_root, ns.addr)
    runner = Runner(cfg, backend, SerialTail(serial_log), RealClock(), out,
                    telemetry_fn)
    try:
        summary = runner.run()
    finally:
        if capture is not None:
            capture.terminate()
            try:
                capture.wait(timeout=5)
            except subprocess.TimeoutExpired:
                capture.kill()
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
