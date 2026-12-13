#!/usr/bin/env python3
"""Verify main/mqtt.c keeps restart task create/register under the lock."""
from pathlib import Path
import re

SRC = Path(__file__).resolve().parents[2] / "main" / "mqtt.c"
text = SRC.read_text(encoding="utf-8")
start = text.index("bool app_mqtt_schedule_restart(void)")
end = text.index("\n}", start)
body = text[start:end]

lock = body.index("app_mqtt_lock();")
create = body.index("xTaskCreate(app_mqtt_restart_task_fn")
register = body.index("s_mqtt.restart_task = h;")
unlock = body.index("app_mqtt_unlock();", register)

create_scope = body[body.index("xEventGroupClearBits"):create]
notify = body.index("xTaskNotifyGive(h);", register)
checks = {
    "LOCK_BEFORE_CREATE": lock < create,
    "CREATE_SCOPE_NO_UNLOCK": "app_mqtt_unlock();" not in create_scope,
    "CREATE_BEFORE_REGISTER": create < register,
    "REGISTER_BEFORE_UNLOCK": register < unlock,
    "NO_RELOCK_BETWEEN_CREATE_REGISTER": "app_mqtt_lock();" not in body[
        create:register],
    "NOTIFY_AFTER_REGISTER_UNLOCK": notify > register and notify > unlock,
}
failed = 0
for name, ok in checks.items():
    print(f"{name}={'PASS' if ok else 'FAIL'}")
    if not ok:
        failed += 1
print(f"RESULT: {'PASS' if failed == 0 else 'FAIL'} ({failed} failures)")
raise SystemExit(0 if failed == 0 else 1)
