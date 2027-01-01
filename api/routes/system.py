"""System capability discovery and real runtime status.

The Settings page uses ``/capabilities`` to avoid presenting actions the
backend cannot perform. The System page and sidebar panel use ``/status``,
which aggregates only real state: runtime/embedding processes, vector backend
readiness, document/model counts, process basics, request telemetry, and the
active retrieval settings. Nothing here is a static placeholder.
"""

from __future__ import annotations

import os
import platform
import shutil
import sys
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import APIRouter

import config
import documents as document_service
import llama_client
import rag_config
import telemetry
import vector_store
from concurrency_manager import is_generation_busy
from embedding_server import embedding_server
from models import ModelRecord, get_db
from runtime import runtime_manager

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/capabilities")
async def capabilities():
    """Describe the maintenance actions the backend can safely perform."""
    return {
        "clear_history": {
            "supported": True,
            "endpoint": "DELETE /api/chat/conversations",
            "reason": None,
        },
        "clear_documents": {
            "supported": True,
            "endpoint": "DELETE /api/documents",
            "reason": None,
        },
        "clear_cache": {
            "supported": False,
            "endpoint": None,
            "reason": (
                "This backend does not manage a cache directory. "
                "llama.cpp keeps only an in-memory prompt cache that is "
                "released when the model is unloaded."
            ),
        },
    }


async def _runtime_status() -> dict[str, Any]:
    snapshot = runtime_manager.snapshot()
    reachable = snapshot["status"] == "running"
    if not reachable:
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                response = await client.get(
                    f"{config.EXTERNAL_LLAMA_BASE_URL}/health"
                )
                reachable = response.status_code == 200
        except httpx.HTTPError:
            reachable = False

    snapshot["reachable"] = reachable
    snapshot["active_base_url"] = llama_client.get_base_url()
    snapshot["models_dir"] = str(config.MODELS_DIR)
    return snapshot


def _document_status() -> dict[str, Any]:
    db = get_db()
    try:
        return document_service.stats(db)
    finally:
        db.close()


def _model_store_status() -> dict[str, Any]:
    db = get_db()
    try:
        records = db.query(ModelRecord).all()
        registered = len(records)
        registered_bytes = sum(int(record.size or 0) for record in records)
    finally:
        db.close()

    file_count = 0
    file_bytes = 0
    try:
        for path in config.MODELS_DIR.rglob("*"):
            if path.is_file() and path.suffix.lower() == ".gguf":
                file_count += 1
                try:
                    file_bytes += path.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass

    disk_total = disk_free = disk_used = None
    try:
        base = config.MODELS_DIR if config.MODELS_DIR.exists() else config.BASE_DIR
        usage = shutil.disk_usage(base)
        disk_total = usage.total
        disk_free = usage.free
        disk_used = usage.used
    except OSError:
        pass

    return {
        "registered": registered,
        "files": file_count,
        "bytes": file_bytes,
        "registered_bytes": registered_bytes,
        "models_dir": str(config.MODELS_DIR),
        "disk_total_bytes": disk_total,
        "disk_free_bytes": disk_free,
        "disk_used_bytes": disk_used,
    }


def _max_rss_bytes() -> int | None:
    try:
        import resource  # noqa: PLC0415 - unavailable on Windows
    except ImportError:
        return None
    try:
        max_rss = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    except (OSError, ValueError):
        return None
    # macOS reports bytes; Linux reports KiB.
    return max_rss if sys.platform == "darwin" else max_rss * 1024


def _process_status() -> dict[str, Any]:
    return {
        "pid": int(os.getpid()),
        "python": platform.python_version(),
        "platform": sys.platform,
        "cpu_count": os.cpu_count(),
        "memory_rss_bytes": _max_rss_bytes(),
    }


@router.get("/status")
async def system_status():
    """Real status for the System page and sidebar panel."""
    return {
        "status": "ok",
        "service": "offline-llm-api",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "runtime": await _runtime_status(),
        "embedding": embedding_server.snapshot(),
        "vector_store": vector_store.backend_status(),
        "documents": _document_status(),
        "models": _model_store_status(),
        "process": _process_status(),
        "concurrency": {
            "generation_busy": is_generation_busy(),
            "mode": "reject_409",
        },
        "telemetry": telemetry.snapshot(),
        "retrieval": {
            "top_k": rag_config.RAG_TOP_K,
            "min_score": rag_config.RAG_MIN_SCORE,
            "chunk_size": rag_config.CHUNK_SIZE,
            "chunk_overlap": rag_config.CHUNK_OVERLAP,
            "max_context_chars": rag_config.RAG_MAX_CONTEXT_CHARS,
        },
    }
