#!/usr/bin/env python3
"""SOAK-01 runner (outside repository), Rev.2.

- monotonic clock only for local durations; Unix wall time for evidence windows
- serial capture started once; runner tails the log and never opens the port
- baseline restart on reset/uptime/reset_reason change
- 6-hour window with immediate stop on reset, capture loss, resource stop,
  BLE failure threshold, MQTT recovery timeout, or evidence gap
"""
from __future__ import annotations
import argparse
import json
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from soak01_io import (
    P0BleBackend,
    RealClock,
    SerialTail,
    SessionError,
    StopTest,
)

@dataclass
class Config:
    baseline_s: float = 600
    baseline_max_s: float = 1800
    soak_s: float = 21600
    interval_s: float = 60
    max_sample_gap_s: float = 120
    serial_stall_s: float = 300
    free_normal_kb: float = 30
    largest_normal_kb: float = 24
    free_stop_kb: float = 8
    largest_stop_kb: float = 6
    max_failed_sessions: int = 3
    max_consecutive_failures: int = 3
    ble_recovery_s: float = 30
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
    expected_ota_state: str = "valid"


def load_config(path, overrides=None):
    data = {}
    if path:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    if overrides:
        data.update({k: v for k, v in overrides.items() if v is not None})
    fields = Config.__dataclass_fields__
    return Config(**{k: v for k, v in data.items() if k in fields})


class Runner:
    def __init__(self, cfg, session_fn, serial_tail, clock, out_dir,
                 telemetry_fn=None, capture_proc=None):
        self.cfg = cfg
        self.session_fn = session_fn
        self.serial_tail = serial_tail
        self.clock = clock
        self.out_dir = Path(out_dir)
        self.telemetry_fn = telemetry_fn
        self.capture_proc = capture_proc
        self._stop_reason = None

    def request_stop(self, reason):
        self._stop_reason = reason

    def run(self):
        cfg = self.cfg
        self.out_dir.mkdir(parents=True, exist_ok=True)
        samples, events = [], []
        phase = "BASELINE"
        start_mono = self.clock.mono()
        start_wall = self.clock.wall()
        baseline_start_mono = start_mono
        window_start_mono = window_end_mono = None
        window_start_wall = window_end_wall = None
        last_uptime = last_reset_reason = None
        last_sample_mono = None
        failed_total = failed_consec = 0
        failure_stages = []
        last_failure_mono = last_failure_stage = None
        ble_recovery_max = 0.0
        mqtt_down_mono = None
        mqtt_last_error = ""
        mqtt_confirmed = mqtt_suspected = mqtt_unknown = 0
        serial_disconnects = serial_connects = 0
        resource_warnings = 0
        warning_active = False
        serial_size = self.serial_tail.size()
        serial_last_change = start_mono
        verdict = reason = None
        max_iter = int((cfg.baseline_max_s + cfg.soak_s) / cfg.interval_s) + 100

        try:
            for _ in range(max_iter):
                if self._stop_reason:
                    raise StopTest("INCOMPLETE", self._stop_reason)
                now = self.clock.mono()
                if (last_sample_mono is not None
                        and now - last_sample_mono > cfg.max_sample_gap_s):
                    raise StopTest("INCOMPLETE", "sample_gap")
                if self.capture_proc is not None and self.capture_proc.poll() is not None:
                    raise StopTest("INCOMPLETE", "capture_exited")
                new_size = self.serial_tail.size()
                if new_size != serial_size:
                    serial_size = new_size
                    serial_last_change = now
                if (phase == "SOAK"
                        and now - serial_last_change > cfg.serial_stall_s):
                    raise StopTest("INCOMPLETE", "serial_stall")
                if (phase == "BASELINE"
                        and now - baseline_start_mono > cfg.baseline_max_s):
                    raise StopTest("BLOCKED", "baseline_timeout")

                for ev in self.serial_tail.poll():
                    ev["ts_mono"] = now
                    ev["ts_wall"] = self.clock.wall()
                    events.append(ev)
                    if ev["kind"] == "reset":
                        if phase == "BASELINE":
                            baseline_start_mono = now
                            last_uptime = last_reset_reason = None
                            events.append({"ts_mono": now,
                                           "ts_wall": self.clock.wall(),
                                           "kind": "baseline_restart"})
                        else:
                            raise StopTest("FAIL", "reset_in_window")
                    elif ev["kind"] == "mqtt_disconnect":
                        serial_disconnects += 1
                        if mqtt_down_mono is None:
                            mqtt_down_mono = now
                            mqtt_confirmed += 1
                            events.append({"ts_mono": now,
                                           "ts_wall": self.clock.wall(),
                                           "kind": "mqtt_confirmed_down"})
                    elif ev["kind"] == "mqtt_connect":
                        serial_connects += 1
                        if mqtt_down_mono is not None:
                            duration = now - mqtt_down_mono
                            events.append({"ts_mono": now,
                                           "ts_wall": self.clock.wall(),
                                           "kind": "mqtt_recovered",
                                           "duration_s": duration})
                            if duration > cfg.mqtt_recovery_s:
                                raise StopTest(
                                    "BLOCKED" if phase == "BASELINE" else "FAIL",
                                    "mqtt_recovery_timeout")
                            mqtt_down_mono = None
                    elif ev["kind"] == "mqtt_restart":
                        mqtt_suspected += 1
                        events.append({"ts_mono": now,
                                       "ts_wall": self.clock.wall(),
                                       "kind": "mqtt_restart_suspected"})

                try:
                    sample = dict(self.session_fn(now))
                    failed_consec = 0
                    if last_failure_mono is not None:
                        recovery = now - last_failure_mono
                        ble_recovery_max = max(ble_recovery_max, recovery)
                        events.append({"ts_mono": now,
                                       "ts_wall": self.clock.wall(),
                                       "kind": "ble_recovered",
                                       "stage": last_failure_stage,
                                       "duration_s": recovery})
                        if recovery > cfg.ble_recovery_s:
                            raise StopTest(
                                "BLOCKED" if phase == "BASELINE" else "FAIL",
                                "ble_recovery_timeout")
                        last_failure_mono = last_failure_stage = None
                except StopTest:
                    raise
                except SessionError as exc:
                    failed_total += 1
                    failed_consec += 1
                    failure_stages.append(exc.stage)
                    last_failure_mono = now
                    last_failure_stage = exc.stage
                    samples.append({"ts_mono": now, "ts_wall": self.clock.wall(),
                                    "error": str(exc), "stage": exc.stage})
                    last_sample_mono = now
                    events.append({"ts_mono": now, "ts_wall": self.clock.wall(),
                                   "kind": "session_failure",
                                   "stage": exc.stage, "error": str(exc)})
                    if (failed_total >= cfg.max_failed_sessions
                            or failed_consec >= cfg.max_consecutive_failures):
                        raise StopTest(
                            "BLOCKED" if phase == "BASELINE" else "FAIL",
                            "session_failure_limit")
                    self.clock.sleep(cfg.interval_s)
                    continue
                except Exception as exc:  # noqa: BLE001
                    raise StopTest("INCOMPLETE", f"session_exception:{type(exc).__name__}")

                sample["ts_mono"] = now
                sample["ts_wall"] = self.clock.wall()
                samples.append(sample)
                last_sample_mono = now

                bad = []
                if sample.get("device_id") != cfg.expected_device_id:
                    bad.append("device_id")
                if sample.get("firmware") != cfg.expected_firmware:
                    bad.append("firmware")
                if sample.get("build_sha") != cfg.expected_build_sha:
                    bad.append("build_sha")
                if sample.get("partition_label") != cfg.expected_partition:
                    bad.append("partition")
                if sample.get("ota_state") != cfg.expected_ota_state:
                    bad.append("ota_state")
                if bad:
                    raise StopTest(
                        "BLOCKED" if phase == "BASELINE" else "FAIL",
                        "identity:" + ",".join(bad))

                reset_by_state = False
                uptime = sample.get("uptime_ms")
                reset_reason = sample.get("reset_reason")
                if (uptime is not None and last_uptime is not None
                        and uptime < last_uptime):
                    reset_by_state = True
                if (reset_reason is not None and last_reset_reason is not None
                        and reset_reason != last_reset_reason):
                    reset_by_state = True
                if reset_by_state:
                    if phase == "BASELINE":
                        baseline_start_mono = now
                        last_uptime = uptime
                        last_reset_reason = reset_reason
                        events.append({"ts_mono": now,
                                       "ts_wall": self.clock.wall(),
                                       "kind": "baseline_restart",
                                       "source": "uptime_or_reset_reason"})
                        self.clock.sleep(cfg.interval_s)
                        continue
                    raise StopTest("FAIL", "reset_in_window")
                if uptime is not None:
                    last_uptime = uptime
                if reset_reason is not None:
                    last_reset_reason = reset_reason

                free_heap = sample.get("free_heap")
                largest = sample.get("largest")
                mqtt_ok = sample.get("mqtt_connected") is True
                err = sample.get("mqtt_last_error") or ""
                if err and not mqtt_last_error:
                    mqtt_suspected += 1
                    events.append({"ts_mono": now, "ts_wall": self.clock.wall(),
                                   "kind": "mqtt_error_suspected",
                                   "last_error": err})
                mqtt_last_error = err

                if phase == "BASELINE":
                    if (free_heap is None or largest is None
                            or free_heap < cfg.free_normal_kb * 1024
                            or largest < cfg.largest_normal_kb * 1024):
                        raise StopTest("BLOCKED", "baseline_resource_below_normal")
                    if (now - baseline_start_mono >= cfg.baseline_s
                            and mqtt_ok and mqtt_down_mono is None):
                        phase = "SOAK"
                        window_start_mono = now
                        window_start_wall = sample["ts_wall"]
                        window_end_mono = window_start_mono + cfg.soak_s
                        window_end_wall = window_start_wall + cfg.soak_s
                        events.append({"ts_mono": now, "ts_wall": sample["ts_wall"],
                                       "kind": "window_start",
                                       "window_start_wall": window_start_wall})
                else:
                    if (free_heap is None or largest is None
                            or free_heap < cfg.free_stop_kb * 1024
                            or largest < cfg.largest_stop_kb * 1024):
                        raise StopTest("FAIL", "resource_stop")
                    below_normal = (free_heap < cfg.free_normal_kb * 1024
                                    or largest < cfg.largest_normal_kb * 1024)
                    if below_normal and not warning_active:
                        warning_active = True
                        resource_warnings += 1
                        events.append({"ts_mono": now, "ts_wall": self.clock.wall(),
                                       "kind": "resource_warning",
                                       "free_heap": free_heap,
                                       "largest": largest})
                    elif not below_normal:
                        warning_active = False

                    if mqtt_ok:
                        if mqtt_down_mono is not None:
                            duration = now - mqtt_down_mono
                            events.append({"ts_mono": now,
                                           "ts_wall": self.clock.wall(),
                                           "kind": "mqtt_recovered",
                                           "duration_s": duration})
                            if duration > cfg.mqtt_recovery_s:
                                raise StopTest("FAIL", "mqtt_recovery_timeout")
                            mqtt_down_mono = None
                    else:
                        if mqtt_down_mono is None:
                            mqtt_down_mono = now
                            mqtt_confirmed += 1
                            events.append({"ts_mono": now,
                                           "ts_wall": self.clock.wall(),
                                           "kind": "mqtt_confirmed_down"})
                            if mqtt_confirmed > cfg.mqtt_max_disconnects:
                                raise StopTest("FAIL", "mqtt_disconnect_count")
                        elif now - mqtt_down_mono > cfg.mqtt_recovery_s:
                            raise StopTest("FAIL", "mqtt_recovery_timeout")

                    if now >= window_end_mono:
                        if mqtt_down_mono is not None:
                            raise StopTest("FAIL", "mqtt_down_at_end")
                        break
                self.clock.sleep(cfg.interval_s)
            else:
                raise StopTest("INCOMPLETE", "iteration_limit")
        except StopTest as exc:
            verdict, reason = exc.verdict, exc.reason
        except KeyboardInterrupt:
            verdict, reason = "INCOMPLETE", "interrupted"

        if window_start_mono is not None and last_sample_mono is not None:
            window_samples = [s for s in samples
                              if s.get("ts_mono") is not None
                              and s["ts_mono"] >= window_start_mono]
            expected_intervals = int((self.clock.mono() - window_start_mono)
                                     // cfg.interval_s)
            mqtt_unknown = max(0, expected_intervals - len(window_samples))
        telemetry = {"status": "NOT_MEASURABLE"}
        if window_start_wall is not None and self.telemetry_fn is not None:
            telemetry = self.telemetry_fn(window_start_wall, window_end_wall)
        if verdict is None:
            tstat = telemetry.get("status")
            if tstat == "FAIL":
                verdict, reason = "FAIL", "telemetry_fail"
            elif (tstat == "PASS"
                  and telemetry.get("device_side_gap") != "NOT_MEASURABLE"
                  and telemetry.get("e2e_gap") != "NOT_MEASURABLE"):
                verdict, reason = "PASS", "window_complete"
            else:
                verdict, reason = "PASS_WITH_GAPS", "telemetry_not_measurable"

        summary = {
            "verdict": verdict,
            "reason": reason,
            "phase_reached": phase,
            "start_mono": start_mono,
            "end_mono": self.clock.mono(),
            "start_wall": start_wall,
            "end_wall": self.clock.wall(),
            "window_start_mono": window_start_mono,
            "window_end_mono": window_end_mono,
            "window_start_wall": window_start_wall,
            "window_end_wall": window_end_wall,
            "samples": len(samples),
            "failed_sessions": failed_total,
            "ble_failure_stages": failure_stages,
            "ble_recovery_max_s": ble_recovery_max,
            "baseline_restarts": sum(1 for e in events
                                     if e.get("kind") == "baseline_restart"),
            "mqtt_confirmed_disconnects": mqtt_confirmed,
            "mqtt_suspected": mqtt_suspected,
            "mqtt_unknown_intervals": mqtt_unknown,
            "serial_mqtt_disconnects": serial_disconnects,
            "serial_mqtt_connects": serial_connects,
            "resource_warnings": resource_warnings,
            "telemetry": telemetry,
            "config": asdict(cfg),
        }
        try:
            self._write_evidence(samples, events, summary)
        except OSError as exc:
            summary["evidence_error"] = str(exc)
            if summary["verdict"] != "FAIL":
                summary["verdict"] = "INCOMPLETE"
                summary["reason"] = "evidence_write_failed"
        return summary

    def _write_evidence(self, samples, events, summary):
        (self.out_dir / "samples.jsonl").write_text(
            "".join(json.dumps(s, ensure_ascii=False) + "\n" for s in samples),
            encoding="utf-8")
        (self.out_dir / "events.jsonl").write_text(
            "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events),
            encoding="utf-8")
        (self.out_dir / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--params", default=str(Path(__file__).with_name("params.json")))
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--serial-log")
    ap.add_argument("--serial-port")
    ap.add_argument("--tb-jsonl")
    ap.add_argument("--tb-coverage")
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
                cfg.telemetry_max_gap_periods,
                coverage_path=ns.tb_coverage)

    backend = P0BleBackend(ns.repo_root, ns.addr)
    runner = Runner(cfg, backend, SerialTail(serial_log), RealClock(), out,
                    telemetry_fn, capture)
    signal.signal(signal.SIGTERM, lambda *_: runner.request_stop("sigterm"))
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
