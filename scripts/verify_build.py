from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def main() -> None:
    workspace = Path(__file__).resolve().parents[1]
    executable = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else workspace / "dist" / "Win2Linux.exe"
    if not executable.is_file():
        raise SystemExit(f"Executable not found: {executable}")

    with tempfile.TemporaryDirectory(prefix=".exe-test-", dir=workspace) as temporary:
        environment = os.environ.copy()
        environment["APPDATA"] = temporary
        for argument in ("--smoke-test", "--ui-smoke-test"):
            subprocess.run(
                [str(executable), argument],
                cwd=workspace,
                env=environment,
                check=True,
                timeout=90,
            )

    data = executable.read_bytes()
    print(f"Executable: {executable}")
    print(f"Size: {len(data):,} bytes")
    print(f"SHA-256: {hashlib.sha256(data).hexdigest()}")
    print("Core and packaged UI smoke tests passed.")


if __name__ == "__main__":
    main()
