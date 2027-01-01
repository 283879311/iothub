"""Exercise the firmware monitor, link bookkeeping and TB JSON with fake time."""
from pathlib import Path
import re

wifi = Path("../../main/wifi.c").read_text()
mqtt = Path("../../main/mqtt.c").read_text()
print(wifi[wifi.index("static const uint8_t APP_WIFI_STA_RETRY_LIMIT"):wifi.index("/* M1 离线 quiesce")])
for name in ("mark_disconnect", "record_loss", "retry_snapshot",
             "boot_monitor_task_fn", "netcheck_on_result"):
    body, = re.findall(r"^static void app_wifi_" + name + r"\([^;]*?\)\n\{.*?^\}", wifi, re.M | re.S)
    print(body)
end = mqtt.index("} app_mqtt_wifi_snap_t;")
print(mqtt[mqtt.rindex("typedef struct {", 0, end):mqtt.index("\n}", end)+2])
print("static void fields(cJSON *root, app_config_t cfg, app_mqtt_wifi_snap_t wifi) {")
print(mqtt[mqtt.index('    cJSON_AddStringToObject(root, "sta_ssid"'):mqtt.index('    cJSON_AddStringToObject(root, "bt_mode"')])
print("}")
