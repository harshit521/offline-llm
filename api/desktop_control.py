"""Cooperative shutdown and parent-process watch for the desktop sidecar.

The Tauri shell asks the backend to stop through ``POST /api/desktop/shutdown``
so FastAPI's lifespan can terminate managed llama-server children first. The
parent-PID watch is a safety net for an abruptly closed desktop process: if the
shell disappears, the backend still cleans up instead of leaving orphans.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys

logger = logging.getLogger("offline_llm.desktop_control")

_server = None


def bind_server(server) -> None:
    """Register the uvicorn server started by ``desktop_entry``."""
    global _server
    _server = server


def request_shutdown() -> None:
    """Request a graceful ASGI shutdown, including lifespan cleanup."""
    if _server is not None:
        _server.should_exit = True
        return
    # Development mode (`uvicorn app:app`): uvicorn installs SIGTERM handlers.
    try:
        os.kill(os.getpid(), signal.SIGTERM)
    except OSError:
        pass


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


async def watch_parent(server, interval: float = 2.0) -> None:
    """Stop the server when the Tauri shell that spawned it is gone."""
    raw = (os.getenv("OFFLINE_LLM_PARENT_PID") or "").strip()
    if not raw:
        return
    try:
        parent_pid = int(raw)
    except ValueError:
        return
    # Never treat PID 1 or our own process as the parent watch target.
    if parent_pid <= 1 or parent_pid == os.getpid():
        return
    while not server.should_exit:
        if not _pid_alive(parent_pid):
            logger.warning(
                "Desktop shell (pid %s) is no longer running; shutting down backend",
                parent_pid,
            )
            server.should_exit = True
            break
        await asyncio.sleep(interval)


def parent_pid_from_env() -> int | None:
    raw = (os.getenv("OFFLINE_LLM_PARENT_PID") or "").strip()
    try:
        return int(raw) if raw else None
    except ValueError:
        return None


def platform_summary() -> str:
    return f"{sys.platform}/{os.name}"
