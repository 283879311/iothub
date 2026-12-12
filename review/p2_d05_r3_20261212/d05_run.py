#!/usr/bin/env python3
"""D-05 short load run: one BLE session, 3x10s dual ping, no config writes."""
import asyncio
import hashlib
import ipaddress
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path("/home/tc/esp/workspace/iothub")
TOOLS = REPO / "tools/ble_pilot2"
P0 = REPO / "tools/ble_p0"
OUT = Path(os.environ.get(
    "D05_OUT",
    "/home/tc/esp/workspace/iothub/.zcode/review/p2_d05_r3_20261212"))
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(P0))

from bleak import BleakClient, BleakScanner  # noqa: E402
from p0_acceptance import CMD_RX, CMD_TX, JsonStream, NUS_SVC  # noqa: E402
from ble_420ms_pilot2_runtime_load import LoadSession  # noqa: E402
from ble_420ms_pilot2_transports import SubprocessPingRunner  # noqa: E402
from d05_window_policy import finalize_summary, run_windows  # noqa: E402

EXPECT_DEVICE_ID = "IotHub-65D8"
EXPECT_BUILD_SHA = "dabde5c16"
WINDOW_COUNT = 3
SCAN_TIMEOUT = 8.0
REQUEST_TIMEOUT = 20.0


class BoundedLoadSession(LoadSession):
    """LoadSession wrapper that records explicit per-window start/end times."""

    def __init__(self, *args, clock=None, **kwargs):
        self._boundary_clock = clock or time
        super().__init__(*args, clock=clock, **kwargs)
        self.window_times = []
        self._time_lock = threading.Lock()

    def _run_window(self):
        start = self._boundary_clock.monotonic()
        try:
            window = super()._run_window()
        finally:
            end = self._boundary_clock.monotonic()
            with self._time_lock:
                self.window_times.append((start, end))
        if isinstance(window, dict):
            for proc in window.get("processes") or []:
                if not isinstance(proc, dict) or "loss_pct" in proc:
                    continue
                sent = proc.get("sent")
                recv = proc.get("recv")
                if (type(sent) is int and type(recv) is int and
                        sent > 0 and 0 <= recv <= sent):
                    proc["loss_pct"] = round(
                        (sent - recv) * 100.0 / sent, 3)
                    proc["loss_pct_source"] = "DERIVED_FROM_SENT_RECV"
        return window


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def safe_print(text):
    print(text, flush=True)


def redact_network(data):
    out = {}
    for key, value in data.items():
        if key in ("sta_ssid", "connected_ssid", "sta_ip", "bssid",
                   "last_disconnect"):
            out[key] = "<redacted>" if value else value
        elif key == "rssi":
            out[key] = "<redacted>"
        else:
            out[key] = value
    return out


def redact_status(data):
    out = {}
    for key, value in data.items():
        if key == "network" and isinstance(value, dict):
            out[key] = redact_network(value)
        elif key == "ble" and isinstance(value, dict):
            out[key] = {
                k: ("<redacted>" if k in ("addr", "address") else v)
                for k, v in value.items()
            }
        else:
            out[key] = value
    return out


def default_credentials():
    text = (REPO / "sdkconfig").read_text(encoding="utf-8", errors="replace")
    user = re.search(r'^CONFIG_AUTH_DEFAULT_USERNAME="(.*)"$', text, re.M)
    password = re.search(r'^CONFIG_AUTH_DEFAULT_PASSWORD="(.*)"$', text, re.M)
    if not user or not password:
        raise RuntimeError("default credentials unavailable")
    return user.group(1), password.group(1)


def expected_ssid():
    text = (REPO / ".local/test-env.md").read_text(
        encoding="utf-8", errors="replace")
    candidates = []
    for line in text.splitlines():
        if "长期在线并接入互联网的wifi ssid" in line:
            value = line.split("：", 1)[-1].split("密码", 1)[0].strip()
            if value:
                candidates.append(value)
    index = int(os.environ.get("D05_SSID_INDEX", "1"))
    if index < 1 or index > len(candidates):
        raise RuntimeError("expected SSID index unavailable")
    return candidates[index - 1]


def one_ch340():
    out = subprocess.check_output(["lsusb"], text=True)
    rows = [line for line in out.splitlines() if "1a86:7523" in line]
    return len(rows) == 1


async def request(session, cmd, args=None, token=True, timeout=REQUEST_TIMEOUT):
    rid = f"d05-{cmd.replace('.', '-')}"
    req = {"id": rid, "version": "1.0", "cmd": cmd, "args": args or {}}
    if token and session.token:
        req["token"] = session.token
    return await session.send_request(
        req, timeout=timeout, retries=0,
        allow_relogin=False, allow_reconnect=False)


async def main():
    OUT.mkdir(parents=True, exist_ok=True)
    result = {"status": "NOT_STARTED", "errors": []}
    summary = {"status": "FAIL", "window_count": WINDOW_COUNT,
               "windows": []}
    cleanup_errors = []
    ble_close_error = ""
    session = None
    load = None
    client = None
    try:
        if not one_ch340():
            raise RuntimeError("CH340 count != 1")
        safe_print("re_enumeration=one_ch340")

        expected = expected_ssid()
        user, password = default_credentials()

        found = await BleakScanner.discover(
            timeout=SCAN_TIMEOUT, service_uuids=[NUS_SVC], return_adv=True)
        targets = []
        for dev, adv in found.values():
            name = dev.name or adv.local_name or ""
            if name.startswith("IotHubBLE-") or name.startswith("IH-"):
                targets.append((dev, adv, name))
        if len(targets) != 1:
            raise RuntimeError(f"BLE target count={len(targets)}")
        dev, adv, name = targets[0]
        safe_print(f"scan_hits=1 name={name}")

        client = BleakClient(dev.address, timeout=25)
        await client.connect()
        session = __import__("p0_acceptance").Session(
            client, address=dev.address, username=user, password=password,
            max_write=20)
        session.record = lambda _text: None
        await client.start_notify(CMD_TX, session.on_notify)

        info = await request(session, "device.info", token=False)
        result["device_info"] = info.obj
        data = info.obj.get("data") if isinstance(info.obj, dict) else {}
        if not (info.obj and info.obj.get("ok") is True and
                data.get("device_id") == EXPECT_DEVICE_ID and
                data.get("build_sha") == EXPECT_BUILD_SHA):
            raise RuntimeError("device identity mismatch")
        (OUT / "d05_device_info.json").write_text(
            json.dumps(info.obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8")
        safe_print(f"identity_ok device_id={EXPECT_DEVICE_ID} build_sha={EXPECT_BUILD_SHA}")

        await session.login(retries=0)
        safe_print("auth_login=ok")

        net = await request(session, "network.status")
        ndata = net.obj.get("data") if isinstance(net.obj, dict) else {}
        if not (net.obj and net.obj.get("ok") is True):
            raise RuntimeError("network.status failed")
        if not (ndata.get("sta_connected") is True and
                ndata.get("sta_has_ip") is True):
            raise RuntimeError("network not connected/has_ip")
        ip = ndata.get("sta_ip") or ""
        try:
            ipaddress.IPv4Address(ip)
        except Exception:
            raise RuntimeError("invalid sta_ip") from None
        if ndata.get("connected_ssid") != expected:
            raise RuntimeError(
                f"SSID mismatch expected_sha={sha(expected)[:16]} "
                f"actual_sha={sha(ndata.get('connected_ssid') or '')[:16]}")
        (OUT / "d05_network_status.json").write_text(
            json.dumps(redact_network(ndata), ensure_ascii=False,
                       indent=2, sort_keys=True) + "\n",
            encoding="utf-8")
        safe_print(f"network_ok target_ip_sha={sha(ip)[:16]} ssid_match=true")
        result["target_ip_sha256"] = sha(ip)
        result["expected_ssid_sha256"] = sha(expected)

        load = BoundedLoadSession(SubprocessPingRunner())
        load_started = time.monotonic()
        load.start(ip)
        summary = run_windows(
            load, OUT, window_count=WINDOW_COUNT,
            wait_timeout=15.0, window_times=load.window_times)
        result["window_summary"] = summary
        if summary["status"] != "PASS":
            raise RuntimeError(
                "window failure: " + ",".join(
                    f"{w['window']}:{w['failure_reason']}"
                    for w in summary["windows"]
                    if w["status"] != "PASS"))

        fenced = load.fence_window(15.0)
        snapshot = load.snapshot_windows()
        cleanup = load.stop_and_join()
        if fenced is None:
            cleanup_errors.append("fence_timeout")
        if cleanup:
            cleanup_errors.append(cleanup)
        if len(snapshot) != WINDOW_COUNT:
            cleanup_errors.append("snapshot_count")
        if cleanup_errors:
            raise RuntimeError("fence/cleanup failed: " + ",".join(cleanup_errors))

        status = await request(session, "device.status")
        sdata = status.obj.get("data") if isinstance(status.obj, dict) else {}
        if not (status.obj and status.obj.get("ok") is True):
            raise RuntimeError("device.status failed")
        ble = sdata.get("ble") if isinstance(sdata, dict) else {}
        if not (isinstance(ble, dict) and ble.get("connected") is True):
            raise RuntimeError("device.status ble.connected != true")
        (OUT / "d05_device_status.json").write_text(
            json.dumps(redact_status(sdata), ensure_ascii=False,
                       indent=2, sort_keys=True) + "\n", encoding="utf-8")
        safe_print("device_status=ok ble_connected=true")

        result["status"] = "PASS"
        result["load_started_mono"] = load_started
    except Exception as exc:  # noqa: BLE001
        result["status"] = "FAIL"
        result["errors"].append(f"{type(exc).__name__}:{exc}")
        safe_print(f"STOP {type(exc).__name__}: {exc}")
    finally:
        if load is not None:
            try:
                cleanup = load.stop_and_join()
                if cleanup:
                    cleanup_errors.append(cleanup)
            except Exception as exc:  # noqa: BLE001
                cleanup_errors.append(f"cleanup:{type(exc).__name__}")
        if session is not None:
            try:
                await session.close()
            except Exception as exc:  # noqa: BLE001
                ble_close_error = type(exc).__name__
        if client is not None and getattr(client, "is_connected", False):
            try:
                await client.disconnect()
            except Exception as exc:  # noqa: BLE001
                ble_close_error = type(exc).__name__
        try:
            final = finalize_summary(
                OUT, summary, cleanup_errors=cleanup_errors,
                ble_close_error=ble_close_error,
                run_error=(None if result.get("status") == "PASS"
                           else "RUN_FAILED"))
            result["window_summary"] = final
            if result.get("status") == "PASS" and final["status"] != "PASS":
                result["status"] = "FAIL"
        except Exception as exc:  # noqa: BLE001
            result["status"] = "FAIL"
            result["errors"].append(f"summary:{type(exc).__name__}")
        (OUT / "d05_result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2,
                       sort_keys=True) + "\n", encoding="utf-8")
    return 0 if result["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
