#!/usr/bin/env python3
"""Verify main/mqtt.c keeps restart task create/register under the lock."""
from pathlib import Path
import re

SRC = Path(__file__).resolve().parents[2] / "main" / "mqtt.c"
text = SRC.read_text(encoding="utf-8")
start = text.index("bool app_mqtt_schedule_restart(void)")
end = text.index("\n}", start)
body = text[start:end]
worker_start = text.index("static void app_mqtt_restart_task_fn(void *arg)")
worker_end = text.index("\n}", worker_start)
worker = text[worker_start:worker_end]
defer_start = text.index("esp_err_t app_mqtt_defer_restart_begin(void)")
defer_end = text.index("\n}", defer_start)
defer_begin = text[defer_start:defer_end]

lock = body.index("app_mqtt_lock();")
create = body.index("xTaskCreate(app_mqtt_restart_task_fn")
register = body.index("s_mqtt.restart_task = h;")
unlock = body.index("app_mqtt_unlock();", register)

create_scope = body[body.index("xEventGroupClearBits"):create]
notify = body.index("xTaskNotifyGive(h);", register)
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
checks = {
    "LOCK_BEFORE_CREATE": lock < create,
    "CREATE_SCOPE_NO_UNLOCK": "app_mqtt_unlock();" not in create_scope,
    "CREATE_BEFORE_REGISTER": create < register,
    "REGISTER_BEFORE_UNLOCK": register < unlock,
    "NO_RELOCK_BETWEEN_CREATE_REGISTER": "app_mqtt_lock();" not in body[
        create:register],
    "NOTIFY_AFTER_REGISTER_UNLOCK": notify > register and notify > unlock,
    "COMMIT_CHECKS_DEFER_BEFORE_ACTIVE": active_lock < defer_check < active,
    "COMMIT_PENDING_BEFORE_ACTIVE": active_lock < pending < active,
    "ACTIVE_RELEASED_AFTER_APPLY": active < apply < release,
    "DEFER_BEGIN_CHECKS_ACTIVE": defer_active_check < defer_depth,
    "FAST_DEFER_LOCKED": fast_lock < fast_deferred < fast_pending < fast_unlock,
    "FAST_DEFER_NO_SEPARATE_HELPER":
        "app_mqtt_restart_is_deferred()" not in worker,
}
failed = 0
for name, ok in checks.items():
    print(f"{name}={'PASS' if ok else 'FAIL'}")
    if not ok:
        failed += 1
print(f"RESULT: {'PASS' if failed == 0 else 'FAIL'} ({failed} failures)")
raise SystemExit(0 if failed == 0 else 1)
