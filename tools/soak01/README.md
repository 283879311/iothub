# SOAK-01 tools (outside repository), Rev.2

Status: tool development and mock Host tests only. This directory does not
authorize device, serial, BLE, ThingsBoard, flashing, or long-run execution.
The real BLE, serial-capture, and REST paths have not been exercised against a
device or server in this environment.

## Files

- `soak01_runner.py` — baseline + 6-hour state machine, evidence writer.
- `soak01_io.py` — clocks, serial-log tail, BLE backend.
- `tb_observer.py` — read-only ThingsBoard REST observer and telemetry
  summarizer. No MQTT session.
- `params.json` — thresholds and expected identity for SOAK-01.
- `tests/` — mock Host tests; no device, serial, BLE, or network access.
- `SHA256SUMS` — hashes of all delivered source and test files.

## Clocks

- Monotonic time is used only for local scheduling, timeouts, and baseline /
  window durations.
- Unix wall time is used for sample timestamps, window boundaries passed to
  the telemetry summarizer, and all cross-process evidence.
- `window_start_wall` / `window_end_wall` are the values sent to
  `tb_observer`; telemetry points are Unix seconds.

## State machine

1. `BASELINE`: 10 minutes. Serial reset, any uptime decrease, or a change of
   `reset_reason` restarts the full baseline. Identity, firmware, `build_sha`,
   `ota_state=valid`, MQTT, and normal resource lines must hold.
2. `SOAK`: 6 hours from the first successful `device.status` after baseline.
   Reset, uptime decrease, `reset_reason` change, capture process exit,
   serial-log stall, resource stop line, BLE failure limits, MQTT recovery
   timeout, or sample gap stops immediately.
3. Final telemetry summary:
   - `PASS` only if the device publish count and end-to-end gap are measurable
     and within thresholds;
   - `PASS_WITH_GAPS` if runtime criteria pass but telemetry is
     `NOT_MEASURABLE`;
   - `FAIL` if any runtime or observed server telemetry criterion fails.

## Serial ownership and capture health

The runner never opens the serial port. In production mode it starts
`tools/capture_serial.py` once and tails its log. It checks the capture
process every cycle; exit or non-growing log beyond `serial_stall_s` stops with
`INCOMPLETE`. `capture_serial.py` holds the port lock; no second reader is
allowed. Its open may reset the device; that is absorbed only by the baseline.

## BLE sampling

- Every 60 s: connect → login → read → disconnect. Planned disconnects are not
  failures.
- Connection, login, and read failures are counted with their stage and
  duration.
- Total failures `>= max_failed_sessions` or consecutive failures
  `>= max_consecutive_failures` stop immediately.
- Recovery after a failure must be `<= ble_recovery_s` (default 30 s).

## MQTT evidence

- Periodic `mqtt_connected` samples.
- `mqtt_last_error` transitions are recorded as suspected events.
- Serial `MQTT_EVENT_DISCONNECTED` / `MQTT_EVENT_CONNECTED` / restart lines are
  event-level evidence.
- 60 s sampling can miss short outages; the summary reports confirmed,
  suspected, and unknown intervals instead of treating "not sampled" as "no
  disconnect". `outbox` is not used as disconnect proof.

## Telemetry

Three gaps are kept distinct:

- device-side publish gap: requires a trusted device counter; otherwise
  `NOT_MEASURABLE`;
- server receive gap: expected count minus TB received points;
- end-to-end gap: measurable only when the device publish count exists;
  otherwise `NOT_MEASURABLE`.

Without a device publish counter, a real run can at best be
`PASS_WITH_GAPS`; it cannot be a full telemetry PASS. The observer writes a
coverage file; missing coverage, query errors, or truncated results make
telemetry `NOT_MEASURABLE`. REST requires HTTPS by default; `--allow-http` is
only for local tests.

## Host tests

```bash
python3 -m unittest discover -s tests -v
```

Expected: 38 tests, all passing. They use fake clocks, fake BLE callbacks,
temporary serial logs, a fake capture process, and mock telemetry summaries.

## Production invocation (requires separate authorization; do not run now)

```bash
# Set IOTHUB_BLE_USER and IOTHUB_BLE_PASSWORD in the shell first.
python3 soak01_runner.py \
  --params params.json \
  --out-dir /tmp/soak01_20261129/run \
  --serial-port /dev/ttyUSB0 \
  --tb-jsonl /tmp/soak01_20261129/tb.jsonl \
  --tb-coverage /tmp/soak01_20261129/tb_coverage.json \
  --repo-root /home/tc/esp/workspace/iothub
```

`--serial-log PATH` can replace `--serial-port` when a single capture is
already running. The TB observer is a separate process:

```bash
# Set TB_USER and TB_PASSWORD in the shell first.
python3 tb_observer.py --base-url <https-url> --device-id <id> \
  --keys net_mode,uart_baudrate,sta_has_ip \
  --out /tmp/soak01_20261129/tb.jsonl \
  --coverage-out /tmp/soak01_20261129/tb_coverage.json \
  --duration 22200
```

`params.json` has `telemetry_period_s: null`. It must be set to the actual
telemetry period before a run; otherwise telemetry is `NOT_MEASURABLE`.

## Evidence

The runner writes `samples.jsonl`, `events.jsonl`, and `summary.json` in the
output directory. Evidence write failure cannot produce PASS. No credentials
or tokens are written. Raw evidence stays outside the repository; archiving it
requires separate authorization.

## Known limits

- 60 s sampling can miss short MQTT/BLE events; serial events are the
  supplemental event-level evidence.
- Device-side telemetry publish gap is `NOT_MEASURABLE` without a trusted
  counter, so a real run is expected to be `PASS_WITH_GAPS` at best.
- The BLE backend and REST observer have not been exercised against real
  hardware/services in this environment.
