"""D-08 credential/endpoint injection for Pilot-2.

Pure host module.  Secrets are loaded from a JSON file outside the repository;
they are never accepted from command-line arguments, defaults, or source code.
The loader fails closed on missing/empty/wrong-type fields, unsafe file
permissions, symlinks, unknown keys, and malformed JSON.

Logging helpers intentionally expose only presence flags, never values.
"""
from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

ENV_FILE_VAR = "IOTHUB_PILOT2_ENV_FILE"

REQUIRED_FIELDS = ("serial_port", "ble_address", "username", "password")
OPTIONAL_FIELDS = ("p0_tools_path", "serial_log_path")
ALLOWED_FIELDS = frozenset(REQUIRED_FIELDS + OPTIONAL_FIELDS)
SECRET_FIELDS = frozenset(("username", "password"))

_BLE_ADDRESS = re.compile(r"^(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")


class ConfigError(ValueError):
    """Raised when the Pilot-2 environment cannot be used safely."""


@dataclass(frozen=True)
class Pilot2Env:
    serial_port: str
    ble_address: str
    username: str = field(repr=False)
    password: str = field(repr=False)
    p0_tools_path: str = ""
    serial_log_path: str = ""

    def redacted(self):
        """Return reviewable metadata with no credential values."""
        return {
            "serial_port": self.serial_port,
            "ble_address": self.ble_address,
            "username_present": bool(self.username),
            "password_present": bool(self.password),
            "p0_tools_path": self.p0_tools_path,
            "serial_log_path": self.serial_log_path,
        }

    def __repr__(self):
        data = self.redacted()
        return (
            "Pilot2Env("
            f"serial_port={data['serial_port']!r}, "
            f"ble_address={data['ble_address']!r}, "
            f"username_present={data['username_present']}, "
            f"password_present={data['password_present']}, "
            f"p0_tools_path={data['p0_tools_path']!r}, "
            f"serial_log_path={data['serial_log_path']!r})"
        )


def resolve_env_path(explicit=None, environ=None):
    """Resolve only the *path*; secret values are still read from the file."""
    if explicit is not None:
        if not isinstance(explicit, (str, os.PathLike)):
            raise ConfigError("environment file path must be a path string")
        if not os.fspath(explicit):
            raise ConfigError("environment file path must be a non-empty string")
        return Path(explicit)
    raw = (environ if environ is not None else os.environ).get(ENV_FILE_VAR, "")
    if not raw:
        raise ConfigError(f"{ENV_FILE_VAR} is not set")
    if not isinstance(raw, str):
        raise ConfigError(f"{ENV_FILE_VAR} must be a string")
    return Path(raw)


def _reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ConfigError(f"duplicate environment field: {key}")
        result[key] = value
    return result


def _open_checked(path):
    """Open and validate the same file descriptor used for reading.

    O_NOFOLLOW rejects a final-component symlink atomically; O_NONBLOCK keeps
    FIFO/device opens from blocking; O_CLOEXEC avoids descriptor inheritance.
    """
    if not hasattr(os, "O_NOFOLLOW"):
        raise ConfigError("platform cannot enforce no-symlink open")
    flags = os.O_RDONLY | os.O_NOFOLLOW
    flags |= getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        raise ConfigError("environment file cannot be opened safely") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ConfigError("environment file must be a regular file")
        if stat.S_IMODE(info.st_mode) & 0o077:
            raise ConfigError(
                "environment file permissions must be 0600 or stricter")
        return fd
    except Exception:
        os.close(fd)
        raise


def _require_text(raw, key):
    if key not in raw:
        raise ConfigError(f"missing environment field: {key}")
    value = raw[key]
    if not isinstance(value, str):
        raise ConfigError(f"environment field must be a string: {key}")
    if not value.strip():
        raise ConfigError(f"environment field must not be empty: {key}")
    if "\x00" in value:
        raise ConfigError(f"environment field contains NUL: {key}")
    return value


def _validate_endpoint(env):
    if not env.serial_port.startswith("/dev/"):
        raise ConfigError("serial_port must be an absolute /dev path")
    if not _BLE_ADDRESS.match(env.ble_address):
        raise ConfigError("ble_address must be a colon-separated BLE address")
    if env.p0_tools_path and not os.path.isdir(env.p0_tools_path):
        raise ConfigError("p0_tools_path must be an existing directory")
    if env.serial_log_path and os.path.isdir(env.serial_log_path):
        raise ConfigError("serial_log_path must not be a directory")


def load_env(path=None, environ=None):
    """Load a mode-0600 JSON file and validate all fields.

    Accepted keys:
      required: serial_port, ble_address, username, password
      optional: p0_tools_path, serial_log_path

    No field has a default.  Error messages contain field names only, never
    values.
    """
    resolved = resolve_env_path(path, environ)
    fd = _open_checked(resolved)
    try:
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            fd = -1
            raw = json.load(handle, object_pairs_hook=_reject_duplicate_keys)
    except ConfigError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ConfigError("environment file is not valid JSON") from None
    finally:
        if fd >= 0:
            os.close(fd)
    if not isinstance(raw, dict):
        raise ConfigError("environment file must contain a JSON object")
    unknown = sorted(set(raw) - ALLOWED_FIELDS)
    if unknown:
        raise ConfigError("unknown environment field: " + ",".join(unknown))

    values = {key: _require_text(raw, key) for key in REQUIRED_FIELDS}
    for key in OPTIONAL_FIELDS:
        if key in raw:
            values[key] = _require_text(raw, key)
        else:
            values[key] = ""

    env = Pilot2Env(**values)
    _validate_endpoint(env)
    return env


def load_or_exit(path=None, environ=None):
    """Fail closed for a process entry point; never prints secret values."""
    try:
        return load_env(path, environ)
    except ConfigError as exc:
        raise SystemExit(f"pilot2 environment error: {exc}") from None


def describe_env(env):
    """Return a log-safe description; never returns credential values."""
    return env.redacted()
