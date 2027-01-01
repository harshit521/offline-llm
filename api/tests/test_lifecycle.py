"""Tests for FastAPI startup/shutdown lifecycle side effects."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import support  # noqa: F401  (sets up env before app imports)

from fastapi.testclient import TestClient  # noqa: E402

import documents  # noqa: E402
import rag_config  # noqa: E402
from app import app  # noqa: E402
from embedding_server import embedding_server  # noqa: E402


class LifespanTests(unittest.TestCase):
    def test_startup_creates_storage_and_shutdown_stops_embedding_server(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="lifecycle-test-", dir=support.TMP_DIR))
        docs_dir = root / "documents"
        vector_dir = root / "vectordb"
        shutdown = AsyncMock()

        with (
            patch.object(rag_config, "DOCUMENTS_DIR", docs_dir),
            patch.object(rag_config, "VECTOR_DB_DIR", vector_dir),
            patch.object(documents, "_prepared", False),
            patch.object(embedding_server, "shutdown", shutdown),
        ):
            with TestClient(app) as client:
                self.assertEqual(client.get("/health").status_code, 200)
                self.assertTrue(docs_dir.is_dir())
                self.assertTrue((docs_dir / ".gitignore").is_file())
                self.assertTrue(vector_dir.is_dir())
                self.assertTrue((vector_dir / ".gitignore").is_file())

        shutdown.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
