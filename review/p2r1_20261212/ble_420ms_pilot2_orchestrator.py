"""Pilot-2 orchestrator with injectable transports (v1.2 execution rules).

Pure Host module: imports only stdlib + policy.  The real serial/BLE/load
wiring lives in ble_420ms_pilot2_runtime.py; this module must stay importable
without pyserial/bleak so integration tests never open the serial device or
the Bluetooth adapter.

Frozen rules implemented here:
  - two complete load windows gate the 600 commands;
  - every later complete window must pass 95-105pps;
  - a final fence waits for the in-flight window before the last check;
  - partial final windows are evidence only;
  - load/serial faults are classified INVALID, not EVIDENCE_INCOMPLETE;
  - primary/evidence/cleanup outcomes are independent;
  - generation and policy are bound to the current serial session;
  - command timeout/disconnect/other are distinct and never retried.
"""
import hashlib
import time

from ble_420ms_pilot2_policy import (
    classify_disconnect,
    missing_manifest_fields,
    nearest_rank,
    p99_limit_ms,
    wifi_status,
    window_ok,
)


class CommandError(Exception):
    pass


class CommandTimeout(CommandError):
    pass


class CommandDisconnected(CommandError):
    pass


class _Stop(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status
        self.reason = reason


class PilotConfig:
    expected_device_id = "IotHub-65D8"
    expected_build = "dabde5c16"
    commands = 600
    interval_s = 1.0
    gate_windows = 2
    gate_timeout_s = 20.0
    baseline_timeout_s = 120.0
    baseline_interval_s = 3.0
    final_fence_timeout_s = 11.0
    disconnect_timeout_s = 3.0


def policy_ok(policy):
    return (
        isinstance(policy, dict) and
        policy.get("status") == "preference_unmet" and
        policy.get("legal") == 1 and
        policy.get("preference_met") == 0 and
        policy.get("itvl_ms") == 45 and
        policy.get("latency") == 0 and
        policy.get("sup_ms") == 420
    )


def cleanup_processes(procs, timeout=3.0):
    """Terminate and reap all child processes; return an error string or ''."""
    for p in procs:
        if p.poll() is None:
            try:
                p.terminate()
            except Exception:  # noqa: BLE001
                pass
    deadline = time.monotonic() + timeout
    for p in procs:
        while p.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        if p.poll() is None:
            try:
                p.kill()
            except Exception:  # noqa: BLE001
                pass
            try:
                p.wait(timeout=1)
            except Exception:  # noqa: BLE001
                return "process_cleanup_failed"
    return ""


class Pilot2Orchestrator:
    def __init__(self, serial_io, ble, load, wifi, clock, config=None):
        self.serial = serial_io
        self.ble = ble
        self.load = load
        self.wifi = wifi
        self.clock = clock
        self.cfg = config or PilotConfig()
        self._target_ip = None

    # ------------------------------------------------------------------ run
    def run(self):
        result = self._base_result()
        result["commands_target"] = self.cfg.commands
        try:
            self._primary(result)
        except _Stop as stop:
            result["primary_status"] = stop.status
            result["primary_reason"] = stop.reason
        except Exception as exc:  # noqa: BLE001
            result["primary_status"] = "ABNORMAL"
            result["primary_reason"] = f"EXCEPTION_{type(exc).__name__}"
        finally:
            try:
                self._cleanup(result)
            except Exception as exc:  # noqa: BLE001
                result["cleanup_status"] = "FAIL"
                result["cleanup_errors"].append(
                    f"cleanup:{type(exc).__name__}")
            try:
                self._finalize(result)
            except Exception as exc:  # noqa: BLE001
                result["cleanup_status"] = "FAIL"
                result["cleanup_errors"].append(
                    f"finalize:{type(exc).__name__}")
        result["final_status"] = self._final_status(result)
        result["verdict"] = result["final_status"]
        result["reason"] = result["primary_reason"]
        return result

    # -------------------------------------------------------------- primary
    def _primary(self, result):
        try:
            self.serial.open()
        except Exception as exc:  # noqa: BLE001
            raise _Stop("EVIDENCE_INCOMPLETE",
                        f"SERIAL_OPEN_FAILED_{type(exc).__name__}")
        result["evidence"]["serial_open"] = True

        try:
            self.ble.connect()
        except Exception as exc:  # noqa: BLE001
            raise _Stop("ABNORMAL",
                        f"BLE_CONNECT_FAILED_{type(exc).__name__}")

        try:
            info = self.ble.device_info()
        except Exception as exc:  # noqa: BLE001
            raise _Stop("ABNORMAL",
                        f"DEVICE_INFO_FAILED_{type(exc).__name__}")
        if not isinstance(info, dict):
            raise _Stop("EVIDENCE_INCOMPLETE", "DEVICE_INFO_MISSING")
        result["device_info"] = info
        result["build_sha"] = info.get("build_sha")
        result["device_id"] = info.get("device_id")
        result["evidence"]["device_info"] = True
        if (info.get("build_sha") != self.cfg.expected_build or
                info.get("device_id") != self.cfg.expected_device_id):
            raise _Stop("INVALID", "IDENTITY_MISMATCH")

        generation = self.ble.session_generation()
        result["generation"] = generation
        if generation is None:
            raise _Stop("EVIDENCE_INCOMPLETE", "GENERATION_MISSING")

        policy = self.ble.policy()
        if not isinstance(policy, dict):
            raise _Stop("EVIDENCE_INCOMPLETE", "POLICY_LOG_MISSING")
        result["policy"] = policy
        result["evidence"]["policy"] = True
        if policy.get("gen") != generation:
            raise _Stop("EVIDENCE_INCOMPLETE", "POLICY_GEN_MISMATCH")
        if not policy_ok(policy):
            raise _Stop("INVALID", "POLICY_NOT_COMPARABLE")

        baseline = self._wait_baseline()
        result["baseline"] = self._public_baseline(baseline)
        result["wifi_status"] = wifi_status(baseline)
        result["evidence"]["baseline"] = True
        self._target_ip = baseline.get("sta_ip")

        try:
            self.serial.arm()
        except Exception as exc:  # noqa: BLE001
            raise _Stop("EVIDENCE_INCOMPLETE",
                        f"SERIAL_ARM_FAILED_{type(exc).__name__}")

        self._run_load(result)
        self._run_commands(result)
        self._final_load_check(result)
        self._operator_end(result)
        self._post_check(result)

        result["primary_status"] = "PASS"
        result["primary_reason"] = "pilot_valid"

    # ------------------------------------------------------------- baseline
    def _wait_baseline(self):
        deadline = self.clock.monotonic() + self.cfg.baseline_timeout_s
        last_state = "UNKNOWN"
        while True:
            try:
                snap = self.wifi.read()
            except Exception as exc:  # noqa: BLE001
                raise _Stop("EVIDENCE_INCOMPLETE",
                            f"WIFI_STATUS_FAILED_{type(exc).__name__}")
            if not isinstance(snap, dict):
                raise _Stop("EVIDENCE_INCOMPLETE", "WIFI_STATUS_MISSING")

            state = wifi_status(snap)
            if state == "OK" and not snap.get("sta_ip"):
                state = "UNKNOWN"
            if state == "OK":
                return snap
            last_state = state

            if self.clock.monotonic() >= deadline:
                if last_state == "UNKNOWN":
                    raise _Stop("EVIDENCE_INCOMPLETE",
                                "WIFI_BASELINE_UNKNOWN")
                raise _Stop("INVALID", "WIFI_BASELINE_INVALID")
            self.clock.sleep(self.cfg.baseline_interval_s)

    def _public_baseline(self, snap):
        ssid = snap.get("connected_ssid")
        return {
            "sta_connected": bool(snap.get("sta_connected")),
            "sta_has_ip": bool(snap.get("sta_has_ip")),
            "internet_verified": bool(snap.get("internet_verified")),
            "mqtt_connected": bool(snap.get("mqtt_connected")),
            "sta_ip_present": bool(snap.get("sta_ip")),
            "ap_ssid_sha256": (hashlib.sha256(ssid.encode("utf-8")).hexdigest()
                               if isinstance(ssid, str) and ssid else ""),
        }

    # ----------------------------------------------------------------- load
    def _run_load(self, result):
        try:
            self.load.start(self._target_ip)
        except Exception as exc:  # noqa: BLE001
            raise _Stop("ABNORMAL",
                        f"LOAD_START_FAILED_{type(exc).__name__}")

        gate = []
        for _ in range(self.cfg.gate_windows):
            try:
                w = self.load.wait_next_window(self.cfg.gate_timeout_s)
            except Exception as exc:  # noqa: BLE001
                raise _Stop("ABNORMAL",
                            f"LOAD_WINDOW_ERROR_{type(exc).__name__}")
            if w is None:
                raise _Stop("EVIDENCE_INCOMPLETE", "LOAD_WINDOW_MISSING")
            if w.get("partial"):
                raise _Stop("EVIDENCE_INCOMPLETE",
                            "LOAD_WINDOW_PARTIAL_GATE")
            if not self._window_ok(w):
                raise _Stop("INVALID", "INVALID_LOAD_DEVIATION")
            gate.append(w)
        result["load_windows"] = gate

    def _run_commands(self, result):
        for i in range(self.cfg.commands):
            serial_fault = self.serial.poll_fault()
            if serial_fault:
                self._raise_serial_fault(serial_fault)
            load_fault = self.load.poll_fault()
            if load_fault:
                raise _Stop("INVALID", "INVALID_LOAD_DEVIATION")

            try:
                resp = self.ble.send_device_info(i)
            except CommandTimeout:
                result["timeouts"] += 1
                raise _Stop("INVALID", "COMMAND_TIMEOUT")
            except CommandDisconnected:
                ev = self.serial.last_disconnect()
                self._record_disconnect(result, ev)
                gen = self.ble.session_generation()
                cls = classify_disconnect(
                    False,
                    bool(ev and gen is not None and ev.get("gen") == gen),
                    ev is not None,
                    ev.get("reason") if ev else None)
                result["disconnect_classification"] = cls
                if cls == "EVIDENCE_INCOMPLETE":
                    raise _Stop("EVIDENCE_INCOMPLETE",
                                "DISCONNECT_EVENT_MISSING")
                raise _Stop("ABNORMAL", "NATURAL_DISCONNECT")
            except CommandError:
                result["unexpected_errors"] += 1
                raise _Stop("ABNORMAL", "COMMAND_ERROR")
            except Exception as exc:  # noqa: BLE001
                result["unexpected_errors"] += 1
                raise _Stop("ABNORMAL",
                            f"COMMAND_EXCEPTION_{type(exc).__name__}")

            if not (isinstance(resp, dict) and resp.get("ok") is True):
                result["unexpected_errors"] += 1
                raise _Stop("ABNORMAL", "COMMAND_ERROR")
            request_id = resp.get("request_id")
            latency = resp.get("latency_ms")
            tx_mono = resp.get("tx_mono")
            rx_mono = resp.get("rx_mono")
            if (not isinstance(request_id, str) or not request_id or
                    not isinstance(latency, (int, float)) or
                    not isinstance(tx_mono, (int, float)) or
                    not isinstance(rx_mono, (int, float))):
                result["unexpected_errors"] += 1
                raise _Stop("ABNORMAL", "LATENCY_SAMPLE_INVALID")

            result["commands_completed"] += 1
            result["commands_success"] += 1
            result["latency_samples"].append({
                "seq": i + 1,
                "request_id": request_id,
                "tx_mono": float(tx_mono),
                "rx_mono": float(rx_mono),
                "latency_ms": float(latency),
            })
            self.clock.sleep(self.cfg.interval_s)

    def _final_load_check(self, result):
        try:
            final_window = self.load.fence_window(
                self.cfg.final_fence_timeout_s)
        except Exception as exc:  # noqa: BLE001
            raise _Stop("ABNORMAL",
                        f"LOAD_FENCE_ERROR_{type(exc).__name__}")
        if final_window is None:
            raise _Stop("EVIDENCE_INCOMPLETE", "LOAD_FENCE_MISSING")
        if self.load.poll_fault():
            raise _Stop("INVALID", "INVALID_LOAD_DEVIATION")
        serial_fault = self.serial.poll_fault()
        if serial_fault:
            self._raise_serial_fault(serial_fault)

    # --------------------------------------------------------------- finish
    def _operator_end(self, result):
        self.serial.expect_operator_end()
        try:
            self.ble.disconnect()
        except Exception as exc:  # noqa: BLE001
            raise _Stop("ABNORMAL",
                        f"OPERATOR_DISCONNECT_FAILED_{type(exc).__name__}")
        ev = self.serial.wait_disconnect(self.cfg.disconnect_timeout_s)
        self._record_disconnect(result, ev)
        gen = self.ble.session_generation()
        cls = classify_disconnect(
            True,
            bool(ev and gen is not None and ev.get("gen") == gen),
            ev is not None,
            ev.get("reason") if ev else None)
        result["disconnect_classification"] = cls
        if cls == "EVIDENCE_INCOMPLETE":
            raise _Stop("EVIDENCE_INCOMPLETE", "DISCONNECT_EVENT_MISSING")
        if cls != "NORMAL_OPERATOR_END":
            raise _Stop("ABNORMAL", "DISCONNECT_ABNORMAL")

    def _post_check(self, result):
        try:
            evd = self.serial.evidence()
        except Exception as exc:  # noqa: BLE001
            raise _Stop("EVIDENCE_INCOMPLETE",
                        f"SERIAL_EVIDENCE_FAILED_{type(exc).__name__}")
        if not isinstance(evd, dict):
            raise _Stop("EVIDENCE_INCOMPLETE", "SERIAL_EVIDENCE_MISSING")
        result["serial_evidence"] = evd
        result["update_requested"] = int(evd.get("update_requested", 0) or 0)
        result["conn_update_count"] = int(evd.get("conn_update_count", 0) or 0)
        result["ll_timeout_count"] = int(evd.get("ll_timeout_count", 0) or 0)

        if result["update_requested"] > 0:
            raise _Stop("INVALID", "UPDATE_REQUESTED")
        if result["conn_update_count"] > 0:
            raise _Stop("INVALID", "CONN_UPDATE_EVENT")
        if result["ll_timeout_count"] > 0:
            raise _Stop("ABNORMAL", "LL_TIMEOUT")
        if int(evd.get("session_count", 1) or 1) > 1:
            raise _Stop("ABNORMAL", "SECOND_SESSION")
        if evd.get("wifi_events"):
            raise _Stop("INVALID", "WIFI_EVENT")

    def _raise_serial_fault(self, fault):
        kind = fault.get("kind") if isinstance(fault, dict) else None
        if kind in ("update_requested", "conn_update"):
            raise _Stop("INVALID", f"SERIAL_FAULT_{str(kind).upper()}")
        if kind == "second_session":
            raise _Stop("ABNORMAL", "SECOND_SESSION")
        if kind == "ll_timeout":
            raise _Stop("ABNORMAL", "LL_TIMEOUT")
        if kind == "reset":
            raise _Stop("ABNORMAL", "DEVICE_RESET")
        if kind == "wifi_event":
            raise _Stop("INVALID", "WIFI_EVENT")
        raise _Stop("ABNORMAL", "SERIAL_FAULT")

    def _record_disconnect(self, result, ev):
        if not ev:
            return
        result["evidence"]["disconnect_event"] = True
        reason = ev.get("reason")
        result["disconnect_reason"] = (
            f"0x{reason:x}" if isinstance(reason, int) else reason)

    # --------------------------------------------------------------- cleanup
    def _cleanup(self, result):
        errors = []
        if self.load is not None:
            errors += self._call_cleanup("load", self.load.stop_and_join)
        if self.ble is not None:
            errors += self._call_cleanup("ble", self.ble.close)
        if self.serial is not None:
            errors += self._call_cleanup("serial_disarm", self.serial.disarm)
            errors += self._call_cleanup("serial", self.serial.close)
        result["cleanup_status"] = "FAIL" if errors else "PASS"
        result["cleanup_errors"] = errors

    @staticmethod
    def _call_cleanup(name, fn):
        try:
            err = fn()
        except Exception as exc:  # noqa: BLE001
            return [f"{name}:{type(exc).__name__}"]
        if err:
            return [f"{name}:{err}"]
        return []

    # -------------------------------------------------------------- finalize
    def _finalize(self, result):
        try:
            windows = self.load.snapshot_windows()
        except Exception:  # noqa: BLE001
            windows = []
        if not windows:
            windows = result.get("load_windows", [])
        for w in windows:
            if "pps" not in w and w.get("elapsed_s"):
                w["pps"] = round(w["sent"] / w["elapsed_s"], 2)
        result["load_windows"] = windows

        complete = [w for w in windows if not w.get("partial")]
        pps_values = [w["pps"] for w in complete if "pps" in w]
        result["load_min_pps"] = min(pps_values) if pps_values else None
        result["load_max_pps"] = max(pps_values) if pps_values else None
        result["load_ok"] = bool(complete) and all(
            self._window_ok(w) for w in complete)
        result["partial_windows"] = len(windows) - len(complete)

        samples = result["latency_samples"]
        values = sorted(s["latency_ms"] for s in samples)
        if values:
            result["p50_ms"] = nearest_rank(values, 0.50)
            result["p95_ms"] = nearest_rank(values, 0.95)
            result["p99_ms"] = nearest_rank(values, 0.99)
            result["p99_limit_ms"] = p99_limit_ms(result["p99_ms"])

        if not result["serial_evidence"]:
            try:
                evd = self.serial.evidence()
                if isinstance(evd, dict):
                    result["serial_evidence"] = evd
                    result["update_requested"] = int(
                        evd.get("update_requested", 0) or 0)
                    result["conn_update_count"] = int(
                        evd.get("conn_update_count", 0) or 0)
                    result["ll_timeout_count"] = int(
                        evd.get("ll_timeout_count", 0) or 0)
            except Exception:  # noqa: BLE001
                pass

        result["evidence"]["load"] = bool(windows)
        required = ["serial_open", "device_info", "policy", "baseline",
                    "load"]
        if result["disconnect_classification"] not in ("",
                                                       "NOT_APPLICABLE"):
            required.append("disconnect_event")
        result["evidence_complete"] = all(
            result["evidence"].get(k) for k in required)

    def _final_status(self, result):
        if (result["primary_status"] == "PASS" and
                result["evidence_complete"] and
                result["cleanup_status"] == "PASS"):
            return "PASS"
        return "FAIL"

    @staticmethod
    def _window_ok(w):
        if w.get("partial"):
            return False
        if "sent" not in w or "elapsed_s" not in w:
            return False
        return bool(w.get("ok", True)) and window_ok(w["sent"], w["elapsed_s"])

    @staticmethod
    def _base_result():
        return {
            "verdict": "FAIL",
            "final_status": "FAIL",
            "primary_status": "",
            "primary_reason": "",
            "evidence_complete": False,
            "cleanup_status": "",
            "cleanup_errors": [],
            "commands_target": 600,
            "commands_completed": 0,
            "commands_success": 0,
            "timeouts": 0,
            "unexpected_errors": 0,
            "update_requested": 0,
            "conn_update_count": 0,
            "ll_timeout_count": 0,
            "disconnect_classification": "NOT_APPLICABLE",
            "disconnect_reason": None,
            "generation": None,
            "device_id": None,
            "build_sha": None,
            "policy": None,
            "baseline": None,
            "wifi_status": "UNKNOWN",
            "load_windows": [],
            "load_min_pps": None,
            "load_max_pps": None,
            "load_ok": False,
            "partial_windows": 0,
            "latency_samples": [],
            "p50_ms": None,
            "p95_ms": None,
            "p99_ms": None,
            "p99_limit_ms": None,
            "serial_evidence": {},
            "evidence": {
                "serial_open": False,
                "device_info": False,
                "policy": False,
                "baseline": False,
                "load": False,
                "disconnect_event": False,
            },
        }


def manifest_missing(manifest):
    return missing_manifest_fields(manifest)
