from __future__ import annotations

import shlex
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterator

import paramiko

from .config import AppConfig
from .transfer import normalize_remote_root


@dataclass(slots=True)
class ConnectionSettings:
    host: str
    port: int
    username: str
    remote_dir: str
    password: str = ""
    key_file: str = ""
    key_passphrase: str = ""
    trust_on_first_use: bool = True

    @classmethod
    def from_config(
        cls,
        config: AppConfig,
        password: str = "",
        key_passphrase: str = "",
    ) -> "ConnectionSettings":
        return cls(
            host=config.host.strip(),
            port=config.port,
            username=config.username.strip(),
            remote_dir=config.remote_dir.strip(),
            password=password,
            key_file=config.key_file.strip(),
            key_passphrase=key_passphrase,
            trust_on_first_use=config.trust_on_first_use,
        )

    def validate(self) -> None:
        if not self.host:
            raise ValueError("请填写 Linux 主机地址。")
        if not self.username:
            raise ValueError("请填写 SSH 用户名。")
        if not 1 <= int(self.port) <= 65535:
            raise ValueError("SSH 端口必须在 1 到 65535 之间。")
        normalize_remote_root(self.remote_dir)
        if self.key_file and not Path(self.key_file).expanduser().is_file():
            raise ValueError("所选的 SSH 私钥文件不存在。")


class RemoteBatchHasher:
    """Calculate SHA-256 on Linux without downloading remote file contents."""

    def __init__(self, client: paramiko.SSHClient, max_command_chars: int = 48_000) -> None:
        self.client = client
        self.max_command_chars = max_command_chars

    def hash(self, paths: list[PurePosixPath]) -> dict[str, str]:
        results: dict[str, str] = {}
        for batch in self._batches(paths):
            command = "sha256sum -z -- " + shlex.join([str(path) for path in batch])
            _stdin, stdout, stderr = self.client.exec_command(command)
            output = stdout.read()
            error = stderr.read().decode("utf-8", errors="replace").strip()
            exit_status = stdout.channel.recv_exit_status()
            if exit_status != 0:
                raise OSError(f"sha256sum 返回状态 {exit_status}：{error or '无错误详情'}")
            for record in output.split(b"\x00"):
                if not record:
                    continue
                if len(record) < 67:
                    raise OSError("服务器返回了无法识别的 sha256sum 输出。")
                digest = record[:64].decode("ascii")
                if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest.lower()):
                    raise OSError("服务器返回了无效的 SHA-256 摘要。")
                path = record[66:].decode("utf-8", errors="surrogateescape")
                results[path] = digest.lower()
        return results

    def _batches(self, paths: list[PurePosixPath]) -> Iterator[list[PurePosixPath]]:
        batch: list[PurePosixPath] = []
        length = 0
        for path in paths:
            path_length = len(shlex.quote(str(path))) + 1
            if batch and length + path_length > self.max_command_chars:
                yield batch
                batch = []
                length = 0
            batch.append(path)
            length += path_length
        if batch:
            yield batch


@contextmanager
def open_connection(
    settings: ConnectionSettings,
    known_hosts: Path,
) -> Iterator[tuple[paramiko.SSHClient, paramiko.SFTPClient]]:
    settings.validate()
    known_hosts.parent.mkdir(parents=True, exist_ok=True)
    client = paramiko.SSHClient()
    if known_hosts.exists():
        client.load_host_keys(str(known_hosts))
    client.set_missing_host_key_policy(
        paramiko.AutoAddPolicy() if settings.trust_on_first_use else paramiko.RejectPolicy()
    )
    sftp = None
    try:
        client.connect(
            hostname=settings.host,
            port=settings.port,
            username=settings.username,
            password=settings.password or None,
            key_filename=settings.key_file or None,
            passphrase=settings.key_passphrase or None,
            timeout=15,
            banner_timeout=20,
            auth_timeout=20,
            look_for_keys=True,
            allow_agent=True,
        )
        if settings.trust_on_first_use:
            client.save_host_keys(str(known_hosts))
        sftp = client.open_sftp()
        yield client, sftp
    finally:
        if sftp is not None:
            sftp.close()
        client.close()


@contextmanager
def open_sftp(settings: ConnectionSettings, known_hosts: Path) -> Iterator[paramiko.SFTPClient]:
    with open_connection(settings, known_hosts) as (_client, sftp):
        yield sftp


def test_connection(settings: ConnectionSettings, known_hosts: Path) -> str:
    with open_sftp(settings, known_hosts) as sftp:
        remote_dir = normalize_remote_root(settings.remote_dir)
        try:
            info = sftp.stat(str(remote_dir))
        except OSError as exc:
            if getattr(exc, "errno", None) == 2:
                return "SSH 连接成功。远端目录尚不存在，上传时会自动创建。"
            raise
        if not stat.S_ISDIR(info.st_mode):
            raise OSError("远端目标路径已存在，但不是目录。")
        return "SSH 连接成功，远端目录可用。"
