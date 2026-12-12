"""Runtime assembly for Pilot-2 B batch (no device access by itself).

Host tests may import RuntimeConfig/RuntimeBundle, but must not call
build_runtime() because that constructs real transports.  The real transport
module is imported lazily so Host tests stay free of pyserial/bleak.
"""
from dataclasses import dataclass

from ble_420ms_pilot2_runtime_ble import BleSession, WifiProbe
from ble_420ms_pilot2_runtime_load import LoadSession
from ble_420ms_pilot2_runtime_serial import SerialSession


@dataclass
class RuntimeConfig:
    serial_port: str
    serial_log_path: str
    ble_address: str
    username: str
    password: str
    p0_tools_path: str = ""
    boot_wait_s: float = 6.0


@dataclass
class RuntimeBundle:
    serial: SerialSession
    ble: BleSession
    load: LoadSession
    wifi: WifiProbe

    def close(self):
        errors = []
        for name, target in (("load", self.load), ("ble", self.ble),
                             ("serial", self.serial)):
            try:
                if name == "load":
                    error = target.stop_and_join()
                else:
                    error = target.close()
                if error:
                    errors.append(f"{name}:{error}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}:{type(exc).__name__}")
        return ";".join(errors)


def build_runtime(config):
    from ble_420ms_pilot2_transports import (
        BleakTransport,
        PySerialTransport,
        SubprocessPingRunner,
    )

    serial = SerialSession(
        PySerialTransport(config.serial_port),
        log_path=config.serial_log_path,
        boot_wait_s=config.boot_wait_s,
    )
    ble = BleSession(
        BleakTransport(config.ble_address, config.p0_tools_path or None),
        serial, config.username, config.password,
    )
    load = LoadSession(SubprocessPingRunner())
    wifi = WifiProbe(ble)
    return RuntimeBundle(serial=serial, ble=ble, load=load, wifi=wifi)
