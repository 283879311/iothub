#!/usr/bin/env python3
"""Verify main/mqtt.c keeps the restart protocol and poke-only cancellation.

The model tests (test_mqtt_restart_guard.c / test_poke_cancel_guard.c) prove
the protocol shape; this script checks the production source keeps the same
structure: single-flight create/register under the lock, defer/active commit
ordering, intent merging, and the poke-only skip at the commit point.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "main" / "mqtt.c"
CONFIG_APPLY = ROOT / "main" / "config_apply.c"

text = SRC.read_text(encoding="utf-8")
cfg_text = CONFIG_APPLY.read_text(encoding="utf-8")


def body_of(anchor: str, last: bool = False) -> str:
    start = text.rindex(anchor) if last else text.index(anchor)
    end = text.index("\n}", start)
    return text[start:end]


sched = body_of("static bool app_mqtt_schedule_restart_intent("
                "app_mqtt_restart_intent_t intent,\n", last=True)
worker = body_of("static void app_mqtt_restart_task_fn(void *arg)")
defer_begin = body_of("esp_err_t app_mqtt_defer_restart_begin(void)")
defer_end = body_of("void app_mqtt_defer_restart_end(void)")
poke = body_of("void app_mqtt_poke_restart(void)")
forced = body_of("bool app_mqtt_schedule_restart_forced(void)")

lock = sched.index("app_mqtt_lock();")
create = sched.index("xTaskCreate(app_mqtt_restart_task_fn")
register = sched.index("s_mqtt.restart_task = h;")
unlock = sched.index("app_mqtt_unlock();", register)

create_scope = sched[sched.index("xEventGroupClearBits"):create]
notify = sched.index("xTaskNotifyGive(h);", register)

active = worker.index("s_restart_active = true;")
active_lock = worker.rfind("app_mqtt_lock();", 0, active)
defer_check = worker.index("if (s_restart_deferred)", active_lock)
pending = worker.index("s_restart_pending = true;", active_lock)
release = worker.index("s_restart_active = false;", active)
apply = worker.index("app_mqtt_apply_config()", active)

defer_active_check = defer_begin.index("if (s_restart_active)")
defer_depth = defer_begin.index("s_restart_defer_depth++")

fast_deferred = worker.index("deferred = s_restart_deferred;")
fast_lock = worker.rfind("app_mqtt_lock();", 0, fast_deferred)
fast_unlock = worker.index("app_mqtt_unlock();", fast_deferred)
fast_pending = worker.index("s_restart_pending = true;", fast_deferred)

poke_latch_check = worker.index("s_restart_poke_queued", active_lock)
latch_connected = worker.index("s_mqtt.connected", poke_latch_check)
intent_clear = worker.index("s_restart_intent = APP_MQTT_RESTART_INTENT_NONE;",
                            active_lock)
defer_timeout_body = body_of("static void app_mqtt_defer_timeout(void *arg)\n{")

checks = {
    # single-flight scheduler (unchanged protocol)
    "LOCK_BEFORE_CREATE": lock < create,
    "CREATE_SCOPE_NO_UNLOCK": "app_mqtt_unlock();" not in create_scope,
    "CREATE_BEFORE_REGISTER": create < register,
    "REGISTER_BEFORE_UNLOCK": register < unlock,
    "NO_RELOCK_BETWEEN_CREATE_REGISTER": "app_mqtt_lock();" not in sched[
        create:register],
    "NOTIFY_AFTER_REGISTER_UNLOCK": notify > register and notify > unlock,
    # defer/active mutual exclusion (PR #6/#7 semantics)
    "COMMIT_CHECKS_DEFER_BEFORE_ACTIVE": active_lock < defer_check < active,
    "COMMIT_PENDING_BEFORE_ACTIVE": active_lock < pending < active,
    "ACTIVE_RELEASED_AFTER_APPLY": active < apply < release,
    "DEFER_BEGIN_CHECKS_ACTIVE": defer_active_check < defer_depth,
    "FAST_DEFER_LOCKED": fast_lock < fast_deferred < fast_pending < fast_unlock,
    "FAST_DEFER_NO_SEPARATE_HELPER":
        "app_mqtt_restart_is_deferred()" not in worker,
    # poke-only cancellation (2026-12-13 design)
    "SCHEDULE_MERGES_INTENT_MAX":
        "if (intent > s_restart_intent)" in sched
        and "s_restart_intent = intent;" in sched,
    "DEFER_MERGES_PENDING_INTENT":
        worker.count("s_restart_pending_intent = s_restart_intent;") >= 2,
    "COMMIT_SKIPS_ON_POKE_LATCH":
        active_lock < poke_latch_check < latch_connected < active,
    "COMMIT_CLEARS_INTENT_BEFORE_ACTIVE":
        active_lock < intent_clear < active,
    "COMMIT_SKIP_BEFORE_ACTIVE":
        worker.index("restart skipped: poke target already connected") < active,
    "POKE_USES_INTENT":
        "APP_MQTT_RESTART_INTENT_POKE, true" in poke
        and "app_mqtt_schedule_restart_intent(" in poke,
    "SCHEDULE_SETS_POKE_LATCH":
        "if (poke_queued)" in sched
        and "s_restart_poke_queued = true;" in sched,
    "DEFER_MERGES_POKE_LATCH":
        worker.count("s_restart_pending_poke_queued = true;") >= 2,
    "FORCED_USES_INTENT":
        "APP_MQTT_RESTART_INTENT_FORCED" in forced
        and "app_mqtt_schedule_restart_intent(" in forced,
    "DEFER_END_RESTORES_INTENT":
        "app_mqtt_schedule_restart_intent(pending_intent, pending_poke)" in defer_end,
    "DEFER_END_RESTORES_POKE":
        "s_restart_pending_poke_queued" in defer_end,
    "DEFER_TIMEOUT_RESTORES_INTENT":
        "app_mqtt_schedule_restart_intent(pending_intent, pending_poke)"
        in defer_timeout_body,
    "DEFER_TIMEOUT_RESTORES_POKE":
        "s_restart_pending_poke_queued" in defer_timeout_body,
    "CONFIG_APPLY_MQTT_FORCED":
        "app_mqtt_schedule_restart_forced()" in cfg_text,
    "CONFIG_APPLY_NO_PLAIN_SCHEDULE":
        "app_mqtt_schedule_restart()" not in cfg_text,
}

failed = 0
for name, ok in checks.items():
    print(f"{name}={'PASS' if ok else 'FAIL'}")
    if not ok:
        failed += 1
print(f"RESULT: {'PASS' if failed == 0 else 'FAIL'} ({failed} failures)")
raise SystemExit(0 if failed == 0 else 1)
