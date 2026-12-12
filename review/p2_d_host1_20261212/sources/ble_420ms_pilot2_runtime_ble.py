"""BLE/WiFi adapters for Pilot-2 B batch.

Transport is injected.  Real bleak/p0_acceptance wiring lives in transports.py
and is never imported by Host tests.  This module imports only the orchestrator
exception types (for the Host contract) and stdlib.
"""
import time

from ble_420ms_pilot2_orchestrator import (
    CommandDisconnected,
    CommandError,
    CommandTimeout,
)


class BleSessionError(Exception):
    pass


class BleTransportTimeout(Exception):
    pass


class BleTransportDisconnected(Exception):
    pass


class BleTransportError(Exception):
    pass


class BleSession:
    def __init__(self, transport, serial_session, username, password,
                 connect_timeout=15.0):
        self._transport = transport
        self._serial = serial_session
        self._username = username
        self._password = password
        self._connect_timeout = connect_timeout
        self._connect_attempted = False
        self._connected = False
        self._seq = 0

    def connect(self):
        if self._connect_attempted:
            raise BleSessionError("BLE session already opened")
        self._connect_attempted = True
        self._transport.connect()
        self._transport.login(self._username, self._password)
        deadline = time.monotonic() + self._connect_timeout
        while True:
            generation = self._serial.current_generation()
            policy = self._serial.policy()
            if (generation is not None and policy is not None and
                    policy.get("gen") == generation):
                self._connected = True
                return
            if time.monotonic() >= deadline:
                raise BleTransportTimeout(
                    "serial session/policy evidence not ready")
            time.sleep(0.05)

    def device_info(self):
        data = self._request_data("device.info", timeout=10.0)
        return data

    def policy(self):
        return self._serial.policy()

    def session_generation(self):
        return self._serial.current_generation()

    def send_device_info(self, index):
        response = self._request("device.info", timeout=2.0)
        if not response.get("ok"):
            raise CommandError("device.info response not ok")
        request_id = response.get("request_id")
        tx_mono = response.get("tx_mono")
        rx_mono = response.get("rx_mono")
        if (not isinstance(request_id, str) or not request_id or
                type(tx_mono) not in (int, float) or
                type(rx_mono) not in (int, float)):
            raise CommandError("device.info timestamp/request id missing")
        return {
            "ok": True,
            "request_id": request_id,
            "tx_mono": float(tx_mono),
            "rx_mono": float(rx_mono),
            "latency_ms": (float(rx_mono) - float(tx_mono)) * 1000.0,
        }

    def disconnect(self):
        if self._connected:
            self._transport.disconnect()
            self._connected = False

    def close(self):
        errors = []
        if self._connected:
            try:
                self._transport.disconnect()
            except Exception as exc:  # noqa: BLE001
                errors.append(f"ble_disconnect:{type(exc).__name__}")
            self._connected = False
        try:
            self._transport.close()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"ble_close:{type(exc).__name__}")
        return ";".join(errors)

    def request_data(self, cmd, args=None, timeout=8.0):
        return self._request_data(cmd, args, timeout)

    # ------------------------------------------------------------- internals
    def _request_data(self, cmd, args=None, timeout=8.0):
        response = self._request(cmd, args, timeout)
        if not response.get("ok"):
            raise CommandError(f"{cmd} response not ok")
        data = response.get("data")
        if not isinstance(data, dict):
            raise CommandError(f"{cmd} data missing")
        return data

    def _request(self, cmd, args=None, timeout=8.0):
        self._seq += 1
        try:
            response = self._transport.request(
                cmd, args or {}, timeout, self._seq)
        except BleTransportTimeout:
            raise CommandTimeout(f"{cmd} timeout")
        except BleTransportDisconnected:
            raise CommandDisconnected(f"{cmd} disconnected")
        except BleTransportError as exc:
            raise CommandError(str(exc))
        except Exception as exc:  # noqa: BLE001
            raise CommandError(f"{type(exc).__name__}:{exc}")
        if not isinstance(response, dict):
            raise CommandError(f"{cmd} response missing")
        return response


class WifiProbe:
    def __init__(self, ble_session):
        self._ble = ble_session

    def read(self):
        return self._ble.request_data("network.status", timeout=8.0)
