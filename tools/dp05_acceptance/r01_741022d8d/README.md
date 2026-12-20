# R-01 UART runtime stats device verification scripts

Independent copy adapted for main@24485527 / candidate `1.3-24485527-dirty` / `build_sha=741022d8d`
and device `IotHub-C8E4`.

- `r01_preflash_baseline.py`: pre-flash RC `1cb358125` identity/config baseline backup.
- `r01_postflash_verify.py`: R-01 image identity and preserved NVS/TB/UART/network/bluetooth config.
- `r01_runtime_verify.py`: stages B–G (BLE/TB `uart.runtime` silence, UART1→BLE 1/64/600/4096 B, BLE→UART and `uart.send` text/hex, alternating direct/forward with concurrent TB snapshots, MQTT-exclusive `guard_rejected`, restore + 120 s observation).
- `dp07a_lib.py`: local helper copy pointing to `/tmp/dp07-r01-device-20261221` and candidate identity.

Sanitized evidence (including host/build logs and attempts 1–4 archives) is on `evidence/dp05-device-acceptance`
under `r01_741022d8d/`. Local `env.sh`, `state/baseline.json`, full raw serial log and firmware binary are not committed.
