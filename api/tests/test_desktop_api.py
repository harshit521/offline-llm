"""Tests for desktop setup, diagnostics, and lifecycle HTTP routes."""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import support  # noqa: F401  (sets up env before app imports)

from fastapi.testclient import TestClient  # noqa: E402

import config  # noqa: E402
import desktop_control  # noqa: E402
import desktop_settings  # noqa: E402
import desktop_system  # noqa: E402
from app import app  # noqa: E402
from routes import desktop as desktop_routes  # noqa: E402
from setup_manager import SetupConflict, SetupManager  # noqa: E402


def _fake_system() -> dict:
    return {
        "os": "test",
        "os_name": "TestOS",
        "os_version": "1.0",
        "arch": "x64",
        "platform_key": "linux-x64",
        "cpu_model": "Test CPU",
        "cpu_count": 4,
        "cpu_features": [],
        "memory_total_bytes": 16 * 1024**3,
        "memory_available_bytes": 8 * 1024**3,
        "acceleration": {"metal": False, "cuda": False, "vulkan": False, "devices": []},
        "warnings": [],
    }


class DesktopApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(
            tempfile.mkdtemp(prefix="desktop-api-", dir=support.TMP_DIR)
        )
        self.manager = SetupManager(self.root)
        self.client = TestClient(app)
        self.patchers = [
            patch.object(desktop_routes, "setup_manager", self.manager),
            patch.object(desktop_system, "detect_system", return_value=_fake_system()),
            patch.object(config, "MODEL_LOG_DIR", self.root / "logs"),
            patch.object(config, "MODELS_DIR", self.root / "models"),
        ]
        for patcher in self.patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_info_reports_real_paths_models_and_runtime(self) -> None:
        response = self.client.get("/api/desktop/info")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["data_dir"], str(self.root.resolve()))
        self.assertEqual(body["setup_state"], "NOT_STARTED")
        self.assertEqual(body["platform"]["platform_key"], "linux-x64")
        self.assertEqual(
            body["models"]["chat"]["repo_id"], "ggml-org/Qwen3.5-0.8B-GGUF"
        )
        self.assertEqual(
            body["models"]["embedding"]["filename"],
            "nomic-embed-text-v1.5.Q8_0.gguf",
        )
        self.assertIsNone(body["jobs"]["chat_model_id"])
        self.assertFalse(body["runtime"]["installed"])
        self.assertEqual(
            body["paths"]["data_dir"], str(self.root.resolve())
        )
        self.assertIn("standard_locations", body["storage"])

        desktop_settings.save_settings(
            {
                "chat_model": {"model_id": "model-123"},
                "embedding_model": {"path": str(self.root / "embed.gguf")},
                "runtime": {"server_path": str(self.root / "missing-server")},
            },
            self.root,
        )
        body = self.client.get("/api/desktop/info").json()
        self.assertEqual(body["jobs"]["chat_model_id"], "model-123")
        self.assertEqual(
            body["jobs"]["embedding_path"], str(self.root / "embed.gguf")
        )
        self.assertFalse(body["runtime"]["installed"])

    def test_setup_status_returns_persistent_snapshot(self) -> None:
        response = self.client.get("/api/desktop/setup")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["state"], "NOT_STARTED")
        self.assertEqual(body["paths"]["data_dir"], str(self.root.resolve()))
        self.assertIn("chat", body["descriptors"])
        self.assertIn("embedding", body["descriptors"])
        self.assertIn("steps", body)
        self.assertFalse(body["running"])
        self.assertFalse(body["cancellable"])

    def test_start_setup_returns_202_and_updates_state(self) -> None:
        async def fast_complete(self: SetupManager) -> None:
            self._state["state"] = "COMPLETED"
            self._state["completed_at"] = "2026-01-01T00:00:00+00:00"
            self._publish(persist=True)

        with patch.object(SetupManager, "_run_setup", fast_complete):
            response = self.client.post("/api/desktop/setup/start")
        self.assertEqual(response.status_code, 202, response.text)
        body = response.json()
        self.assertEqual(body["state"], "COMPLETED")
        persisted = json.loads(
            (self.root / "setup" / "installation-state.json").read_text()
        )
        self.assertEqual(persisted["state"], "COMPLETED")

    def test_start_setup_conflict_returns_409(self) -> None:
        with patch.object(
            self.manager,
            "start",
            new=AsyncMock(side_effect=SetupConflict("Setup is already running.")),
        ):
            response = self.client.post("/api/desktop/setup/start")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "Setup is already running.")

    def test_cancel_setup_requires_cancellable_running_state(self) -> None:
        response = self.client.post("/api/desktop/setup/cancel")
        self.assertEqual(response.status_code, 409)

        self.manager._running = True
        self.manager._state["state"] = "DOWNLOADING_CHAT_MODEL"
        response = self.client.post("/api/desktop/setup/cancel")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(self.manager._cancel_event.is_set())
        self.assertIn("Cancelling", response.json()["progress"]["message"])
        self.manager._running = False

    def test_setup_events_streams_initial_snapshot_sse(self) -> None:
        async def first_frame():
            response = await desktop_routes.setup_events()
            iterator = response.body_iterator
            frame = await asyncio.wait_for(iterator.__anext__(), timeout=2)
            await iterator.aclose()
            return frame

        frame = asyncio.run(first_frame())
        self.assertTrue(frame.startswith("data: "))
        payload = json.loads(frame[len("data: ") :].strip())
        self.assertEqual(payload["state"], "NOT_STARTED")
        self.assertEqual(payload["paths"]["data_dir"], str(self.root.resolve()))
        # Unsubscribed when the stream closes.
        self.assertEqual(self.manager._subscribers, set())

    def test_diagnostics_includes_log_tails_and_setup_report(self) -> None:
        log_dir = self.root / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "llama-chat.log").write_text("boot\nready on 8081\n")
        response = self.client.get("/api/desktop/diagnostics")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["data_dir"], str(self.root.resolve()))
        self.assertEqual(body["setup"]["state"], "NOT_STARTED")
        self.assertEqual(body["platform"]["platform_key"], "linux-x64")
        self.assertEqual(len(body["logs"]), 1)
        self.assertEqual(body["logs"][0]["name"], "llama-chat.log")
        self.assertIn("ready on 8081", body["logs"][0]["tail"])
        self.assertIn("settings", body)
        self.assertIn("runtime", body)
        self.assertIn("paths", body)

    def test_shutdown_requests_graceful_stop(self) -> None:
        with patch.object(desktop_control, "request_shutdown") as request_shutdown:
            response = self.client.post("/api/desktop/shutdown")
            deadline = time.time() + 1.0
            while not request_shutdown.called and time.time() < deadline:
                time.sleep(0.02)
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["shutting_down"])
        self.assertIn("T", body["at"])
        request_shutdown.assert_called_once()

    def test_cors_allows_tauri_webview_origins(self) -> None:
        for origin in ("tauri://localhost", "http://tauri.localhost"):
            response = self.client.options(
                "/api/desktop/setup",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "GET",
                },
            )
            self.assertEqual(
                response.headers.get("access-control-allow-origin"), origin
            )


if __name__ == "__main__":
    unittest.main()
