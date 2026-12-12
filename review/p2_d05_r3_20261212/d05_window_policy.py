"""D-05 Host window evaluation and failure-evidence persistence.

Pure Host module: no BLE, serial, ping, or device imports.  It evaluates the
window dictionaries produced by LoadSession and writes per-window records
atomically, including failed windows.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
from pathlib import Path

PPS_MIN = 95.0
PPS_MAX = 105.0
PROCESS_COUNT = 2
PACKETS_PER_PROC = 500
LOSS_TOLERANCE = 0.001
WINDOW_ELAPSED_TOLERANCE_S = 0.05


def _loss(sent, recv):
    return round(((sent - recv) * 100.0 / sent) if sent else 100.0, 3)


def _fail(record, reason, reasons):
    record["status"] = "FAIL"
    record["failure_reason"] = reason
    record["reasons"] = reasons
    return record


def evaluate_window(window, expected_index, *, start_mono=None, end_mono=None):
    """Return a complete record; never raises for malformed window data."""
    record = {
        "window": expected_index,
        "status": "PASS",
        "failure_reason": None,
        "window_start_mono": start_mono,
        "window_end_mono": end_mono,
        "window_elapsed_s": None,
        "sent": None,
        "recv": None,
        "pps": None,
        "partial": None,
        "processes": [],
        "reasons": [],
    }
    reasons = record["reasons"]
    if not isinstance(window, dict):
        return _fail(record, "WINDOW_NOT_OBJECT", reasons)
    if window.get("window") != expected_index:
        reasons.append("WINDOW_ID_MISMATCH")
    record["sent"] = window.get("sent")
    record["recv"] = window.get("recv")
    partial = window.get("partial")
    record["partial"] = partial
    if type(partial) is not bool or partial is not False:
        reasons.append("PARTIAL_MISSING_OR_TRUE")

    raw_processes = window.get("processes")
    if not isinstance(raw_processes, list):
        reasons.append("PROCESSES_NOT_LIST")
        raw_processes = []
    if len(raw_processes) != PROCESS_COUNT:
        reasons.append("PROCESS_COUNT_NOT_2")
    processes = []
    for proc in raw_processes:
        if not isinstance(proc, dict):
            reasons.append("PROCESS_NOT_OBJECT")
            continue
        item = dict(proc)
        sent = item.get("sent")
        recv = item.get("recv")
        loss = item.get("loss_pct")
        if type(sent) is not int or type(recv) is not int:
            reasons.append("PROCESS_COUNTS_MISSING")
        else:
            if sent != PACKETS_PER_PROC:
                reasons.append("PROCESS_SENT_NOT_500")
            if recv < 0 or recv > sent:
                reasons.append("PROCESS_RECV_RANGE")
                item["loss_pct"] = None
            else:
                expected_loss = _loss(sent, recv)
                if loss is None:
                    item["loss_pct"] = expected_loss
                    item["loss_pct_source"] = "DERIVED_FROM_SENT_RECV"
                elif type(loss) not in (int, float) or not math.isfinite(
                        float(loss)):
                    reasons.append("PROCESS_LOSS_NONFINITE")
                    item["loss_pct"] = None
                elif abs(float(loss) - expected_loss) > LOSS_TOLERANCE:
                    reasons.append("PROCESS_LOSS_INCONSISTENT")
                    item["loss_pct"] = loss
                else:
                    item["loss_pct"] = loss
                    item.setdefault("loss_pct_source", "LOAD_SESSION")
        processes.append(item)
    record["processes"] = processes

    if type(record["sent"]) is not int or type(record["recv"]) is not int:
        reasons.append("AGGREGATE_COUNTS_MISSING")
    else:
        sum_sent = sum(p.get("sent", 0) for p in processes
                       if type(p.get("sent")) is int)
        sum_recv = sum(p.get("recv", 0) for p in processes
                       if type(p.get("recv")) is int)
        if record["sent"] != sum_sent:
            reasons.append("AGGREGATE_SENT_MISMATCH")
        if record["recv"] != sum_recv:
            reasons.append("AGGREGATE_RECV_MISMATCH")
        if record["sent"] != PROCESS_COUNT * PACKETS_PER_PROC:
            reasons.append("AGGREGATE_SENT_NOT_1000")

    elapsed = window.get("elapsed_s")
    if start_mono is None or end_mono is None:
        reasons.append("WINDOW_TIME_MISSING")
    elif (type(start_mono) not in (int, float) or
          type(end_mono) not in (int, float) or
          not math.isfinite(float(start_mono)) or
          not math.isfinite(float(end_mono)) or
          end_mono <= start_mono):
        reasons.append("WINDOW_TIME_INVALID")
    else:
        measured = float(end_mono) - float(start_mono)
        record["window_elapsed_s"] = round(measured, 6)
        if (type(elapsed) not in (int, float) or
                not math.isfinite(float(elapsed)) or elapsed <= 0):
            reasons.append("WINDOW_ELAPSED_MISSING")
        elif abs(float(elapsed) - measured) > WINDOW_ELAPSED_TOLERANCE_S:
            reasons.append("WINDOW_ELAPSED_INCONSISTENT")
        if type(record["sent"]) is int and measured > 0:
            pps = record["sent"] / measured
            record["pps"] = round(pps, 2)
            if not (PPS_MIN <= pps <= PPS_MAX):
                reasons.append("PPS_OUT_OF_RANGE")
        else:
            reasons.append("PPS_UNCOMPUTABLE")

    if reasons:
        return _fail(record, reasons[0], reasons)
    return record


def atomic_write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2,
                      sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _write_or_mark(out_dir, record):
    try:
        write_window_record(out_dir, record)
    except Exception as exc:  # noqa: BLE001
        record["status"] = "FAIL"
        record["failure_reason"] = "WINDOW_WRITE_FAILED"
        record["write_error"] = type(exc).__name__
        record["reasons"].append("WINDOW_WRITE_FAILED")
    return record


def not_run_record(index, reason="WINDOW_NOT_REACHED"):
    return {
        "window": index,
        "status": "NOT_RUN",
        "failure_reason": reason,
        "window_start_mono": None,
        "window_end_mono": None,
        "window_elapsed_s": None,
        "sent": None,
        "recv": None,
        "pps": None,
        "partial": None,
        "processes": [],
        "reasons": [reason],
    }


def write_window_record(out_dir, record):
    path = Path(out_dir) / f"d05_window_{record['window']:02d}.json"
    atomic_write_json(path, record)
    return path


def summarize(records, window_count=3, cleanup_errors=None,
              ble_close_error=None, run_error=None):
    records = list(records)
    present = {r["window"] for r in records}
    for index in range(1, window_count + 1):
        if index not in present:
            records.append(not_run_record(index))
    records.sort(key=lambda r: r["window"])
    failed = [r for r in records if r["status"] != "PASS"]
    cleanup_errors = list(cleanup_errors or [])
    summary = {
        "status": ("PASS" if not failed and not cleanup_errors and
                   not ble_close_error and not run_error else "FAIL"),
        "window_count": window_count,
        "windows": records,
        "failed_windows": [r["window"] for r in failed],
        "cleanup_errors": cleanup_errors,
        "ble_close_error": ble_close_error,
        "run_error": run_error,
    }
    return summary


def run_windows(load, out_dir, window_count=3, wait_timeout=15.0,
                window_times=None):
    """Consume up to N windows, persist each immediately, never raise for data.

    load must expose wait_next_window(timeout).  The caller owns start/fence/
    stop; this function only records windows and writes the summary.
    """
    records = []
    times = window_times if window_times is not None else getattr(
        load, "window_times", [])
    time_pos = 0
    for index in range(1, window_count + 1):
        window = load.wait_next_window(wait_timeout)
        start_mono = end_mono = None
        if window is not None and time_pos < len(times):
            start_mono, end_mono = times[time_pos]
            time_pos += 1
        if window is None:
            record = not_run_record(index, "WINDOW_MISSING")
            records.append(_write_or_mark(out_dir, record))
            for remaining in range(index + 1, window_count + 1):
                records.append(_write_or_mark(
                    out_dir, not_run_record(remaining, "WINDOW_NOT_REACHED")))
            break
        record = evaluate_window(
            window, index, start_mono=start_mono, end_mono=end_mono)
        records.append(_write_or_mark(out_dir, record))
        if record["status"] != "PASS":
            for remaining in range(index + 1, window_count + 1):
                records.append(_write_or_mark(
                    out_dir, not_run_record(remaining, "WINDOW_NOT_REACHED")))
            break
    summary = summarize(records, window_count)
    atomic_write_json(Path(out_dir) / "d05_load_windows.json", summary)
    return summary


def finalize_summary(out_dir, summary, cleanup_errors=None,
                     ble_close_error=None, run_error=None):
    final = summarize(
        summary.get("windows", []),
        summary.get("window_count", 3),
        cleanup_errors=cleanup_errors,
        ble_close_error=ble_close_error,
        run_error=run_error,
    )
    atomic_write_json(Path(out_dir) / "d05_load_windows.json", final)
    return final
