#!/usr/bin/env python3
"""Build the packaged backend sidecar and place it where Tauri expects it.

Usage:
    python scripts/build_backend.py [--python PYTHON] [--target TRIPLE]

The PyInstaller executable is written to ``api/dist/offline-llm-backend`` and
copied to ``src-tauri/binaries/offline-llm-backend-<rust-target-triple>``.
Tauri's ``externalBin`` config bundles that file into the desktop app.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DIR = REPO_ROOT / "api"
TAURI_BIN_DIR = REPO_ROOT / "src-tauri" / "binaries"


def host_target_triple() -> str:
    result = subprocess.run(
        ["rustc", "-vV"], capture_output=True, text=True, check=True
    )
    for line in result.stdout.splitlines():
        if line.startswith("host:"):
            return line.split(":", 1)[1].strip()
    raise RuntimeError("Could not determine rustc host target triple.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="Python interpreter that has requirements and PyInstaller installed.",
    )
    parser.add_argument(
        "--target",
        default=None,
        help="Rust target triple used in the sidecar filename (defaults to host).",
    )
    args = parser.parse_args()

    target = args.target or host_target_triple()
    python = args.python
    if os.sep in python or (os.altsep and os.altsep in python):
        # Keep symlinks intact (resolving a venv interpreter leaves its venv).
        python = os.path.abspath(os.path.expanduser(python))
    subprocess.run(
        [
            python,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "offline_llm_backend.spec",
        ],
        cwd=str(API_DIR),
        check=True,
    )

    exe_name = "offline-llm-backend.exe" if os.name == "nt" else "offline-llm-backend"
    source = API_DIR / "dist" / exe_name
    if not source.is_file():
        raise SystemExit(f"Expected built backend at {source}")

    TAURI_BIN_DIR.mkdir(parents=True, exist_ok=True)
    destination = TAURI_BIN_DIR / f"offline-llm-backend-{target}{source.suffix}"
    shutil.copy2(source, destination)
    destination.chmod(destination.stat().st_mode | 0o111)
    print(f"Backend sidecar ready: {destination} ({destination.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
