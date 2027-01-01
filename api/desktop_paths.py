"""Cross-platform application-data locations for the desktop build.

The desktop application must never write conversations, models, documents, or
configuration inside the installation directory. Everything lives under one
per-user data directory, which is also used by the packaged Python sidecar via
``OFFLINE_LLM_DATA_DIR``.

The layout matches the paths documented in the README:

macOS    ~/Library/Application Support/OfflineLLM
Windows  %LOCALAPPDATA%/OfflineLLM
Linux    ~/.local/share/offline-llm (or ``$XDG_DATA_HOME/offline-llm``)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


APP_DATA_DIR_NAME = "OfflineLLM"
LINUX_DATA_DIR_NAME = "offline-llm"


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def desktop_mode_enabled() -> bool:
    """Desktop mode is active when launched by Tauri or given a data dir."""
    return _truthy(os.getenv("OFFLINE_LLM_DESKTOP")) or bool(
        (os.getenv("OFFLINE_LLM_DATA_DIR") or "").strip()
    )


def default_data_dir() -> Path:
    """Return the platform's per-user Offline LLM data directory."""
    if sys.platform == "darwin":
        return (
            Path.home()
            / "Library"
            / "Application Support"
            / APP_DATA_DIR_NAME
        )
    if os.name == "nt":
        local_app_data = os.getenv("LOCALAPPDATA") or os.getenv("APPDATA")
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        return base / APP_DATA_DIR_NAME
    xdg_data_home = os.getenv("XDG_DATA_HOME")
    base = Path(xdg_data_home).expanduser() if xdg_data_home else Path.home() / ".local" / "share"
    return base / LINUX_DATA_DIR_NAME


def resolve_data_dir() -> Path:
    """Resolve the data directory from the environment or platform default."""
    override = (os.getenv("OFFLINE_LLM_DATA_DIR") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return default_data_dir().expanduser().resolve()


def data_layout(root: Path) -> dict[str, Path]:
    """Return the full desktop data layout for ``root``."""
    return {
        "root": root,
        "runtime": root / "runtime",
        "llama": root / "runtime" / "llama",
        "models": root / "models",
        "chat_models": root / "models" / "chat",
        "embedding_models": root / "models" / "embeddings",
        "database": root / "database",
        "database_file": root / "database" / "offline_llm.sqlite",
        "documents": root / "documents",
        "vectordb": root / "vectordb",
        "logs": root / "logs",
        "config": root / "config",
        "settings": root / "config" / "settings.json",
        "setup": root / "setup",
        "installation_state": root / "setup" / "installation-state.json",
    }


def ensure_layout(root: Path) -> dict[str, Path]:
    """Create the user-writable data layout with owner-only POSIX permissions."""
    layout = data_layout(root)
    for key in (
        "runtime",
        "llama",
        "models",
        "chat_models",
        "embedding_models",
        "database",
        "documents",
        "vectordb",
        "logs",
        "config",
        "setup",
    ):
        path = layout[key]
        path.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            try:
                path.chmod(0o700)
            except OSError:
                pass
    return layout
