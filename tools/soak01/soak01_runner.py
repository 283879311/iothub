#!/usr/bin/env python3
"""SOAK-01 runner (outside repository), Rev.3.

- monotonic clock only for local durations; Unix wall time for evidence windows
- serial capture started once; runner tails the log and never opens the port
- baseline restart on reset/uptime/reset_reason change
- 6-hour window with immediate stop on reset, capture loss, resource stop,
  BLE failure threshold, MQTT recovery timeout, or evidence gap
"""
from __future__ import annotations
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from soak01_io import SerialTail, SessionError, StopTest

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
    ble_retry_interval_s: float = 3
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


def count_unknown(window_start_mono, end_mono, interval_s, valid_count):
    expected = int((end_mono - window_start_mono) // interval_s)
    return max(0, expected - valid_count)


def window_stats(samples, window_start_mono, end_mono, interval_s):
    window = [s for s in samples
              if s.get("ts_mono") is not None
              and window_start_mono <= s["ts_mono"] <= end_mono]
    valid = [s for s in window if "error" not in s]
    failed = [s for s in window if "error" in s]
    return {
        "valid_samples": len(valid),
        "failed_samples": len(failed),
        "unknown_intervals": count_unknown(
            window_start_mono, end_mono, interval_s, len(valid)),
    }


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
        window_start_wall = None
        window_end_wall_planned = None
        window_end_wall_actual = None
        window_end_mono_actual = None
        window_complete = False
        last_uptime = last_reset_reason = None
        last_sample_mono = None
        failed_total = failed_consec = 0
        failure_stages = []
        failure_stage_ms = []
        ble_last_failure_stage = None
        last_free_heap = last_largest = None
        ble_recovery_max = 0.0
        mqtt_down_mono = None
        mqtt_down_start_wall = None
        mqtt_intervals = []
        mqtt_last_error = ""
        mqtt_confirmed = mqtt_suspected = mqtt_unknown = 0
        serial_disconnects = serial_connects = 0
        resource_warnings = 0
        warning_active = False
        window_failed_samples = 0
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
                            mqtt_down_start_wall = self.clock.wall()
                            mqtt_confirmed += 1
                            events.append({"ts_mono": now,
                                           "ts_wall": mqtt_down_start_wall,
                                           "kind": "mqtt_confirmed_down"})
                            if mqtt_confirmed > cfg.mqtt_max_disconnects:
                                raise StopTest(
                                    "BLOCKED" if phase == "BASELINE" else "FAIL",
                                    "mqtt_disconnect_count")
                    elif ev["kind"] == "mqtt_connect":
                        serial_connects += 1
                        if mqtt_down_mono is not None:
                            duration = now - mqtt_down_mono
                            end_wall = self.clock.wall()
                            interval = {
                                "start_mono": mqtt_down_mono,
                                "start_wall": mqtt_down_start_wall,
                                "end_mono": now,
                                "end_wall": end_wall,
                                "duration_s": duration,
                                "recovered": True,
                            }
                            mqtt_intervals.append(interval)
                            events.append({"ts_mono": now,
                                           "ts_wall": end_wall,
                                           "kind": "mqtt_recovered",
                                           "duration_s": duration})
                            if duration > cfg.mqtt_recovery_s:
                                raise StopTest(
                                    "BLOCKED" if phase == "BASELINE" else "FAIL",
                                    "mqtt_recovery_timeout")
                            mqtt_down_mono = None
                            mqtt_down_start_wall = None
                    elif ev["kind"] == "mqtt_restart":
                        mqtt_suspected += 1
                        events.append({"ts_mono": now,
                                       "ts_wall": self.clock.wall(),
                                       "kind": "mqtt_restart_suspected"})

                try:
                    sample = dict(self.session_fn(now, None))
                    failed_consec = 0
                except StopTest:
                    raise
                except SessionError as exc:
                    failure_detected = self.clock.mono()
                    failed_total += 1
                    failed_consec += 1
                    failure_stages.append(exc.stage)
                    failure_stage_ms.append(exc.stage_ms)
                    ble_last_failure_stage = exc.stage
                    samples.append({"ts_mono": now, "ts_wall": self.clock.wall(),
                                    "error": str(exc), "stage": exc.stage,
                                    "stage_ms": exc.stage_ms})
                    last_sample_mono = now
                    events.append({"ts_mono": now, "ts_wall": self.clock.wall(),
                                   "kind": "session_failure",
                                   "stage": exc.stage, "error": str(exc),
                                   "stage_ms": exc.stage_ms})
                    if (failed_total >= cfg.max_failed_sessions
                            or failed_consec >= cfg.max_consecutive_failures):
                        raise StopTest(
                            "BLOCKED" if phase == "BASELINE" else "FAIL",
                            "session_failure_limit")

                    deadline = failure_detected + cfg.ble_recovery_s
                    attempts = 0
                    recovered = None
                    while self.clock.mono() < deadline:
                        if (self.capture_proc is not None
                                and self.capture_proc.poll() is not None):
                            raise StopTest("INCOMPLETE", "capture_exited")
                        if (phase == "SOAK"
                                and self.clock.mono() - serial_last_change
                                > cfg.serial_stall_s):
                            raise StopTest("INCOMPLETE", "serial_stall")
                        if (phase == "SOAK" and last_free_heap is not None
                                and last_largest is not None
                                and (last_free_heap < cfg.free_stop_kb * 1024
                                     or last_largest < cfg.largest_stop_kb * 1024)):
                            raise StopTest("FAIL", "resource_stop")
                        self.clock.sleep(cfg.ble_retry_interval_s)
                        if self.clock.mono() > deadline:
                            break
                        attempts += 1
                        retry_start = self.clock.mono()
                        try:
                            retry_sample = dict(self.session_fn(retry_start,
                                                                deadline))
                            retry_end = self.clock.mono()
                            recovery = retry_end - failure_detected
                            if recovery > cfg.ble_recovery_s:
                                raise StopTest(
                                    "BLOCKED" if phase == "BASELINE" else "FAIL",
                                    "ble_recovery_timeout")
                            recovered = (retry_sample, recovery, attempts)
                            events.append({"ts_mono": retry_start,
                                           "ts_wall": self.clock.wall(),
                                           "kind": "ble_retry_ok",
                                           "stage": "read",
                                           "attempt": attempts,
                                           "start_mono": retry_start,
                                           "end_mono": retry_end,
                                           "duration_s": recovery,
                                           "stage_ms": retry_sample.get("stage_ms")})
                            break
                        except StopTest:
                            raise
                        except SessionError as rexc:
                            retry_end = self.clock.mono()
                            ble_last_failure_stage = rexc.stage
                            events.append({"ts_mono": retry_start,
                                           "ts_wall": self.clock.wall(),
                                           "kind": "ble_retry_failed",
                                           "attempt": attempts,
                                           "start_mono": retry_start,
                                           "end_mono": retry_end,
                                           "duration_s": retry_end - retry_start,
                                           "stage": rexc.stage,
                                           "stage_ms": rexc.stage_ms,
                                           "error": str(rexc)})
                        except Exception as exc:  # noqa: BLE001
                            raise StopTest(
                                "INCOMPLETE",
                                f"session_exception:{type(exc).__name__}")
                    if recovered is None:
                        raise StopTest(
                            "BLOCKED" if phase == "BASELINE" else "FAIL",
                            "ble_recovery_timeout")
                    sample, recovery, attempts = recovered
                    ble_recovery_max = max(ble_recovery_max, recovery)
                    failed_consec = 0
                    now = self.clock.mono()
                    sample["recovery_s"] = recovery
                    sample["retry_attempts"] = attempts
                    events.append({"ts_mono": now, "ts_wall": self.clock.wall(),
                                   "kind": "ble_recovered",
                                   "stage": exc.stage,
                                   "duration_s": recovery,
                                   "attempts": attempts})
                except StopTest:
                    raise
                except Exception as exc:  # noqa: BLE001
                    raise StopTest(
                        "INCOMPLETE",
                        f"session_exception:{type(exc).__name__}")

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
                last_free_heap = free_heap
                last_largest = largest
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
                        window_end_wall_planned = (window_start_wall
                                                   + cfg.soak_s)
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
                            end_wall = self.clock.wall()
                            mqtt_intervals.append({
                                "start_mono": mqtt_down_mono,
                                "start_wall": mqtt_down_start_wall,
                                "end_mono": now,
                                "end_wall": end_wall,
                                "duration_s": duration,
                                "recovered": True,
                            })
                            events.append({"ts_mono": now,
                                           "ts_wall": end_wall,
                                           "kind": "mqtt_recovered",
                                           "duration_s": duration})
                            if duration > cfg.mqtt_recovery_s:
                                raise StopTest("FAIL", "mqtt_recovery_timeout")
                            mqtt_down_mono = None
                            mqtt_down_start_wall = None
                    else:
                        if mqtt_down_mono is None:
                            mqtt_down_mono = now
                            mqtt_down_start_wall = self.clock.wall()
                            mqtt_confirmed += 1
                            events.append({"ts_mono": now,
                                           "ts_wall": mqtt_down_start_wall,
                                           "kind": "mqtt_confirmed_down"})
                            if mqtt_confirmed > cfg.mqtt_max_disconnects:
                                raise StopTest("FAIL", "mqtt_disconnect_count")
                        elif now - mqtt_down_mono > cfg.mqtt_recovery_s:
                            raise StopTest("FAIL", "mqtt_recovery_timeout")

                    if now >= window_end_mono:
                        if mqtt_down_mono is not None:
                            raise StopTest("FAIL", "mqtt_down_at_end")
                        window_end_wall_actual = self.clock.wall()
                        window_end_mono_actual = self.clock.mono()
                        window_complete = True
                        break
                self.clock.sleep(cfg.interval_s)
            else:
                raise StopTest("INCOMPLETE", "iteration_limit")
        except StopTest as exc:
            verdict, reason = exc.verdict, exc.reason
        except KeyboardInterrupt:
            verdict, reason = "INCOMPLETE", "interrupted"

        if mqtt_down_mono is not None:
            end_mono = self.clock.mono()
            end_wall = self.clock.wall()
            mqtt_intervals.append({
                "start_mono": mqtt_down_mono,
                "start_wall": mqtt_down_start_wall,
                "end_mono": end_mono,
                "end_wall": end_wall,
                "duration_s": end_mono - mqtt_down_mono,
                "recovered": False,
            })
        if window_start_mono is not None and last_sample_mono is not None:
            if window_complete and window_end_mono is not None:
                stats_end = window_end_mono
            elif window_end_mono_actual is not None:
                stats_end = window_end_mono_actual
            else:
                stats_end = self.clock.mono()
            stats = window_stats(samples, window_start_mono,
                                 stats_end, cfg.interval_s)
            mqtt_unknown = stats["unknown_intervals"]
            window_failed_samples = stats["failed_samples"]
        if window_start_wall is not None and window_end_wall_actual is None:
            window_end_wall_actual = self.clock.wall()
            window_end_mono_actual = self.clock.mono()
        telemetry = {"status": "NOT_MEASURABLE"}
        if (window_start_wall is not None and window_complete
                and self.telemetry_fn is not None):
            try:
                telemetry = self.telemetry_fn(window_start_wall,
                                              window_end_wall_actual)
            except Exception as exc:  # noqa: BLE001
                telemetry = {
                    "status": "NOT_MEASURABLE",
                    "error": f"{type(exc).__name__}: {exc}",
                }
                events.append({"ts_mono": self.clock.mono(),
                               "ts_wall": self.clock.wall(),
                               "kind": "telemetry_summary_error",
                               "error": telemetry["error"]})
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
            "window_end_wall": window_end_wall_actual,
            "window_end_wall_planned": window_end_wall_planned,
            "window_end_wall_actual": window_end_wall_actual,
            "window_end_mono_actual": window_end_mono_actual,
            "window_complete": window_complete,
            "samples": len(samples),
            "failed_sessions": failed_total,
            "ble_failure_stages": failure_stages,
            "ble_failure_stage_ms": failure_stage_ms,
            "ble_last_failure_stage": ble_last_failure_stage,
            "ble_recovery_max_s": ble_recovery_max,
            "baseline_restarts": sum(1 for e in events
                                     if e.get("kind") == "baseline_restart"),
            "mqtt_confirmed_disconnects": mqtt_confirmed,
            "mqtt_intervals": mqtt_intervals,
            "mqtt_suspected": mqtt_suspected,
            "mqtt_unknown_intervals": mqtt_unknown,
            "window_failed_samples": window_failed_samples,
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
