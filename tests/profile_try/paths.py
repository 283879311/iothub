"""Extract production BLE dispatch helpers and NVS reader, as in tests/uart_config."""
from pathlib import Path
main = Path("../../main")
cmd = (main / "cmd.c").read_text()
cfg = (main / "config.c").read_text()

def emit(text, start, end="\n}"):
    assert text.count(start) == 1, start
    body = text[text.index(start):]
    print(body[:body.index(end)] + ("\n}" if end == "\n}" else ""))

emit(cfg, "#define APP_NAMESPACE", "/* G2")
emit(cfg, "static bool app_config_wifi_profiles_blob_valid(")
emit(cfg, "static void app_config_normalize_wifi_profiles(")
emit(cfg, "static app_wifi_profiles_blob_t s_read_profiles;")
emit(cmd, "static app_operation_owner_t app_cmd_operation_owner(")
emit(cmd, "static bool app_cmd_static_switch_blocked(")
wifi = (main / "wifi.h").read_text()
print(wifi[wifi.index("typedef enum {", wifi.index("试连验证")):wifi.index("app_wifi_try_result_t app_wifi_try_candidate")])
print('#include "worker_fixture.h"')
emit(cmd, "static app_operation_error_t app_cmd_net_wifi_error(")
emit(cmd, "static esp_err_t app_cmd_net_async_run(")
emit(cmd, "static bool app_cmd_net_apply_async(")
emit(cmd, "static bool app_cmd_net_tryconnect_async(")
emit(cmd, "bool app_cmd_net_tryconnect_adapter(")
print("static cJSON *list_profiles(void) { cJSON *resp = NULL; const char *err = NULL;")
emit(cmd, "            app_wifi_profile_t profiles[APP_WIFI_PROFILE_MAX] = {0};",
     '        } else if (strcmp(m, "network.scan")')
print("assert(!err); return resp; }")
