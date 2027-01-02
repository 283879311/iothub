"""Compile the production config.set branch and RPC handler without the full SDK.

Only transport I/O and unrelated handlers are stubbed. Markers must be unique
so a dispatch refactor requires reviewing this host harness.
"""
from pathlib import Path

main = Path("../../main")
cmd, mqtt, ota, ble = [(main / (name + ".c")).read_text()
                       for name in ("cmd", "mqtt", "ota", "ble_cmd")]


def between(text, start, end):
    assert text.count(start) == 1, start
    body = text[text.index(start):]
    assert end in body, end
    return body[:body.index(end)]


def function(text, signature):
    print(between(text, signature, "\n}") + "\n}")


print("#ifdef TEST_MQTT_CAS")
cfg = (main / "config.c").read_text()
print(between(cfg, "/* Legacy v3-v6 mirrors:", "} app_config_v6_t;") + "} app_config_v6_t;")
print(between(cfg, "#define APP_ASSIGN_UINT8(", "static void app_config_init_wifi_profiles("))
function(cfg, "static inline void app_config_mark_current_version(")
function(cfg, "void app_config_set_defaults(")
print(between(cfg, "static inline void app_config_migrate_set_strings_from_ptr(", "static app_wifi_profiles_blob_t s_read_profiles;"))
function(cfg, "bool app_config_scrub_legacy_ap(")
function(cfg, "esp_err_t app_config_save(")
function(ble, "static void app_ble_cmd_wrap_v1(")
function(cmd, "static bool app_cmd_domain_wanted(")
print("static cJSON *read_mqtt(app_config_t cfg) { const cJSON *domains=NULL; cJSON *root=cJSON_CreateObject(),*sec;")
print(between(cmd[cmd.index("static cJSON *app_cmd_build_get_config("):],
              '    sec = cJSON_AddObjectToObject(root, "mqtt");', '        {\n            bool connected;'))
print("    } return root; }")
print("#endif")
print(between(cmd, "#define APP_CLOUD_ALLOW_NET_CMDS", "static bool app_cmd_patch_allowed"))
function(cmd, "static bool app_cmd_patch_allowed")
function(cmd, "static cJSON *app_cmd_build_success")
function(cmd, "static void app_cmd_add_txn_fields")
function(cmd, "static bool app_cmd_run_patch")
print(between(cmd, "esp_err_t app_cmd_execute_method(", "    app_io_source_t io_source ="))
print("    { const char *m = method;")
print(between(cmd, '        handled = true;\n        if (strcmp(m, "config.set")', '        } else if (strcmp(m, "device.info")'))
print('        } else { abort(); }\n    }')
print(cmd[cmd.rindex("\ndone:\n"):])
print(ota[ota.index("static atomic_bool s_reboot_pending"):])
for name in ("app_mqtt_v1_error", "app_mqtt_v1_ok", "app_mqtt_execute_v1"):
    function(mqtt, "static cJSON *" + name + "(")
function(mqtt, "static void app_mqtt_apply_command(")
assert ble.index("app_ble_cmd_send(resp, session);", ble.index("reboot_after_response = out.")) < ble.index('app_reboot_schedule("ble_cmd_reboot")')
