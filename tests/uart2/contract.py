from pathlib import Path
import json
base = Path("../../contract/v1")
def read(name):
    return json.loads((base / (name + ".json")).read_text())
registry = Path("../../main/cmd_v1.c").read_text()
cmds = read("commands")["commands"]
codes = {e["code"] for e in read("errors")["codes"]}
for name in ["uart2.status", "uart2.exchange"]:
    assert cmds[name]["sources"] == ["BLE", "MQTT"]
    assert '{"' + name + '", SRC_BLE | SRC_MQTT, V1_KIND_KERNEL}' in registry
    assert set(cmds[name]["possible_errors"]) <= codes
assert cmds["uart.send"]["sources"] == ["BLE"]
assert read("timing")["uart2"]["response_ms"] == 250
assert read("timing")["uart2"]["payload_max_bytes"] == 32
print("PASS MCU-01 v1 Contract, registry, error codes and UART1 scope")
