from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path


@dataclass(slots=True)
class AppConfig:
    host: str = ""
    port: int = 22
    username: str = ""
    remote_dir: str = "/tmp/win2linux"
    key_file: str = ""
    trust_on_first_use: bool = True
    conflict_action: str = "overwrite"
    window_geometry: str = "1000x760"

    def validate(self) -> None:
        if not 1 <= int(self.port) <= 65535:
            raise ValueError("SSH 端口必须在 1 到 65535 之间。")
        if self.conflict_action not in {"overwrite", "skip"}:
            raise ValueError("同名不同内容文件的处理方式无效。")
        self.port = int(self.port)


class ConfigStore:
    def __init__(self, path: Path | None = None) -> None:
        if path is None:
            base = Path(os.environ.get("APPDATA", Path.home() / ".config"))
            path = base / "Win2Linux" / "config.json"
        self.path = path

    def load(self) -> AppConfig:
        if not self.path.exists():
            return AppConfig()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("配置文件根节点必须是对象。")
            allowed = {item.name for item in fields(AppConfig)}
            config = AppConfig(**{key: value for key, value in raw.items() if key in allowed})
            config.validate()
            return config
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError(f"无法读取配置 {self.path}：{exc}") from exc

    def save(self, config: AppConfig) -> None:
        config.validate()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        try:
            temporary.write_text(
                json.dumps(asdict(config), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(temporary, self.path)
        finally:
            if temporary.exists():
                temporary.unlink(missing_ok=True)
