"""Pilot runner: Fake/real runtime + frozen orchestrator + manifest evidence.

Pure host module for Phase-1.  Real runtime construction stays in
ble_420ms_pilot2_runtime.py; tests inject a fake RuntimeBundle.
"""
import json
import os
from dataclasses import dataclass

from ble_420ms_pilot2_manifest import (
    harness_sha256,
    hash_if_file,
    missing_manifest_fields,
    verify_manifest,
    write_manifest,
)
from ble_420ms_pilot2_orchestrator import (
    Pilot2Orchestrator,
    PilotConfig,
    policy_ok,
)
from ble_420ms_pilot2_policy import pilot_verdict

V1_0_SHA = "e22ba8eba048d48be5c1b0a7f85d8f58febe605f1600484a70b53e17a920e785"
V1_1_SHA = "03f5529bd42764d6e91a952634e200277e61911d85eefaa20affafc63a3ada79"


@dataclass
class PilotRunConfig:
    run_dir: str
    serial_log_path: str
    expected_device_id: str = "IotHub-65D8"
    expected_build: str = "dabde5c16"
    commands: int = 600
    interval_s: float = 1.0
    final_fence_timeout_s: float = 11.0
    host_bluez_path: str = "/etc/bluetooth/main.conf"
    design_sha256: str = V1_0_SHA
    design_v1_1_sha256: str = V1_1_SHA
    harness_files: tuple = ()
    threshold_frozen: bool = False


class PilotRunner:
    def __init__(self, runtime, config, clock=None):
        self.runtime = runtime
        self.cfg = config
        self.clock = clock

    def run(self):
        os.makedirs(self.cfg.run_dir, exist_ok=True)
        result = self._run_orchestrator()
        artifacts = self._write_evidence(result)
        manifest = self._build_manifest(result, artifacts)
        missing = missing_manifest_fields(manifest)
        hash_ok = all(manifest.get(key) for key in (
            "serial_sha256", "ping_sha256", "script_sha256",
            "host_bluez_sha256"))
        manifest_ok = not missing and hash_ok
        manifest["evidence_complete"] = bool(
            result.get("evidence_complete")) and manifest_ok
        manifest_path = os.path.join(self.cfg.run_dir, "manifest.json")
        manifest_digest = write_manifest(manifest_path, manifest)
        verified = verify_manifest(manifest_path)
        manifest_ok = manifest_ok and verified

        verdict, reason = pilot_verdict(
            load_ok=bool(result.get("load_ok")),
            wifi_state=result.get("wifi_status", "UNKNOWN"),
            commands_completed=int(result.get("commands_completed", 0)),
            commands_success=int(result.get("commands_success", 0)),
            timeouts=int(result.get("timeouts", 0)),
            unexpected_errors=int(result.get("unexpected_errors", 0)),
            policy_ok=policy_ok(result.get("policy")),
            update_requested=int(result.get("update_requested", 0)),
            conn_update_count=int(result.get("conn_update_count", 0)),
            ll_timeout_count=int(result.get("ll_timeout_count", 0)),
            disconnect_class=result.get(
                "disconnect_classification", "EVIDENCE_INCOMPLETE"),
            evidence_complete=bool(manifest["evidence_complete"]),
            manifest_ok=manifest_ok,
            p99_ms=result.get("p99_ms"),
            p99_limit=result.get("p99_limit_ms"),
        )
        orchestrator_ok = (
            result.get("final_status") == "PASS" and
            result.get("cleanup_status") == "PASS")
        if not manifest_ok:
            runner_status = "EVIDENCE_INCOMPLETE"
            if verdict == "PASS":
                verdict, reason = "FAIL", "evidence_incomplete"
        elif not orchestrator_ok:
            runner_status = "FAIL"
            if verdict == "PASS":
                verdict, reason = "FAIL", "orchestrator_final_fail"
        else:
            runner_status = verdict
        return {
            "orchestrator": result,
            "manifest_path": manifest_path,
            "manifest_sha256": manifest_digest,
            "manifest_verified": verified,
            "manifest_ok": manifest_ok,
            "missing_fields": missing,
            "runner_status": runner_status,
            "pilot_verdict": verdict,
            "pilot_reason": reason,
            "threshold_frozen": self.cfg.threshold_frozen,
            "pilot_authorized": False,
        }

    # ------------------------------------------------------------- orchestrator
    def _run_orchestrator(self):
        cfg = PilotConfig()
        cfg.expected_device_id = self.cfg.expected_device_id
        cfg.expected_build = self.cfg.expected_build
        cfg.commands = self.cfg.commands
        cfg.interval_s = self.cfg.interval_s
        cfg.final_fence_timeout_s = self.cfg.final_fence_timeout_s
        orch = Pilot2Orchestrator(
            self.runtime.serial, self.runtime.ble, self.runtime.load,
            self.runtime.wifi, self.clock, cfg)
        try:
            return orch.run()
        except Exception as exc:  # noqa: BLE001
            return self._exception_result(exc)

    @staticmethod
    def _exception_result(exc):
        return {
            "final_status": "FAIL",
            "primary_status": "ABNORMAL",
            "primary_reason": f"PILOT_RUNNER_EXCEPTION_{type(exc).__name__}",
            "evidence_complete": False,
            "cleanup_status": "FAIL",
            "cleanup_errors": [f"runner:{type(exc).__name__}"],
            "commands_target": 0,
            "commands_completed": 0,
            "commands_success": 0,
            "timeouts": 0,
            "unexpected_errors": 1,
            "load_windows": [],
            "load_min_pps": None,
            "load_max_pps": None,
            "load_ok": False,
            "policy": None,
            "update_requested": 0,
            "conn_update_count": 0,
            "ll_timeout_count": 0,
            "wifi_status": "UNKNOWN",
            "disconnect_reason": None,
            "disconnect_classification": "EVIDENCE_INCOMPLETE",
            "p99_ms": None,
            "p99_limit_ms": None,
            "device_id": None,
            "build_sha": None,
            "baseline": None,
        }

    # --------------------------------------------------------------- evidence
    def _write_evidence(self, result):
        load_path = os.path.join(self.cfg.run_dir, "ping_evidence.json")
        with open(load_path, "w", encoding="utf-8") as handle:
            json.dump(result.get("load_windows", []), handle,
                      ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        latency_path = os.path.join(self.cfg.run_dir,
                                    "latency_samples.jsonl")
        with open(latency_path, "w", encoding="utf-8") as handle:
            for sample in result.get("latency_samples", []):
                handle.write(json.dumps(sample, ensure_ascii=False,
                                        sort_keys=True) + "\n")
        return {
            "load_path": load_path,
            "ping_sha256": hash_if_file(load_path),
            "latency_path": latency_path,
            "serial_sha256": hash_if_file(self.cfg.serial_log_path),
            "host_bluez_sha256": hash_if_file(self.cfg.host_bluez_path),
            "script_sha256": harness_sha256(self.cfg.harness_files)
                            if self.cfg.harness_files else "",
        }

    def _build_manifest(self, result, artifacts):
        baseline = result.get("baseline") or {}
        return {
            "design_sha256": self.cfg.design_sha256,
            "design_v1_1_sha256": self.cfg.design_v1_1_sha256,
            "device_id": result.get("device_id") or self.cfg.expected_device_id,
            "build_sha": result.get("build_sha") or self.cfg.expected_build,
            "host_bluez_sha256": artifacts["host_bluez_sha256"],
            "ap_ssid_sha256": baseline.get("ap_ssid_sha256", ""),
            "load_windows": result.get("load_windows", []),
            "load_min_pps": result.get("load_min_pps"),
            "load_max_pps": result.get("load_max_pps"),
            "load_ok": bool(result.get("load_ok")),
            "commands_target": int(result.get("commands_target", 0)),
            "commands_completed": int(result.get("commands_completed", 0)),
            "commands_success": int(result.get("commands_success", 0)),
            "timeouts": int(result.get("timeouts", 0)),
            "unexpected_errors": int(result.get("unexpected_errors", 0)),
            "policy": result.get("policy"),
            "update_requested": int(result.get("update_requested", 0)),
            "conn_update_count": int(result.get("conn_update_count", 0)),
            "ll_timeout_count": int(result.get("ll_timeout_count", 0)),
            "wifi_status": result.get("wifi_status", "UNKNOWN"),
            "disconnect_reason": result.get("disconnect_reason"),
            "disconnect_classification": result.get(
                "disconnect_classification", "EVIDENCE_INCOMPLETE"),
            "evidence_complete": bool(result.get("evidence_complete")),
            "p99_ms": result.get("p99_ms"),
            "p99_limit_ms": result.get("p99_limit_ms"),
            "serial_sha256": artifacts["serial_sha256"],
            "ping_sha256": artifacts["ping_sha256"],
            "script_sha256": artifacts["script_sha256"],
            "manifest_sha256": "",
            "cleanup_status": result.get("cleanup_status"),
            "cleanup_errors": result.get("cleanup_errors", []),
            "load_snapshot_reason": result.get("load_snapshot_reason"),
            "latency_samples_sha256": hash_if_file(
                artifacts["latency_path"]),
        }
