"""Manifest builder for Pilot-2 Phase-1 host evidence.

Pure module: no device imports.  Builds the 29 required fields, canonicalizes
JSON (3-decimal floats, sorted keys, compact separators), and hashes the
manifest excluding its own manifest_sha256 field.
"""
import hashlib
import json
import os
import posixpath

from ble_420ms_pilot2_policy import missing_manifest_fields

_STRING_FIELDS = (
    "design_sha256", "design_v1_1_sha256", "device_id", "build_sha",
    "host_bluez_sha256", "ap_ssid_sha256", "wifi_status",
    "disconnect_classification", "serial_sha256", "ping_sha256",
    "script_sha256", "manifest_sha256",
)
_INT_FIELDS = (
    "commands_target", "commands_completed", "commands_success",
    "timeouts", "unexpected_errors", "update_requested",
    "conn_update_count", "ll_timeout_count",
)
_NUMBER_OR_NONE = ("load_min_pps", "load_max_pps", "p99_ms", "p99_limit_ms")


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _round_value(value):
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("manifest contains non-finite float")
        return round(value, 3)
    if isinstance(value, dict):
        return {key: _round_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_round_value(item) for item in value]
    return value


def canonical_bytes(manifest, include_manifest_hash=False):
    body = dict(manifest)
    if not include_manifest_hash:
        body.pop("manifest_sha256", None)
    text = json.dumps(
        _round_value(body), ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False)
    return (text + "\n").encode("utf-8")


def manifest_sha256(manifest):
    return hashlib.sha256(canonical_bytes(manifest)).hexdigest()


def validate_manifest(manifest, allow_empty_manifest_hash=True):
    missing = missing_manifest_fields(manifest)
    if missing:
        raise ValueError("missing manifest fields: " + ",".join(missing))
    for key in _STRING_FIELDS:
        if not isinstance(manifest.get(key), str):
            raise ValueError(f"{key} must be a string")
    if not allow_empty_manifest_hash and len(manifest["manifest_sha256"]) != 64:
        raise ValueError("manifest_sha256 must be 64 hex characters")
    for key in _INT_FIELDS:
        if type(manifest.get(key)) is not int:
            raise ValueError(f"{key} must be an int")
    for key in ("load_ok", "evidence_complete"):
        if type(manifest.get(key)) is not bool:
            raise ValueError(f"{key} must be bool")
    if not isinstance(manifest.get("load_windows"), list):
        raise ValueError("load_windows must be a list")
    if any(not isinstance(item, dict) for item in manifest["load_windows"]):
        raise ValueError("load_windows entries must be dicts")
    if manifest.get("policy") is not None and not isinstance(
            manifest.get("policy"), dict):
        raise ValueError("policy must be a dict or null")
    if manifest.get("disconnect_reason") is not None and not isinstance(
            manifest.get("disconnect_reason"), str):
        raise ValueError("disconnect_reason must be a string or null")
    for key in _NUMBER_OR_NONE:
        value = manifest.get(key)
        if value is not None and type(value) not in (int, float):
            raise ValueError(f"{key} must be a number or null")


def write_manifest(path, manifest):
    validate_manifest(manifest, allow_empty_manifest_hash=True)
    body = dict(manifest)
    body.pop("manifest_sha256", None)
    digest = manifest_sha256(body)
    final = dict(body)
    final["manifest_sha256"] = digest
    with open(path, "wb") as handle:
        handle.write(canonical_bytes(final, include_manifest_hash=True))
    return digest


def verify_manifest(path):
    with open(path, "rb") as handle:
        manifest = json.loads(handle.read().decode("utf-8"))
    try:
        validate_manifest(manifest, allow_empty_manifest_hash=False)
    except ValueError:
        return False
    return manifest.get("manifest_sha256") == manifest_sha256(manifest)


def _normalize_harness_name(name):
    if not isinstance(name, str) or not name:
        raise ValueError("harness name must be a non-empty string")
    if name.startswith("/") or "\\" in name:
        raise ValueError(f"harness path must be relative: {name!r}")
    if len(name) >= 2 and name[0].isalpha() and name[1] == ":":
        raise ValueError(f"harness path must not use a drive prefix: {name!r}")
    normalized = posixpath.normpath(name)
    if normalized in (".", "..") or normalized.startswith("../"):
        raise ValueError(f"harness path escapes bundle: {name!r}")
    return normalized


def harness_sha256(files):
    """Hash a deterministic bundle of (relative_name, path) tuples."""
    normalized = []
    seen = set()
    for name, path in files:
        safe_name = _normalize_harness_name(name)
        if safe_name in seen:
            raise ValueError(f"duplicate harness name: {safe_name}")
        seen.add(safe_name)
        normalized.append((safe_name, path))
    lines = []
    for name, path in sorted(normalized, key=lambda item: item[0]):
        lines.append(f"{name}\n{sha256_file(path)}\n")
    return sha256_text("".join(lines))


def hash_if_file(path):
    if path and os.path.isfile(path):
        return sha256_file(path)
    return ""
