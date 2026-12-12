"""SerialSession adapter for Pilot-2 B batch.

The session owns exactly one reader thread and one pyserial open.  The parser
is armed at open so BLE can read the current session generation/policy before
the campaign baseline; SerialSession.arm() records the campaign evidence
baseline and excludes pre-arm counters/events from poll_fault/evidence.

No pyserial import lives here; the transport is injected.
"""
import os
import threading
import time

from ble_420ms_pilot2_logparse import SerialLogParser


class SerialSessionError(Exception):
    pass


class SerialSession:
    def __init__(self, transport, parser=None, log_path=None,
                 boot_wait_s=6.0, reader_poll_s=0.2, arm_timeout_s=1.0):
        self._transport = transport
        self._parser = parser or SerialLogParser()
        self._log_path = log_path
        self._boot_wait_s = boot_wait_s
        self._reader_poll_s = reader_poll_s
        self._arm_timeout_s = arm_timeout_s
        self._cond = threading.Condition(threading.RLock())
        self._stop = threading.Event()
        self._reader = None
        self._log = None
        self._open_attempted = False
        self._opened = False
        self._error = ""
        self._baseline = None
        self._arm_mono = None
        self._expect_operator_end = False
        self._read_in_flight = False
        self._processing = False
        self._pause = False

    def open(self):
        with self._cond:
            if self._open_attempted:
                raise SerialSessionError("serial session already opened")
            self._open_attempted = True
        self._transport.open()
        try:
            if self._log_path:
                self._log = open(self._log_path, "wb")
        except Exception:
            try:
                self._transport.close()
            except Exception:  # noqa: BLE001
                pass
            raise
        self._parser.arm()
        self._stop.clear()
        self._reader = threading.Thread(target=self._reader_loop,
                                        name="pilot-serial", daemon=True)
        self._reader.start()
        if self._boot_wait_s:
            time.sleep(self._boot_wait_s)
        with self._cond:
            self._opened = True

    def arm(self):
        pending = getattr(self._transport, "pending", None)
        if pending is None:
            raise SerialSessionError("transport pending unavailable")
        deadline = time.monotonic() + self._arm_timeout_s
        with self._cond:
            try:
                while True:
                    self._pause = True
                    while self._read_in_flight or self._processing:
                        if time.monotonic() >= deadline:
                            raise SerialSessionError(
                                "serial arm barrier timeout")
                        self._cond.wait(0.01)
                    try:
                        pending_count = pending()
                    except Exception as exc:  # noqa: BLE001
                        raise SerialSessionError(
                            f"transport pending failed:{type(exc).__name__}")
                    if pending_count <= 0:
                        if self._error:
                            raise SerialSessionError(
                                f"serial reader error:{self._error}")
                        if (self._reader is None or
                                not self._reader.is_alive()):
                            raise SerialSessionError(
                                "serial reader not alive")
                        self._baseline = self._parser.evidence()
                        self._arm_mono = time.monotonic()
                        return
                    self._pause = False
                    self._cond.notify_all()
                    if time.monotonic() >= deadline:
                        raise SerialSessionError(
                            "serial arm barrier timeout")
                    self._cond.wait(0.01)
            finally:
                self._pause = False
                self._cond.notify_all()

    def disarm(self):
        # Keep the parser armed until close so a trailing partial line can be
        # flushed; campaign evidence already has its baseline.
        pass

    def expect_operator_end(self):
        self._expect_operator_end = True

    def wait_disconnect(self, timeout):
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                event = self._last_disconnect_locked()
                if event is not None:
                    return event
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._cond.wait(min(0.05, remaining))

    def last_disconnect(self):
        with self._cond:
            return self._last_disconnect_locked()

    def current_generation(self):
        with self._cond:
            return self._parser.current_generation()

    def policy(self):
        with self._cond:
            return self._parser.policy()

    def poll_fault(self):
        with self._cond:
            if self._error:
                return {"kind": "serial_error", "error": self._error}
            evidence = self._parser.evidence()
            base = self._baseline or {}
            if self._delta(evidence, base, "update_requested") > 0:
                return {"kind": "update_requested",
                        "gen": evidence.get("current_generation")}
            if self._delta(evidence, base, "conn_update_count") > 0:
                return {"kind": "conn_update",
                        "gen": evidence.get("current_generation")}
            if self._delta(evidence, base, "ll_timeout_count") > 0:
                return {"kind": "ll_timeout",
                        "gen": evidence.get("current_generation")}
            if self._campaign_session_count(evidence, base) > 1:
                return {"kind": "second_session",
                        "gen": evidence.get("current_generation")}
            if self._delta(evidence, base, "reset_count") > 0:
                return {"kind": "reset",
                        "gen": evidence.get("current_generation")}
            wifi = self._campaign_wifi(evidence)
            if wifi:
                return {"kind": "wifi_event",
                        "gen": evidence.get("current_generation"),
                        "event": wifi[0].get("event")}
            return None

    def evidence(self):
        with self._cond:
            evidence = self._parser.evidence()
            base = self._baseline or {}
            return {
                "update_requested": self._delta(
                    evidence, base, "update_requested"),
                "conn_update_count": self._delta(
                    evidence, base, "conn_update_count"),
                "ll_timeout_count": self._delta(
                    evidence, base, "ll_timeout_count"),
                "session_count": self._campaign_session_count(
                    evidence, base),
                "reset_count": self._delta(
                    evidence, base, "reset_count"),
                "wifi_events": self._campaign_wifi(evidence),
                "current_generation": evidence.get("current_generation"),
                "serial_log_path": self._log_path or "",
            }

    def close(self):
        errors = []
        with self._cond:
            self._stop.set()
            self._cond.notify_all()
        if self._reader is not None:
            self._reader.join(timeout=5.0)
            if self._reader.is_alive():
                errors.append("reader_join_timeout")
        try:
            self._parser.flush()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"parser_flush:{type(exc).__name__}")
        if self._log is not None:
            try:
                self._log.flush()
                os.fsync(self._log.fileno())
            except Exception as exc:  # noqa: BLE001
                errors.append(f"log_fsync:{type(exc).__name__}")
            try:
                self._log.close()
            except Exception as exc:  # noqa: BLE001
                errors.append(f"log_close:{type(exc).__name__}")
            self._log = None
        try:
            self._transport.close()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"transport_close:{type(exc).__name__}")
        with self._cond:
            self._opened = False
        return ";".join(errors)

    # ------------------------------------------------------------- internals
    def _reader_loop(self):
        while not self._stop.is_set():
            with self._cond:
                while self._pause and not self._stop.is_set():
                    self._cond.wait(0.05)
                if self._stop.is_set():
                    return
                self._read_in_flight = True
            try:
                data = self._transport.read(4096, self._reader_poll_s)
            except Exception as exc:  # noqa: BLE001
                with self._cond:
                    self._read_in_flight = False
                    self._error = f"{type(exc).__name__}:{exc}"
                    self._cond.notify_all()
                return
            with self._cond:
                self._read_in_flight = False
                if data:
                    self._processing = True
                    try:
                        if self._log is not None:
                            try:
                                self._log.write(data)
                                self._log.flush()
                            except Exception as exc:  # noqa: BLE001
                                self._error = (
                                    f"log_write:{type(exc).__name__}")
                        self._parser.feed(data.decode("utf-8", "replace"))
                    except Exception as exc:  # noqa: BLE001
                        self._error = f"parser:{type(exc).__name__}"
                        self._processing = False
                        self._cond.notify_all()
                        return
                    self._processing = False
                self._cond.notify_all()

    def _last_disconnect_locked(self):
        if self._arm_mono is None:
            return None
        event = self._parser.last_disconnect()
        if event is None:
            return None
        if event.get("mono", 0) < self._arm_mono:
            return None
        current = self._parser.current_generation()
        if current is None or event.get("gen") != current:
            return None
        return event

    def _campaign_wifi(self, evidence):
        events = evidence.get("wifi_events", [])
        if self._arm_mono is None:
            return events
        return [event for event in events
                if event.get("mono", 0) >= self._arm_mono]

    @staticmethod
    def _delta(evidence, base, key):
        return max(0, int(evidence.get(key, 0)) - int(base.get(key, 0)))

    @staticmethod
    def _campaign_session_count(evidence, base):
        count = int(evidence.get("session_count", 0))
        base_count = int(base.get("session_count", 0))
        if count > 1 and count > base_count:
            return 2
        return 1
