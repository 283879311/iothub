#!/usr/bin/env python3
"""Verify the M2-03 tri-state wiring in main/wifi.c, main/runtime.h, main/cmd.c.

The model test proves the policy mapping; this guard keeps the production
call sites honest: MAC read failure must not become CONFLICT, task-create
failure and resets must be UNKNOWN, and network.status must expose the
tri-state string.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WIFI = (ROOT / "main" / "wifi.c").read_text(encoding="utf-8")
RUNTIME = (ROOT / "main" / "runtime.h").read_text(encoding="utf-8")
CMD = (ROOT / "main" / "cmd.c").read_text(encoding="utf-8")


def body_of(text: str, anchor: str, last: bool = False) -> str:
    start = text.rindex(anchor) if last else text.index(anchor)
    end = text.index("\n}", start)
    return text[start:end]


task = body_of(WIFI, "static void app_sta_ip_conflict_check_task(void *arg)\n{")
start_fn = body_of(WIFI, "static void app_sta_ip_conflict_check_start(uint32_t gen)\n{")

checks = {
    "RUNTIME_FIELD_TRI_STATE":
        "app_ip_conflict_state_t sta_ip_conflict" in RUNTIME,
    "TASK_TAKES_EVIDENCE":
        "app_ip_conflict_evidence_t evidence" in task,
    "TASK_MAC_UNAVAILABLE_UNKNOWN":
        "APP_IP_CONFLICT_EV_MAC_UNAVAILABLE" in task
        and "conflict = true" not in task,
    "TASK_USES_DECIDE":
        "app_ip_conflict_decide(evidence)" in task,
    "TASK_LOGS_STATE":
        "app_ip_conflict_state_name(state)" in task,
    "START_SETS_UNKNOWN":
        "APP_IP_CONFLICT_UNKNOWN" in start_fn,
    "START_LOGS_CREATE_FAILURE":
        "task create failed" in start_fn,
    "RESETS_USE_UNKNOWN":
        WIFI.count("s_wifi.sta_ip_conflict = APP_IP_CONFLICT_UNKNOWN;") >= 3,
    "STATUS_EXPOSES_STRING":
        '"ip_conflict"' in CMD and "app_ip_conflict_state_name(" in CMD,
    # M2-03 lifecycle: stale workers must not publish into a newer link
    "TASK_USES_REQUEST_GEN":
        "uint32_t gen = (uint32_t)(uintptr_t)arg;" in task,
    "START_TAKES_GEN":
        "app_sta_ip_conflict_check_start(uint32_t gen)" in WIFI
        and "(void *)(uintptr_t)gen" in WIFI,
    "GOTIP_CAPTURES_GEN":
        "app_sta_ip_conflict_check_start(app_wifi_link_generation())" in WIFI,
    "PUBLISH_REQUIRES_LINK":
        "gen == s_wifi.link_gen" in task
        and "s_wifi.sta_connected" in task
        and "s_wifi.sta_has_ip" in task,
    "PUBLISH_REQUIRES_STATIC":
        "use_static" in task and "if (use_static && gen == s_wifi.link_gen" in task,
    "RECHECK_VALIDATES":
        "recheck_gen" in task and "static_now" in task,
    "STALE_RESULT_DROPPED":
        "result dropped" in task,
    "RECHECK_QUEUED":
        "s_ip_conflict_recheck = true;" in start_fn,
    "RECHECK_RESTARTS":
        "if (recheck)" in task
        and "app_sta_ip_conflict_check_start(recheck_gen);" in task,
    "STARTING_FLAG":
        "s_ip_conflict_starting" in start_fn,
    "RESETS_CLEAR_RECHECK":
        WIFI.count("s_ip_conflict_recheck = false;") >= 3
        and WIFI.count("s_ip_conflict_recheck_gen = 0;") >= 4,
}

failed = 0
for name, ok in checks.items():
    print(f"{name}={'PASS' if ok else 'FAIL'}")
    if not ok:
        failed += 1
print(f"RESULT: {'PASS' if failed == 0 else 'FAIL'} ({failed} failures)")
raise SystemExit(0 if failed == 0 else 1)
