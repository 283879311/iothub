#!/usr/bin/env bash
# D-09 isolated Host replay.  No device, serial, BLE, build, or Git access.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONPATH="$HERE:$HERE/support"
cd "$HERE"

python3 - <<'PY'
import os
from pathlib import Path

here = Path.cwd().resolve()
modules = (
    "ble_420ms_pilot2_policy",
    "ble_420ms_pilot2_windows",
    "ble_420ms_pilot2_logparse",
    "ble_420ms_pilot2_runtime_serial",
    "ble_420ms_pilot2_runtime_ble",
    "ble_420ms_pilot2_runtime_load",
    "ble_420ms_pilot2_runtime",
    "ble_420ms_pilot2_transports",
    "ble_420ms_pilot2_manifest",
    "ble_420ms_pilot2_pilot",
    "pilot2_env",
    "pilot2_p99",
)
for name in modules:
    module = __import__(name)
    path = Path(module.__file__).resolve()
    if here not in path.parents:
        raise SystemExit(f"import escaped fixed directory: {name} -> {path}")
    print(f"{name} -> {path}")
if "/tmp" in os.environ.get("PYTHONPATH", ""):
    bad = [
        entry for entry in os.environ["PYTHONPATH"].split(os.pathsep)
        if os.path.abspath(entry) == "/tmp"
    ]
    if bad:
        raise SystemExit("PYTHONPATH contains bare /tmp")
print("fixed-directory imports OK")
PY

python3 -m unittest \
  test_pilot2_env \
  test_pilot2_p99 \
  test_ble_420ms_pilot2_manifest \
  test_ble_420ms_pilot2_pilot \
  -v
