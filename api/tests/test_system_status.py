"""Tests for the real system status endpoint and runtime telemetry."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import rag_support  # noqa: F401  (sets up env before app imports)

from fastapi.testclient import TestClient  # noqa: E402

import config  # noqa: E402
import embeddings  # noqa: E402
import rag_config  # noqa: E402
import support  # noqa: E402
from app import app  # noqa: E402
from models import init_db  # noqa: E402
from rag_helpers import fake_embed  # noqa: E402
from rag_support import isolate_storage  # noqa: E402
from routes import system as system_routes  # noqa: E402

PLANTS = (
    "Photosynthesis is the process plants use to turn light into chemical energy. "
    "Chlorophyll in the chloroplasts absorbs sunlight and drives the reaction. "
) * 3


class SystemStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_db()
        cls.client = TestClient(app)

    def setUp(self) -> None:
        isolate_storage(self)
        patcher = patch.object(embeddings, "embed", fake_embed)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.assertEqual(self.client.delete("/api/documents").status_code, 200)

    def test_reports_real_sections_and_active_retrieval_settings(self) -> None:
        response = self.client.get("/api/system/status")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()

        for key in (
            "status",
            "service",
            "timestamp",
            "runtime",
            "embedding",
            "vector_store",
            "documents",
            "models",
            "process",
            "concurrency",
            "telemetry",
            "retrieval",
        ):
            self.assertIn(key, body)

        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["service"], "offline-llm-api")
        self.assertEqual(body["runtime"]["models_dir"], str(config.MODELS_DIR))
        self.assertIn("reachable", body["runtime"])
        self.assertIn("active_base_url", body["runtime"])

        self.assertIn("configured", body["embedding"])
        self.assertIn("warnings", body["embedding"])

        self.assertEqual(body["vector_store"]["backend"], rag_config.VECTOR_BACKEND)
        self.assertTrue(body["vector_store"]["ready"])
        self.assertIsInstance(body["vector_store"]["vectors"], int)

        self.assertEqual(body["documents"]["total"], 0)
        self.assertEqual(body["documents"]["stale"], 0)

        self.assertEqual(body["process"]["pid"], os.getpid())
        self.assertEqual(body["process"]["python"], __import__("platform").python_version())
        self.assertIsNotNone(body["process"]["cpu_count"])

        self.assertEqual(body["concurrency"]["mode"], "reject_409")
        self.assertFalse(body["concurrency"]["generation_busy"])

        self.assertGreaterEqual(body["telemetry"]["uptime_seconds"], 0)
        self.assertGreaterEqual(body["telemetry"]["requests_total"], 1)
        self.assertIn("avg_latency_ms", body["telemetry"])

        retrieval = body["retrieval"]
        self.assertEqual(retrieval["top_k"], rag_config.RAG_TOP_K)
        self.assertEqual(retrieval["min_score"], rag_config.RAG_MIN_SCORE)
        self.assertEqual(retrieval["chunk_size"], rag_config.CHUNK_SIZE)
        self.assertEqual(retrieval["chunk_overlap"], rag_config.CHUNK_OVERLAP)
        self.assertEqual(retrieval["max_context_chars"], rag_config.RAG_MAX_CONTEXT_CHARS)

    def test_reflects_indexed_stale_documents_and_model_files(self) -> None:
        with patch.object(embeddings, "model_name", return_value="model-a"):
            upload = self.client.post(
                "/api/documents",
                files={"file": ("plants.txt", PLANTS.encode())},
            )
            self.assertEqual(upload.status_code, 202, upload.text)

        with patch.object(embeddings, "model_name", return_value="model-b"):
            body = self.client.get("/api/system/status").json()

        self.assertEqual(body["documents"]["total"], 1)
        self.assertEqual(body["documents"]["indexed"], 1)
        self.assertEqual(body["documents"]["stale"], 1)
        self.assertEqual(body["documents"]["errors"], 0)
        self.assertEqual(body["documents"]["enabled"], 1)
        self.assertGreaterEqual(body["documents"]["chunks"], 1)
        self.assertEqual(body["documents"]["bytes"], len(PLANTS.encode()))
        self.assertGreaterEqual(body["vector_store"]["vectors"], 1)

        with tempfile.TemporaryDirectory(dir=support.TMP_DIR) as directory:
            models_dir = Path(directory)
            (models_dir / "a.gguf").write_bytes(b"x" * 123)
            (models_dir / "notes.txt").write_bytes(b"ignored")
            with patch.object(config, "MODELS_DIR", models_dir):
                models = self.client.get("/api/system/status").json()["models"]

        self.assertEqual(models["files"], 1)
        self.assertEqual(models["bytes"], 123)
        self.assertEqual(models["models_dir"], str(models_dir))
        self.assertIsNotNone(models["disk_total_bytes"])
        self.assertIsNotNone(models["disk_free_bytes"])

    def test_reports_unavailable_chroma_backend_without_crashing(self) -> None:
        status = {
            "backend": "chroma",
            "ready": False,
            "location": "/tmp/vectordb",
            "reason": "chromadb is not installed.",
            "vectors": None,
        }
        with patch.object(system_routes.vector_store, "backend_status", return_value=status):
            body = self.client.get("/api/system/status").json()
        self.assertFalse(body["vector_store"]["ready"])
        self.assertEqual(body["vector_store"]["backend"], "chroma")
        self.assertIn("chromadb", body["vector_store"]["reason"])


if __name__ == "__main__":
    unittest.main()
