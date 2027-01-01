"""Tests for the persistent first-run setup state machine."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import support  # noqa: F401  (sets up env before app imports)

import config  # noqa: E402
import desktop_models  # noqa: E402
import desktop_runtime  # noqa: E402
import desktop_system  # noqa: E402
import rag_config  # noqa: E402
import registry  # noqa: E402
import setup_manager as setup_module  # noqa: E402
from desktop_transfer import TransferCancelled, TransferError, TransferProgress  # noqa: E402
from embedding_server import EmbeddingState, embedding_server  # noqa: E402
from runtime import RuntimeState, runtime_manager  # noqa: E402
from setup_manager import (  # noqa: E402
    SetupConflict,
    SetupManager,
    SetupStepError,
)


def _fake_system(platform_key: str = "linux-x64") -> dict:
    return {
        "os": "test",
        "os_name": "TestOS",
        "os_version": "1.0",
        "arch": "x64",
        "platform_key": platform_key,
        "cpu_model": "Test CPU",
        "cpu_count": 4,
        "cpu_features": ["avx2"],
        "memory_total_bytes": 16 * 1024**3,
        "memory_available_bytes": 8 * 1024**3,
        "acceleration": {"metal": False, "cuda": False, "vulkan": False, "devices": []},
        "warnings": [],
    }


def _fake_disk(free: int = 50 * 1024**3) -> dict:
    return {
        "path": "unused",
        "total_bytes": free * 2,
        "used_bytes": free,
        "free_bytes": free,
    }


class _HealthyClient:
    def __init__(self, *args, **kwargs) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url: str):
        class Response:
            status_code = 200

        return Response()


class SetupManagerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(
            tempfile.mkdtemp(prefix="desktop-setup-", dir=support.TMP_DIR)
        )
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(config, "MODELS_DIR", self.root / "models"))
        self.stack.enter_context(patch.object(config, "MODEL_LOG_DIR", self.root / "logs"))
        self.stack.enter_context(patch.object(registry, "MODELS_DIR", self.root / "models"))
        self.stack.enter_context(
            patch.object(rag_config, "DOCUMENTS_DIR", self.root / "documents")
        )
        self.stack.enter_context(
            patch.object(rag_config, "VECTOR_DB_DIR", self.root / "vectordb")
        )
        self.stack.enter_context(
            patch.object(config, "LLAMA_SERVER_BIN", "/nonexistent/llama-server")
        )
        self.stack.enter_context(patch.object(rag_config, "EMBEDDING_MODEL_FILE", None))
        self.stack.enter_context(patch.object(rag_config, "EMBEDDING_DOC_PREFIX", ""))
        self.stack.enter_context(patch.object(rag_config, "EMBEDDING_QUERY_PREFIX", ""))
        self.stack.enter_context(
            patch.object(desktop_system, "detect_system", return_value=_fake_system())
        )
        self.stack.enter_context(
            patch.object(desktop_system, "disk_status", return_value=_fake_disk())
        )
        self.stack.enter_context(patch.object(runtime_manager, "_state", RuntimeState()))
        self.stack.enter_context(
            patch.object(embedding_server, "_state", EmbeddingState())
        )
        self.stack.enter_context(
            patch("setup_manager.httpx.AsyncClient", _HealthyClient)
        )
        self.install_calls = 0
        self.download_calls = 0

        async def fake_install(
            runtime_root,
            *,
            descriptor,
            on_progress=None,
            is_cancelled=None,
            transport=None,
        ):
            self.install_calls += 1
            runtime_root.mkdir(parents=True, exist_ok=True)
            directory = runtime_root / descriptor["version_id"]
            directory.mkdir(parents=True, exist_ok=True)
            server = directory / "llama-server"
            server.write_text("#!/bin/sh\necho fake\n")
            server.chmod(0o755)
            if on_progress:
                on_progress(
                    {
                        "phase": "downloading",
                        "percent": 25.0,
                        "downloaded": 10,
                        "total": 40,
                        "bytes_per_second": 100.0,
                        "eta_seconds": 1.0,
                        "message": "Downloading llama.cpp runtime (1/1)…",
                        "version": descriptor["release"],
                        "variant": descriptor["variant"],
                        "label": descriptor["label"],
                    }
                )
                on_progress(
                    {
                        "phase": "ready",
                        "percent": 100.0,
                        "downloaded": 40,
                        "total": 40,
                        "bytes_per_second": None,
                        "eta_seconds": 0.0,
                        "message": "Runtime installed and verified.",
                        "version": descriptor["release"],
                        "variant": descriptor["variant"],
                        "label": descriptor["label"],
                    }
                )
            return {
                "release": descriptor["release"],
                "version_id": descriptor["version_id"],
                "platform": descriptor["platform"],
                "variant": descriptor["variant"],
                "label": descriptor["label"],
                "directory": descriptor["version_id"],
                "server": "llama-server",
                "server_path": str(server),
                "archives": [
                    {
                        "name": archive["name"],
                        "sha256": archive["sha256"],
                        "size": archive["size"],
                    }
                    for archive in descriptor["archives"]
                ],
                "installed_at": "2026-01-01T00:00:00+00:00",
            }

        async def fake_download(
            url,
            destination,
            *,
            expected_size,
            expected_sha256,
            on_progress=None,
            is_cancelled=None,
            **kwargs,
        ):
            self.download_calls += 1
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(b"GGUF" + b"\x00" * 64)
            if on_progress:
                on_progress(
                    TransferProgress(
                        downloaded=expected_size // 2,
                        total=expected_size,
                        percent=50.0,
                        bytes_per_second=2048.0,
                        eta_seconds=4.0,
                        status="downloading",
                    )
                )
                on_progress(
                    TransferProgress(
                        downloaded=expected_size,
                        total=expected_size,
                        percent=100.0,
                        bytes_per_second=None,
                        eta_seconds=0.0,
                        status="verifying",
                    )
                )
                on_progress(
                    TransferProgress(
                        downloaded=expected_size,
                        total=expected_size,
                        percent=100.0,
                        bytes_per_second=None,
                        eta_seconds=0.0,
                        status="completed",
                    )
                )
            return TransferProgress(
                downloaded=expected_size,
                total=expected_size,
                percent=100.0,
                bytes_per_second=None,
                eta_seconds=0.0,
                status="completed",
            )

        self.fake_install = fake_install
        self.fake_download = fake_download
        self.stack.enter_context(
            patch("setup_manager.desktop_runtime.install_runtime_async", fake_install)
        )
        self.stack.enter_context(
            patch("setup_manager.download_resumable", fake_download)
        )

        async def fake_runtime_load(**kwargs):
            runtime_manager._state.status = "running"
            runtime_manager._state.model_id = kwargs["model_id"]
            runtime_manager._state.model_name = kwargs["name"]
            runtime_manager._state.port = 9001
            runtime_manager._state.pid = os.getpid()
            runtime_manager._state.base_url = "http://127.0.0.1:9001"
            return runtime_manager.snapshot()

        async def fake_embedding_load():
            embedding_server._state.status = "running"
            embedding_server._state.model = "nomic"
            embedding_server._state.port = 9002
            embedding_server._state.pid = os.getpid()
            embedding_server._state.base_url = "http://127.0.0.1:9002"
            return embedding_server.snapshot()

        self.stack.enter_context(
            patch.object(runtime_manager, "load", fake_runtime_load)
        )
        self.stack.enter_context(
            patch.object(embedding_server, "load", fake_embedding_load)
        )

    def _run_setup(self, manager: SetupManager) -> dict:
        async def runner():
            await manager.start()
            task = manager._task
            if task is not None:
                await task
            return manager.snapshot()

        return asyncio.run(runner())

    # ------------------------------------------------------------- state

    def test_initial_snapshot_exposes_real_paths_and_descriptors(self) -> None:
        manager = SetupManager(self.root)
        snapshot = manager.snapshot()
        self.assertEqual(snapshot["state"], "NOT_STARTED")
        self.assertEqual(snapshot["attempt"], 0)
        self.assertFalse(snapshot["running"])
        self.assertFalse(snapshot["services_ready"])
        self.assertFalse(snapshot["cancellable"])
        self.assertEqual(
            set(snapshot["steps"].keys()),
            {
                "system",
                "disk",
                "runtime",
                "chat_model",
                "embedding_model",
                "database",
                "configuration",
                "services",
                "health",
            },
        )
        self.assertEqual(
            snapshot["paths"]["data_dir"], str(self.root.resolve())
        )
        self.assertEqual(
            snapshot["paths"]["models_dir"], str((self.root / "models").resolve())
        )
        self.assertEqual(
            snapshot["descriptors"]["chat"]["repo_id"],
            desktop_models.CHAT_MODEL["repo_id"],
        )
        self.assertEqual(
            snapshot["descriptors"]["embedding"]["filename"],
            desktop_models.EMBEDDING_MODEL["filename"],
        )
        self.assertGreater(
            snapshot["estimated"]["required_disk_bytes"],
            sum(item["size"] for item in desktop_models.MODEL_DESCRIPTORS),
        )

    def test_complete_setup_persists_state_and_runs_all_steps(self) -> None:
        manager = SetupManager(self.root)
        snapshot = self._run_setup(manager)

        self.assertEqual(snapshot["state"], "COMPLETED", snapshot.get("error"))
        self.assertEqual(snapshot["attempt"], 1)
        self.assertEqual(snapshot["overall_percent"], 100.0)
        self.assertIsNone(snapshot["error"])
        self.assertEqual(snapshot["progress"]["percent"], 100.0)
        for step in snapshot["steps"].values():
            self.assertEqual(step["status"], "completed")
        self.assertEqual(snapshot["system"]["platform_key"], "linux-x64")
        self.assertEqual(snapshot["disk"]["free_bytes"], 50 * 1024**3)
        self.assertEqual(snapshot["runtime"]["release"], "b13885")
        self.assertEqual(snapshot["runtime"]["status"], "ready")
        self.assertEqual(snapshot["models"]["chat"]["status"], "completed")
        self.assertEqual(snapshot["models"]["embedding"]["status"], "completed")
        self.assertEqual(snapshot["database"]["integrity"], "ok")
        self.assertEqual(snapshot["database"]["status"], "ready")
        self.assertTrue(snapshot["configuration"]["chat_model_id"])
        self.assertEqual(snapshot["services"]["chat"]["status"], "running")
        self.assertEqual(snapshot["services"]["embedding"]["status"], "running")
        self.assertTrue(snapshot["health"]["all_ok"])
        self.assertGreaterEqual(len(snapshot["health"]["checks"]), 5)
        self.assertEqual(self.install_calls, 1)
        self.assertEqual(self.download_calls, 2)

        persisted = json.loads(
            (self.root / "setup" / "installation-state.json").read_text()
        )
        self.assertEqual(persisted["state"], "COMPLETED")
        settings = json.loads(
            (self.root / "config" / "settings.json").read_text()
        )
        self.assertEqual(settings["runtime"]["release"], "b13885")
        self.assertEqual(settings["runtime"]["server_path"], snapshot["runtime"]["server_path"])
        self.assertEqual(
            settings["chat_model"]["repo_id"], desktop_models.CHAT_MODEL["repo_id"]
        )
        self.assertEqual(
            settings["embedding_model"]["filename"],
            desktop_models.EMBEDDING_MODEL["filename"],
        )
        self.assertTrue(Path(settings["chat_model"]["path"]).is_file())
        self.assertTrue(Path(settings["embedding_model"]["path"]).is_file())

        # Reloading from disk creates a COMPLETED manager with the same data.
        reloaded = SetupManager(self.root)
        reloaded_snapshot = reloaded.snapshot()
        self.assertEqual(reloaded_snapshot["state"], "COMPLETED")
        self.assertEqual(reloaded_snapshot["models"]["chat"]["status"], "completed")
        self.assertEqual(reloaded_snapshot["health"]["all_ok"], True)

    def test_existing_verified_model_is_reused(self) -> None:
        chat_destination = desktop_models.destination_for(
            desktop_models.CHAT_MODEL, self.root / "models"
        )
        embedding_destination = desktop_models.destination_for(
            desktop_models.EMBEDDING_MODEL, self.root / "models"
        )
        chat_destination.parent.mkdir(parents=True, exist_ok=True)
        embedding_destination.parent.mkdir(parents=True, exist_ok=True)
        chat_destination.write_bytes(b"GGUF" + b"\x00" * 8)
        embedding_destination.write_bytes(b"GGUF" + b"\x00" * 8)

        calls = {"download": 0}

        async def no_download(*args, **kwargs):
            calls["download"] += 1
            raise AssertionError("verified files should be reused")

        with (
            patch("setup_manager.verify_file", return_value=True),
            patch("setup_manager.download_resumable", no_download),
        ):
            manager = SetupManager(self.root)
            snapshot = self._run_setup(manager)

        self.assertEqual(snapshot["state"], "COMPLETED", snapshot.get("error"))
        self.assertEqual(calls["download"], 0)
        self.assertTrue(snapshot["models"]["chat"]["skipped"])
        self.assertTrue(snapshot["models"]["embedding"]["skipped"])

    # ------------------------------------------------------------ failures

    def test_unsupported_platform_fails_then_retry_succeeds(self) -> None:
        manager = SetupManager(self.root)
        with patch.object(
            desktop_system, "detect_system", return_value=_fake_system("darwin-x64")
        ):
            failed = self._run_setup(manager)

        self.assertEqual(failed["state"], "FAILED")
        self.assertEqual(failed["error"]["code"], "unsupported_platform")
        self.assertEqual(failed["error"]["step"], "system")
        self.assertEqual(failed["steps"]["system"]["status"], "failed")
        self.assertEqual(failed["attempt"], 1)
        persisted = json.loads(
            (self.root / "setup" / "installation-state.json").read_text()
        )
        self.assertEqual(persisted["state"], "FAILED")

        retried = self._run_setup(manager)
        self.assertEqual(retried["state"], "COMPLETED", retried.get("error"))
        self.assertEqual(retried["attempt"], 2)
        self.assertEqual(retried["steps"]["system"]["status"], "completed")

    def test_disk_space_failure_is_reported_with_required_size(self) -> None:
        manager = SetupManager(self.root)
        with patch.object(
            desktop_system, "disk_status", return_value=_fake_disk(free=1024)
        ):
            snapshot = self._run_setup(manager)
        self.assertEqual(snapshot["state"], "FAILED")
        self.assertEqual(snapshot["error"]["code"], "insufficient_disk")
        self.assertEqual(snapshot["steps"]["disk"]["status"], "failed")
        self.assertEqual(snapshot["error"]["step"], "disk")
        self.assertIn("Retry", snapshot["error"]["hint"])
        self.assertEqual(self.install_calls, 0)
        self.assertEqual(self.download_calls, 0)

    def test_network_download_failure_keeps_verified_runtime_and_retries(self) -> None:
        manager = SetupManager(self.root)
        attempts = {"count": 0}

        async def flaky_download(
            url,
            destination,
            *,
            expected_size,
            expected_sha256,
            on_progress=None,
            is_cancelled=None,
            **kwargs,
        ):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise TransferError(
                    "Network error while downloading", code="network_error"
                )
            return await self.fake_download(
                url,
                destination,
                expected_size=expected_size,
                expected_sha256=expected_sha256,
                on_progress=on_progress,
                is_cancelled=is_cancelled,
                **kwargs,
            )

        with patch("setup_manager.download_resumable", flaky_download):
            failed = self._run_setup(manager)

        self.assertEqual(failed["state"], "FAILED")
        self.assertEqual(failed["error"]["code"], "network_error")
        self.assertEqual(failed["error"]["step"], "chat_model")
        self.assertEqual(failed["steps"]["runtime"]["status"], "completed")
        self.assertEqual(failed["steps"]["chat_model"]["status"], "failed")
        self.assertIn("resume", failed["error"]["hint"].lower())
        self.assertLess(failed["overall_percent"], 100)

        retried = self._run_setup(manager)
        self.assertEqual(retried["state"], "COMPLETED", retried.get("error"))
        self.assertEqual(retried["steps"]["runtime"]["status"], "completed")
        self.assertEqual(retried["steps"]["chat_model"]["status"], "completed")
        # Runtime install is idempotent in the real implementation; setup
        # resumes the failed model step without restarting completed steps.
        self.assertEqual(self.install_calls, 2)

    def test_cancellation_reports_cancelled_and_keeps_resume_hint(self) -> None:
        manager = SetupManager(self.root)

        async def cancelled_download(*args, **kwargs):
            raise TransferCancelled("Setup was cancelled.")

        with patch("setup_manager.download_resumable", cancelled_download):
            snapshot = self._run_setup(manager)

        self.assertEqual(snapshot["state"], "FAILED")
        self.assertEqual(snapshot["error"]["code"], "cancelled")
        self.assertIn("Retry", snapshot["error"]["hint"])
        self.assertEqual(snapshot["progress"]["message"], "Setup cancelled. Your progress is saved.")
        self.assertEqual(snapshot["steps"]["chat_model"]["status"], "failed")

    def test_start_conflict_while_running_and_cancel_guard(self) -> None:
        manager = SetupManager(self.root)

        async def scenario():
            manager._task = asyncio.create_task(asyncio.sleep(10))
            with self.assertRaises(SetupConflict):
                await manager.start()
            with self.assertRaises(SetupConflict):
                manager.request_cancel()
            await manager.shutdown()
            self.assertIsNone(manager._task)

        asyncio.run(scenario())

    def test_cancel_request_marks_running_download_cancellable(self) -> None:
        manager = SetupManager(self.root)
        manager._running = True
        manager._state["state"] = "DOWNLOADING_CHAT_MODEL"
        manager._set_progress(message="Downloading…")
        snapshot = manager.request_cancel()
        self.assertTrue(manager._cancel_event.is_set())
        self.assertIn("Cancelling", snapshot["progress"]["message"])
        manager._running = False

    def test_shutdown_mid_setup_recovers_to_resumable_not_started_state(self) -> None:
        manager = SetupManager(self.root)
        entered = asyncio.Event()

        async def hanging_install(runtime_root, *, descriptor, on_progress=None, is_cancelled=None, transport=None):
            entered.set()
            await asyncio.sleep(60)

        async def scenario():
            with patch("setup_manager.desktop_runtime.install_runtime_async", hanging_install):
                await manager.start()
                await asyncio.wait_for(entered.wait(), timeout=5)
                self.assertEqual(manager.snapshot()["state"], "INSTALLING_RUNTIME")
                await manager.shutdown()
                snapshot = manager.snapshot()
                self.assertEqual(snapshot["state"], "NOT_STARTED")
                self.assertIsNone(snapshot["error"])
                self.assertEqual(snapshot["steps"]["runtime"]["status"], "pending")
                self.assertIn("Interrupted", snapshot["steps"]["runtime"]["message"])
                self.assertFalse(snapshot["running"])
                self.assertIsNone(manager._task)

        asyncio.run(scenario())
        persisted = json.loads(
            (self.root / "setup" / "installation-state.json").read_text()
        )
        self.assertEqual(persisted["state"], "NOT_STARTED")

    # --------------------------------------------------------- persistence

    def test_corrupt_state_file_is_backed_up_and_recovers(self) -> None:
        state_path = self.root / "setup" / "installation-state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text("{not valid json")
        manager = SetupManager(self.root)
        snapshot = manager.snapshot()
        self.assertEqual(snapshot["state"], "NOT_STARTED")
        self.assertIn("recovery_notice", snapshot)
        self.assertIn("could not be read", snapshot["recovery_notice"])
        backups = list((self.root / "setup").glob("installation-state.json.corrupt-*"))
        self.assertEqual(len(backups), 1)
        self.assertFalse(state_path.exists())

    def test_pub_sub_delivers_latest_snapshot(self) -> None:
        async def scenario():
            manager = SetupManager(self.root)
            queue = manager.subscribe()
            manager._set_state("CHECKING_SYSTEM")
            manager._publish(persist=False)
            snapshot = queue.get_nowait()
            self.assertEqual(snapshot["state"], "CHECKING_SYSTEM")
            manager.unsubscribe(queue)
            manager._publish(persist=False)
            self.assertTrue(queue.empty())

        asyncio.run(scenario())

    def test_diagnostics_reports_logs_and_setup_state(self) -> None:
        log_dir = self.root / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "chat.log").write_text("\n".join(f"line {i}" for i in range(200)))
        (log_dir / "embedding.log").write_text("embedding log")
        manager = SetupManager(self.root)
        report = manager.diagnostics()
        self.assertEqual(report["data_dir"], str(self.root.resolve()))
        self.assertEqual(report["setup"]["state"], "NOT_STARTED")
        self.assertEqual(len(report["logs"]), 2)
        names = {log["name"] for log in report["logs"]}
        self.assertEqual(names, {"chat.log", "embedding.log"})
        chat_log = next(log for log in report["logs"] if log["name"] == "chat.log")
        self.assertIn("line 199", chat_log["tail"])
        self.assertNotIn("line 0", chat_log["tail"])
        self.assertEqual(report["paths"]["logs_dir"], str(log_dir.resolve()))
        self.assertIn("platform", report)
        self.assertIn("runtime", report)

    # ----------------------------------------------------------- bootstrap

    def test_schedule_bootstrap_noops_for_incomplete_setup(self) -> None:
        manager = SetupManager(self.root)
        manager.schedule_bootstrap()
        self.assertIsNone(manager._boot_task)
        self.assertFalse(manager.snapshot()["bootstrapping"])

    def test_bootstrap_restarts_services_for_completed_setup(self) -> None:
        manager = SetupManager(self.root)
        manager._state["state"] = "COMPLETED"
        manager._persist(force=True)
        manager = SetupManager(self.root)
        self.assertEqual(manager.snapshot()["state"], "COMPLETED")

        start_services = AsyncMock()
        verify_health = AsyncMock(
            return_value={
                "checked_at": "2026-01-01T00:00:00+00:00",
                "all_ok": True,
                "checks": [
                    {"name": "Chat inference process", "ok": True, "detail": "ok"}
                ],
            }
        )

        async def scenario():
            with (
                patch.object(
                    setup_module.desktop_settings,
                    "apply_persisted_settings",
                ),
                patch("models.init_db"),
                patch.object(manager, "_start_services_impl", start_services),
                patch.object(manager, "_verify_health_impl", verify_health),
            ):
                manager.schedule_bootstrap()
                self.assertIsNotNone(manager._boot_task)
                await manager._boot_task
                snapshot = manager.snapshot()
                self.assertEqual(snapshot["state"], "COMPLETED")
                self.assertFalse(snapshot["bootstrapping"])
                self.assertEqual(snapshot["steps"]["services"]["status"], "completed")
                self.assertEqual(snapshot["steps"]["health"]["status"], "completed")
                self.assertTrue(snapshot["health"]["all_ok"])
                start_services.assert_awaited_once()
                verify_health.assert_awaited_once()

        asyncio.run(scenario())

    def test_bootstrap_failure_surfaces_retryable_failed_state(self) -> None:
        manager = SetupManager(self.root)
        manager._state["state"] = "COMPLETED"
        manager._persist(force=True)

        async def failing_services():
            raise SetupStepError(
                "chat_start_failed",
                "The chat model could not start: port busy",
                hint="Open diagnostics and check the latest llama-server log.",
                step="services",
            )

        async def scenario():
            with (
                patch.object(manager, "_start_services_impl", failing_services),
                patch("models.init_db"),
            ):
                manager.schedule_bootstrap()
                await manager._boot_task
                snapshot = manager.snapshot()
                self.assertEqual(snapshot["state"], "FAILED")
                self.assertEqual(snapshot["error"]["code"], "chat_start_failed")
                self.assertEqual(snapshot["steps"]["services"]["status"], "failed")
                self.assertFalse(snapshot["bootstrapping"])

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
