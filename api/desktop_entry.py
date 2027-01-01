"""Entry point for the packaged desktop backend and local development sidecar.

Tauri starts this program with a loopback port and writable data directory in
its environment. All user data paths are derived before the FastAPI app is
imported so every module sees the same configuration.
"""

from __future__ import annotations

import asyncio
import logging
import multiprocessing
import os
import sys
from pathlib import Path

API_DIR = Path(__file__).resolve().parent
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))


def _configure_logging() -> None:
    logging.basicConfig(
        level=os.getenv("OFFLINE_LLM_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
        force=True,
    )


def _port() -> int:
    raw = (os.getenv("OFFLINE_LLM_API_PORT") or "8000").strip()
    try:
        port = int(raw)
    except ValueError as exc:
        raise SystemExit(f"OFFLINE_LLM_API_PORT must be an integer, got {raw!r}") from exc
    if not 1 <= port <= 65535:
        raise SystemExit("OFFLINE_LLM_API_PORT must be between 1 and 65535")
    return port


async def _serve() -> None:
    import uvicorn

    import desktop_control
    from app import app

    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=_port(),
            log_level=os.getenv("OFFLINE_LLM_LOG_LEVEL", "info").lower(),
            access_log=False,
            lifespan="on",
        )
    )
    desktop_control.bind_server(server)
    watcher = asyncio.create_task(
        desktop_control.watch_parent(server), name="desktop-parent-watch"
    )
    try:
        await server.serve()
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


def main() -> None:
    multiprocessing.freeze_support()
    _configure_logging()
    asyncio.run(_serve())


if __name__ == "__main__":
    main()
