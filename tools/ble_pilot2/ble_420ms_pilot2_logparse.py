"""Pure serial-log parser for the Pilot-2 runtime adapter.

A-batch module: no pyserial, BLE, ESP-IDF, or device imports.  It accepts
text chunks, buffers partial lines, and exposes structured events, evidence,
and parse issues.  It does not decide pilot PASS/FAIL.
"""
import copy
import re
import time

SESSION_RE = re.compile(r"session begin gen=(\d+) conn=(\d+)")
CENTRAL_RE = re.compile(r"central connected \(gen=(\d+) conn")
POLICY_RE = re.compile(
    r"conn params policy: gen=(\d+) status=(\w+) legal=(\d) "
    r"preference_met=(\d) itvl=(\d+)ms lat=(\d+) sup=(\d+)ms")
UPDATE_REQ_RE = re.compile(
    r"update request gen=(\d+) requested=1 rc=(-?\d+)")
CONN_UPDATE_RE = re.compile(
    r"conn update \(gen=(\d+) status=0x([0-9a-fA-F]+)")
DISCONNECT_RE = re.compile(
    r"central disconnected \(gen=(\d+) reason=0x([0-9a-fA-F]+)\)")

WIFI_NEEDLES = ("STA disconnected", "netcheck fail",
                "MQTT_EVENT_DISCONNECTED")
KNOWN_PREFIXES = (
    "session begin",
    "central connected",
    "conn params policy",
    "update request",
    "conn update (",
    "central disconnected",
    "STA disconnected",
    "netcheck fail",
    "MQTT_EVENT_DISCONNECTED",
)


class SerialLogParser:
    def __init__(self):
        self._armed = False
        self._buf = ""
        self._gen = None
        self._session_count = 0
        self._policy = None
        self._last_disconnect = None
        self._update_requested = 0
        self._conn_update_count = 0
        self._ll_timeout_count = 0
        self._reset_count = 0
        self._wifi_events = []
        self._issues = []
        self._events = []

    def arm(self):
        """Start a campaign; discard anything buffered before it."""
        self._armed = True
        self._buf = ""
        self._gen = None
        self._session_count = 0
        self._policy = None
        self._last_disconnect = None
        self._update_requested = 0
        self._conn_update_count = 0
        self._ll_timeout_count = 0
        self._reset_count = 0
        self._wifi_events = []
        self._issues = []
        self._events = []

    def disarm(self):
        self._armed = False

    def feed(self, text, mono=None):
        """Feed a text chunk; return events parsed from complete lines."""
        if not self._armed:
            return []
        if not isinstance(text, str):
            self._issue(repr(text), "non_text_chunk", mono)
            return []
        if mono is None:
            mono = time.monotonic()
        self._buf += text
        lines = self._buf.split("\n")
        self._buf = lines.pop()
        events = []
        for raw in lines:
            line = raw.rstrip("\r")
            if not line:
                continue
            event = self._process(line, mono)
            if event is not None:
                events.append(event)
        return events

    def flush(self, mono=None):
        """Process a trailing partial line (call before closing the reader)."""
        if not self._armed or not self._buf:
            return []
        line = self._buf.rstrip("\r")
        self._buf = ""
        event = self._process(line, mono)
        return [event] if event is not None else []

    def current_generation(self):
        return self._gen

    def policy(self):
        return copy.deepcopy(self._policy) if self._policy else None

    def last_disconnect(self):
        return (copy.deepcopy(self._last_disconnect)
                if self._last_disconnect else None)

    def evidence(self):
        return {
            "update_requested": self._update_requested,
            "conn_update_count": self._conn_update_count,
            "ll_timeout_count": self._ll_timeout_count,
            "session_count": self._session_count,
            "reset_count": self._reset_count,
            "wifi_events": copy.deepcopy(self._wifi_events),
            "current_generation": self._gen,
        }

    def issues(self):
        return copy.deepcopy(self._issues)

    def events(self):
        return copy.deepcopy(self._events)

    # ------------------------------------------------------------- internals
    def _process(self, line, mono):
        for needle in WIFI_NEEDLES:
            if needle in line:
                event = self._event("wifi_event", line, mono,
                                    event=needle)
                self._wifi_events.append({
                    "event": needle,
                    "line": line,
                    "mono": mono,
                })
                return event
        if "ESP-ROM" in line or "rst:0x" in line:
            self._reset_count += 1
            return self._event("reset", line, mono)

        match = SESSION_RE.search(line)
        if match:
            gen = int(match.group(1))
            if not self._valid_gen(gen):
                self._issue(line, "invalid_generation", mono)
                return None
            if self._gen is None:
                self._session_count = 1
            elif gen == self._gen:
                self._issue(line, "duplicate_session_begin", mono)
                return None
            elif gen < self._gen:
                self._issue(line, "stale_generation", mono)
                return None
            else:
                self._policy = None
                self._last_disconnect = None
                self._session_count += 1
            self._gen = gen
            return self._event("session_begin", line, mono, gen=gen,
                               conn=int(match.group(2)))

        match = CENTRAL_RE.search(line)
        if match:
            gen = int(match.group(1))
            if not self._valid_gen(gen):
                self._issue(line, "invalid_generation", mono)
                return None
            if self._gen is None:
                self._issue(line, "session_missing", mono)
                return None
            if gen != self._gen:
                self._issue(line, "generation_mismatch", mono)
                return None
            return self._event("central_connected", line, mono, gen=gen)

        match = POLICY_RE.search(line)
        if match:
            gen = int(match.group(1))
            if not self._valid_gen(gen):
                self._issue(line, "invalid_generation", mono)
                return None
            if gen != self._gen:
                self._issue(line, "stale_generation", mono)
                return None
            policy = {
                "gen": gen,
                "status": match.group(2),
                "legal": int(match.group(3)),
                "preference_met": int(match.group(4)),
                "itvl_ms": int(match.group(5)),
                "latency": int(match.group(6)),
                "sup_ms": int(match.group(7)),
            }
            self._policy = policy
            return self._event("policy", line, mono, **policy)

        match = UPDATE_REQ_RE.search(line)
        if match:
            gen = int(match.group(1))
            if not self._valid_gen(gen):
                self._issue(line, "invalid_generation", mono)
                return None
            if gen != self._gen:
                self._issue(line, "stale_generation", mono)
                return None
            self._update_requested += 1
            return self._event("update_request", line, mono, gen=gen,
                               rc=int(match.group(2)))

        match = CONN_UPDATE_RE.search(line)
        if match:
            gen = int(match.group(1))
            if not self._valid_gen(gen):
                self._issue(line, "invalid_generation", mono)
                return None
            if gen != self._gen:
                self._issue(line, "stale_generation", mono)
                return None
            self._conn_update_count += 1
            return self._event("conn_update", line, mono, gen=gen,
                               status=int(match.group(2), 16))

        match = DISCONNECT_RE.search(line)
        if match:
            gen = int(match.group(1))
            reason = int(match.group(2), 16)
            if not self._valid_gen(gen):
                self._issue(line, "invalid_generation", mono)
                return None
            if gen != self._gen:
                self._issue(line, "stale_generation", mono)
                return None
            self._last_disconnect = {
                "gen": gen,
                "reason": reason,
                "mono": mono,
                "line": line,
            }
            if reason == 0x222:
                self._ll_timeout_count += 1
            return self._event("disconnected", line, mono, gen=gen,
                               reason=reason)

        for prefix in KNOWN_PREFIXES:
            if prefix in line:
                self._issue(line, f"malformed:{prefix}", mono)
                return None
        return None

    def _event(self, kind, line, mono, **fields):
        event = {"kind": kind, "line": line, "mono": mono}
        event.update(fields)
        self._events.append(event)
        return event

    def _issue(self, line, reason, mono):
        if mono is None:
            mono = time.monotonic()
        self._issues.append({
            "line": str(line),
            "reason": reason,
            "mono": mono,
        })

    @staticmethod
    def _valid_gen(gen):
        return type(gen) is int and gen > 0
