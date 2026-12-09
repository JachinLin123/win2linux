from __future__ import annotations

import hashlib
import io
import stat
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import Mock, patch

from win2linux.transfer import UploadService, discover_sources, normalize_remote_root


class FakeSFTP:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.directories = {"/"}

    def stat(self, path: str):
        if path in self.files:
            return SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_size=len(self.files[path]))
        if path in self.directories:
            return SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_size=0)
        raise OSError(2, "No such file")

    def open(self, path: str, mode: str = "rb"):
        if path not in self.files:
            raise OSError(2, "No such file")
        return io.BytesIO(self.files[path])

    def mkdir(self, path: str) -> None:
        parent = str(PurePosixPath(path).parent)
        if parent not in self.directories:
            raise OSError(2, "No such parent")
        self.directories.add(path)

    def put(self, local: str, remote: str, callback=None, confirm: bool = True):
        data = Path(local).read_bytes()
        if callback:
            callback(0, len(data))
            callback(len(data), len(data))
        self.files[remote] = data
        return SimpleNamespace(st_size=len(data))

    def posix_rename(self, temporary: str, target: str) -> None:
        self.files[target] = self.files.pop(temporary)

    def rename(self, temporary: str, target: str) -> None:
        if target in self.files:
            raise OSError(17, "File exists")
        self.files[target] = self.files.pop(temporary)

    def remove(self, path: str) -> None:
        if path not in self.files:
            raise OSError(2, "No such file")
        del self.files[path]

    def utime(self, path: str, times) -> None:
        if path not in self.files:
            raise OSError(2, "No such file")


class TransferTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def make_file(self, name: str, content: bytes) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_directory_structure_and_empty_directories_are_preserved(self) -> None:
        source = self.root / "folder"
        (source / "empty").mkdir(parents=True)
        (source / "nested").mkdir()
        (source / "nested" / "a.txt").write_bytes(b"a")
        plan = discover_sources([source], "/uploads")
        self.assertEqual([str(item.remote_path) for item in plan.files], ["/uploads/folder/nested/a.txt"])
        self.assertIn(PurePosixPath("/uploads/folder/empty"), plan.directories)

    def test_same_content_with_different_names_is_not_duplicate(self) -> None:
        first = self.make_file("first.txt", b"identical")
        second = self.make_file("second.txt", b"identical")
        sftp = FakeSFTP()
        stats = UploadService(sftp).run([first, second], "/uploads")
        self.assertEqual(stats.uploaded, 2)
        self.assertEqual(stats.skipped, 0)
        self.assertEqual(sftp.files["/uploads/first.txt"], b"identical")
        self.assertEqual(sftp.files["/uploads/second.txt"], b"identical")

    def test_same_name_size_and_content_is_skipped(self) -> None:
        local = self.make_file("same.txt", b"same")
        sftp = FakeSFTP()
        sftp.files["/uploads/same.txt"] = b"same"
        with (
            patch("win2linux.transfer.sha256_local", return_value="x") as local_hash,
            patch("win2linux.transfer.sha256_remote", return_value="x"),
        ):
            stats = UploadService(sftp).run([local], "/uploads")
        self.assertEqual(stats.skipped, 1)
        self.assertEqual(stats.uploaded, 0)
        local_hash.assert_called_once()
        self.assertFalse(any(path.endswith(".part") for path in sftp.files))

    def test_same_name_different_content_is_overwritten(self) -> None:
        local = self.make_file("same.txt", b"new content")
        sftp = FakeSFTP()
        sftp.files["/uploads/same.txt"] = b"old"
        stats = UploadService(sftp).run([local], "/uploads", "overwrite")
        self.assertEqual(stats.uploaded, 1)
        self.assertEqual(sftp.files["/uploads/same.txt"], b"new content")

    def test_same_size_different_content_is_not_misclassified(self) -> None:
        local = self.make_file("same.txt", b"new")
        sftp = FakeSFTP()
        sftp.files["/uploads/same.txt"] = b"old"
        stats = UploadService(sftp).run([local], "/uploads")
        self.assertEqual(stats.uploaded, 1)
        self.assertEqual(sftp.files["/uploads/same.txt"], b"new")

    def test_conflict_skip_preserves_remote_file(self) -> None:
        local = self.make_file("same.txt", b"new")
        sftp = FakeSFTP()
        sftp.files["/uploads/same.txt"] = b"old"
        stats = UploadService(sftp).run([local], "/uploads", "skip")
        self.assertEqual(stats.skipped, 1)
        self.assertEqual(sftp.files["/uploads/same.txt"], b"old")

    def test_empty_file_duplicate_is_skipped(self) -> None:
        local = self.make_file("empty.bin", b"")
        sftp = FakeSFTP()
        sftp.files["/uploads/empty.bin"] = b""
        stats = UploadService(sftp).run([local], "/uploads")
        self.assertEqual(stats.skipped, 1)

    def test_server_side_batch_hashing_avoids_sftp_file_reads(self) -> None:
        first = self.make_file("first.js", b"same")
        second = self.make_file("second.js", b"same")
        sftp = FakeSFTP()
        sftp.files["/uploads/first.js"] = b"same"
        sftp.files["/uploads/second.js"] = b"same"
        digest = hashlib.sha256(b"same").hexdigest()
        hasher = Mock(return_value={
            "/uploads/first.js": digest,
            "/uploads/second.js": digest,
        })
        with patch("win2linux.transfer.sha256_remote", side_effect=AssertionError("SFTP read was used")):
            stats = UploadService(sftp, remote_hasher=hasher).run([first, second], "/uploads")
        self.assertEqual(stats.skipped, 2)
        hasher.assert_called_once_with([
            PurePosixPath("/uploads/first.js"),
            PurePosixPath("/uploads/second.js"),
        ])

    def test_unsupported_server_hashing_falls_back_to_sftp(self) -> None:
        local = self.make_file("same.js", b"same")
        sftp = FakeSFTP()
        sftp.files["/uploads/same.js"] = b"same"
        hasher = Mock(side_effect=OSError("sha256sum unavailable"))
        events = []
        service = UploadService(sftp, lambda event, data: events.append(event), remote_hasher=hasher)
        stats = service.run([local], "/uploads")
        self.assertEqual(stats.skipped, 1)
        self.assertIn("warning", events)

    def test_remote_root_must_be_absolute(self) -> None:
        with self.assertRaises(ValueError):
            normalize_remote_root("relative/path")
        self.assertEqual(str(normalize_remote_root("/a/../b")), "/b")


if __name__ == "__main__":
    unittest.main()
