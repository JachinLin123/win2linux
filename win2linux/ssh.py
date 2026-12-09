from __future__ import annotations

import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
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


@contextmanager
def open_sftp(settings: ConnectionSettings, known_hosts: Path) -> Iterator[paramiko.SFTPClient]:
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
            look_for_agent=True,
            allow_agent=True,
        )
        if settings.trust_on_first_use:
            client.save_host_keys(str(known_hosts))
        sftp = client.open_sftp()
        yield sftp
    finally:
        if sftp is not None:
            sftp.close()
        client.close()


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
