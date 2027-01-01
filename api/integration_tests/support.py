"""Bootstrap shared by the manual integration scripts.

Import this module *before* any application module. It points the database,
model storage, and RAG storage at a temporary directory so running the scripts
can never mutate ``api/database.sqlite`` or real uploaded documents.
"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1]
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

TMP_DIR = tempfile.mkdtemp(prefix="offline-llm-integration-")

os.environ["DATABASE_URL"] = f"sqlite:///{TMP_DIR}/integration.sqlite"
os.environ["MODELS_DIR"] = f"{TMP_DIR}/models"
os.environ["MODEL_LOG_DIR"] = f"{TMP_DIR}/logs"
os.environ["DOCUMENTS_DIR"] = f"{TMP_DIR}/documents"
os.environ["VECTOR_DB_DIR"] = f"{TMP_DIR}/vectordb"

atexit.register(shutil.rmtree, TMP_DIR, ignore_errors=True)

# Integration scripts exercise an externally running llama-server (or a
# managed one whose URL is passed explicitly via LLAMA_BASE_URL).
LLAMA_BASE_URL = (
    os.getenv("LLAMA_BASE_URL", "http://127.0.0.1:8080").rstrip("/")
)
API_BASE_URL = os.getenv("API_URL", "http://127.0.0.1:8000").rstrip("/")


def llama_server_available(base_url: str | None = None) -> bool:
    import httpx

    url = (base_url or LLAMA_BASE_URL).rstrip("/")
    try:
        response = httpx.get(f"{url}/health", timeout=1.5)
    except httpx.HTTPError:
        return False
    return response.status_code == 200


def require_llama_server(base_url: str | None = None) -> bool:
    """Return True when a llama-server is reachable, otherwise skip cleanly."""
    url = (base_url or LLAMA_BASE_URL).rstrip("/")
    if llama_server_available(url):
        return True
    print(f"SKIP: llama-server is not available at {url}")
    return False
