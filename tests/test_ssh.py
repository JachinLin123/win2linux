from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import create_autospec, patch

import paramiko

from win2linux.ssh import ConnectionSettings, open_sftp


class SSHTests(unittest.TestCase):
    def test_open_sftp_uses_real_connect_signature(self) -> None:
        # Autospec rejects misspelled or unsupported keyword arguments. This
        # regression test catches errors that a fully mocked connect would hide.
        client = create_autospec(paramiko.SSHClient, instance=True)
        sftp = create_autospec(paramiko.SFTPClient, instance=True)
        client.open_sftp.return_value = sftp
        settings = ConnectionSettings(
            host="192.0.2.1",
            port=22,
            username="tester",
            remote_dir="/tmp/uploads",
            trust_on_first_use=False,
        )

        with tempfile.TemporaryDirectory() as temporary:
            known_hosts = Path(temporary) / "known_hosts"
            with patch("win2linux.ssh.paramiko.SSHClient", return_value=client):
                with open_sftp(settings, known_hosts) as opened:
                    self.assertIs(opened, sftp)

        connect = client.connect.call_args.kwargs
        self.assertTrue(connect["look_for_keys"])
        self.assertTrue(connect["allow_agent"])
        self.assertNotIn("look_for_agent", connect)
        self.assertEqual(connect["hostname"], "192.0.2.1")
        sftp.close.assert_called_once_with()
        client.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
