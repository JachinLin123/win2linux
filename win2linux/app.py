from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from . import __version__
from .config import AppConfig, ConfigStore
from .ssh import ConnectionSettings, RemoteBatchHasher, open_connection, test_connection
from .transfer import UploadService


def human_size(value: int) -> str:
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


class Win2LinuxApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.store = ConfigStore()
        self.known_hosts = self.store.path.parent / "known_hosts"
        self.events: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
        self.worker: threading.Thread | None = None
        self.cancel_event = threading.Event()
        self.sources: list[str] = []
        self.busy = False
        self.total_bytes = 0

        self.host_var = tk.StringVar()
        self.port_var = tk.StringVar(value="22")
        self.username_var = tk.StringVar()
        self.remote_dir_var = tk.StringVar(value="/tmp/win2linux")
        self.password_var = tk.StringVar()
        self.key_file_var = tk.StringVar()
        self.key_passphrase_var = tk.StringVar()
        self.trust_var = tk.BooleanVar(value=True)
        self.conflict_var = tk.StringVar(value="overwrite")
        self.status_var = tk.StringVar(value="就绪")
        self.progress_var = tk.DoubleVar(value=0)

        self.root.title(f"Win2Linux {__version__}")
        self.root.minsize(900, 680)
        self._build_ui()
        self._load_config()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._poll_events)

    def _build_ui(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(2, weight=1)
        outer = ttk.Frame(self.root, padding=12)
        outer.grid(row=0, column=0, sticky="nsew")
        outer.columnconfigure(0, weight=1)

        connection = ttk.LabelFrame(outer, text="Linux / SSH 连接", padding=10)
        connection.grid(row=0, column=0, sticky="ew")
        connection.columnconfigure(1, weight=1)
        connection.columnconfigure(4, weight=1)

        ttk.Label(connection, text="主机地址").grid(row=0, column=0, sticky="w", padx=(0, 6), pady=4)
        self.host_entry = ttk.Entry(connection, textvariable=self.host_var, width=30)
        self.host_entry.grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(connection, text="端口").grid(row=0, column=2, sticky="w", padx=(12, 6), pady=4)
        self.port_entry = ttk.Entry(connection, textvariable=self.port_var, width=7)
        self.port_entry.grid(row=0, column=3, sticky="w", pady=4)
        ttk.Label(connection, text="用户名").grid(row=0, column=4, sticky="w", padx=(12, 6), pady=4)
        self.username_entry = ttk.Entry(connection, textvariable=self.username_var, width=18)
        self.username_entry.grid(row=0, column=5, sticky="ew", pady=4)

        ttk.Label(connection, text="远端目录").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=4)
        self.remote_entry = ttk.Entry(connection, textvariable=self.remote_dir_var)
        self.remote_entry.grid(row=1, column=1, columnspan=5, sticky="ew", pady=4)

        ttk.Label(connection, text="密码").grid(row=2, column=0, sticky="w", padx=(0, 6), pady=4)
        self.password_entry = ttk.Entry(connection, textvariable=self.password_var, show="●", width=30)
        self.password_entry.grid(row=2, column=1, sticky="ew", pady=4)
        ttk.Label(connection, text="私钥文件").grid(row=2, column=2, columnspan=2, sticky="w", padx=(12, 6), pady=4)
        self.key_entry = ttk.Entry(connection, textvariable=self.key_file_var)
        self.key_entry.grid(row=2, column=4, sticky="ew", pady=4)
        self.key_button = ttk.Button(connection, text="浏览…", command=self._choose_key)
        self.key_button.grid(row=2, column=5, sticky="e", pady=4)

        ttk.Label(connection, text="私钥口令").grid(row=3, column=0, sticky="w", padx=(0, 6), pady=4)
        self.passphrase_entry = ttk.Entry(connection, textvariable=self.key_passphrase_var, show="●", width=30)
        self.passphrase_entry.grid(row=3, column=1, sticky="ew", pady=4)
        self.trust_check = ttk.Checkbutton(
            connection,
            text="首次连接时信任并保存主机指纹",
            variable=self.trust_var,
        )
        self.trust_check.grid(row=3, column=2, columnspan=4, sticky="w", padx=(12, 0), pady=4)

        action_row = ttk.Frame(connection)
        action_row.grid(row=4, column=0, columnspan=6, sticky="ew", pady=(8, 0))
        self.save_button = ttk.Button(action_row, text="保存配置", command=lambda: self._save_config(True))
        self.save_button.pack(side="left")
        self.test_button = ttk.Button(action_row, text="测试连接", command=self._test_connection)
        self.test_button.pack(side="left", padx=(8, 20))
        ttk.Label(action_row, text="同名但内容不同：").pack(side="left")
        self.conflict_combo = ttk.Combobox(
            action_row,
            textvariable=self.conflict_var,
            values=("overwrite", "skip"),
            state="readonly",
            width=12,
        )
        self.conflict_combo.pack(side="left")
        ttk.Label(action_row, text="（overwrite=覆盖，skip=保留远端）").pack(side="left", padx=(6, 0))

        sources_frame = ttk.LabelFrame(self.root, text="上传内容（目录会保留其名称和内部结构）", padding=10)
        sources_frame.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 12))
        sources_frame.columnconfigure(0, weight=1)
        self.source_list = tk.Listbox(sources_frame, height=7, activestyle="dotbox")
        self.source_list.grid(row=0, column=0, rowspan=5, sticky="nsew")
        source_scroll = ttk.Scrollbar(sources_frame, orient="vertical", command=self.source_list.yview)
        source_scroll.grid(row=0, column=1, rowspan=5, sticky="ns")
        self.source_list.configure(yscrollcommand=source_scroll.set)
        self.add_files_button = ttk.Button(sources_frame, text="添加文件…", command=self._add_files)
        self.add_files_button.grid(row=0, column=2, sticky="ew", padx=(10, 0), pady=2)
        self.add_dir_button = ttk.Button(sources_frame, text="添加目录…", command=self._add_directory)
        self.add_dir_button.grid(row=1, column=2, sticky="ew", padx=(10, 0), pady=2)
        self.remove_button = ttk.Button(sources_frame, text="移除选中", command=self._remove_selected)
        self.remove_button.grid(row=2, column=2, sticky="ew", padx=(10, 0), pady=2)
        self.clear_button = ttk.Button(sources_frame, text="清空列表", command=self._clear_sources)
        self.clear_button.grid(row=3, column=2, sticky="ew", padx=(10, 0), pady=2)

        transfer = ttk.Frame(self.root, padding=(12, 0, 12, 8))
        transfer.grid(row=3, column=0, sticky="ew")
        transfer.columnconfigure(2, weight=1)
        self.start_button = ttk.Button(transfer, text="开始上传", command=self._start_upload)
        self.start_button.grid(row=0, column=0, padx=(0, 8))
        self.cancel_button = ttk.Button(transfer, text="取消", command=self.cancel_event.set, state="disabled")
        self.cancel_button.grid(row=0, column=1, padx=(0, 12))
        self.progress = ttk.Progressbar(transfer, variable=self.progress_var, maximum=100)
        self.progress.grid(row=0, column=2, sticky="ew")
        ttk.Label(transfer, textvariable=self.status_var).grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))

        log_frame = ttk.LabelFrame(self.root, text="运行日志", padding=8)
        log_frame.grid(row=2, column=0, sticky="nsew", padx=12, pady=(0, 12))
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log_text = tk.Text(log_frame, height=12, wrap="word", state="disabled", font=("Consolas", 9))
        self.log_text.grid(row=0, column=0, sticky="nsew")
        log_scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        log_scroll.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=log_scroll.set)

        self.interactive_widgets = [
            self.host_entry,
            self.port_entry,
            self.username_entry,
            self.remote_entry,
            self.password_entry,
            self.key_entry,
            self.passphrase_entry,
            self.key_button,
            self.trust_check,
            self.save_button,
            self.test_button,
            self.add_files_button,
            self.add_dir_button,
            self.remove_button,
            self.clear_button,
            self.start_button,
        ]

    def _load_config(self) -> None:
        try:
            config = self.store.load()
        except ValueError as exc:
            self.root.after(0, lambda: messagebox.showerror("配置读取失败", str(exc)))
            config = AppConfig()
        self.host_var.set(config.host)
        self.port_var.set(str(config.port))
        self.username_var.set(config.username)
        self.remote_dir_var.set(config.remote_dir)
        self.key_file_var.set(config.key_file)
        self.trust_var.set(config.trust_on_first_use)
        self.conflict_var.set(config.conflict_action)
        try:
            self.root.geometry(config.window_geometry)
        except tk.TclError:
            self.root.geometry("1000x760")

    def _current_config(self) -> AppConfig:
        config = AppConfig(
            host=self.host_var.get().strip(),
            port=int(self.port_var.get().strip()),
            username=self.username_var.get().strip(),
            remote_dir=self.remote_dir_var.get().strip(),
            key_file=self.key_file_var.get().strip(),
            trust_on_first_use=self.trust_var.get(),
            conflict_action=self.conflict_var.get(),
            window_geometry=self.root.geometry(),
        )
        config.validate()
        return config

    def _settings(self, config: AppConfig) -> ConnectionSettings:
        settings = ConnectionSettings.from_config(
            config,
            password=self.password_var.get(),
            key_passphrase=self.key_passphrase_var.get(),
        )
        settings.validate()
        return settings

    def _save_config(self, show_message: bool = False) -> bool:
        try:
            self.store.save(self._current_config())
            if show_message:
                messagebox.showinfo("配置已保存", f"配置已保存到：\n{self.store.path}\n\n密码和私钥口令不会写入配置文件。")
            return True
        except (OSError, ValueError) as exc:
            if show_message:
                messagebox.showerror("保存失败", str(exc))
            return False

    def _choose_key(self) -> None:
        path = filedialog.askopenfilename(title="选择 SSH 私钥", filetypes=[("所有文件", "*.*")])
        if path:
            self.key_file_var.set(path)

    def _add_sources(self, paths: list[str] | tuple[str, ...]) -> None:
        existing = {os.path.normcase(os.path.abspath(item)) for item in self.sources}
        for path in paths:
            key = os.path.normcase(os.path.abspath(path))
            if key not in existing:
                self.sources.append(path)
                self.source_list.insert("end", path)
                existing.add(key)

    def _add_files(self) -> None:
        self._add_sources(filedialog.askopenfilenames(title="选择要上传的文件"))

    def _add_directory(self) -> None:
        path = filedialog.askdirectory(title="选择要上传的目录")
        if path:
            self._add_sources([path])

    def _remove_selected(self) -> None:
        for index in reversed(self.source_list.curselection()):
            self.source_list.delete(index)
            del self.sources[index]

    def _clear_sources(self) -> None:
        self.sources.clear()
        self.source_list.delete(0, "end")

    def _set_busy(self, busy: bool, uploading: bool = False) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        for widget in self.interactive_widgets:
            widget.configure(state=state)
        self.conflict_combo.configure(state="disabled" if busy else "readonly")
        self.cancel_button.configure(state="normal" if busy and uploading else "disabled")

    def _test_connection(self) -> None:
        try:
            config = self._current_config()
            settings = self._settings(config)
        except ValueError as exc:
            messagebox.showerror("连接信息不完整", str(exc))
            return
        self._save_config()
        self._set_busy(True)
        self.status_var.set("正在测试 SSH 连接…")
        self._append_log(f"正在连接 {settings.username}@{settings.host}:{settings.port} …")
        self.worker = threading.Thread(target=self._test_worker, args=(settings,), daemon=True)
        self.worker.start()

    def _test_worker(self, settings: ConnectionSettings) -> None:
        try:
            message = test_connection(settings, self.known_hosts)
            self.events.put(("test_succeeded", {"message": message}))
        except Exception as exc:
            self.events.put(("fatal", {"message": f"连接失败：{exc}"}))

    def _start_upload(self) -> None:
        if not self.sources:
            messagebox.showwarning("没有上传内容", "请先添加文件或目录。")
            return
        try:
            config = self._current_config()
            settings = self._settings(config)
        except ValueError as exc:
            messagebox.showerror("上传信息不完整", str(exc))
            return
        self._save_config()
        self.cancel_event = threading.Event()
        self.total_bytes = 0
        self.progress_var.set(0)
        self._set_busy(True, uploading=True)
        self.status_var.set("正在连接…")
        self._append_log("─" * 70)
        self.worker = threading.Thread(
            target=self._upload_worker,
            args=(settings, list(self.sources), config.conflict_action),
            daemon=True,
        )
        self.worker.start()

    def _upload_worker(self, settings: ConnectionSettings, sources: list[str], conflict_action: str) -> None:
        try:
            with open_connection(settings, self.known_hosts) as (client, sftp):
                self.events.put(("connected", {"host": settings.host}))
                hasher = RemoteBatchHasher(client)
                service = UploadService(sftp, self._emit, self.cancel_event, remote_hasher=hasher.hash)
                service.run(sources, settings.remote_dir, conflict_action)
        except Exception as exc:
            self.events.put(("fatal", {"message": f"上传终止：{exc}"}))

    def _emit(self, event: str, data: dict[str, Any]) -> None:
        self.events.put((event, data))

    def _poll_events(self) -> None:
        try:
            while True:
                event, data = self.events.get_nowait()
                self._handle_event(event, data)
        except queue.Empty:
            pass
        if self.root.winfo_exists():
            self.root.after(100, self._poll_events)

    def _handle_event(self, event: str, data: dict[str, Any]) -> None:
        if event == "connected":
            self._append_log("SSH 连接成功，开始扫描上传内容。")
        elif event == "scan_started":
            self.status_var.set("正在扫描本地文件…")
        elif event == "scan_finished":
            self.total_bytes = data["total_bytes"]
            self.status_var.set(
                f"发现 {data['files']} 个文件、{data['directories']} 个目录，共 {human_size(self.total_bytes)}"
            )
            self._append_log(self.status_var.get())
        elif event == "check_started":
            self.status_var.set(f"正在服务器端校验 {data['total']} 个同名文件…")
            self._append_log(self.status_var.get())
        elif event == "check_progress":
            self.status_var.set(f"重复校验：{data['current']} / {data['total']}")
        elif event == "file_started":
            self.status_var.set(f"正在处理：{data['remote']}")
        elif event == "file_progress":
            self._set_progress(data["done_bytes"])
        elif event == "file_skipped":
            self._set_progress(data["done_bytes"])
            self._append_log(f"[跳过] {data['remote']} — {data['reason']}")
        elif event == "file_uploaded":
            self._set_progress(data["done_bytes"])
            action = "覆盖" if data["replaced"] else "上传"
            self._append_log(f"[{action}] {data['remote']}")
        elif event == "file_failed":
            self._set_progress(data["done_bytes"])
            self._append_log(f"[失败] {data['remote']} — {data['error']}")
        elif event == "warning":
            self._append_log(f"[警告] {data['message']}")
        elif event == "cancelled":
            self._append_log("用户取消了上传。")
        elif event == "finished":
            self._upload_finished(data)
        elif event == "test_succeeded":
            self._set_busy(False)
            self.status_var.set("连接测试成功")
            self._append_log(data["message"])
            messagebox.showinfo("连接成功", data["message"])
        elif event == "fatal":
            self._set_busy(False)
            self.status_var.set("操作失败")
            self._append_log(data["message"])
            messagebox.showerror("操作失败", data["message"])

    def _set_progress(self, done_bytes: int) -> None:
        if self.total_bytes > 0:
            self.progress_var.set(min(100, done_bytes * 100 / self.total_bytes))
            self.status_var.set(f"已处理 {human_size(done_bytes)} / {human_size(self.total_bytes)}")
        else:
            self.progress_var.set(0)

    def _upload_finished(self, data: dict[str, Any]) -> None:
        self._set_busy(False)
        stats = data["stats"]
        if stats["cancelled"]:
            self.status_var.set("已取消")
            self._append_log(
                f"本次结果：上传 {stats['uploaded']}，跳过 {stats['skipped']}，失败 {stats['failed']}，已取消。"
            )
            return
        if self.total_bytes == 0:
            self.progress_var.set(100)
        summary = f"完成：上传 {stats['uploaded']} 个，跳过 {stats['skipped']} 个，失败 {stats['failed']} 个。"
        self.status_var.set(summary)
        self._append_log(summary)
        if stats["failed"]:
            messagebox.showwarning("上传完成（有失败项）", summary + "\n请查看运行日志。")
        else:
            messagebox.showinfo("上传完成", summary)

    def _append_log(self, message: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", message + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _on_close(self) -> None:
        if self.busy and not messagebox.askyesno("确认退出", "当前任务尚未结束，确定取消并退出吗？"):
            return
        self.cancel_event.set()
        self._save_config()
        self.root.destroy()


def main() -> None:
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    Win2LinuxApp(root)
    root.mainloop()
