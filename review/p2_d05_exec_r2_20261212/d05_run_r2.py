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
import time
from pathlib import Path

REPO = Path("/home/tc/esp/workspace/iothub")
TOOLS = REPO / "tools/ble_pilot2"
P0 = REPO / "tools/ble_p0"
OUT = Path(os.environ.get(
    "D05_OUT",
    "/home/tc/esp/workspace/iothub/.zcode/review/p2_d05_exec_r2_20261212"))
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(P0))

from bleak import BleakClient, BleakScanner  # noqa: E402
from p0_acceptance import CMD_RX, CMD_TX, JsonStream, NUS_SVC  # noqa: E402
from ble_420ms_pilot2_runtime_load import LoadSession  # noqa: E402
from ble_420ms_pilot2_transports import SubprocessPingRunner  # noqa: E402

EXPECT_DEVICE_ID = "IotHub-65D8"
EXPECT_BUILD_SHA = "dabde5c16"
WINDOW_COUNT = 3
SCAN_TIMEOUT = 8.0
REQUEST_TIMEOUT = 20.0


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


def validate_process(proc):
    sent = proc.get("sent")
    recv = proc.get("recv")
    loss = proc.get("loss_pct")
    if type(sent) is not int or type(recv) is not int:
        return False, "process counts missing"
    if sent != 500:
        return False, "process sent != 500"
    if recv < 0 or recv > sent:
        return False, "process recv out of range"
    if type(loss) not in (int, float):
        return False, "process loss missing"
    expected = (sent - recv) * 100.0 / sent if sent else 100.0
    if abs(float(loss) - expected) > 0.001:
        return False, "process loss inconsistent"
    return True, ""


async def main():
    OUT.mkdir(parents=True, exist_ok=True)
    result = {"status": "NOT_STARTED", "errors": []}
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

        load = LoadSession(SubprocessPingRunner())
        load_started = time.monotonic()
        load.start(ip)
        windows = []
        for index in range(1, WINDOW_COUNT + 1):
            window = load.wait_next_window(15.0)
            if window is None:
                raise RuntimeError(f"window {index} missing")
            processes = []
            for proc in window.get("processes", []):
                proc = dict(proc)
                sent = proc.get("sent", 0)
                recv = proc.get("recv", 0)
                proc["loss_pct"] = round(
                    ((sent - recv) * 100.0 / sent) if sent else 100.0, 3)
                processes.append(proc)
                ok, why = validate_process(proc)
                if not ok:
                    raise RuntimeError(f"window {index} {why}")
            if window.get("window") != index:
                raise RuntimeError(f"window id mismatch {window.get('window')}")
            if window.get("sent") != 1000 or window.get("partial"):
                raise RuntimeError(f"window {index} incomplete")
            elapsed = float(window.get("elapsed_s") or 0)
            if elapsed <= 0:
                raise RuntimeError(f"window {index} elapsed invalid")
            pps = (window["sent"] / elapsed)
            if not (95.0 <= pps <= 105.0):
                raise RuntimeError(f"window {index} pps={pps:.2f}")
            if not client.is_connected:
                raise RuntimeError(f"BLE disconnected during window {index}")
            windows.append({
                "window": index,
                "sent": window["sent"],
                "recv": window.get("recv"),
                "window_elapsed_s": round(elapsed, 3),
                "pps": round(pps, 2),
                "partial": bool(window.get("partial")),
                "processes": processes,
            })
            safe_print(f"window={index} sent={window['sent']} pps={pps:.2f} ok")

        fenced = load.fence_window(15.0)
        snapshot = load.snapshot_windows()
        cleanup = load.stop_and_join()
        if fenced is None or cleanup:
            raise RuntimeError(f"fence/cleanup failed: {cleanup}")
        if len(snapshot) != WINDOW_COUNT:
            raise RuntimeError(f"snapshot count={len(snapshot)}")
        (OUT / "d05_load_windows.json").write_text(
            json.dumps(windows, ensure_ascii=False, indent=2,
                       sort_keys=True) + "\n", encoding="utf-8")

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
        result["windows"] = windows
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
                    result["errors"].append("cleanup:" + cleanup)
            except Exception as exc:  # noqa: BLE001
                result["errors"].append(f"cleanup:{type(exc).__name__}")
        if session is not None:
            try:
                await session.close()
            except Exception:  # noqa: BLE001
                pass
        (OUT / "d05_result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2,
                       sort_keys=True) + "\n", encoding="utf-8")
    return 0 if result["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
