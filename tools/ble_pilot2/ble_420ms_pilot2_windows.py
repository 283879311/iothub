"""Pure 1-based window store for the Pilot-2 runtime adapter.

A-batch module: no serial, BLE, ESP-IDF, or device imports.  The store only
validates, copies, freezes, and versions published windows; it never decides
whether a window passes the pilot.
"""
import copy
import math
import threading

WINDOW_FIELDS = ("sent", "recv", "elapsed_s", "loss_pct", "pps", "ok",
                 "partial")


class WindowStoreError(Exception):
    """Base error for WindowStore."""


class WindowValidationError(WindowStoreError):
    """The window is structurally invalid or out of sequence."""


class WindowStoreFrozen(WindowStoreError):
    """The store has been frozen; no new windows may be published."""


class WindowStore:
    def __init__(self):
        self._lock = threading.RLock()
        self._windows = []
        self._version = 0
        self._frozen = False

    @property
    def frozen(self):
        with self._lock:
            return self._frozen

    def window_version(self):
        """Monotonic publish version; reads never change it."""
        with self._lock:
            return self._version

    def next_window_id(self):
        with self._lock:
            return len(self._windows) + 1

    def count(self):
        with self._lock:
            return len(self._windows)

    def publish(self, window):
        """Publish one window.

        The window may carry a ``window`` ID equal to the next expected
        1-based ID, or omit it and let the store assign that ID.  The stored
        copy is isolated from the caller; the returned dict is another copy.
        """
        with self._lock:
            if self._frozen:
                raise WindowStoreFrozen("window store is frozen")
            if not isinstance(window, dict):
                raise WindowValidationError("window must be a dict")
            data = copy.deepcopy(window)
            expected = len(self._windows) + 1
            idx = data.get("window")
            if idx is None:
                data["window"] = expected
            elif type(idx) is not int or idx != expected:
                raise WindowValidationError(
                    f"window id {idx!r} does not match expected {expected}")
            self._validate(data)
            self._windows.append(data)
            self._version += 1
            return copy.deepcopy(data)

    def published_windows(self):
        """Authoritative sequence as an independent deep copy."""
        with self._lock:
            return copy.deepcopy(self._windows)

    def snapshot_windows(self):
        """Evidence snapshot as an independent deep copy."""
        with self._lock:
            return copy.deepcopy(self._windows)

    def freeze(self):
        """Stop accepting new windows; existing data stays readable."""
        with self._lock:
            self._frozen = True

    @staticmethod
    def _validate(w):
        missing = [name for name in WINDOW_FIELDS if name not in w]
        if missing:
            raise WindowValidationError(
                f"missing window fields: {','.join(missing)}")
        if type(w["sent"]) is not int or w["sent"] < 0:
            raise WindowValidationError("sent must be a non-negative int")
        if type(w["recv"]) is not int or w["recv"] < 0:
            raise WindowValidationError("recv must be a non-negative int")
        for name in ("elapsed_s", "loss_pct", "pps"):
            value = w[name]
            if type(value) not in (int, float) or not math.isfinite(value):
                raise WindowValidationError(f"{name} must be finite")
        if w["elapsed_s"] <= 0:
            raise WindowValidationError("elapsed_s must be positive")
        if w["loss_pct"] < 0 or w["loss_pct"] > 100:
            raise WindowValidationError("loss_pct must be within 0..100")
        if w["pps"] < 0:
            raise WindowValidationError("pps must be non-negative")
        if type(w["ok"]) is not bool:
            raise WindowValidationError("ok must be bool")
        if type(w["partial"]) is not bool:
            raise WindowValidationError("partial must be bool")
