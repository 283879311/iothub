"""Check the additive BLE contract without a device or platform."""
import json
from pathlib import Path

root = Path("../../contract/v1")
commands = json.loads((root / "commands.json").read_text())["commands"]
codes = {e["code"] for e in json.loads((root / "errors.json").read_text())["codes"]}
listing = commands["network.profile.list"]
trial = commands["network.profile.tryconnect"]
assert trial["sources"] == listing["sources"] == ["BLE"]
assert trial["auth"] == listing["auth"] == "local_token"
assert listing["data"]["supports_tryconnect"] == "boolean"
assert set(listing["data"]["profiles"][0]) == {"ssid", "password_set"}
assert set(trial["args"]) == {"ssid", "idempotency_key", "wifi_only"}
assert trial["additional_args"] is False
assert set(trial["possible_errors"]) <= codes
assert "password" in commands["network.tryconnect"]["args"]
assert trial["data"] == commands["network.tryconnect"]["data"]
assert trial["client_timeout_ms"] == 20000
print("PASS saved profile v1 contract")
assert listing["data"]["supports_wifi_only"] == "boolean"
assert "wifi_only" in commands["network.tryconnect"]["args"]
assert {"probe","retry","last_link","link_generation"} <= set(commands["network.status"]["data"])
assert "ip_conflict" in codes
