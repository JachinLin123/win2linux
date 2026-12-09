from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from win2linux.config import AppConfig, ConfigStore


class ConfigTests(unittest.TestCase):
    def test_round_trip_and_unknown_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "config.json"
            store = ConfigStore(path)
            expected = AppConfig(
                host="192.168.1.10",
                port=2222,
                username="dev",
                remote_dir="/home/dev/inbox",
                key_file="C:/keys/id_ed25519",
                trust_on_first_use=False,
                conflict_action="skip",
            )
            store.save(expected)
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("password", raw)
            self.assertNotIn("key_passphrase", raw)
            raw["password"] = "must be ignored"
            path.write_text(json.dumps(raw), encoding="utf-8")
            self.assertEqual(store.load(), expected)

    def test_invalid_port_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            AppConfig(port=70000).validate()

    def test_missing_file_returns_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = ConfigStore(Path(temporary) / "missing.json")
            self.assertEqual(store.load(), AppConfig())


if __name__ == "__main__":
    unittest.main()
