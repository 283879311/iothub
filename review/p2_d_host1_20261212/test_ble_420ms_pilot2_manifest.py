import json
import os
import tempfile
import unittest

from ble_420ms_pilot2_manifest import (
    canonical_bytes,
    harness_sha256,
    manifest_sha256,
    validate_manifest,
    verify_manifest,
    write_manifest,
)
from ble_420ms_pilot2_policy import REQUIRED_MANIFEST_FIELDS


def sample_manifest():
    manifest = {key: "x" for key in REQUIRED_MANIFEST_FIELDS}
    manifest.update({
        "design_sha256": "d0",
        "design_v1_1_sha256": "d1",
        "device_id": "IotHub-65D8",
        "build_sha": "dabde5c16",
        "host_bluez_sha256": "b",
        "ap_ssid_sha256": "a",
        "load_windows": [{"window": 1, "pps": 100.0}],
        "load_min_pps": 100.0,
        "load_max_pps": 100.0,
        "load_ok": True,
        "commands_target": 600,
        "commands_completed": 600,
        "commands_success": 600,
        "timeouts": 0,
        "unexpected_errors": 0,
        "policy": {"gen": 3},
        "update_requested": 0,
        "conn_update_count": 0,
        "ll_timeout_count": 0,
        "wifi_status": "OK",
        "disconnect_reason": "0x213",
        "disconnect_classification": "NORMAL_OPERATOR_END",
        "evidence_complete": True,
        "p99_ms": 100.0,
        "p99_limit_ms": 150,
        "serial_sha256": "s",
        "ping_sha256": "p",
        "script_sha256": "c",
        "manifest_sha256": "",
    })
    return manifest

class ManifestTests(unittest.TestCase):
    def test_write_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "manifest.json")
            digest = write_manifest(path, sample_manifest())
            self.assertEqual(len(digest), 64)
            self.assertTrue(verify_manifest(path))
            with open(path, encoding="utf-8") as handle:
                written = json.load(handle)
            self.assertEqual(written["manifest_sha256"], digest)

    def test_tamper_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "manifest.json")
            write_manifest(path, sample_manifest())
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
            data["commands_success"] = 599
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            self.assertFalse(verify_manifest(path))

    def test_missing_field_rejected(self):
        manifest = sample_manifest()
        del manifest["host_bluez_sha256"]
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                write_manifest(os.path.join(tmp, "manifest.json"), manifest)

    def test_canonical_bytes_stable_and_rounded(self):
        first = sample_manifest()
        first["p99_ms"] = 98.123456
        first["load_windows"] = [{"window": 1, "pps": 100.0004}]
        second = dict(first)
        second["load_windows"] = [{"pps": 100.0004, "window": 1}]
        self.assertEqual(canonical_bytes(first), canonical_bytes(second))
        encoded = canonical_bytes(first).decode("utf-8")
        self.assertIn('"p99_ms":98.123', encoded)
        self.assertIn('100.0', encoded)

    def test_non_finite_float_rejected(self):
        manifest = sample_manifest()
        manifest["p99_ms"] = float("nan")
        with self.assertRaises(ValueError):
            canonical_bytes(manifest)

    def test_manifest_hash_excludes_self(self):
        manifest = sample_manifest()
        base = manifest_sha256(manifest)
        manifest["manifest_sha256"] = "ignored"
        self.assertEqual(base, manifest_sha256(manifest))

    def test_invalid_field_types_rejected(self):
        for key, value in (
                ("commands_success", "x"),
                ("load_ok", 1),
                ("evidence_complete", 1),
                ("load_windows", "x"),
                ("policy", "x"),
                ("serial_sha256", 1)):
            manifest = sample_manifest()
            manifest[key] = value
            with self.assertRaises(ValueError):
                validate_manifest(manifest)

    def test_harness_path_escape_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.py")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("a\n")
            for name in ("../a.py", "/tmp/a.py", "a/../../a.py"):
                with self.assertRaises(ValueError):
                    harness_sha256([(name, path)])

    def test_harness_windows_drive_prefix_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.py")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("a\n")
            for name in ("C:/outside/harness.py", "C:relative.py",
                         "z:/outside/harness.py"):
                with self.assertRaises(ValueError):
                    harness_sha256([(name, path)])

    def test_harness_normal_relative_and_internal_parent_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "b.py")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("b\n")
            self.assertEqual(harness_sha256([("a/../b.py", path)]),
                             harness_sha256([("b.py", path)]))
            self.assertEqual(len(harness_sha256([("dir/b.py", path)])), 64)

    def test_harness_duplicate_normalized_name_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.py")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("a\n")
            with self.assertRaises(ValueError):
                harness_sha256([("./a.py", path), ("a.py", path)])

    def test_harness_bundle_is_sorted_and_content_sensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = os.path.join(tmp, "first.py")
            second = os.path.join(tmp, "second.py")
            with open(first, "w", encoding="utf-8") as handle:
                handle.write("a\n")
            with open(second, "w", encoding="utf-8") as handle:
                handle.write("b\n")
            h1 = harness_sha256([("b.py", second), ("a.py", first)])
            h2 = harness_sha256([("a.py", first), ("b.py", second)])
            self.assertEqual(h1, h2)
            with open(second, "w", encoding="utf-8") as handle:
                handle.write("changed\n")
            self.assertNotEqual(h1, harness_sha256(
                [("a.py", first), ("b.py", second)]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
