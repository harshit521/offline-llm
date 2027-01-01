"""Desktop setup, diagnostics, and lifecycle API.

These endpoints are consumed by the Tauri setup wizard and settings panel. They
report actual state from the setup manager and service managers; no fake
progress or placeholder values are returned.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException
from fastapi.responses import StreamingResponse

import config
import desktop_control
import desktop_models
import desktop_paths
import desktop_settings
import desktop_system
from setup_manager import (
    APP_VERSION,
    SetupConflict,
    setup_manager,
)

router = APIRouter(prefix="/api/desktop", tags=["desktop"])


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


@router.get("/info")
async def desktop_info():
    """Static runtime/environment information for the desktop shell."""
    root = setup_manager.root
    settings = desktop_settings.load_settings(root)
    try:
        platform = desktop_system.detect_system()
    except Exception:
        platform = {"os": os.name, "arch": desktop_system.normalize_arch()}
    return {
        "app_version": APP_VERSION,
        "desktop_mode": bool(config.DESKTOP_MODE),
        "pid": os.getpid(),
        "backend_port": int(os.getenv("OFFLINE_LLM_API_PORT", "8000") or 8000),
        "data_dir": str(root),
        "paths": setup_manager.snapshot()["paths"],
        "platform": platform,
        "runtime": desktop_settings.runtime_summary(root),
        "setup_state": setup_manager.snapshot()["state"],
        "models": {
            "chat": desktop_models.public_descriptor(desktop_models.CHAT_MODEL),
            "embedding": desktop_models.public_descriptor(desktop_models.EMBEDDING_MODEL),
        },
        "jobs": {
            "chat_model_id": (settings.get("chat_model") or {}).get("model_id"),
            "embedding_path": (settings.get("embedding_model") or {}).get("path"),
        },
        "storage": {
            "standard_locations": {
                "macos": "~/Library/Application Support/OfflineLLM",
                "windows": "%LOCALAPPDATA%/OfflineLLM",
                "linux": "~/.local/share/offline-llm",
            }
        },
    }


@router.get("/setup")
async def setup_status():
    """Current persistent setup state, live progress, and health."""
    return setup_manager.snapshot()


@router.post("/setup/start", status_code=202)
async def start_setup():
    """Start first-run setup, or retry/resume a failed or interrupted run."""
    try:
        snapshot = await setup_manager.start()
    except SetupConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return snapshot


@router.post("/setup/cancel")
async def cancel_setup():
    """Cancel a safe, in-progress download step. Partial files are kept."""
    try:
        return setup_manager.request_cancel()
    except SetupConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/setup/events")
async def setup_events():
    """Server-Sent Events stream of real setup snapshots."""

    async def event_stream():
        queue = setup_manager.subscribe()
        try:
            yield _sse(setup_manager.snapshot())
            while True:
                try:
                    snapshot = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    # Heartbeat keeps intermediaries and EventSource alive.
                    yield ": keep-alive\n\n"
                    continue
                yield _sse(snapshot)
        except asyncio.CancelledError:
            raise
        finally:
            setup_manager.unsubscribe(queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/diagnostics")
async def diagnostics():
    """Local logs and setup diagnostics for the recovery/settings UI."""
    return setup_manager.diagnostics()


@router.post("/shutdown")
async def shutdown(background_tasks: BackgroundTasks):
    """Ask the backend to stop gracefully after this response is sent."""
    async def stop_soon() -> None:
        await asyncio.sleep(0.15)
        desktop_control.request_shutdown()

    background_tasks.add_task(stop_soon)
    return {"shutting_down": True, "at": datetime.now(timezone.utc).isoformat()}
