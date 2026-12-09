from __future__ import annotations

import hashlib
import shlex
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import create_autospec, patch

import paramiko

from win2linux.ssh import ConnectionSettings, RemoteBatchHasher, open_sftp


class FakeStream:
    def __init__(self, data: bytes, exit_status: int = 0) -> None:
        self.data = data
        self.channel = SimpleNamespace(recv_exit_status=lambda: exit_status)

    def read(self) -> bytes:
        return self.data


class FakeHashClient:
    def __init__(self, files: dict[str, bytes], exit_status: int = 0) -> None:
        self.files = files
        self.exit_status = exit_status
        self.commands: list[str] = []

    def exec_command(self, command: str):
        self.commands.append(command)
        paths = shlex.split(command)[3:]
        if self.exit_status:
            return None, FakeStream(b"", self.exit_status), FakeStream(b"sha256sum unavailable")
        output = bytearray()
        for path in paths:
            output.extend(hashlib.sha256(self.files[path]).hexdigest().encode("ascii"))
            output.extend(b"  " + path.encode("utf-8") + b"\x00")
        return None, FakeStream(bytes(output)), FakeStream(b"")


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

    def test_remote_batch_hasher_handles_spaces_and_multiple_batches(self) -> None:
        files = {
            "/uploads/a file.js": b"first",
            "/uploads/b.js": b"second",
            "/uploads/目录/c.js": b"third",
        }
        client = FakeHashClient(files)
        hasher = RemoteBatchHasher(client, max_command_chars=35)
        paths = [PurePosixPath(path) for path in files]
        result = hasher.hash(paths)
        self.assertGreater(len(client.commands), 1)
        self.assertEqual(set(result), set(files))
        for path, content in files.items():
            self.assertEqual(result[path], hashlib.sha256(content).hexdigest())
        self.assertTrue(all(command.startswith("sha256sum -z -- ") for command in client.commands))

    def test_remote_batch_hasher_reports_unsupported_command(self) -> None:
        client = FakeHashClient({}, exit_status=127)
        with self.assertRaises(OSError):
            RemoteBatchHasher(client).hash([PurePosixPath("/uploads/a.js")])


if __name__ == "__main__":
    unittest.main()
