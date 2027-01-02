"""python3 tests/uart_config/test_contract.py. Read-only, Python 3, no device.

Check v1 UART registration, fields, errors and protocol examples.
Require exit 0 and PASS on stdout. No driver or transport execution.
"""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]


def unique(pairs):
    obj = dict(pairs)
    assert len(obj) == len(pairs), "duplicate JSON key"
    return obj


def main():
    contract = {}
    for name in ("commands", "errors", "states", "timing"):
        source = ROOT / "contract/v1" / (name + ".json")
        contract[name] = json.loads(source.read_text(), object_pairs_hook=unique)
    commands = contract["commands"]["commands"]
    registry = (ROOT / "main/cmd_v1.c").read_text()
    for name in ("config.get", "config.set", "uart.runtime", "uart.send"):
        sources = "SRC_BLE" if name == "uart.send" else "SRC_BLE | SRC_MQTT"
        assert '{"' + name + '", ' + sources + ', V1_KIND_KERNEL}' in registry
        assert commands[name]["sources"] == sources.replace("SRC_", "").split(" | ")
    errors = {e["code"] for e in contract["errors"]["codes"] if e["scope"] in ("shell", "both")}
    assert set(commands["config.set"]["uart_errors"]) <= errors
    cas = commands["config.set"]["mqtt_cas"]
    assert cas["sources"] == ["BLE"] and "config_conflict" in errors
    assert {"if_instance", "if_revision", "patch"} <= commands["config.set"]["args"].keys()
    assert "config_instance" in commands["config.get"]
    assert "revision" in commands["config.get"]["mqtt"]
    assert "mqtt_token" not in commands["config.get"]["mqtt"]
    assert "mqtt" in commands["config.set"]["data"]["revision"]
    assert set(cas["fields"]) == {"mqtt_backend", "mqtt_host", "mqtt_port",
                                  "mqtt_use_tls", "mqtt_token", "token_clear"}
    fields = {"uart_baudrate", "uart_data_bits", "uart_parity_mode", "uart_stop_bits"}
    assert set(commands["config.set"]["uart_patch"]) == fields
    assert set(commands["config.get"]["uart"]) == fields | {"uart_rx_gpio", "uart_tx_gpio"}
    source = (ROOT / "main/config_apply.c").read_text()
    for field in fields:
        entry = source.split('.field = "' + field + '"', 1)[1].split("}", 1)[0]
        assert ".domain = CFG_DOMAIN_UART" in entry and ".effect = CFG_EFFECT_REBOOT" in entry
    doc = (ROOT / "docs/protocol/BLE命令协议规范.md").read_text()
    section = doc.split("#### 上位机配置 UART1 串口参数", 1)[1].split("\n#### ", 1)[0]
    examples = re.findall(r"```json\n(.*?)\n```", section, re.S)
    read, write, query, active = [json.loads(x, object_pairs_hook=unique) for x in examples]
    assert read["cmd"] == "config.get" and read["args"]["domains"] == ["uart"]
    assert write["cmd"] == "config.set" and query["cmd"] == "uart.runtime"
    assert read["version"] == write["version"] == query["version"] == "1.0"
    assert query["args"] == commands["uart.runtime"]["args"] == {}
    patch = write["args"]["patch"]
    assert set(patch) == fields and "active" in commands["uart.runtime"]["data"]
    parity, letter = {"none": (0, "N"), "even": (2, "E"), "odd": (3, "O")}[patch["uart_parity_mode"]]
    assert active["parity"] == parity
    for field in ("baudrate", "data_bits", "stop_bits"):
        assert active[field] == patch["uart_" + field]
    assert active["frame"] == f"{active['data_bits']}{letter}{active['stop_bits']}"
    print("PASS DP-04 v1 JSON, sources, errors, UART fields, reboot effect and examples")


if __name__ == "__main__":
    main()
