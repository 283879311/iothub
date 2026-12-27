"""Read-only M1-04 schema and wire example check. No device or network."""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
config = json.loads((ROOT / "contract/v1/commands.json").read_text())["commands"]["config.get"]
binding = json.loads((ROOT / "contract/v1/commands.json").read_text())["commands"]["cloud.bind"]
assert binding["sources"] == ["BLE"] and "api_key" in binding["data"]["when_ready"]
device = json.loads((ROOT / "contract/v1/commands.json").read_text())["commands"]["cloud.bind_device"]
assert device["sources"] == ["BLE"] and device["args"] == {}
assert set(device["data"]["when_ready"]) == {"device_uuid", "api_host", "api_port", "binding_version", "device_token"}
cloud = config["cloud"]
assert cloud["sources"] == ["BLE"] and "cloud" in config["args"]["domains"]
protocol = (ROOT / "docs/protocol/BLE命令协议规范.md").read_text()
section = protocol.split("#### M1-04", 1)[1].split("### 4.3", 1)[0]
request, result = (json.loads(x) for x in re.findall(r"```json\n(.*?)\n```", section, re.S))
assert request["cmd"] == "config.get" and request["args"]["domains"] == ["cloud"]
assert result["ok"] and result["id"] == request["id"]
example = result["data"]["cloud"]
assert example["provider"] == "thingsboard" and example["configured"] is True
fields = set(cloud["when_configured"])
assert not {"api_key", "device_token", "mqtt_token"} & (fields | set(cloud["always"]))
assert example["device_token_binding"] is True
assert set(example) == fields | set(cloud["always"])
assert set(cloud["shared_keys"]) == {"app_" + k for k in fields}
mqtt = (ROOT / "main/mqtt.c").read_text()
query = mqtt.split("static const char query[] =", 1)[1].split(";", 1)[0]
def selected(code, enabled):
    return re.sub(r"#if APP_CLOUD_TEST\n(.*?)#endif\n", lambda m: m[1] if enabled else "", code, flags=re.S)
refresh = mqtt.split("static bool app_mqtt_binding_changed(", 1)[1].split("};", 1)[0]
for enabled in (False, True):
    expected = cloud["shared_keys"] + (["app_api_key"] if enabled else [])
    keys = json.loads("".join(json.loads(line.strip()) for line in selected(query, enabled).splitlines()))["sharedKeys"]
    assert keys.split(",") == expected
    assert re.findall(r'"(app_[a-z_]+)"', selected(refresh, enabled)) == expected
cmd = (ROOT / "main/cmd.c").read_text()
assert 'domains != NULL && app_cmd_domain_wanted(domains, "cloud")' in cmd
assert 'source != APP_CMD_SOURCE_BLE && !strcmp(item->valuestring, "cloud")' in cmd
block = cmd.split('strcmp(m, "cloud.bind_device")', 1)[1].split("#endif", 1)[0]
for condition in ("source != APP_CMD_SOURCE_BLE", "ctx->auth_level != APP_CMD_AUTH_LOCAL_TOKEN",
                  "ctx->exec_env != APP_CMD_EXEC_ENTRY", "app_cmd_verify_auth_password(CONFIG_AUTH_DEFAULT_PASSWORD)",
                  "app_cloud_bind_device(&s_config, factory, online)"):
    assert condition in block
print("PASS M1-11 device token contract and BLE dispatch guards")
print("PASS M1-04 binding fields, shared keys and BLE-only contract")
