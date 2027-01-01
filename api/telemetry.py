"""Small, dependency-free runtime request telemetry.

The numbers are real per-process counters (not host CPU/GPU guesses): every HTTP
request records its status and duration, and chat completion endpoints are
counted separately. They reset when the backend restarts, which is the honest
scope for a local single-process application.
"""

from __future__ import annotations

import threading
import time
from typing import Any

_CHAT_PATHS = {
    "/api/chat",
    "/api/chat/stream",
    "/api/rag/chat",
    "/api/rag/chat/stream",
}

_lock = threading.Lock()
_started_monotonic = time.monotonic()
_state: dict[str, Any] = {
    "requests_total": 0,
    "requests_in_flight": 0,
    "chat_requests": 0,
    "client_errors": 0,
    "server_errors": 0,
    "latency_total": 0.0,
    "last_latency": None,
}


def request_started() -> None:
    with _lock:
        _state["requests_in_flight"] += 1


def record_request(method: str, path: str, status: int, duration: float) -> None:
    with _lock:
        _state["requests_in_flight"] = max(0, _state["requests_in_flight"] - 1)
        _state["requests_total"] += 1
        if method.upper() == "POST" and path in _CHAT_PATHS:
            _state["chat_requests"] += 1
        if 400 <= status < 500:
            _state["client_errors"] += 1
        elif status >= 500:
            _state["server_errors"] += 1
        _state["latency_total"] += max(0.0, duration)
        _state["last_latency"] = max(0.0, duration)


def snapshot() -> dict[str, Any]:
    with _lock:
        total = int(_state["requests_total"])
        average = (
            _state["latency_total"] / total if total and _state["latency_total"] else None
        )
        last = _state["last_latency"]
        return {
            "uptime_seconds": round(time.monotonic() - _started_monotonic, 3),
            "requests_total": total,
            "requests_in_flight": int(_state["requests_in_flight"]),
            "chat_requests": int(_state["chat_requests"]),
            "client_errors": int(_state["client_errors"]),
            "server_errors": int(_state["server_errors"]),
            "avg_latency_ms": round(average * 1000, 2) if average is not None else None,
            "last_latency_ms": round(last * 1000, 2) if last is not None else None,
        }
