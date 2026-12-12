import json
import logging
import os
import stat
import tempfile
import unittest
from pathlib import Path

from pilot2_env import (
    ConfigError,
    ENV_FILE_VAR,
    describe_env,
    load_env,
    load_or_exit,
    resolve_env_path,
)

USER = "fixture-user"
PASSWORD = "fixture-pass-9x"


def valid_payload():
    return {
        "serial_port": "/dev/ttyUSB0",
        "ble_address": "AA:BB:CC:DD:EE:FF",
        "username": USER,
        "password": PASSWORD,
    }


class Pilot2EnvTests(unittest.TestCase):
    def write(self, tmp, payload=None, mode=0o600, name="env.json"):
        path = os.path.join(tmp, name)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(valid_payload() if payload is None else payload, handle)
        os.chmod(path, mode)
        return path

    def test_load_valid_and_redact_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = load_env(self.write(tmp))
            self.assertEqual(env.serial_port, "/dev/ttyUSB0")
            self.assertEqual(env.username, USER)
            self.assertEqual(env.password, PASSWORD)
            for text in (repr(env), str(env), str(env.redacted()),
                         str(describe_env(env))):
                self.assertNotIn(USER, text)
                self.assertNotIn(PASSWORD, text)
            self.assertTrue(env.redacted()["username_present"])
            self.assertTrue(env.redacted()["password_present"])

    def test_logging_does_not_write_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = load_env(self.write(tmp))
            logger = logging.getLogger("pilot2-env-test")
            with self.assertLogs(logger, level="INFO") as captured:
                logger.info("env=%s", env)
                logger.info("redacted=%s", describe_env(env))
            text = "\n".join(captured.output)
            self.assertNotIn(USER, text)
            self.assertNotIn(PASSWORD, text)

    def test_load_or_exit_fails_closed_without_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit) as caught:
                load_or_exit(os.path.join(tmp, "missing.json"))
            self.assertNotEqual(caught.exception.code, 0)
            self.assertNotIn(USER, str(caught.exception))
            self.assertNotIn(PASSWORD, str(caught.exception))

    def test_missing_file_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError):
                load_env(os.path.join(tmp, "missing.json"))

    def test_missing_required_field_rejected(self):
        for key in ("serial_port", "ble_address", "username", "password"):
            payload = valid_payload()
            del payload[key]
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(ConfigError):
                    load_env(self.write(tmp, payload))

    def test_empty_or_wrong_type_rejected(self):
        for key, value in (
                ("serial_port", ""),
                ("ble_address", "   "),
                ("username", None),
                ("password", 123456),
                ("p0_tools_path", 1),
                ("serial_log_path", [])):
            payload = valid_payload()
            payload[key] = value
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(ConfigError):
                    load_env(self.write(tmp, payload))

    def test_malformed_json_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "env.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{not-json")
            os.chmod(path, 0o600)
            with self.assertRaises(ConfigError):
                load_env(path)

    def test_non_object_json_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError):
                load_env(self.write(tmp, ["not", "an", "object"]))

    def test_open_permissions_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError):
                load_env(self.write(tmp, mode=0o644))

    def test_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = self.write(tmp, name="target.json")
            link = os.path.join(tmp, "link.json")
            os.symlink(target, link)
            with self.assertRaises(ConfigError):
                load_env(link)

    def test_unknown_field_rejected(self):
        payload = valid_payload()
        payload["unexpected"] = "x"
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError):
                load_env(self.write(tmp, payload))

    def test_invalid_endpoints_rejected(self):
        for key, value in (
                ("serial_port", "ttyUSB0"),
                ("serial_port", "/tmp/ttyUSB0"),
                ("ble_address", "AA:BB:CC:DD:EE"),
                ("ble_address", "not-an-address")):
            payload = valid_payload()
            payload[key] = value
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(ConfigError):
                    load_env(self.write(tmp, payload))

    def test_optional_paths(self):
        payload = valid_payload()
        with tempfile.TemporaryDirectory() as tmp:
            payload["p0_tools_path"] = tmp
            payload["serial_log_path"] = os.path.join(tmp, "serial.log")
            env = load_env(self.write(tmp, payload))
            self.assertEqual(env.p0_tools_path, tmp)
            self.assertTrue(env.serial_log_path.endswith("serial.log"))

    def test_p0_tools_must_exist_and_log_must_not_be_dir(self):
        payload = valid_payload()
        payload["p0_tools_path"] = "/nonexistent/p0-tools"
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError):
                load_env(self.write(tmp, payload))
        payload = valid_payload()
        payload["serial_log_path"] = "/tmp"
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError):
                load_env(self.write(tmp, payload))

    def test_env_path_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp)
            self.assertEqual(resolve_env_path(None, {ENV_FILE_VAR: path}),
                             Path(path))
            self.assertEqual(resolve_env_path(Path(path), {}), Path(path))
            with self.assertRaises(ConfigError):
                resolve_env_path(123, {})
            with self.assertRaises(ConfigError):
                resolve_env_path(None, {})
            with self.assertRaises(ConfigError):
                resolve_env_path("", {})

    def test_error_messages_do_not_leak_secret_values(self):
        payload = valid_payload()
        payload["ble_address"] = "CC:DD:EE:FF:00:11:22:33"
        with tempfile.TemporaryDirectory() as tmp:
            try:
                load_env(self.write(tmp, payload))
            except ConfigError as exc:
                text = str(exc)
            else:
                self.fail("expected ConfigError")
        self.assertNotIn(USER, text)
        self.assertNotIn(PASSWORD, text)
        self.assertNotIn("CC:DD:EE:FF:00:11:22:33", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
