# DP-07C round11 scripts (2026-12-20)

Independent round11 harness copy derived from script archive `7682fabb`
(`tools/dp05_acceptance/round10` + `round10_dual` capture approach), adapted to:

- temp root `/tmp/dp07c-r11-20261220` (env.sh loaded from outside repo; never committed);
- device identity `IotHub-C8E4`, `build_sha=9a7f2504c`, `1.3-c0c212ba-dirty`;
- independent output `evidence/` for the `round11/` evidence branch bundle.

Scripts:

- `dp07a_lib.py`, `dp07a_baseline.py`, `round10_baseline.py`: local helpers/baseline reader (paths adapted).
- `stageA_sixdir_r11.py`: six directions × 3 rounds, 4096 B, exact R0/R1 SHA + R2, persistent single UART reader, raw per-round BLE/MQTT/UART segments/targets/tails, late-data failure, restore on failure.
- `stageB_cr03_r11.py`: CR-03 route 6/1/0, 3 rounds, UART 128 B / BLE 3328 B / MQTT 3328 B with independent monotonic timestamps at UART non-empty read return, BLE `_on_data`, MQTT `_on_message`; signed `delta_ns = t_mqtt - max(t_uart, t_ble)`; raw segments.
- `stageC1_f05_f06_r11.py`: F05 UART backlog / BLE route switch raw windows + device events (F06 unsubscribe trial0 initial verification logic is retained in evidence as an archived script-judgment issue).
- `stageC_f06_r11.py`: corrected F06 unsubscribe/resubscribe and disconnect/reconnect (3 each), distinguishes queued host old notifications from device resend using serial subscribe/notify counts and off/on events.
- `stageC_cr01_r11.py`: CR-01 route 0/0/3 fanout, immediate cancel / after-prefix cancel / disconnect-reconnect (3 each), UART old 4096 exact, BLE queued-old analysis, new 128 B BLE+UART exact.
- `stageD_concurrency_r11.py`: E01A (2/4/1) + E01B (4/1/2), 50 rounds each, 3×600 B per round, 10 management queries per ring, per-round raw segments/tails, stats; note original first-run E01A summary-mirroring duplicate `event` keyword was fixed in this copy and E01B ran separately via `stageD_e01b_r11.py`.
- `stageD_e01b_r11.py`: E01B-only run from same harness (route 4/1/2).
- `stageE_tb_uart_r11.py`: TB twoway RPC device.info/config.get/uart.runtime, 96 B shared attribute live downlink + delete, TB 19200 config.set/reboot, duplicate 19200 `effect=none`, restore 115200/reboot, two replies-before-reboot, identity/boot segments, 128 B bidirectional UART↔BLE at 19200 and restored 115200; pre-write serial correlation attempts archived in evidence.
- `stageF_observe_r11.py`: post-restore 600 s observation, 40 TB telemetry checks every 15 s, 10 BLE status checks every 60 s, serial reset/disconnect scan, final independent readback.
- `build_round11_bundle.py`: sanitizes evidence, writes `round11/` bundle, result summary, README, recursive SHA256SUMS.

No credentials, tokens, raw baseline state, NVS, or firmware images are stored here. `env.sh` must be created locally from `.local/test-env.md` with mode 600 and deleted after use. Scripts perform real device configuration/reboots only under explicit authorization and restore routes 2/5/2 + ThingsBoard `21883` + UART 115200 8N1 on failure/end; stop on first device failure.
