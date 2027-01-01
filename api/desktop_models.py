"""Pinned model descriptors used by the first-run setup manager.

These are the exact models the project has always used. Revisions, byte sizes,
and SHA-256 digests are pinned so a downloaded file is never trusted merely
because the request completed. Updating a model means changing its descriptor
(and the user-visible version) deliberately, never silently during an app
update.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

CHAT_MODEL = {
    "id": "qwen3.5-0.8b-q8_0",
    "role": "chat",
    "display_name": "Qwen3.5 0.8B · Q8_0",
    "repo_id": "ggml-org/Qwen3.5-0.8B-GGUF",
    "filename": "Qwen3.5-0.8B-Q8_0.gguf",
    "subdir": "chat",
    "revision": "1c0b5292de5ccd62235595d1557c0d70d46c3d9d",
    "size": 833590240,
    "sha256": "49738991d8d1441056f9048043a518bf61ff8c83bb51eed9b621358f7797da30",
    "quant": "Q8_0",
    "context": 4096,
}

EMBEDDING_MODEL = {
    "id": "nomic-embed-text-v1.5-q8_0",
    "role": "embedding",
    "display_name": "Nomic Embed Text v1.5 · Q8_0",
    "repo_id": "nomic-ai/nomic-embed-text-v1.5-GGUF",
    "filename": "nomic-embed-text-v1.5.Q8_0.gguf",
    "subdir": "embeddings",
    "revision": "0188c9bf409793f810680a5a431e7b899c46104c",
    "size": 146146432,
    "sha256": "3e24342164b3d94991ba9692fdc0dd08e3fd7362e0aacc396a9a5c54a544c3b7",
    "quant": "Q8_0",
    "context": 512,
}

MODEL_DESCRIPTORS = (CHAT_MODEL, EMBEDDING_MODEL)


@dataclass(frozen=True)
class ModelDownloadResult:
    """Result of validating or downloading a pinned model."""

    descriptor_id: str
    path: str
    size: int
    sha256: str
    skipped: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def destination_for(descriptor: dict[str, Any], models_dir: Path) -> Path:
    """Return the canonical location for a descriptor under ``models_dir``."""
    return (models_dir / descriptor["subdir"] / descriptor["filename"]).resolve()


def public_descriptor(descriptor: dict[str, Any]) -> dict[str, Any]:
    """Descriptor safe for API responses (no local path)."""
    return {
        "id": descriptor["id"],
        "role": descriptor["role"],
        "display_name": descriptor["display_name"],
        "repo_id": descriptor["repo_id"],
        "filename": descriptor["filename"],
        "revision": descriptor["revision"],
        "size": descriptor["size"],
        "sha256": descriptor["sha256"],
        "quant": descriptor["quant"],
        "context": descriptor["context"],
    }
