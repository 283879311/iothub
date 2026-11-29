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
    try:
        if capture is None:
            return
        if capture.poll() is None:
            capture.terminate()
        try:
            capture.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                capture.kill()
            except Exception:
                return
            try:
                capture.wait(timeout=5)
            except Exception:
                pass
    except Exception:
        # Cleanup must never mask the original exception.
        pass


def start_capture(port, log_path, repo_root, popen=subprocess.Popen,
                  sleep=time.sleep, attempts=40):
    proc = popen([
        sys.executable,
        str(Path(repo_root) / "tools" / "capture_serial.py"),
        port, str(log_path)])
    for _ in range(attempts):
        if Path(log_path).exists():
            return proc
        if proc.poll() is not None:
            _stop_capture(proc)
            raise SystemExit("serial capture exited before opening the port")
        sleep(0.25)
    _stop_capture(proc)
    raise SystemExit("serial capture did not create its log in 10s")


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
    summary = None
    try:
        if ns.serial_log:
            serial_log = Path(ns.serial_log)
        elif ns.serial_port:
            serial_log = out / "serial_soak.log"
            capture = start_capture(ns.serial_port, serial_log,
                                    ns.repo_root)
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
    if summary is not None:
        print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
