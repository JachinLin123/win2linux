from __future__ import annotations

import sys
import tempfile
from pathlib import Path


def smoke_test() -> int:
    from win2linux.config import AppConfig, ConfigStore
    from win2linux.ssh import ConnectionSettings  # Verifies bundled Paramiko imports.
    from win2linux.transfer import discover_sources

    with tempfile.TemporaryDirectory(prefix="win2linux-smoke-") as temporary:
        root = Path(temporary)
        first = root / "first.txt"
        second = root / "second.txt"
        first.write_text("same content", encoding="utf-8")
        second.write_text("same content", encoding="utf-8")
        plan = discover_sources([first, second], "/tmp/win2linux")
        assert len(plan.files) == 2
        assert plan.files[0].remote_path != plan.files[1].remote_path

        store = ConfigStore(root / "config.json")
        store.save(AppConfig(host="localhost", username="tester"))
        assert store.load().host == "localhost"
        settings = ConnectionSettings("localhost", 22, "tester", "/tmp/win2linux")
        settings.validate()
    return 0


def ui_smoke_test() -> int:
    import tkinter as tk

    from win2linux.app import Win2LinuxApp

    root = tk.Tk()
    app = Win2LinuxApp(root)
    root.update_idletasks()
    assert root.winfo_width() >= 900
    assert app.start_button.winfo_exists()
    root.after(200, root.destroy)
    root.mainloop()
    return 0


if __name__ == "__main__":
    if "--smoke-test" in sys.argv:
        raise SystemExit(smoke_test())
    if "--ui-smoke-test" in sys.argv:
        raise SystemExit(ui_smoke_test())
    from win2linux.app import main

    main()
