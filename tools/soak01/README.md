# SOAK-01 tools (outside repository)

Status: tool development and mock Host tests only. This directory does not
authorize device, serial, BLE, ThingsBoard, flashing, or long-run execution.

## Files

- `soak01_runner.py` — baseline + 6-hour state machine, serial-log tailing,
  BLE session sampling, stop conditions, evidence writer.
- `tb_observer.py` — read-only ThingsBoard REST observer and telemetry
  summarizer. No MQTT session.
- `params.json` — thresholds and expected identity for SOAK-01.
- `tests/` — mock Host tests; no device, serial, BLE, or network access.
- `SHA256SUMS` — hashes of the files above.

## State machine

1. `BASELINE`: 10 minutes. Serial reset or uptime decrease restarts the full
   baseline. Identity, firmware, `build_sha`, partition, MQTT, and normal
   resource lines must hold. Baseline timeout is `baseline_max_s`.
2. `SOAK`: 6 hours from the first successful `device.status` after baseline.
   Reset, uptime decrease, resource stop line, three consecutive session
   failures, MQTT recovery timeout, or sample gap stops immediately.
3. Final telemetry summary:
   - `PASS` only if telemetry is measurable and within thresholds;
   - `PASS_WITH_GAPS` if everything else passed but telemetry is
     `NOT_MEASURABLE`;
   - `FAIL` if telemetry or any runtime criterion fails.

## Serial ownership

The runner never opens the serial port. In production mode it starts
`tools/capture_serial.py` once and tails its log. `capture_serial.py` holds
the port lock; no second reader is allowed. Its open may still reset the
device; that reset is absorbed only by the baseline phase.

## Host tests

```bash
python3 -m unittest discover -s tests -v
```

Expected: 20 tests, all passing. Tests use fake clocks, fake BLE session
callbacks, temporary serial logs, and a fake telemetry summary.

## Production invocation (requires separate authorization; do not run now)

```bash
export IOTHUB_BLE_USER=... IOTHUB_BLE_PASSWORD=...
python3 soak01_runner.py \
  --params params.json \
  --out-dir /tmp/soak01_20261129/run \
  --serial-port /dev/ttyUSB0 \
  --tb-jsonl /tmp/soak01_20261129/tb.jsonl \
  --repo-root /home/tc/esp/workspace/iothub
```

`--serial-log PATH` can replace `--serial-port` when a single capture is
already running. The TB observer is a separate process:

```bash
export TB_USER=... TB_PASSWORD=...
python3 tb_observer.py --base-url <url> --device-id <id> \
  --keys net_mode,uart_baudrate,sta_has_ip \
  --out /tmp/soak01_20261129/tb.jsonl --duration 22200
```

`params.json` has `telemetry_period_s: null`. It must be set to the actual
telemetry period before a run; otherwise telemetry is `NOT_MEASURABLE` and
SOAK-01 cannot be a full `PASS`.

## Evidence

The runner writes `samples.jsonl`, `events.jsonl`, and `summary.json` in the
output directory. No credentials or tokens are written. Raw evidence stays
outside the repository; archiving it requires separate authorization.

## Known limits

- 60 s sampling can miss short MQTT/BLE events; serial events are the
  supplemental event-level evidence.
- `outbox` is not used as proof of MQTT disconnect.
- Device-side telemetry publish gap is `NOT_MEASURABLE` without a trusted
  counter.
- BLE sessions are connect/read/disconnect every 60 s by design; planned
  session ends are not failures.
