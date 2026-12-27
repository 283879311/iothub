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
