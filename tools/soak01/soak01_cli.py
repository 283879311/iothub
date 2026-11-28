#!/usr/bin/env python3
"""Command-line entry point for the SOAK-01 runner."""
from __future__ import annotations

import argparse
import json
import signal
import subprocess
import sys
import time
from pathlib import Path

from soak01_io import P0BleBackend, RealClock, SerialTail
from soak01_runner import Runner, load_config


def _stop_capture(capture):
    if capture is None:
        return
    if capture.poll() is None:
        capture.terminate()
    try:
        capture.wait(timeout=5)
    except subprocess.TimeoutExpired:
        capture.kill()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--params",
                    default=str(Path(__file__).with_name("params.json")))
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--serial-log")
    ap.add_argument("--serial-port")
    ap.add_argument("--tb-jsonl")
    ap.add_argument("--tb-coverage")
    ap.add_argument("--repo-root", default="/home/tc/esp/workspace/iothub")
    ap.add_argument("--addr", default="10:97:BD:D3:65:DA")
    ns = ap.parse_args()

    cfg = load_config(ns.params)
    out = Path(ns.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    capture = None
    try:
        if ns.serial_log:
            serial_log = Path(ns.serial_log)
        elif ns.serial_port:
            serial_log = out / "serial_soak.log"
            capture = subprocess.Popen([
                sys.executable,
                str(Path(ns.repo_root) / "tools" / "capture_serial.py"),
                ns.serial_port, str(serial_log)])
            for _ in range(40):
                if serial_log.exists():
                    break
                if capture.poll() is not None:
                    raise SystemExit(
                        "serial capture exited before opening the port")
                time.sleep(0.25)
            else:
                raise SystemExit(
                    "serial capture did not create its log in 10s")
        else:
            raise SystemExit("--serial-log or --serial-port required")

        telemetry_fn = None
        if ns.tb_jsonl:
            sys.path.insert(0, str(Path(__file__).parent))
            import tb_observer

            def telemetry_fn(ws, we):
                return tb_observer.summarize_jsonl(
                    ns.tb_jsonl, cfg.telemetry_period_s, ws, we,
                    cfg.telemetry_keys or [],
                    cfg.telemetry_e2e_max_loss_pct,
                    cfg.telemetry_max_gap_periods,
                    coverage_path=ns.tb_coverage)

        backend = P0BleBackend(ns.repo_root, ns.addr)
        runner = Runner(cfg, backend, SerialTail(serial_log), RealClock(), out,
                        telemetry_fn, capture)
        signal.signal(signal.SIGTERM,
                      lambda *_: runner.request_stop("sigterm"))
        summary = runner.run()
    finally:
        _stop_capture(capture)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
