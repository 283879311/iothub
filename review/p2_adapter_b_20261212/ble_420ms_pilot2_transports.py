"""Real transport implementations for Pilot-2 runtime (device-side wiring).

This module is the only place that imports pyserial/bleak/p0_acceptance.  Host
tests must not import it; they use injected fake transports instead.
"""
import asyncio
import concurrent.futures
import subprocess
import sys
import threading


class PySerialTransport:
    def __init__(self, port, baudrate=115200):
        self._port = port
        self._baudrate = baudrate
        self._ser = None

    def open(self):
        import serial  # local import: device-only dependency
        ser = serial.Serial()
        ser.port = self._port
        ser.baudrate = self._baudrate
        ser.timeout = 0.2
        ser.exclusive = True
        ser.dsrdtr = False
        ser.rtscts = False
        ser.dtr = True
        ser.rts = True
        ser.open()
        ser.dtr = True
        ser.rts = True
        self._ser = ser

    def read(self, size, timeout):
        self._ser.timeout = timeout
        return self._ser.read(size)

    def pending(self):
        return self._ser.in_waiting if self._ser is not None else 0

    def set_dtr(self, value):
        if self._ser is not None:
            self._ser.dtr = bool(value)

    def set_rts(self, value):
        if self._ser is not None:
            self._ser.rts = bool(value)

    def close(self):
        if self._ser is not None:
            self._ser.close()
            self._ser = None


class SubprocessPingRunner:
    def __init__(self):
        self._procs = {}
        self._lock = threading.Lock()
        self._next = 0

    def start(self, command):
        proc = subprocess.Popen(command, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT)
        with self._lock:
            handle = self._next
            self._next += 1
            self._procs[handle] = proc
        return handle

    def wait(self, handle, timeout):
        proc = self._proc(handle)
        try:
            output = proc.communicate(timeout=timeout)[0]
        except subprocess.TimeoutExpired:
            raise TimeoutError(f"ping handle {handle} timed out")
        return output.decode("utf-8", "replace")

    def signal(self, handle, sig):
        self._proc(handle).send_signal(sig)

    def terminate(self, handle):
        self._proc(handle).terminate()

    def kill(self, handle):
        self._proc(handle).kill()

    def _proc(self, handle):
        with self._lock:
            return self._procs[handle]


class BleakTransport:
    """Thin adapter over bleak + tools/ble_p0 p0_acceptance.Session."""

    def __init__(self, address, p0_tools_path=None, scan_timeout=8.0):
        self._address = address
        self._p0_tools_path = p0_tools_path
        self._scan_timeout = scan_timeout
        self._loop = None
        self._thread = None
        self._cli = None
        self._session = None

    def connect(self):
        self._ensure_loop()
        self._run(self._connect_async(), timeout=60.0)

    async def _connect_async(self):
        if self._p0_tools_path and self._p0_tools_path not in sys.path:
            sys.path.insert(0, self._p0_tools_path)
        from p0_acceptance import (CMD_TX, Session, choose_target,
                                   scan_filtered)
        from bleak import BleakClient

        rows = await scan_filtered(self._scan_timeout)
        target = choose_target(rows, self._address)
        if target is None:
            raise RuntimeError("BLE target not found")
        cli = BleakClient(target["address"], timeout=25)
        await cli.connect()
        session = Session(cli, address=target["address"],
                          username="", password="", max_write=20)
        await cli.start_notify(CMD_TX, session.on_notify)
        await asyncio.sleep(0.2)
        self._cli = cli
        self._session = session

    def login(self, username, password):
        self._run(self._session.login(username, password, retries=0),
                  timeout=20.0)

    def request(self, cmd, args, timeout, seq):
        from p0_acceptance import ConnectionLost
        from bleak.exc import BleakError

        req = {
            "id": f"runtime-{cmd.replace('.', '-')}-{seq}",
            "version": "1.0",
            "cmd": cmd,
            "args": args,
        }
        if self._session.token:
            req["token"] = self._session.token
        try:
            response = self._run(
                self._session.send_request(
                    req, timeout=timeout, retries=0,
                    allow_relogin=False, allow_reconnect=False),
                timeout=timeout + 5.0)
        except (concurrent.futures.TimeoutError, TimeoutError):
            from ble_420ms_pilot2_runtime_ble import BleTransportTimeout
            raise BleTransportTimeout(f"{cmd} timeout")
        except (ConnectionLost, BleakError) as exc:
            from ble_420ms_pilot2_runtime_ble import (
                BleTransportDisconnected)
            raise BleTransportDisconnected(str(exc))
        except Exception as exc:  # noqa: BLE001
            from ble_420ms_pilot2_runtime_ble import BleTransportError
            raise BleTransportError(f"{type(exc).__name__}:{exc}")
        obj = response.obj if isinstance(response.obj, dict) else {}
        return {
            "ok": obj.get("ok") is True,
            "data": obj.get("data") if isinstance(obj.get("data"), dict)
                    else {},
            "request_id": response.request_id,
            "tx_mono": response.tx_time,
            "rx_mono": response.rx_time,
        }

    def disconnect(self):
        if self._session is not None:
            self._run(self._session.close(), timeout=5.0)
        if self._cli is not None:
            self._run(self._cli.disconnect(), timeout=5.0)

    def close(self):
        try:
            self.disconnect()
        except Exception:  # noqa: BLE001
            pass
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        if self._loop is not None:
            self._loop.close()
        self._loop = None
        self._thread = None
        self._cli = None
        self._session = None

    def _ensure_loop(self):
        if self._loop is not None:
            return
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever,
                                        name="pilot-ble", daemon=True)
        self._thread.start()

    def _run(self, coro, timeout):
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return future.result(timeout=timeout)
