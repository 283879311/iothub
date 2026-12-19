"""python3 tests/data_pipe/test_routes_contract.py (Python 3, read-only).

Cross-check v1 routing declarations, firmware registration and the published
JSON examples. PASS on stdout and exit 0 required. No device or transport.
"""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]


def unique(pairs):
    obj = dict(pairs)
    assert len(obj) == len(pairs), "duplicate JSON key"
    return obj


def load(name):
    path = ROOT / "contract" / "v1" / (name + ".json")
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def main():
    commands = load("commands")["commands"]
    codes = load("errors")["codes"]
    registry = (ROOT / "main/cmd_v1.c").read_text(encoding="utf-8")
    for name in ("config.get", "config.set", "uart.send", "data.loopback"):
        sources = "SRC_BLE | SRC_MQTT" if name.startswith("config.") else "SRC_BLE"
        assert '{"' + name + '", ' + sources + ', V1_KIND_KERNEL}' in registry
        if sources == "SRC_BLE":
            assert commands[name]["sources"] == ["BLE"]
    assert "guard_rejected" in commands["uart.send"]["possible_errors"]
    assert any(c["code"] == "guard_rejected" and c["class"] == "state" for c in codes)
    fields = {"data_route_uart1", "data_route_ble", "data_route_mqtt"}
    assert set(commands["config.set"]["route_patch"]) == fields
    schema = commands["config.get"]["datapipe"]
    assert set(schema["saved"]) == set(schema["effective"]) == fields

    doc = (ROOT / "docs/protocol/BLE命令协议规范.md").read_text(encoding="utf-8")
    section = doc.split("#### 上位机可配置的三通道数据路由", 1)[1].split("### 4.4", 1)[0]
    examples = re.findall(r"```json\n(.*?)\n```", section, re.S)
    write, read, reply = [json.loads(s, object_pairs_hook=unique) for s in examples]
    assert write["cmd"] == "config.set" and read["cmd"] == "config.get"
    assert write["version"] == read["version"] == "1.0"
    assert reply["ok"] and reply["id"] == read["id"]
    assert read["args"]["domains"] == ["datapipe"]
    dp = reply["data"]["datapipe"]
    assert set(dp) == set(schema)
    patch = write["args"]["patch"]
    assert set(patch) == fields and all(type(x) is int and 0 <= x <= 7 for x in patch.values())
    assert not dp["loopback"] and dp["effective"] == dp["saved"] == patch
    exclusive = bool(patch["data_route_mqtt"] & 1) and not (patch["data_route_ble"] & 1)
    assert dp["mqtt_exclusive"] is exclusive
    print("PASS DP-03 v1 sources, fields, guard error and protocol examples")


if __name__ == "__main__":
    main()
