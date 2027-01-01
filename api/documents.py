"""RagDocument ingestion service.

Lifecycle of one upload::

    create_document()  ->  row + file on disk, status PROCESSING
    ingest_document()  ->  extract -> clean -> chunk -> embed -> store
                           status INDEXED (or ERROR with a readable message)

``ingest_document`` is designed to run as a background task, so it never
raises: every failure ends up in ``RagDocument.error``.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import embeddings
import rag_config
from chunking import chunk_pages
from embeddings import EmbeddingError
from extraction import ExtractionError, extract_pages
from models import get_db
from rag_models import RagChunk, RagDocument
from vector_store import get_store

logger = logging.getLogger("offline_llm.documents")

PROCESSING = "PROCESSING"
INDEXED = "INDEXED"
ERROR = "ERROR"

_POSIX = os.name == "posix"

# In-memory stage for documents that are being indexed right now. This is not
# persisted: after a restart recover_interrupted() marks them ERROR, so there is
# never an old progress entry to confuse the UI.
_activity: dict[str, dict[str, Any]] = {}


def _set_activity(
    document_id: str,
    stage: str,
    current: int | None = None,
    total: int | None = None,
) -> None:
    _activity[document_id] = {"stage": stage, "current": current, "total": total}


def _clear_activity(document_id: str) -> None:
    _activity.pop(document_id, None)


class DocumentError(Exception):
    """Base class for expected document failures."""


class InvalidDocument(DocumentError):
    """Unsupported type, empty file, or unusable name."""


class DocumentTooLarge(DocumentError):
    """Upload exceeds MAX_UPLOAD_BYTES."""


class DuplicateDocument(DocumentError):
    """The same content is already in the knowledge base."""


class DocumentNotFound(DocumentError):
    """No document with that id."""


# --------------------------------------------------------------------- helpers


def display_name(filename: str | None) -> str:
    """Reduce a client-supplied filename to a safe, short display name."""
    name = Path((filename or "").replace("\\", "/")).name
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    if not name or name in {".", ".."}:
        raise InvalidDocument("The uploaded file has no usable name.")
    return name[:200]


def _path_for(document: RagDocument) -> Path:
    return rag_config.DOCUMENTS_DIR / document.stored_name


def get_document(db: Session, document_id: str) -> RagDocument:
    document = db.query(RagDocument).filter(RagDocument.id == document_id).first()
    if document is None:
        raise DocumentNotFound("RagDocument not found.")
    return document


def serialize_document(document: RagDocument) -> dict:
    current = embeddings.model_name()
    return {
        "id": document.id,
        "name": document.name,
        "type": document.ext.lstrip(".").upper(),
        "size": int(document.size or 0),
        "status": document.status,
        "error": document.error,
        "pages": document.pages,
        "chunks": int(document.chunk_count or 0),
        "embedding": document.embedding_model,
        # Indexed with a different embedding model than the one configured now:
        # its vectors are not comparable and it needs a re-index.
        "stale": bool(
            document.status == INDEXED and document.embedding_model != current
        ),
        "enabled": bool(document.enabled),
        # Current stage while PROCESSING (extracting / chunking / embedding /
        # storing); null when the document is not being indexed.
        "progress": (
            _activity.get(document.id)
            if document.status == PROCESSING
            else None
        ),
        "created_at": document.created_at.isoformat() if document.created_at else None,
        "updated_at": document.updated_at.isoformat() if document.updated_at else None,
    }


def _restrict_file(path: Path) -> None:
    """Keep stored originals readable only by their owner on POSIX."""
    if not _POSIX:
        return
    try:
        path.chmod(0o600)
    except OSError:
        pass


def stats(db: Session) -> dict[str, Any]:
    """Aggregate real document/index counts for the system status page."""
    current = embeddings.model_name()
    documents = db.query(RagDocument).all()
    return {
        "total": len(documents),
        "indexed": sum(1 for d in documents if d.status == INDEXED),
        "processing": sum(1 for d in documents if d.status == PROCESSING),
        "errors": sum(1 for d in documents if d.status == ERROR),
        "stale": sum(
            1
            for d in documents
            if d.status == INDEXED and d.embedding_model != current
        ),
        "enabled": sum(1 for d in documents if d.enabled),
        "chunks": sum(int(d.chunk_count or 0) for d in documents),
        "bytes": sum(int(d.size or 0) for d in documents),
        "embedding_model": current,
    }


# ---------------------------------------------------------------------- create


def create_document(db: Session, filename: str | None, data: bytes) -> RagDocument:
    """Validate and store an upload; the caller schedules :func:`ingest_document`."""
    name = display_name(filename)
    ext = Path(name).suffix.lower()

    if ext not in rag_config.ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(rag_config.ALLOWED_EXTENSIONS))
        raise InvalidDocument(f"Unsupported file type {ext or '(none)'}. Allowed: {allowed}.")
    if not data:
        raise InvalidDocument("The uploaded file is empty.")
    if len(data) > rag_config.MAX_UPLOAD_BYTES:
        limit_mb = rag_config.MAX_UPLOAD_BYTES // (1024 * 1024)
        raise DocumentTooLarge(f"File is larger than the {limit_mb} MB upload limit.")

    digest = hashlib.sha256(data).hexdigest()
    existing = db.query(RagDocument).filter(RagDocument.sha256 == digest).first()
    if existing is not None:
        raise DuplicateDocument(f"This file is already in the knowledge base as '{existing.name}'.")

    document_id = str(uuid.uuid4())
    stored_name = f"{document_id}{ext}"
    rag_config.ensure_private_dir(rag_config.DOCUMENTS_DIR)
    stored_path = rag_config.DOCUMENTS_DIR / stored_name
    stored_path.write_bytes(data)
    _restrict_file(stored_path)

    document = RagDocument(
        id=document_id,
        name=name,
        stored_name=stored_name,
        ext=ext,
        size=len(data),
        sha256=digest,
        status=PROCESSING,
    )
    try:
        db.add(document)
        db.commit()
    except Exception:
        db.rollback()
        (rag_config.DOCUMENTS_DIR / stored_name).unlink(missing_ok=True)
        raise
    _set_activity(document_id, "queued")
    db.refresh(document)
    return document


# ---------------------------------------------------------------------- ingest


def _set_status(document_id: str, status: str, error: str | None = None, **fields) -> None:
    db = get_db()
    try:
        document = db.query(RagDocument).filter(RagDocument.id == document_id).first()
        if document is None:
            return
        document.status = status
        document.error = error
        for key, value in fields.items():
            setattr(document, key, value)
        db.commit()
    finally:
        db.close()


def _wipe_index(db: Session, document_id: str) -> None:
    """Remove a document's chunks and vectors (the document row stays)."""
    get_store().delete_document(document_id)
    db.query(RagChunk).filter(RagChunk.document_id == document_id).delete(
        synchronize_session=False
    )
    db.commit()


async def ingest_document(document_id: str) -> None:
    """Extract, chunk, embed and store one document. Never raises."""
    _set_activity(document_id, "extracting")
    try:
        db = get_db()
        try:
            document = db.query(RagDocument).filter(RagDocument.id == document_id).first()
            if document is None:
                return
            path, ext = _path_for(document), document.ext
        finally:
            db.close()

        pages = await asyncio.to_thread(extract_pages, path, ext)
        _set_activity(document_id, "chunking", 0, len(pages))
        chunks = chunk_pages(pages)
        if not chunks:
            raise ExtractionError("The document produced no text chunks.")
        _set_activity(document_id, "embedding", 0, len(chunks))

        vectors = await embeddings.embed([chunk.text for chunk in chunks])
        if len(vectors) != len(chunks):
            raise EmbeddingError("Embedding count does not match chunk count.")
        _set_activity(document_id, "storing", len(chunks), len(chunks))

        db = get_db()
        try:
            document = db.query(RagDocument).filter(RagDocument.id == document_id).first()
            if document is None:  # deleted while we were embedding
                return

            _wipe_index(db, document_id)  # re-index replaces the old chunks

            chunk_ids = [str(uuid.uuid4()) for _ in chunks]
            db.add_all(
                RagChunk(
                    id=chunk_id,
                    document_id=document_id,
                    idx=chunk.index,
                    page=chunk.page,
                    text=chunk.text,
                )
                for chunk_id, chunk in zip(chunk_ids, chunks)
            )
            db.commit()

            try:
                get_store().add(document_id, chunk_ids, vectors)
            except Exception:
                _wipe_index(db, document_id)
                raise

            document.status = INDEXED
            document.error = None
            document.chunk_count = len(chunks)
            document.pages = pages[-1][0] if ext == ".pdf" else None
            document.embedding_model = embeddings.model_name()
            db.commit()
        finally:
            db.close()

        logger.info("Indexed document %s (%d chunks)", document_id, len(chunks))

    except (ExtractionError, EmbeddingError) as exc:
        logger.warning("Indexing %s failed: %s", document_id, exc)
        _set_status(document_id, ERROR, str(exc))
    except Exception:  # noqa: BLE001 - background task must not leak exceptions
        logger.exception("Unexpected error while indexing %s", document_id)
        _set_status(document_id, ERROR, "Unexpected error while indexing this document.")
    finally:
        _clear_activity(document_id)


def start_reindex(db: Session, document_id: str) -> RagDocument:
    """Mark a document as PROCESSING again; the caller schedules ingestion."""
    document = get_document(db, document_id)
    if not _path_for(document).exists():
        raise InvalidDocument("The original file is missing from disk; upload it again.")
    document.status = PROCESSING
    document.error = None
    default_progress = {"stage": "queued", "current": None, "total": None}
    _activity[document.id] = default_progress
    db.commit()
    db.refresh(document)
    return document


def stale_documents(db: Session) -> list[RagDocument]:
    """Indexed documents whose vectors came from another embedding model."""
    current = embeddings.model_name()
    return [
        document
        for document in db.query(RagDocument)
        .filter(RagDocument.status == INDEXED)
        .order_by(RagDocument.created_at.asc())
        .all()
        if document.embedding_model != current
    ]


def start_stale_reindex(db: Session) -> tuple[list[RagDocument], list[str]]:
    """Mark every stale document PROCESSING; return ``(started, skipped_ids)``.

    Documents whose stored original disappeared are marked ERROR instead of
    failing the whole batch, so the rest of the knowledge base can recover.
    """
    started: list[RagDocument] = []
    skipped: list[str] = []
    for document in stale_documents(db):
        if not _path_for(document).exists():
            document.status = ERROR
            document.error = (
                "The original file is missing from disk; upload it again."
            )
            skipped.append(document.id)
            continue
        document.status = PROCESSING
        document.error = None
        _activity[document.id] = {"stage": "queued", "current": None, "total": None}
        started.append(document)

    if started or skipped:
        db.commit()
    for document in started:
        db.refresh(document)
    return started, skipped


# ---------------------------------------------------------------- housekeeping


def set_enabled(db: Session, document_id: str, enabled: bool) -> RagDocument:
    document = get_document(db, document_id)
    document.enabled = enabled
    db.commit()
    db.refresh(document)
    return document


def list_chunks(db: Session, document_id: str, limit: int = 20) -> list[dict]:
    get_document(db, document_id)
    rows = (
        db.query(RagChunk)
        .filter(RagChunk.document_id == document_id)
        .order_by(RagChunk.idx.asc())
        .limit(limit)
        .all()
    )
    return [{"index": r.idx, "page": r.page, "text": r.text} for r in rows]


def delete_document(db: Session, document_id: str) -> None:
    document = get_document(db, document_id)
    path = _path_for(document)
    get_store().delete_document(document_id)
    db.delete(document)  # cascades to document_chunks
    db.commit()
    path.unlink(missing_ok=True)
    _clear_activity(document_id)


def clear_documents(db: Session) -> int:
    documents = db.query(RagDocument).all()
    paths = [_path_for(document) for document in documents]
    document_ids = [document.id for document in documents]
    count = len(documents)

    get_store().clear()
    db.query(RagChunk).delete(synchronize_session=False)
    db.query(RagDocument).delete(synchronize_session=False)
    db.commit()

    for path in paths:
        path.unlink(missing_ok=True)
    for document_id in document_ids:
        _clear_activity(document_id)
    return count


_prepared = False


def prepare() -> None:
    """One-time setup, run lazily on first use.

    The application has no startup hook for this feature, so the first request
    creates the storage directory and flags documents that a crash or restart
    left in PROCESSING. It always runs before any ingestion can start.
    """
    global _prepared
    if _prepared:
        return
    rag_config.ensure_storage_directories()
    try:
        interrupted = recover_interrupted()
    except SQLAlchemyError:
        logger.exception("Could not check for interrupted documents")
        return
    if interrupted:
        logger.warning("Marked %d interrupted document(s) for re-index", interrupted)
    _prepared = True


def recover_interrupted() -> int:
    """Flag documents left PROCESSING by a crash or restart so they can be re-indexed."""
    db = get_db()
    try:
        stuck = db.query(RagDocument).filter(RagDocument.status == PROCESSING).all()
        for document in stuck:
            document.status = ERROR
            document.error = "Indexing was interrupted. Use re-index to try again."
        db.commit()
        return len(stuck)
    finally:
        db.close()
