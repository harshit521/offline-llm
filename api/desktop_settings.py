"""Persistent desktop configuration (``<data>/config/settings.json``).

This file describes the installed runtime and models that setup prepared. It
is intentionally separate from secrets: no tokens or credentials belong here.
Writes are atomic so a crash never leaves a truncated configuration file.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import config
import rag_config
from desktop_paths import data_layout, ensure_layout, resolve_data_dir

_LOCK = threading.RLock()


def settings_path(root: Path | None = None) -> Path:
    root = root or resolve_data_dir()
    return data_layout(root)["settings"]


def load_settings(root: Path | None = None) -> dict[str, Any]:
    path = settings_path(root)
    with _LOCK:
        try:
            value = json.loads(path.read_text())
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError):
            return {}
    return value if isinstance(value, dict) else {}


def save_settings(settings: dict[str, Any], root: Path | None = None) -> dict[str, Any]:
    root = root or resolve_data_dir()
    layout = ensure_layout(root)
    path = layout["settings"]
    payload = dict(settings)
    payload["updated_at"] = datetime.now(timezone.utc).isoformat()
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix="settings-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w") as handle:
                json.dump(payload, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            if os.name == "posix":
                try:
                    os.chmod(temp_name, 0o600)
                except OSError:
                    pass
            os.replace(temp_name, path)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise
    return payload


def update_settings(patch: dict[str, Any], root: Path | None = None) -> dict[str, Any]:
    current = load_settings(root)
    current.update(patch)
    return save_settings(current, root)


def apply_persisted_settings(root: Path | None = None) -> dict[str, Any]:
    """Load installed paths into the existing config/RAG modules.

    The managed lifecycle managers read these values when starting inference,
    so no second process manager is introduced. Missing paths are ignored and
    surface later as clear runtime errors or a setup repair prompt.
    """
    settings = load_settings(root)
    runtime = settings.get("runtime") or {}
    server_path = runtime.get("server_path")
    if isinstance(server_path, str) and Path(server_path).is_file():
        config.LLAMA_SERVER_BIN = server_path
    embedding = settings.get("embedding_model") or {}
    embedding_path = embedding.get("path")
    if isinstance(embedding_path, str) and Path(embedding_path).is_file():
        rag_config.EMBEDDING_MODEL_FILE = embedding_path
        if not rag_config.EMBEDDING_DOC_PREFIX and embedding.get("doc_prefix"):
            rag_config.EMBEDDING_DOC_PREFIX = str(embedding["doc_prefix"])
        if not rag_config.EMBEDDING_QUERY_PREFIX and embedding.get("query_prefix"):
            rag_config.EMBEDDING_QUERY_PREFIX = str(embedding["query_prefix"])
    return settings


def runtime_summary(root: Path | None = None) -> dict[str, Any]:
    settings = load_settings(root)
    runtime = settings.get("runtime") or {}
    if not runtime and config.DESKTOP_MODE:
        return {"installed": False, "version": None, "variant": None, "path": None}
    return {
        "installed": bool(runtime.get("server_path") and Path(runtime["server_path"]).is_file()),
        "version": runtime.get("release"),
        "variant": runtime.get("variant"),
        "label": runtime.get("label"),
        "path": runtime.get("server_path"),
        "installed_at": runtime.get("installed_at"),
    }
