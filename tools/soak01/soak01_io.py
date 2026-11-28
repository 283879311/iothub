#!/usr/bin/env python3
"""I/O helpers for the SOAK-01 runner: clocks, serial tail, BLE backend."""
from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from pathlib import Path

RESET_RE = re.compile(
    r"rst:0x|Guru Meditation|abort\(\)|assert failed|task_wdt|Task watchdog|panic",
    re.IGNORECASE,
)
MQTT_DOWN_RE = re.compile(
    r"MQTT disconnected|MQTT_EVENT_DISCONNECTED|mqtt disconnected", re.IGNORECASE)
MQTT_UP_RE = re.compile(
    r"MQTT connected|MQTT_EVENT_CONNECTED|mqtt connected", re.IGNORECASE)
MQTT_RESTART_RE = re.compile(r"mqtt restart attempt", re.IGNORECASE)


class StopTest(Exception):
    def __init__(self, verdict, reason):
        super().__init__(reason)
        self.verdict = verdict
        self.reason = reason


class SessionError(Exception):
    def __init__(self, stage, detail, stage_ms=None):
        super().__init__(f"{stage}: {detail}")
        self.stage = stage
        self.stage_ms = stage_ms or {}


class SerialTail:
    """Tail a capture_serial.py log without opening the serial port."""

    def __init__(self, path):
        self.path = Path(path)
        self.pos = 0
        self.buf = ""

    def size(self):
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    def poll(self):
        if not self.path.exists():
            return []
        with self.path.open("rb") as f:
            f.seek(self.pos)
            chunk = f.read()
            self.pos = f.tell()
        if not chunk:
            return []
        self.buf += chunk.decode("utf-8", errors="replace")
        lines = self.buf.splitlines(keepends=True)
        self.buf = ""
        if lines and not lines[-1].endswith(("\n", "\r")):
            self.buf = lines.pop()
        events = []
        for line in lines:
            text = line.strip()
            if RESET_RE.search(text):
                events.append({"kind": "reset", "line": text})
            elif MQTT_DOWN_RE.search(text):
                events.append({"kind": "mqtt_disconnect", "line": text})
            elif MQTT_UP_RE.search(text):
                events.append({"kind": "mqtt_connect", "line": text})
            elif MQTT_RESTART_RE.search(text):
                events.append({"kind": "mqtt_restart", "line": text})
        return events


class P0BleBackend:
    """Production BLE backend; lazy import so host tests need no bleak."""

    def __init__(self, repo_root, address):
        self.repo_root = Path(repo_root)
        self.address = address

    def __call__(self, _now_mono):
        return asyncio.run(self._sample())

    async def _sample(self):
        sys.path.insert(0, str(self.repo_root / "tools" / "ble_p0"))
        import p0_acceptance as p0  # noqa: E402
        from bleak import BleakClient  # noqa: E402

        user = os.environ.get("IOTHUB_BLE_USER")
        password = os.environ.get("IOTHUB_BLE_PASSWORD")
        if not user or not password:
            raise SessionError("login", "IOTHUB_BLE_USER/PASSWORD missing")
        sess = p0.Session(cli=None, address=self.address,
                          username=user, password=password)
        cli = None
        stage = "connect"
        t0 = time.monotonic()
        t_connect = t_login = None
        t_read = t0
        try:
            cli = BleakClient(self.address, timeout=25)
            await cli.connect()
            sess.cli = cli
            t_connect = time.monotonic()
            stage = "login"
            cmd_tx = getattr(p0, "CMD_TX", None)
            if cmd_tx is None:
                raise RuntimeError("p0_acceptance.CMD_TX not found")
            await cli.start_notify(cmd_tx, sess.on_notify)
            await asyncio.sleep(0.2)
            await sess.login(sess.username, sess.password, retries=1)
            t_login = time.monotonic()
            stage = "read"
            info = await sess.v1("device.info", {}, timeout=15, token=False)
            st = await sess.v1("device.status", {}, timeout=20)
            ns = await sess.v1("network.status", {}, timeout=15)
            t_read = time.monotonic()
        except Exception as exc:  # noqa: BLE001
            now = time.monotonic()
            stage_ms = {
                "connect": round((t_connect - t0) * 1000, 1) if t_connect else None,
                "login": (round((t_login - t_connect) * 1000, 1)
                          if t_login and t_connect else None),
                "read": round((now - t_login) * 1000, 1) if t_login else None,
            }
            raise SessionError(stage, str(exc), stage_ms) from exc
        finally:
            if cli is not None:
                try:
                    await cli.disconnect()
                except Exception:
                    pass

        def data(obj):
            raw = obj.obj or {}
            return raw.get("data", raw)

        di, ds, nst = data(info), data(st), data(ns)
        part = ds.get("partition") if isinstance(ds.get("partition"), dict) else {}
        heap = ds.get("heap") if isinstance(ds.get("heap"), dict) else {}
        return {
            "device_id": di.get("device_id"),
            "firmware": di.get("firmware"),
            "build_sha": di.get("build_sha"),
            "uptime_ms": ds.get("uptime_ms"),
            "reset_reason": ds.get("reset_reason"),
            "partition_label": part.get("label"),
            "ota_state": part.get("ota_state"),
            "free_heap": heap.get("free"),
            "largest": heap.get("largest"),
            "mqtt_connected": nst.get("mqtt_connected"),
            "mqtt_last_error": nst.get("mqtt_last_error"),
            "net_mode": nst.get("net_mode"),
            "mode_present": "mode" in nst,
            "session_duration_s": round(t_read - t0, 3),
            "stage_ms": {
                "connect": round((t_connect - t0) * 1000, 1),
                "login": round((t_login - t_connect) * 1000, 1),
                "read": round((t_read - t_login) * 1000, 1),
            },
        }


class RealClock:
    mono = staticmethod(time.monotonic)
    wall = staticmethod(time.time)
    sleep = staticmethod(time.sleep)
