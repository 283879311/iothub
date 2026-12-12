"""LoadSession adapter for Pilot-2 B batch.

Injected PingRunner and WindowStore keep this module free of serial/BLE/device
imports.  A worker thread runs 10-second windows, publishes 1-based windows,
and owns fence/stop.  The Host still decides PASS/FAIL from the evidence.
"""
import re
import signal
import threading
import time

from ble_420ms_pilot2_policy import window_ok
from ble_420ms_pilot2_windows import WindowStore

PACKETS_PER_PROC = 500
PING_INTERVAL = 0.019
PAYLOAD = 1400
PING_RE = re.compile(r"(\d+) packets transmitted, (\d+) received")


class LoadSessionError(Exception):
    pass


class LoadSession:
    def __init__(self, ping_runner, store=None, window_seconds=10.0,
                 packets_per_proc=PACKETS_PER_PROC,
                 interval=PING_INTERVAL, payload=PAYLOAD,
                 partial_timeout=2.0, clock=None,
                 stop_join_timeout_s=5.0, stop_kill_timeout_s=2.0):
        self._runner = ping_runner
        self._store = store or WindowStore()
        self._window_seconds = window_seconds
        self._packets = packets_per_proc
        self._interval = interval
        self._payload = payload
        self._partial_timeout = partial_timeout
        self._clock = clock or time
        self._stop_join_timeout_s = stop_join_timeout_s
        self._stop_kill_timeout_s = stop_kill_timeout_s
        self._cond = threading.Condition(threading.RLock())
        self._thread = None
        self._started = False
        self._stop = False
        self._fence = False
        self._fault = None
        self._error = ""
        self._target = None
        self._delivered = 0
        self._current_handles = []
        self._current_active = False

    def start(self, target_ip):
        with self._cond:
            if self._started:
                raise LoadSessionError("load session already started")
            self._started = True
            self._target = target_ip
            self._stop = False
            self._fence = False
            self._thread = threading.Thread(target=self._worker,
                                            name="pilot-load", daemon=True)
            self._thread.start()

    def wait_next_window(self, timeout):
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                if self._store.count() > self._delivered:
                    windows = self._store.published_windows()
                    window = windows[self._delivered]
                    self._delivered += 1
                    return window
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._cond.wait(min(0.05, remaining))

    def poll_fault(self):
        with self._cond:
            if self._error:
                return {"kind": "load_error", "error": self._error}
            return dict(self._fault) if self._fault else None

    def fence_window(self, timeout):
        deadline = time.monotonic() + timeout
        with self._cond:
            self._fence = True
            self._cond.notify_all()
            while self._current_active and time.monotonic() < deadline:
                self._cond.wait(min(0.05, max(0.0, deadline -
                                                   time.monotonic())))
            if self._current_active:
                for handle in list(self._current_handles):
                    try:
                        self._runner.signal(handle, signal.SIGINT)
                    except Exception:  # noqa: BLE001
                        pass
                extra = time.monotonic() + self._partial_timeout
                while self._current_active and time.monotonic() < extra:
                    self._cond.wait(min(0.05, max(0.0, extra -
                                                       time.monotonic())))
            if self._current_active:
                return None
            self._store.freeze()
            windows = self._store.published_windows()
            return windows[-1] if windows else None

    def published_windows(self):
        return self._store.published_windows()

    def snapshot_windows(self):
        return self._store.snapshot_windows()

    def window_version(self):
        return self._store.window_version()

    def stop_and_join(self):
        with self._cond:
            self._stop = True
            self._fence = True
            for handle in list(self._current_handles):
                try:
                    self._runner.signal(handle, signal.SIGINT)
                except Exception:  # noqa: BLE001
                    pass
            self._cond.notify_all()
        errors = []
        if self._thread is not None:
            self._thread.join(timeout=self._stop_join_timeout_s)
            if self._thread.is_alive():
                with self._cond:
                    for handle in list(self._current_handles):
                        try:
                            self._runner.kill(handle)
                        except Exception:  # noqa: BLE001
                            pass
                self._thread.join(timeout=self._stop_kill_timeout_s)
            if self._thread.is_alive():
                errors.append("load_worker_join_timeout")
                return ";".join(errors)
        self._store.freeze()
        if self._error:
            errors.append(f"load_error:{self._error}")
        return ";".join(errors)

    # ------------------------------------------------------------- internals
    def _worker(self):
        while True:
            with self._cond:
                if self._stop or self._fence:
                    return
                if self._store.frozen:
                    return
                self._current_active = True
                self._current_handles = []
            window = None
            try:
                window = self._run_window()
            except Exception as exc:  # noqa: BLE001
                with self._cond:
                    self._error = f"{type(exc).__name__}:{exc}"
                    self._cond.notify_all()
                return
            with self._cond:
                if window is not None:
                    try:
                        stored = self._store.publish(window)
                    except Exception as exc:  # noqa: BLE001
                        self._error = f"publish:{type(exc).__name__}"
                        self._cond.notify_all()
                        return
                    if not stored["partial"] and not stored["ok"]:
                        self._fault = {"kind": "load_window",
                                       "window": stored["window"]}
                    elif stored["partial"] and not self._fence and not self._stop:
                        self._fault = {"kind": "load_window",
                                       "window": stored["window"]}
                self._current_active = False
                self._current_handles = []
                self._cond.notify_all()
            with self._cond:
                if self._fault is not None or self._stop or self._fence:
                    return

    def _run_window(self):
        commands = self._ping_commands()
        started = self._clock.monotonic()
        handles = []
        try:
            for command in commands:
                handles.append(self._runner.start(command))
                with self._cond:
                    self._current_handles = list(handles)
            outputs = []
            for handle in handles:
                output = self._runner.wait(
                    handle, self._window_seconds + 5.0)
                if isinstance(output, bytes):
                    output = output.decode("utf-8", "replace")
                outputs.append(output or "")
        except Exception:
            for handle in handles:
                try:
                    self._runner.kill(handle)
                except Exception:  # noqa: BLE001
                    pass
            raise
        elapsed = self._clock.monotonic() - started
        processes = []
        for output in outputs:
            sent, recv = self._parse_ping(output)
            processes.append({"sent": sent, "recv": recv,
                              "elapsed_s": round(elapsed, 3)})
        sent = sum(item["sent"] for item in processes)
        recv = sum(item["recv"] for item in processes)
        partial = sent < 2 * self._packets
        pps = sent / elapsed if elapsed > 0 else 0.0
        loss_pct = ((sent - recv) * 100.0 / sent) if sent else 100.0
        ok = (not partial and sent == 2 * self._packets and
              window_ok(sent, elapsed))
        return {
            "sent": sent,
            "recv": recv,
            "elapsed_s": round(elapsed, 3),
            "loss_pct": round(loss_pct, 3),
            "pps": round(pps, 2),
            "ok": bool(ok),
            "partial": bool(partial),
            "processes": processes,
        }

    def _ping_commands(self):
        return [
            ["ping", "-n", "-c", str(self._packets),
             "-i", str(self._interval), "-s", str(self._payload),
             "-W", "1", "-q", self._target]
            for _ in range(2)
        ]

    @staticmethod
    def _parse_ping(output):
        sent = recv = 0
        for line in output.splitlines():
            match = PING_RE.search(line)
            if match:
                sent = int(match.group(1))
                recv = int(match.group(2))
        return sent, recv
