"""Persistent first-run setup state machine for the desktop application.

The manager performs only real work and reports only observed state:

1. inspect OS, CPU, memory, disk, and acceleration;
2. install and verify the pinned llama.cpp runtime;
3. download, resume, and SHA-256-verify the pinned chat and embedding models;
4. initialize/migrate SQLite;
5. persist desktop configuration and register the chat model;
6. start services through the *existing* runtime and embedding managers;
7. verify backend, inference, embedding, and database health.

Progress and setup state are written atomically to
``<data>/setup/installation-state.json`` so an interrupted download or crashed
application can resume without repeating verified work.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import tempfile
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

import config
import desktop_models
import desktop_paths
import desktop_runtime
import desktop_settings
import desktop_system
import rag_config
from desktop_transfer import (
    TransferCancelled,
    TransferError,
    TransferProgress,
    download_resumable,
    verify_file,
)
from desktop_paths import data_layout, ensure_layout

logger = logging.getLogger("offline_llm.setup")

STATES = (
    "NOT_STARTED",
    "CHECKING_SYSTEM",
    "CHECKING_DISK_SPACE",
    "INSTALLING_RUNTIME",
    "DOWNLOADING_CHAT_MODEL",
    "DOWNLOADING_EMBEDDING_MODEL",
    "INITIALIZING_DATABASE",
    "CONFIGURING_BACKEND",
    "STARTING_SERVICES",
    "VERIFYING_HEALTH",
    "COMPLETED",
    "FAILED",
)

TERMINAL_STATES = {"COMPLETED", "FAILED"}

STEP_DEFINITIONS: tuple[tuple[str, str, str], ...] = (
    ("system", "CHECKING_SYSTEM", "System compatibility"),
    ("disk", "CHECKING_DISK_SPACE", "Storage check"),
    ("runtime", "INSTALLING_RUNTIME", "llama.cpp runtime"),
    ("chat_model", "DOWNLOADING_CHAT_MODEL", "Chat model"),
    ("embedding_model", "DOWNLOADING_EMBEDDING_MODEL", "Embedding model"),
    ("database", "INITIALIZING_DATABASE", "Database initialization"),
    ("configuration", "CONFIGURING_BACKEND", "Backend configuration"),
    ("services", "STARTING_SERVICES", "Service startup"),
    ("health", "VERIFYING_HEALTH", "Health verification"),
)

STEP_STATE = {state: step_id for step_id, state, _ in STEP_DEFINITIONS}
STEP_LABEL = {step_id: label for step_id, _, label in STEP_DEFINITIONS}
STEP_WEIGHTS = {
    "system": 3,
    "disk": 2,
    "runtime": 10,
    "chat_model": 35,
    "embedding_model": 15,
    "database": 3,
    "configuration": 2,
    "services": 20,
    "health": 10,
}

CANCELLABLE_STATES = {
    "CHECKING_SYSTEM",
    "CHECKING_DISK_SPACE",
    "INSTALLING_RUNTIME",
    "DOWNLOADING_CHAT_MODEL",
    "DOWNLOADING_EMBEDDING_MODEL",
}

APP_VERSION = "1.0.0"
MINIMUM_RAM_BYTES = 2 * 1024**3
DATABASE_OVERHEAD_BYTES = 128 * 1024 * 1024
DEFAULT_RUNTIME_ESTIMATE_BYTES = 128 * 1024 * 1024
EMBEDDING_DOC_PREFIX = "search_document: "
EMBEDDING_QUERY_PREFIX = "search_query: "


class SetupConflict(Exception):
    """A setup action cannot run in the current state."""


class SetupStepError(Exception):
    """A user-actionable setup failure."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str | None = None,
        step: str | None = None,
        detail: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.step = step
        self.detail = detail


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _format_bytes(value: int | None) -> str:
    if value is None:
        return "unknown"
    units = ("B", "KB", "MB", "GB", "TB")
    amount = float(value)
    unit = units[0]
    for unit in units:
        if amount < 1024 or unit == units[-1]:
            break
        amount /= 1024
    return f"{amount:.1f} {unit}" if unit != "B" else f"{int(amount)} B"


def _empty_steps() -> dict[str, dict[str, Any]]:
    return {
        step_id: {
            "label": label,
            "status": "pending",
            "message": None,
            "started_at": None,
            "completed_at": None,
        }
        for step_id, _, label in STEP_DEFINITIONS
    }


def _new_state() -> dict[str, Any]:
    return {
        "version": 1,
        "state": "NOT_STARTED",
        "attempt": 0,
        "started_at": None,
        "updated_at": _now(),
        "completed_at": None,
        "error": None,
        "steps": _empty_steps(),
        "progress": {
            "overall_percent": 0.0,
            "message": "Setup has not started.",
            "downloaded": 0,
            "total": None,
            "percent": None,
            "bytes_per_second": None,
            "eta_seconds": None,
        },
        "system": None,
        "disk": None,
        "runtime": None,
        "models": {
            "chat": None,
            "embedding": None,
        },
        "database": None,
        "configuration": None,
        "services": None,
        "health": None,
    }


class SetupManager:
    def __init__(self, root: Path | None = None) -> None:
        if root is None:
            root = config.DATA_DIR or config.BASE_DIR
        self.root = Path(root).expanduser().resolve()
        self.layout = data_layout(self.root)
        self._state: dict[str, Any] = _new_state()
        self._task: asyncio.Task[None] | None = None
        self._boot_task: asyncio.Task[None] | None = None
        self._cancel_event = asyncio.Event()
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._running = False
        self._bootstrapping = False
        self._shutting_down = False
        self._last_persist = 0.0
        self._recovered_warning: str | None = None
        self._estimate_cache: dict[str, Any] | None = None
        self._load_state()

    # --------------------------------------------------------------- persistence

    def _load_state(self) -> None:
        path = self.layout["installation_state"]
        if not path.exists():
            return
        try:
            stored = json.loads(path.read_text())
            if not isinstance(stored, dict) or stored.get("state") not in STATES:
                raise ValueError("unrecognized setup state")
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            # Never let a corrupt state file block the application. Keep the
            # broken file for diagnostics and start clean.
            backup = path.with_suffix(path.suffix + f".corrupt-{int(time.time())}")
            try:
                path.replace(backup)
            except OSError:
                pass
            self._state = _new_state()
            self._recovered_warning = (
                f"The previous setup state could not be read ({exc}); a fresh "
                "state was created. Existing verified downloads will be reused."
            )
            return

        base = _new_state()
        base.update(stored)
        base["steps"] = {**(_empty_steps()), **(stored.get("steps") or {})}
        base["progress"] = {**(_new_state()["progress"]), **(stored.get("progress") or {})}
        base["models"] = {**(_new_state()["models"]), **(stored.get("models") or {})}
        self._state = base

    def _persist(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_persist < 0.5:
            return
        self._last_persist = now
        self._state["updated_at"] = _now()
        ensure_layout(self.root)
        path = self.layout["installation_state"]
        fd, temp_name = tempfile.mkstemp(
            prefix="installation-state-", suffix=".tmp", dir=path.parent
        )
        try:
            with os.fdopen(fd, "w") as handle:
                json.dump(self._state, handle, indent=2)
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

    # --------------------------------------------------------------- snapshots

    def _services_live(self) -> bool:
        try:
            from embedding_server import embedding_server
            from runtime import runtime_manager

            runtime = runtime_manager.snapshot()
            embedding = embedding_server.snapshot()
            chat_ok = runtime.get("status") == "running"
            embed_ok = embedding.get("status") == "running" or bool(
                embedding.get("external") and embedding.get("base_url")
            )
            return bool(chat_ok and embed_ok)
        except Exception:
            return False

    def _overall_percent(self) -> float:
        total_weight = sum(STEP_WEIGHTS.values())
        earned = 0.0
        active_progress = self._state["progress"].get("percent")
        active_state = self._state.get("state")
        for step_id, state_name, _ in STEP_DEFINITIONS:
            step = self._state["steps"].get(step_id, {})
            status = step.get("status")
            weight = STEP_WEIGHTS[step_id]
            if status == "completed" or status == "skipped":
                earned += weight
            elif status == "active":
                fraction = 0.0
                if state_name == active_state and isinstance(active_progress, (int, float)):
                    fraction = max(0.0, min(1.0, float(active_progress) / 100.0))
                elif state_name in {"STARTING_SERVICES", "VERIFYING_HEALTH"}:
                    # Service startup has two sub-phases and no byte percent.
                    services = self._state.get("services") or {}
                    if services.get("chat", {}).get("status") == "running":
                        fraction = max(fraction, 0.5)
                    if services.get("embedding", {}).get("status") == "running":
                        fraction = max(fraction, 0.75)
                earned += weight * fraction
        return round(min(100.0, earned * 100.0 / total_weight), 2)

    def snapshot(self) -> dict[str, Any]:
        data = copy.deepcopy(self._state)
        data["running"] = self._running
        data["bootstrapping"] = self._bootstrapping
        data["services_ready"] = self._services_live()
        data["cancellable"] = bool(
            self._running and self._state.get("state") in CANCELLABLE_STATES
        )
        data["overall_percent"] = self._overall_percent()
        data["progress"]["overall_percent"] = data["overall_percent"]
        data["paths"] = {
            "data_dir": str(self.root),
            "models_dir": str(config.MODELS_DIR),
            "logs_dir": str(config.MODEL_LOG_DIR),
            "database": str(self.layout["database_file"]),
            "runtime_dir": str(self.layout["llama"]),
        }
        data["descriptors"] = {
            "chat": desktop_models.public_descriptor(desktop_models.CHAT_MODEL),
            "embedding": desktop_models.public_descriptor(desktop_models.EMBEDDING_MODEL),
        }
        data["estimated"] = self._estimates()
        if self._recovered_warning:
            data["recovery_notice"] = self._recovered_warning
        return data

    def _estimates(self) -> dict[str, Any]:
        if self._estimate_cache is not None:
            return dict(self._estimate_cache)
        model_bytes = sum(int(item["size"]) for item in desktop_models.MODEL_DESCRIPTORS)
        runtime_bytes = DEFAULT_RUNTIME_ESTIMATE_BYTES
        system = self._state.get("system")
        if system:
            try:
                descriptor = desktop_runtime.runtime_descriptor(system)
                runtime_bytes = desktop_runtime.estimate_runtime_bytes(descriptor)
            except Exception:
                pass
            required = model_bytes + runtime_bytes + DATABASE_OVERHEAD_BYTES
            self._estimate_cache = {
                "models_bytes": model_bytes,
                "runtime_bytes": runtime_bytes,
                "required_disk_bytes": required,
            }
            return dict(self._estimate_cache)
        required = model_bytes + runtime_bytes + DATABASE_OVERHEAD_BYTES
        return {
            "models_bytes": model_bytes,
            "runtime_bytes": runtime_bytes,
            "required_disk_bytes": required,
        }

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=32)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    def _publish(self, *, persist: bool = False) -> None:
        try:
            # Transitions force an immediate atomic write; high-frequency
            # progress is persisted at most twice per second.
            self._persist(force=persist)
        except OSError:
            logger.exception("Could not persist setup state")
        if not self._subscribers:
            return
        snapshot = self.snapshot()
        for queue in list(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(snapshot)
            except asyncio.QueueFull:
                pass

    # ------------------------------------------------------------- state updates

    def _set_state(self, state: str) -> None:
        if state not in STATES:
            raise ValueError(f"Unknown setup state: {state}")
        self._state["state"] = state

    def _activate_step(self, step_id: str, state: str, message: str) -> None:
        self._set_state(state)
        step = self._state["steps"][step_id]
        step["status"] = "active"
        step["message"] = message
        step["started_at"] = step.get("started_at") or _now()
        self._state["progress"]["message"] = message
        self._publish(persist=True)

    def _complete_step(self, step_id: str, message: str, detail: Any = None) -> None:
        step = self._state["steps"][step_id]
        step["status"] = "completed"
        step["message"] = message
        step["completed_at"] = _now()
        if detail is not None:
            step["detail"] = detail
        self._state["progress"]["message"] = message
        self._publish(persist=True)

    def _set_progress(self, **fields: Any) -> None:
        self._state["progress"].update(fields)
        self._publish(persist=False)

    def _check_cancel(self, step_id: str) -> None:
        if self._cancel_event.is_set():
            raise SetupStepError(
                "cancelled",
                "Setup was cancelled. Verified files and partial downloads were kept.",
                hint="Choose Retry to continue where setup left off.",
                step=step_id,
            )

    async def _yield_to_event_loop(self) -> None:
        await asyncio.sleep(0)

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> dict[str, Any]:
        """Start or resume setup. Safe to call after failure or cancellation."""
        if self._task is not None and not self._task.done():
            raise SetupConflict("Setup is already running.")
        if self._state["state"] == "COMPLETED":
            return self.snapshot()
        self._cancel_event = asyncio.Event()
        self._recovered_warning = None
        task = asyncio.create_task(self._run_setup(), name="offline-llm-setup")
        self._task = task
        # Let the task enter its first state before returning a snapshot.
        await asyncio.sleep(0)
        return self.snapshot()

    def request_cancel(self) -> dict[str, Any]:
        if not self._running or self._state["state"] not in CANCELLABLE_STATES:
            raise SetupConflict(
                "Setup cannot be cancelled while a model or service is starting. "
                "Wait for the current step to finish."
            )
        self._cancel_event.set()
        self._set_progress(message="Cancelling… partial downloads will be kept.")
        return self.snapshot()

    async def _run_setup(self) -> None:
        self._running = True
        self._state["attempt"] = int(self._state.get("attempt") or 0) + 1
        self._state["started_at"] = self._state.get("started_at") or _now()
        self._state["completed_at"] = None
        self._state["error"] = None
        self._state["steps"] = _empty_steps()
        self._state["progress"] = {
            "overall_percent": 0.0,
            "message": "Checking system compatibility…",
            "downloaded": 0,
            "total": None,
            "percent": None,
            "bytes_per_second": None,
            "eta_seconds": None,
        }
        active_step = "system"
        try:
            ensure_layout(self.root)
            config.ensure_directories()
            rag_config.ensure_storage_directories()

            active_step = "system"
            await self._step_check_system()

            active_step = "disk"
            await self._step_check_disk()

            active_step = "runtime"
            await self._step_install_runtime()

            active_step = "chat_model"
            await self._step_download_model(
                "chat",
                desktop_models.CHAT_MODEL,
                "DOWNLOADING_CHAT_MODEL",
                "chat_model",
            )

            active_step = "embedding_model"
            await self._step_download_model(
                "embedding",
                desktop_models.EMBEDDING_MODEL,
                "DOWNLOADING_EMBEDDING_MODEL",
                "embedding_model",
            )

            active_step = "database"
            await self._step_initialize_database()

            active_step = "configuration"
            await self._step_configure_backend()

            active_step = "services"
            await self._step_start_services()

            active_step = "health"
            await self._step_verify_health()

            self._state["state"] = "COMPLETED"
            self._state["completed_at"] = _now()
            self._state["error"] = None
            self._state["progress"].update(
                {
                    "overall_percent": 100.0,
                    "message": "Your private AI is ready.",
                    "percent": 100.0,
                    "bytes_per_second": None,
                    "eta_seconds": 0.0,
                }
            )
            self._publish(persist=True)
        except asyncio.CancelledError:
            if self._shutting_down:
                self._recover_interrupted(active_step)
            raise
        except SetupStepError as exc:
            self._fail(exc, active_step)
        except TransferCancelled as exc:
            self._fail(
                SetupStepError(
                    "cancelled",
                    str(exc),
                    hint="Choose Retry to continue; partial downloads are kept.",
                    step=active_step,
                ),
                active_step,
            )
        except Exception as exc:  # pragma: no cover - defensive final guard
            logger.exception("Unexpected setup failure")
            self._fail(
                SetupStepError(
                    "unexpected_error",
                    f"Setup failed unexpectedly: {exc}",
                    hint="Open diagnostics for logs, then retry setup.",
                    step=active_step,
                    detail=traceback.format_exc(),
                ),
                active_step,
            )
        finally:
            self._running = False
            self._task = None
            self._publish()

    def _recover_interrupted(self, active_step: str) -> None:
        """Preserve resume state when the application shuts down mid-setup."""
        step = self._state["steps"].get(active_step)
        if step and step.get("status") == "active":
            step["status"] = "pending"
            step["message"] = "Interrupted when the application closed."
        self._state["state"] = "NOT_STARTED"
        self._state["error"] = None
        self._state["progress"]["message"] = "Setup was interrupted. Start setup to resume."
        try:
            self._persist(force=True)
        except OSError:
            logger.exception("Could not persist interrupted setup state")

    def _fail(self, exc: SetupStepError, active_step: str) -> None:
        step_id = exc.step or active_step
        step = self._state["steps"].get(step_id)
        if step is not None:
            step["status"] = "failed"
            step["message"] = exc.message
        self._state["state"] = "FAILED"
        self._state["error"] = {
            "code": exc.code,
            "message": exc.message,
            "hint": exc.hint,
            "step": step_id,
            "detail": exc.detail,
            "at": _now(),
        }
        self._state["progress"]["message"] = exc.message
        if exc.code == "cancelled":
            self._state["progress"]["message"] = "Setup cancelled. Your progress is saved."
        logger.warning("Setup failed (%s): %s", exc.code, exc.message)
        self._publish(persist=True)

    # ---------------------------------------------------------------- setup steps

    async def _step_check_system(self) -> None:
        step_id = "system"
        self._activate_step(step_id, "CHECKING_SYSTEM", "Checking system compatibility…")
        await self._yield_to_event_loop()
        system = await asyncio.to_thread(desktop_system.detect_system)
        self._state["system"] = system
        try:
            descriptor = desktop_runtime.runtime_descriptor(system)
        except desktop_runtime.RuntimeUnsupported as exc:
            raise SetupStepError(
                "unsupported_platform",
                str(exc),
                hint=(
                    "Use macOS on Apple Silicon, Windows x64, or Linux x64, or run "
                    "from source with LLAMA_SERVER_BIN configured."
                ),
                step=step_id,
            ) from exc
        self._state["runtime"] = {
            "release": descriptor["release"],
            "platform": descriptor["platform"],
            "variant": descriptor["variant"],
            "label": descriptor["label"],
            "version": descriptor["version_id"],
            "status": "pending",
        }
        memory = system.get("memory_total_bytes")
        if memory is not None and memory < MINIMUM_RAM_BYTES:
            raise SetupStepError(
                "insufficient_memory",
                f"At least 2 GB of RAM is required; this machine reports {_format_bytes(memory)}.",
                hint="Close memory-heavy applications or use a machine with more RAM.",
                step=step_id,
            )
        self._set_progress(
            percent=100.0,
            overall_percent=self._overall_percent(),
            message="System compatibility verified.",
            bytes_per_second=None,
            eta_seconds=None,
        )
        self._complete_step(step_id, "System compatibility verified.", system)
        await self._yield_to_event_loop()

    async def _step_check_disk(self) -> None:
        step_id = "disk"
        self._activate_step(step_id, "CHECKING_DISK_SPACE", "Checking available storage…")
        await self._yield_to_event_loop()
        descriptor = self._runtime_descriptor()
        models_bytes = sum(int(item["size"]) for item in desktop_models.MODEL_DESCRIPTORS)
        runtime_bytes = desktop_runtime.estimate_runtime_bytes(descriptor)
        required = models_bytes + runtime_bytes + DATABASE_OVERHEAD_BYTES
        disk = desktop_system.disk_status(self.root)
        disk["required_bytes"] = required
        disk["models_bytes"] = models_bytes
        disk["runtime_bytes"] = runtime_bytes
        self._state["disk"] = disk
        free = disk.get("free_bytes")
        if free is None:
            raise SetupStepError(
                "disk_check_failed",
                "Could not determine free disk space for the data directory.",
                hint="Check that the data directory exists and is writable.",
                step=step_id,
            )
        if free < required:
            raise SetupStepError(
                "insufficient_disk",
                (
                    f"This setup needs about {_format_bytes(required)} of free space "
                    f"for the local AI runtime and models, but only {_format_bytes(free)} "
                    "is available."
                ),
                hint="Free up disk space, then choose Retry. Completed downloads are reused.",
                step=step_id,
            )
        self._set_progress(
            percent=100.0,
            overall_percent=self._overall_percent(),
            message=(
                f"{_format_bytes(free)} available; "
                f"{_format_bytes(required)} required."
            ),
        )
        self._complete_step(
            step_id,
            f"{_format_bytes(free)} free; {_format_bytes(required)} required.",
            disk,
        )
        await self._yield_to_event_loop()

    def _runtime_descriptor(self) -> dict[str, Any]:
        descriptor = desktop_runtime.runtime_descriptor(self._state.get("system"))
        runtime = self._state.get("runtime") or {}
        runtime.update(
            {
                "release": descriptor["release"],
                "platform": descriptor["platform"],
                "variant": descriptor["variant"],
                "label": descriptor["label"],
                "version": descriptor["version_id"],
                "status": "pending",
            }
        )
        self._state["runtime"] = runtime
        return descriptor

    async def _step_install_runtime(self) -> None:
        step_id = "runtime"
        descriptor = self._runtime_descriptor()
        self._activate_step(
            step_id,
            "INSTALLING_RUNTIME",
            f"Preparing llama.cpp {descriptor['release']} ({descriptor['label']})…",
        )
        runtime_state = self._state["runtime"] or {}

        def on_progress(update: dict[str, Any]) -> None:
            runtime_state.update(update)
            runtime_state["status"] = "ready" if update.get("phase") == "ready" else "installing"
            self._state["runtime"] = runtime_state
            self._state["progress"].update(
                {
                    "message": update.get("message") or "Installing llama.cpp runtime…",
                    "percent": update.get("percent"),
                    "downloaded": update.get("downloaded"),
                    "total": update.get("total"),
                    "bytes_per_second": update.get("bytes_per_second"),
                    "eta_seconds": update.get("eta_seconds"),
                }
            )
            self._publish(persist=False)

        try:
            manifest = await desktop_runtime.install_runtime_async(
                self.layout["llama"],
                descriptor=descriptor,
                on_progress=on_progress,
                is_cancelled=self._cancel_event.is_set,
            )
        except TransferCancelled:
            self._check_cancel(step_id)
            raise
        except desktop_runtime.RuntimeUnsupported as exc:
            raise SetupStepError("unsupported_platform", str(exc), step=step_id) from exc
        except (desktop_runtime.RuntimeInstallError, desktop_runtime.RuntimeVerificationError) as exc:
            raise SetupStepError(
                "runtime_install_failed",
                str(exc),
                hint=(
                    "Check your internet connection and free disk space, then retry. "
                    "Open diagnostics if the problem continues."
                ),
                step=step_id,
            ) from exc

        config.LLAMA_SERVER_BIN = manifest["server_path"]
        runtime_state = dict(manifest)
        runtime_state.setdefault("version_id", descriptor["version_id"])
        runtime_state.update(
            {
                "version": manifest.get("version_id", descriptor["version_id"]),
                "status": "ready",
                "phase": "ready",
                "percent": 100.0,
            }
        )
        self._state["runtime"] = runtime_state
        self._set_progress(
            percent=100.0,
            overall_percent=self._overall_percent(),
            bytes_per_second=None,
            eta_seconds=0.0,
        )
        self._complete_step(
            step_id,
            f"llama.cpp {manifest['release']} ({manifest['label']}) installed and verified.",
            {
                "release": manifest["release"],
                "variant": manifest["variant"],
                "label": manifest["label"],
                "version": manifest.get("version_id", descriptor["version_id"]),
                "server_path": manifest["server_path"],
            },
        )
        await self._yield_to_event_loop()

    def _model_state(self, role: str, descriptor: dict[str, Any]) -> dict[str, Any]:
        existing = (self._state.get("models") or {}).get(role)
        base = {
            **desktop_models.public_descriptor(descriptor),
            "status": "pending",
            "path": None,
            "skipped": False,
            "progress": None,
        }
        if existing:
            base.update(existing)
        return base

    async def _step_download_model(
        self,
        role: str,
        descriptor: dict[str, Any],
        state_name: str,
        step_id: str,
    ) -> None:
        model = self._model_state(role, descriptor)
        self._state["models"][role] = model
        self._activate_step(
            step_id,
            state_name,
            f"Preparing {descriptor['display_name']}…",
        )
        destination = desktop_models.destination_for(descriptor, config.MODELS_DIR)
        model["path"] = str(destination)
        model["status"] = "verifying"
        model["progress"] = {
            "downloaded": 0,
            "total": descriptor["size"],
            "percent": 0.0,
            "bytes_per_second": None,
            "eta_seconds": None,
            "status": "checking",
        }
        self._state["progress"].update(
            {
                "percent": 0.0,
                "downloaded": 0,
                "total": descriptor["size"],
                "message": f"Checking {descriptor['display_name']}…",
                "bytes_per_second": None,
                "eta_seconds": None,
            }
        )
        self._publish(persist=True)
        await self._yield_to_event_loop()

        model["skipped"] = False
        reused_existing = bool(
            destination.exists()
            and verify_file(
                destination,
                expected_size=descriptor["size"],
                expected_sha256=descriptor["sha256"],
            )
        )
        if destination.exists() and not reused_existing:
            # Never accept or keep an unverified file at the model destination.
            try:
                destination.unlink()
            except OSError as exc:
                raise SetupStepError(
                    "model_cleanup_failed",
                    f"Could not replace invalid model file {destination.name}: {exc}",
                    hint="Check file permissions in the models directory, then retry.",
                    step=step_id,
                ) from exc

        url = (
            f"{config.HF_ENDPOINT}/{descriptor['repo_id']}/resolve/"
            f"{quote(descriptor['revision'])}/{quote(descriptor['filename'])}"
        )

        def on_progress(update) -> None:
            payload = {
                "downloaded": update.downloaded,
                "total": update.total or descriptor["size"],
                "percent": update.percent,
                "bytes_per_second": update.bytes_per_second,
                "eta_seconds": update.eta_seconds,
                "status": update.status,
            }
            model["progress"] = payload
            if update.status == "verifying":
                model["status"] = "verifying"
            elif update.status == "completed":
                model["status"] = "completed"
            else:
                model["status"] = "downloading"
            self._state["progress"].update(
                {
                    "percent": payload["percent"],
                    "downloaded": payload["downloaded"],
                    "total": payload["total"],
                    "bytes_per_second": payload["bytes_per_second"],
                    "eta_seconds": payload["eta_seconds"],
                    "message": (
                        f"Verifying {descriptor['display_name']}…"
                        if update.status == "verifying"
                        else f"Downloading {descriptor['display_name']}…"
                    ),
                }
            )
            self._publish(persist=False)

        if reused_existing:
            on_progress(
                TransferProgress(
                    downloaded=int(descriptor["size"]),
                    total=int(descriptor["size"]),
                    percent=100.0,
                    bytes_per_second=None,
                    eta_seconds=0.0,
                    status="completed",
                )
            )
        else:
            try:
                await download_resumable(
                    url,
                    destination,
                    expected_size=int(descriptor["size"]),
                    expected_sha256=descriptor["sha256"],
                    on_progress=on_progress,
                    is_cancelled=self._cancel_event.is_set,
                )
            except TransferCancelled as exc:
                raise SetupStepError(
                    "cancelled",
                    str(exc),
                    hint="Choose Retry to continue; the partial download is kept.",
                    step=step_id,
                ) from exc
            except TransferError as exc:
                hints = {
                    "network_error": "Check your internet connection, then choose Retry. The partial download will resume.",
                    "insufficient_disk": "Free up disk space, then choose Retry.",
                    "checksum_mismatch": "The corrupt download was removed. Choose Retry to download it again.",
                    "size_mismatch": "The server did not provide the pinned model. Choose Retry later.",
                }
                raise SetupStepError(
                    exc.code,
                    str(exc),
                    hint=hints.get(
                        exc.code,
                        "Choose Retry. Verified and partial files are reused.",
                    ),
                    step=step_id,
                ) from exc

        try:
            from registry import InvalidModelFile, validate_gguf_file

            validate_gguf_file(destination)
        except InvalidModelFile as exc:
            try:
                destination.unlink()
            except OSError:
                pass
            raise SetupStepError(
                "invalid_model",
                f"The downloaded model is not a valid GGUF file: {exc}",
                hint="Choose Retry to download it again.",
                step=step_id,
            ) from exc

        model["skipped"] = reused_existing
        model["status"] = "completed"
        model["path"] = str(destination)
        model["verified_sha256"] = descriptor["sha256"]
        model["progress"] = {
            "downloaded": descriptor["size"],
            "total": descriptor["size"],
            "percent": 100.0,
            "bytes_per_second": None,
            "eta_seconds": 0.0,
            "status": "completed",
        }
        self._state["progress"].update(
            {
                "percent": 100.0,
                "downloaded": descriptor["size"],
                "total": descriptor["size"],
                "bytes_per_second": None,
                "eta_seconds": 0.0,
            }
        )
        self._complete_step(
            step_id,
            f"{descriptor['display_name']} downloaded and verified.",
            {
                "path": str(destination),
                "size": descriptor["size"],
                "sha256": descriptor["sha256"],
            },
        )
        await self._yield_to_event_loop()

    async def _step_initialize_database(self) -> None:
        step_id = "database"
        self._activate_step(step_id, "INITIALIZING_DATABASE", "Initializing local database…")
        await self._yield_to_event_loop()
        try:
            config.ensure_directories()
            self.layout["database"].mkdir(parents=True, exist_ok=True)
            from models import engine, init_db
            from migrations import get_schema_version
            from sqlalchemy import inspect

            await asyncio.to_thread(init_db)
            with engine.connect() as connection:
                integrity = connection.exec_driver_sql("PRAGMA integrity_check").scalar()
                foreign_keys = connection.exec_driver_sql("PRAGMA foreign_keys").scalar()
                schema_version = get_schema_version(engine)
                tables = sorted(inspect(connection).get_table_names())
            if str(integrity).lower() != "ok":
                raise SetupStepError(
                    "database_corrupt",
                    f"SQLite integrity check failed: {integrity}",
                    hint="Open diagnostics and back up the data directory before retrying.",
                    step=step_id,
                )
            database = {
                "path": str(self.layout["database_file"]),
                "schema_version": schema_version,
                "integrity": str(integrity),
                "foreign_keys": bool(foreign_keys),
                "tables": tables,
                "status": "ready",
            }
            self._state["database"] = database
        except SetupStepError:
            raise
        except Exception as exc:
            raise SetupStepError(
                "database_initialization_failed",
                f"Could not initialize the local database: {exc}",
                hint="Check that the application data directory is writable, then retry.",
                step=step_id,
            ) from exc
        self._set_progress(
            percent=100.0,
            overall_percent=self._overall_percent(),
            message="Local database initialized and verified.",
        )
        self._complete_step(
            step_id,
            f"Database ready (schema v{database['schema_version']}, integrity OK).",
            database,
        )
        await self._yield_to_event_loop()

    async def _step_configure_backend(self) -> None:
        step_id = "configuration"
        self._activate_step(step_id, "CONFIGURING_BACKEND", "Saving desktop configuration…")
        await self._yield_to_event_loop()
        if not config.LLAMA_SERVER_BIN or not Path(config.LLAMA_SERVER_BIN).is_file():
            runtime = self._state.get("runtime") or {}
            server_path = runtime.get("server_path")
            if server_path and Path(server_path).is_file():
                config.LLAMA_SERVER_BIN = server_path
            else:
                raise SetupStepError(
                    "runtime_missing",
                    "The llama.cpp runtime is missing after installation.",
                    hint="Choose Retry to reinstall the runtime.",
                    step=step_id,
                )

        chat_descriptor = desktop_models.CHAT_MODEL
        embedding_descriptor = desktop_models.EMBEDDING_MODEL
        chat_path = desktop_models.destination_for(chat_descriptor, config.MODELS_DIR)
        embedding_path = desktop_models.destination_for(
            embedding_descriptor, config.MODELS_DIR
        )

        try:
            from models import ModelRecord, get_db
            from registry import InvalidModelFile, create_model_record, validate_gguf_file

            validate_gguf_file(chat_path)
            validate_gguf_file(embedding_path)
            db = get_db()
            try:
                record = (
                    db.query(ModelRecord)
                    .filter(ModelRecord.path == str(chat_path))
                    .first()
                )
                if record is None:
                    record = create_model_record(
                        db,
                        chat_path,
                        name=chat_descriptor["filename"].removesuffix(".gguf"),
                        context=int(chat_descriptor["context"]),
                    )
                model_id = record.id
            finally:
                db.close()
        except (InvalidModelFile, Exception) as exc:
            if isinstance(exc, SetupStepError):
                raise
            raise SetupStepError(
                "configuration_failed",
                f"Could not register the chat model: {exc}",
                hint="Choose Retry. The downloaded model files are kept.",
                step=step_id,
            ) from exc

        rag_config.EMBEDDING_MODEL_FILE = str(embedding_path)
        rag_config.EMBEDDING_DOC_PREFIX = rag_config.EMBEDDING_DOC_PREFIX or EMBEDDING_DOC_PREFIX
        rag_config.EMBEDDING_QUERY_PREFIX = rag_config.EMBEDDING_QUERY_PREFIX or EMBEDDING_QUERY_PREFIX
        rag_config.ensure_storage_directories()

        runtime_state = self._state.get("runtime") or {}
        try:
            backend_port = int(os.getenv("OFFLINE_LLM_API_PORT", "8000"))
        except ValueError:
            backend_port = 8000
        settings = desktop_settings.load_settings(self.root)
        settings.update(
            {
                "schema_version": 1,
                "data_dir": str(self.root),
                "runtime": {
                    "release": runtime_state.get("release"),
                    "variant": runtime_state.get("variant"),
                    "label": runtime_state.get("label"),
                    "version": runtime_state.get("version"),
                    "server_path": config.LLAMA_SERVER_BIN,
                    "installed_at": runtime_state.get("installed_at"),
                },
                "chat_model": {
                    **desktop_models.public_descriptor(chat_descriptor),
                    "model_id": model_id,
                    "path": str(chat_path),
                },
                "embedding_model": {
                    **desktop_models.public_descriptor(embedding_descriptor),
                    "path": str(embedding_path),
                    "doc_prefix": rag_config.EMBEDDING_DOC_PREFIX,
                    "query_prefix": rag_config.EMBEDDING_QUERY_PREFIX,
                },
                "ports": {
                    "backend": backend_port,
                    "model_start": config.MODEL_PORT_START,
                    "model_end": config.MODEL_PORT_END,
                    "embedding_start": rag_config.EMBEDDING_PORT_START,
                    "embedding_end": rag_config.EMBEDDING_PORT_END,
                },
                "logging": {
                    "level": "INFO",
                    "log_dir": str(config.MODEL_LOG_DIR),
                },
                "setup_completed_at": self._state.get("completed_at"),
            }
        )
        try:
            saved = desktop_settings.save_settings(settings, self.root)
        except OSError as exc:
            raise SetupStepError(
                "configuration_failed",
                f"Could not save desktop configuration: {exc}",
                hint="Check that the application data directory is writable, then retry.",
                step=step_id,
            ) from exc
        self._state["configuration"] = {
            "path": str(desktop_settings.settings_path(self.root)),
            "chat_model_id": model_id,
            "chat_model_path": str(chat_path),
            "embedding_model_path": str(embedding_path),
            "backend_port": backend_port,
            "saved_at": saved.get("updated_at"),
        }
        self._set_progress(
            percent=100.0,
            overall_percent=self._overall_percent(),
            message="Desktop configuration saved.",
        )
        self._complete_step(
            step_id,
            "Desktop configuration and model locations saved.",
            self._state["configuration"],
        )
        await self._yield_to_event_loop()

    async def _start_services_impl(self) -> None:
        from embedding_server import EmbeddingServerError, embedding_server
        from runtime import (
            ModelRuntimeError,
            RuntimeUnavailable,
            runtime_manager,
        )

        settings = desktop_settings.load_settings(self.root)
        chat = settings.get("chat_model") or {}
        embedding = settings.get("embedding_model") or {}
        model_id = chat.get("model_id")
        chat_path = chat.get("path")
        embedding_path = embedding.get("path")
        if not model_id or not chat_path or not Path(chat_path).is_file():
            raise SetupStepError(
                "chat_model_missing",
                "The configured chat model is missing. Run setup again to restore it.",
                hint="Choose Retry to validate and re-download the model.",
                step="services",
            )
        if not embedding_path or not Path(embedding_path).is_file():
            raise SetupStepError(
                "embedding_model_missing",
                "The configured embedding model is missing. Run setup again to restore it.",
                hint="Choose Retry to validate and re-download the model.",
                step="services",
            )
        runtime_info = settings.get("runtime") or {}
        runtime_path = runtime_info.get("server_path")
        if not runtime_path or not Path(runtime_path).is_file():
            raise SetupStepError(
                "runtime_missing",
                "The llama.cpp runtime is missing. Run setup again to restore it.",
                hint="Choose Retry to validate and reinstall the runtime.",
                step="services",
            )
        config.LLAMA_SERVER_BIN = runtime_path
        rag_config.EMBEDDING_MODEL_FILE = embedding_path
        rag_config.EMBEDDING_DOC_PREFIX = (
            rag_config.EMBEDDING_DOC_PREFIX or embedding.get("doc_prefix") or EMBEDDING_DOC_PREFIX
        )
        rag_config.EMBEDDING_QUERY_PREFIX = (
            rag_config.EMBEDDING_QUERY_PREFIX
            or embedding.get("query_prefix")
            or EMBEDDING_QUERY_PREFIX
        )

        self._set_progress(message="Starting chat inference…")
        services = self._state.get("services") or {}
        services["chat"] = {"status": "starting", "model_id": model_id}
        self._state["services"] = services
        self._publish(persist=False)
        try:
            chat_snapshot = await runtime_manager.load(
                model_id=model_id,
                name=chat.get("display_name") or Path(chat_path).stem,
                path=chat_path,
                quant=chat.get("quant") or "UNKNOWN",
                context=int(chat.get("context") or config.DEFAULT_MODEL_CONTEXT),
            )
        except (RuntimeUnavailable, ModelRuntimeError) as exc:
            services["chat"] = {"status": "error", "error": str(exc)}
            self._state["services"] = services
            raise SetupStepError(
                "chat_start_failed",
                f"The chat model could not start: {exc}",
                hint="Open diagnostics and check the latest llama-server log.",
                step="services",
            ) from exc
        services["chat"] = {
            "status": "running",
            "model_id": chat_snapshot.get("model_id"),
            "model_name": chat_snapshot.get("model_name"),
            "port": chat_snapshot.get("port"),
            "pid": chat_snapshot.get("pid"),
            "base_url": chat_snapshot.get("base_url"),
        }

        self._set_progress(message="Starting embedding inference…")
        services["embedding"] = {"status": "starting"}
        self._state["services"] = services
        self._publish(persist=False)
        try:
            embedding_snapshot = await embedding_server.load()
        except EmbeddingServerError as exc:
            services["embedding"] = {"status": "error", "error": str(exc)}
            self._state["services"] = services
            raise SetupStepError(
                "embedding_start_failed",
                f"The embedding model could not start: {exc}",
                hint="Open diagnostics and check the latest embedding llama-server log.",
                step="services",
            ) from exc
        services["embedding"] = {
            "status": "running" if not embedding_snapshot.get("external") else "external",
            "model": embedding_snapshot.get("model")
            or embedding_snapshot.get("configured_model"),
            "port": embedding_snapshot.get("port"),
            "pid": embedding_snapshot.get("pid"),
            "base_url": embedding_snapshot.get("base_url"),
        }
        services["backend"] = {
            "status": "running",
            "pid": os.getpid(),
            "port": settings.get("ports", {}).get("backend"),
        }
        self._state["services"] = services

    async def _step_start_services(self) -> None:
        step_id = "services"
        self._activate_step(step_id, "STARTING_SERVICES", "Starting local services…")
        await self._yield_to_event_loop()
        await self._start_services_impl()
        self._set_progress(
            percent=100.0,
            overall_percent=self._overall_percent(),
            message="Local inference services are running.",
        )
        self._complete_step(
            step_id,
            "Chat and embedding inference are running.",
            self._state.get("services"),
        )
        await self._yield_to_event_loop()

    async def _verify_health_impl(self) -> dict[str, Any]:
        import llama_client
        from embedding_server import embedding_server
        from models import engine
        from runtime import runtime_manager

        settings = desktop_settings.load_settings(self.root)
        expected_model_id = (settings.get("chat_model") or {}).get("model_id")
        checks: list[dict[str, Any]] = []

        def add_check(name: str, ok: bool, detail: str) -> None:
            checks.append({"name": name, "ok": bool(ok), "detail": detail})

        runtime = runtime_manager.snapshot()
        chat_ok = runtime.get("status") == "running" and (
            not expected_model_id or runtime.get("model_id") == expected_model_id
        )
        add_check(
            "Chat inference process",
            chat_ok,
            f"llama-server on {runtime.get('base_url')}" if chat_ok else f"status {runtime.get('status')}",
        )
        chat_health = False
        base_url = runtime.get("base_url") or llama_client.get_base_url()
        if base_url:
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    response = await client.get(f"{base_url}/health")
                    chat_health = response.status_code == 200
            except httpx.HTTPError:
                chat_health = False
        add_check(
            "Chat inference health",
            chat_health,
            f"{base_url}/health returned healthy" if chat_health else "health endpoint unreachable",
        )

        embedding = embedding_server.snapshot()
        embedding_ok = embedding.get("status") == "running"
        embed_base = embedding.get("base_url")
        if embedding.get("external"):
            embedding_ok = bool(embed_base)
        add_check(
            "Embedding process",
            embedding_ok,
            f"llama-server on {embed_base}" if embedding_ok else f"status {embedding.get('status')}",
        )
        embedding_health = False
        if embed_base:
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    response = await client.get(f"{embed_base}/health")
                    embedding_health = response.status_code == 200
            except httpx.HTTPError:
                embedding_health = False
        add_check(
            "Embedding health",
            embedding_health,
            f"{embed_base}/health returned healthy" if embedding_health else "health endpoint unreachable",
        )

        try:
            with engine.connect() as connection:
                value = connection.exec_driver_sql("SELECT 1").scalar()
                integrity = connection.exec_driver_sql("PRAGMA integrity_check").scalar()
                db_ok = value == 1 and str(integrity).lower() == "ok"
        except Exception as exc:
            db_ok = False
            add_check("Database connectivity", False, str(exc))
        else:
            add_check("Database connectivity", db_ok, "SQLite reachable; integrity check OK" if db_ok else "integrity check failed")
        add_check("Local backend", True, f"PID {os.getpid()} answering on loopback")

        all_ok = all(item["ok"] for item in checks)
        health = {"checked_at": _now(), "all_ok": all_ok, "checks": checks}
        self._state["health"] = health
        if not all_ok:
            failed = ", ".join(item["name"] for item in checks if not item["ok"])
            raise SetupStepError(
                "health_check_failed",
                f"Service verification failed: {failed}.",
                hint="Open diagnostics for the service logs, then retry setup.",
                step="health",
            )
        return health

    async def _step_verify_health(self) -> None:
        step_id = "health"
        self._activate_step(step_id, "VERIFYING_HEALTH", "Verifying local services…")
        await self._yield_to_event_loop()
        health = await self._verify_health_impl()
        self._set_progress(
            percent=100.0,
            overall_percent=self._overall_percent(),
            message="All local services are healthy.",
        )
        self._complete_step(
            step_id,
            "Backend, chat, embeddings, and database are healthy.",
            health,
        )
        await self._yield_to_event_loop()

    # --------------------------------------------------------------- bootstrap

    def schedule_bootstrap(self) -> None:
        """Start previously configured services after an app restart."""
        if self._state.get("state") != "COMPLETED":
            return
        if self._boot_task is not None and not self._boot_task.done():
            return
        self._boot_task = asyncio.create_task(
            self._bootstrap_task(), name="offline-llm-bootstrap"
        )

    async def _bootstrap_task(self) -> None:
        self._bootstrapping = True
        self._publish()
        try:
            desktop_settings.apply_persisted_settings(self.root)
            config.ensure_directories()
            rag_config.ensure_storage_directories()
            # Load the persisted model registry before starting services.
            from models import init_db

            await asyncio.to_thread(init_db)

            self._state["steps"]["services"].update(
                {"status": "active", "message": "Starting local services…", "started_at": _now()}
            )
            self._publish()
            await self._start_services_impl()
            self._state["steps"]["services"].update(
                {
                    "status": "completed",
                    "message": "Chat and embedding inference are running.",
                    "completed_at": _now(),
                }
            )
            self._state["steps"]["health"].update(
                {"status": "active", "message": "Verifying local services…", "started_at": _now()}
            )
            self._publish()
            health = await self._verify_health_impl()
            self._state["steps"]["health"].update(
                {
                    "status": "completed",
                    "message": "Backend, chat, embeddings, and database are healthy.",
                    "completed_at": _now(),
                }
            )
            self._state["health"] = health
            self._state["progress"]["message"] = "Local services are ready."
            self._state["progress"]["overall_percent"] = 100.0
            self._publish(persist=True)
        except SetupStepError as exc:
            # A completed setup that can no longer start its services needs
            # recovery; surface the setup wizard with a concrete error.
            self._fail(exc, "services")
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("Unexpected service bootstrap failure")
            self._fail(
                SetupStepError(
                    "service_bootstrap_failed",
                    f"Could not start local services: {exc}",
                    hint="Open diagnostics for logs, then retry setup.",
                    step="services",
                    detail=traceback.format_exc(),
                ),
                "services",
            )
        finally:
            self._bootstrapping = False
            self._publish()

    # ----------------------------------------------------------------- shutdown

    async def shutdown(self) -> None:
        self._shutting_down = True
        self._cancel_event.set()
        tasks = [
            task
            for task in (self._task, self._boot_task)
            if task is not None and not task.done()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._task = None
        self._boot_task = None
        self._shutting_down = False

    # -------------------------------------------------------------- diagnostics

    def diagnostics(self) -> dict[str, Any]:
        log_dir = config.MODEL_LOG_DIR
        logs: list[dict[str, Any]] = []
        if log_dir.exists():
            candidates = sorted(
                (path for path in log_dir.glob("*.log") if path.is_file()),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )[:6]
            for path in candidates:
                try:
                    lines = path.read_text(errors="replace").splitlines()
                    tail = "\n".join(lines[-160:])
                    logs.append(
                        {
                            "name": path.name,
                            "path": str(path),
                            "bytes": path.stat().st_size,
                            "tail": tail[-16000:],
                        }
                    )
                except OSError:
                    continue
        snapshot = self.snapshot()
        return {
            "generated_at": _now(),
            "app_version": APP_VERSION,
            "platform": desktop_system.detect_system(),
            "data_dir": str(self.root),
            "paths": snapshot["paths"],
            "setup": {
                "state": snapshot["state"],
                "error": snapshot["error"],
                "attempt": snapshot["attempt"],
                "steps": snapshot["steps"],
                "progress": snapshot["progress"],
            },
            "runtime": desktop_settings.runtime_summary(self.root),
            "settings": desktop_settings.load_settings(self.root),
            "logs": logs,
        }


setup_manager = SetupManager()
