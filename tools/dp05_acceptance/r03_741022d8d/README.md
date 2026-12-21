# R-03 BLE actual-disconnect backlog verification scripts

Executed 2026-12-21 on `IotHub-C8E4`, baseline `main@76a55005`, candidate
`1.3-24485527-dirty` / `build_sha=741022d8d`.

Layout matches the run-time local copy (`R03_ROOT/scripts`, with
`R03_ROOT/scripts/lib/{dp05lib,r2lib}.py`). At run time the private environment
was sourced from a local non-repository file (never committed); required
environment variable names only:

`IOTHUB_BLE_ADDR`, `IOTHUB_BLE_USER`, `IOTHUB_BLE_PASSWORD`,
`IOTHUB_STA_MAC`, `IOTHUB_CUSTOM_HOST`, `IOTHUB_CUSTOM_PORT`,
`IOTHUB_TB_HOST`, `IOTHUB_TB_PORT`, `IOTHUB_TB_BASE`,
`IOTHUB_TB_DEVICE_UUID`, `IOTHUB_TB_TOKEN`, `IOTHUB_TB_API_KEY`,
`IOTHUB_UART_PORT`, `IOTHUB_CONSOLE_PORT`, `R03_ROOT`, `R03_SERIAL_LOG`.

- `scripts/r03_preflight.py`: read-only identity/config/TB/broker preflight; writes private TB token into local env only.
- `scripts/r03_device.py`: preflight, custom-MQTT switch, S1/S2 3-round loops, direct D-Bus host-adapter power-off physical disconnect after first old notification (no host `stop_notify`), reconnect quiet window, new 128 B marker, UART1 capture, restore and verification.
- `scripts/r03lib.py`: serial diag parser, redaction, BLE/MQTT/UART capture helpers, `AdapterPower`.

Formal result evidence is on branch `evidence/dp05-device-acceptance` under
`r03_741022d8d/`. Run-time raw serial log, local credentials and private env
were intentionally not archived.
