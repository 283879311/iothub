"""Shared helpers for SOAK-01 mock Host tests."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import soak01_runner as r  # noqa: E402

class FakeClock:
    def __init__(self, mono0=0.0, wall0=1_700_000_000.0):
        self.m = mono0
        self.w = wall0

    def mono(self):
        return self.m

    def wall(self):
        return self.w

    def sleep(self, seconds):
        self.m += seconds
        self.w += seconds

    def advance(self, seconds):
        self.sleep(seconds)

    def jump_wall(self, seconds):
        self.w += seconds


class FakeProc:
    def __init__(self, exit_code=None):
        self.exit_code = exit_code
        self.terminated = False

    def poll(self):
        return self.exit_code

    def terminate(self):
        self.terminated = True
        self.exit_code = 0

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.exit_code = -9


def sample(now, uptime=None, free=40000, largest=34000, mqtt=True,
           mqtt_last_error="", firmware="1.3-8ccef54",
           build_sha="c467c449e", device_id="IotHub-65D8",
           partition="ota_0", ota_state="valid",
           reset_reason="poweron", stage_ms=None):
    return {
        "device_id": device_id,
        "firmware": firmware,
        "build_sha": build_sha,
        "uptime_ms": int(now * 1000 + 100000) if uptime is None else uptime,
        "reset_reason": reset_reason,
        "partition_label": partition,
        "ota_state": ota_state,
        "free_heap": free,
        "largest": largest,
        "mqtt_connected": mqtt,
        "mqtt_last_error": mqtt_last_error,
        "net_mode": "sta",
        "mode_present": False,
        "session_duration_s": 1.0,
        "stage_ms": stage_ms or {"connect": 10, "login": 20, "read": 30},
    }


def cfg(**over):
    base = dict(baseline_s=120, baseline_max_s=600, soak_s=120,
                interval_s=60, max_sample_gap_s=120, serial_stall_s=300,
                free_normal_kb=30, largest_normal_kb=24,
                free_stop_kb=8, largest_stop_kb=6,
                max_failed_sessions=3, max_consecutive_failures=3,
                ble_recovery_s=30, mqtt_max_disconnects=1,
                mqtt_recovery_s=60)
    base.update(over)
    return r.Config(**base)


def telemetry_pass(ws=None, we=None):
    return {"status": "PASS", "device_side_gap": 0, "e2e_gap": 0}
