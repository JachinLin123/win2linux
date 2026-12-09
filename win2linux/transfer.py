from __future__ import annotations

import errno
import hashlib
import os
import posixpath
import stat
import threading
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable

EventHandler = Callable[[str, dict[str, Any]], None]


class UploadCancelled(Exception):
    """Raised when the user cancels the active transfer."""


@dataclass(frozen=True, slots=True)
class SourceFile:
    local_path: Path
    remote_path: PurePosixPath
    size: int


@dataclass(slots=True)
class UploadPlan:
    files: list[SourceFile]
    directories: list[PurePosixPath]


@dataclass(slots=True)
class UploadStats:
    uploaded: int = 0
    skipped: int = 0
    failed: int = 0
    cancelled: bool = False

    @property
    def processed(self) -> int:
        return self.uploaded + self.skipped + self.failed


def normalize_remote_root(value: str) -> PurePosixPath:
    value = value.strip()
    if not value or "\x00" in value:
        raise ValueError("请填写有效的 Linux 远端目录。")
    path = PurePosixPath(value)
    if not path.is_absolute():
        raise ValueError("Linux 远端目录必须是绝对路径，例如 /home/user/uploads。")
    return PurePosixPath(posixpath.normpath(str(path)))


def _relative_posix(path: Path) -> PurePosixPath:
    return PurePosixPath(*path.parts)


def discover_sources(sources: Iterable[str | os.PathLike[str]], remote_root: str) -> UploadPlan:
    root = normalize_remote_root(remote_root)
    files: dict[PurePosixPath, SourceFile] = {}
    directories: set[PurePosixPath] = set()

    for source in sources:
        local = Path(source).expanduser().resolve(strict=True)
        if local.is_file():
            remote_path = root / local.name
            item = SourceFile(local, remote_path, local.stat().st_size)
            previous = files.get(remote_path)
            if previous is not None and previous.local_path != local:
                raise ValueError(f"多个本地文件对应同一远端路径：{remote_path}")
            files[remote_path] = item
            continue

        if not local.is_dir():
            raise ValueError(f"不是可上传的文件或目录：{local}")
        if not local.name:
            raise ValueError(f"不能上传磁盘根目录，请选择其中的子目录：{local}")

        remote_base = root / local.name
        directories.add(remote_base)
        for current, dir_names, file_names in os.walk(local, followlinks=False):
            dir_names.sort()
            file_names.sort()
            current_path = Path(current)
            relative_dir = current_path.relative_to(local)
            for dir_name in dir_names:
                directories.add(remote_base / _relative_posix(relative_dir / dir_name))
            for file_name in file_names:
                file_path = current_path / file_name
                if not file_path.is_file():
                    continue
                relative_file = relative_dir / file_name
                remote_path = remote_base / _relative_posix(relative_file)
                item = SourceFile(file_path, remote_path, file_path.stat().st_size)
                previous = files.get(remote_path)
                if previous is not None and previous.local_path != file_path:
                    raise ValueError(f"多个本地文件对应同一远端路径：{remote_path}")
                files[remote_path] = item

    ordered_files = sorted(files.values(), key=lambda item: str(item.remote_path))
    ordered_directories = sorted(directories, key=lambda path: (len(path.parts), str(path)))
    return UploadPlan(ordered_files, ordered_directories)


def sha256_local(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_remote(sftp: Any, path: PurePosixPath) -> str:
    digest = hashlib.sha256()
    with sftp.open(str(path), "rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _is_missing(exc: OSError) -> bool:
    return getattr(exc, "errno", None) == errno.ENOENT


class UploadService:
    def __init__(
        self,
        sftp: Any,
        event_handler: EventHandler | None = None,
        cancel_event: threading.Event | None = None,
        remote_hasher: Callable[[list[PurePosixPath]], dict[str, str]] | None = None,
    ) -> None:
        self.sftp = sftp
        self.event_handler = event_handler or (lambda _event, _data: None)
        self.cancel_event = cancel_event or threading.Event()
        self.remote_hasher = remote_hasher
        self.completed_bytes = 0

    def _emit(self, event: str, **data: Any) -> None:
        self.event_handler(event, data)

    def _check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise UploadCancelled()

    def run(self, sources: Iterable[str | os.PathLike[str]], remote_root: str, conflict_action: str = "overwrite") -> UploadStats:
        if conflict_action not in {"overwrite", "skip"}:
            raise ValueError("不支持的同名文件处理方式。")

        self._emit("scan_started")
        plan = discover_sources(sources, remote_root)
        total_bytes = sum(item.size for item in plan.files)
        self.completed_bytes = 0
        self._emit(
            "scan_finished",
            files=len(plan.files),
            directories=len(plan.directories),
            total_bytes=total_bytes,
        )
        stats = UploadStats()

        try:
            for directory in plan.directories:
                self._check_cancelled()
                self.mkdir_p(directory)

            comparisons = self._preflight(plan.files)
            for item in plan.files:
                self._check_cancelled()
                self._emit("file_started", local=str(item.local_path), remote=str(item.remote_path), size=item.size)
                try:
                    result = comparisons[item.remote_path]
                    if isinstance(result, Exception):
                        raise result
                    exists, identical = result
                    if identical:
                        stats.skipped += 1
                        self.completed_bytes += item.size
                        self._emit(
                            "file_skipped",
                            remote=str(item.remote_path),
                            reason="名称及内容均相同",
                            done_bytes=self.completed_bytes,
                        )
                        continue
                    if exists and conflict_action == "skip":
                        stats.skipped += 1
                        self.completed_bytes += item.size
                        self._emit(
                            "file_skipped",
                            remote=str(item.remote_path),
                            reason="远端同名文件内容不同，按设置保留远端文件",
                            done_bytes=self.completed_bytes,
                        )
                        continue

                    self._upload_one(item)
                    stats.uploaded += 1
                    self.completed_bytes += item.size
                    self._emit(
                        "file_uploaded",
                        remote=str(item.remote_path),
                        replaced=exists,
                        done_bytes=self.completed_bytes,
                    )
                except UploadCancelled:
                    raise
                except Exception as exc:
                    stats.failed += 1
                    self.completed_bytes += item.size
                    self._emit(
                        "file_failed",
                        remote=str(item.remote_path),
                        error=str(exc),
                        done_bytes=self.completed_bytes,
                    )
        except UploadCancelled:
            stats.cancelled = True
            self._emit("cancelled", stats=asdict(stats))

        self._emit("finished", stats=asdict(stats), total_bytes=total_bytes, done_bytes=self.completed_bytes)
        return stats

    def _preflight(self, files: list[SourceFile]) -> dict[PurePosixPath, tuple[bool, bool] | Exception]:
        results: dict[PurePosixPath, tuple[bool, bool] | Exception] = {}
        pending: list[SourceFile] = []

        for item in files:
            self._check_cancelled()
            try:
                remote_stat = self.sftp.stat(str(item.remote_path))
                if not stat.S_ISREG(remote_stat.st_mode):
                    raise OSError(f"远端目标不是普通文件：{item.remote_path}")
                if remote_stat.st_size != item.size:
                    results[item.remote_path] = (True, False)
                elif item.size == 0:
                    results[item.remote_path] = (True, True)
                else:
                    pending.append(item)
            except OSError as exc:
                if _is_missing(exc):
                    results[item.remote_path] = (False, False)
                else:
                    results[item.remote_path] = exc
            except Exception as exc:
                results[item.remote_path] = exc

        if not pending:
            return results

        self._emit("check_started", total=len(pending))
        remote_hashes: dict[str, str] = {}
        if self.remote_hasher is not None:
            try:
                remote_hashes = self.remote_hasher([item.remote_path for item in pending])
            except Exception as exc:
                self._emit("warning", message=f"服务器端批量校验不可用，改用兼容模式（{exc}）")

        for index, item in enumerate(pending, start=1):
            self._check_cancelled()
            try:
                remote_digest = remote_hashes.get(str(item.remote_path))
                if remote_digest is None:
                    remote_digest = sha256_remote(self.sftp, item.remote_path)
                results[item.remote_path] = (True, sha256_local(item.local_path) == remote_digest)
            except Exception as exc:
                results[item.remote_path] = exc
            self._emit("check_progress", current=index, total=len(pending), remote=str(item.remote_path))
        return results

    def _upload_one(self, item: SourceFile) -> None:
        self.mkdir_p(item.remote_path.parent)
        temporary = item.remote_path.parent / f".{item.remote_path.name}.{uuid.uuid4().hex}.win2linux.part"

        def progress(transferred: int, total: int) -> None:
            self._check_cancelled()
            self._emit(
                "file_progress",
                remote=str(item.remote_path),
                transferred=transferred,
                file_total=total,
                done_bytes=self.completed_bytes + min(transferred, item.size),
                total_bytes=None,
            )

        try:
            self.sftp.put(str(item.local_path), str(temporary), callback=progress, confirm=True)
            uploaded_size = self.sftp.stat(str(temporary)).st_size
            if uploaded_size != item.size:
                raise OSError(f"上传后大小校验失败：期望 {item.size} 字节，实际 {uploaded_size} 字节")
            self._replace(temporary, item.remote_path)
            try:
                local_stat = item.local_path.stat()
                self.sftp.utime(str(item.remote_path), (local_stat.st_atime, local_stat.st_mtime))
            except OSError as exc:
                self._emit("warning", message=f"文件已上传，但保留修改时间失败：{item.remote_path}（{exc}）")
        except Exception:
            try:
                self.sftp.remove(str(temporary))
            except OSError:
                pass
            raise

    def _replace(self, temporary: PurePosixPath, target: PurePosixPath) -> None:
        try:
            self.sftp.posix_rename(str(temporary), str(target))
            return
        except (AttributeError, OSError):
            # Standard SFTP rename cannot overwrite on every server. The complete
            # temporary file is already verified before the old target is removed.
            pass

        try:
            self.sftp.remove(str(target))
        except OSError as exc:
            if not _is_missing(exc):
                raise
        self.sftp.rename(str(temporary), str(target))

    def mkdir_p(self, path: PurePosixPath) -> None:
        if not path.is_absolute():
            raise ValueError(f"远端目录必须是绝对路径：{path}")
        current = PurePosixPath("/")
        for part in path.parts[1:]:
            current = current / part
            try:
                self.sftp.mkdir(str(current))
            except OSError as exc:
                try:
                    info = self.sftp.stat(str(current))
                except OSError:
                    raise exc
                if not stat.S_ISDIR(info.st_mode):
                    raise OSError(f"远端路径存在但不是目录：{current}")
