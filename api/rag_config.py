"""Settings for the document / RAG feature.

Kept in its own module so the feature adds nothing to ``config.py``. Every value
can be overridden with an environment variable (``api/.env`` is already loaded
by ``config``). Other modules read these through the module
(``rag_config.CHUNK_SIZE``), never ``from rag_config import ...``, so tests can
patch them.
"""

from __future__ import annotations

import os
from pathlib import Path

import config  # noqa: F401  (loads api/.env before we read the environment)

_POSIX = os.name == "posix"
BASE_DIR = config.BASE_DIR


def _text(name: str, default: str = "") -> str:
    return os.getenv(name, default)


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


def _optional_int(name: str) -> int | None:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


def _float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc


def _path(name: str, default: Path) -> Path:
    raw = os.getenv(name)
    return (Path(raw).expanduser() if raw else default).resolve()


# --- Storage -----------------------------------------------------------------

# Uploaded originals (kept so documents can be re-indexed) and the Chroma data.
_DEFAULT_DOCUMENTS_DIR = (
    config.DESKTOP_LAYOUT["documents"]
    if getattr(config, "DESKTOP_MODE", False)
    else BASE_DIR / "documents"
)
_DEFAULT_VECTOR_DB_DIR = (
    config.DESKTOP_LAYOUT["vectordb"]
    if getattr(config, "DESKTOP_MODE", False)
    else BASE_DIR / "vectordb"
)
DOCUMENTS_DIR = _path("DOCUMENTS_DIR", _DEFAULT_DOCUMENTS_DIR)
VECTOR_DB_DIR = _path("VECTOR_DB_DIR", _DEFAULT_VECTOR_DB_DIR)

ALLOWED_EXTENSIONS = {".txt", ".md", ".pdf", ".docx"}
MAX_UPLOAD_BYTES = _int("MAX_UPLOAD_MB", 25) * 1024 * 1024

# --- Embedding model (second managed llama-server) ---------------------------

# GGUF embedding model inside MODELS_DIR, e.g. nomic-embed-text-v1.5.Q8_0.gguf.
EMBEDDING_MODEL_FILE = _text("EMBEDDING_MODEL_FILE").strip()
# Or an embedding server you run yourself (then the file above is not needed).
EMBEDDING_BASE_URL = _text("EMBEDDING_BASE_URL").strip().rstrip("/")

# Context window and physical batch size of the embedding server. Every chunk
# must fit in this many tokens or llama-server rejects it.
EMBEDDING_CONTEXT = _int("EMBEDDING_CONTEXT", 512)
EMBEDDING_POOLING = _text("EMBEDDING_POOLING", "mean").strip().lower()
EMBEDDING_BATCH_SIZE = _int("EMBEDDING_BATCH_SIZE", 16)

# Resource handling. Unset values fall back to the chat model's settings
# (MODEL_GPU_LAYERS / MODEL_THREADS) so one machine-wide choice still applies.
EMBEDDING_GPU_LAYERS = _optional_int("EMBEDDING_GPU_LAYERS")
EMBEDDING_THREADS = _optional_int("EMBEDDING_THREADS")

# The embedding server gets its own port range so it never races the chat
# server (MODEL_PORT_START..MODEL_PORT_END) for a port.
EMBEDDING_PORT_START = _int("EMBEDDING_PORT_START", 8200)
EMBEDDING_PORT_END = _int("EMBEDDING_PORT_END", 8299)

# Task prefixes some models need (nomic: "search_document: " / "search_query: ").
EMBEDDING_DOC_PREFIX = _text("EMBEDDING_DOC_PREFIX")
EMBEDDING_QUERY_PREFIX = _text("EMBEDDING_QUERY_PREFIX")

if EMBEDDING_POOLING not in {"none", "mean", "cls", "last", "rank"}:
    raise ValueError("EMBEDDING_POOLING must be one of: none, mean, cls, last, rank")
if EMBEDDING_CONTEXT < 32:
    raise ValueError("EMBEDDING_CONTEXT must be at least 32")
if EMBEDDING_BATCH_SIZE < 1:
    raise ValueError("EMBEDDING_BATCH_SIZE must be at least 1")

# --- Chunking and retrieval --------------------------------------------------

# Chunk size and overlap are in characters (about 4 characters per token).
# 700 characters (~175 tokens) fits comfortably inside the 512-token embedding
# window while keeping each retrieved excerpt specific; 100 characters (~14%)
# overlap preserves sentences that cross a boundary.
CHUNK_SIZE = _int("CHUNK_SIZE", 700)
CHUNK_OVERLAP = _int("CHUNK_OVERLAP", 100)
if CHUNK_OVERLAP >= CHUNK_SIZE:
    raise ValueError("CHUNK_OVERLAP must be smaller than CHUNK_SIZE")

# Five excerpts use at most ~3,500 characters, leaving room for source labels
# and the system instructions inside RAG_MAX_CONTEXT_CHARS. 0.3 filters weak
# bag-of-words coincidences while keeping paraphrased matches.
RAG_TOP_K = _int("RAG_TOP_K", 5)
RAG_MIN_SCORE = _float("RAG_MIN_SCORE", 0.3)  # cosine similarity floor
RAG_MAX_CONTEXT_CHARS = _int("RAG_MAX_CONTEXT_CHARS", 4000)

# "sqlite" (numpy cosine search over SQLite rows) or "chroma".
VECTOR_BACKEND = _text("VECTOR_BACKEND", "sqlite").strip().lower()
if VECTOR_BACKEND not in {"sqlite", "chroma"}:
    raise ValueError("VECTOR_BACKEND must be one of: sqlite, chroma")


def ensure_private_dir(path: Path) -> Path:
    """Create ``path`` with owner-only permissions and keep it out of git.

    A ``.gitignore`` containing ``*`` is written inside the directory, so
    uploaded documents and vectors are never committed by accident and the
    project's own ``.gitignore`` does not need to change. On POSIX the directory
    is tightened to 0700 and the marker file to 0600, so other local users
    cannot read indexed documents or their embeddings.
    """
    path.mkdir(parents=True, exist_ok=True)
    if _POSIX:
        try:
            path.chmod(0o700)
        except OSError:
            pass
    marker = path / ".gitignore"
    if not marker.exists():
        marker.write_text("*\n")
    if _POSIX:
        try:
            marker.chmod(0o600)
        except OSError:
            pass
    return path


def ensure_storage_directories() -> None:
    """Create the document and vector storage directories at startup."""
    ensure_private_dir(DOCUMENTS_DIR)
    ensure_private_dir(VECTOR_DB_DIR)


def chunk_budget_warnings() -> list[str]:
    """Explain settings that would make chunks too large for the embedder."""
    warnings: list[str] = []
    # ~3 characters per token is a conservative estimate for mixed text.
    if CHUNK_SIZE > EMBEDDING_CONTEXT * 3:
        warnings.append(
            f"CHUNK_SIZE={CHUNK_SIZE} characters may exceed EMBEDDING_CONTEXT="
            f"{EMBEDDING_CONTEXT} tokens. Lower CHUNK_SIZE or raise EMBEDDING_CONTEXT."
        )
    return warnings
