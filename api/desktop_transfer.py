"""Resumable, checksum-verified file transfers for desktop setup.

Downloads are written to ``<name>.part`` and kept across cancellations and
network failures so the next attempt can continue with HTTP Range requests.
A file only moves to its final name after its byte size and SHA-256 match the
pinned descriptor. Partial or corrupted files are never treated as valid.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

import httpx

PROGRESS_INTERVAL_SECONDS = 0.2
MIN_FREE_BUFFER_BYTES = 64 * 1024 * 1024


class TransferError(Exception):
    """A transfer failed. The partial file is kept for resume."""

    code = "download_failed"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


class TransferCancelled(TransferError):
    code = "cancelled"


class InsufficientDiskSpace(TransferError):
    code = "insufficient_disk"


class ChecksumMismatch(TransferError):
    code = "checksum_mismatch"


class SizeMismatch(TransferError):
    code = "size_mismatch"


@dataclass
class TransferProgress:
    downloaded: int
    total: int | None
    percent: float | None
    bytes_per_second: float | None
    eta_seconds: float | None
    status: str = "downloading"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


ProgressCallback = Callable[[TransferProgress], None]
CancelCallback = Callable[[], bool]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def verify_file(path: Path, *, expected_size: int, expected_sha256: str) -> bool:
    """Return True only when an existing file matches both pinned values."""
    try:
        if not path.is_file() or path.stat().st_size != expected_size:
            return False
        return sha256_file(path).lower() == expected_sha256.lower()
    except OSError:
        return False


def _free_bytes(path: Path) -> int | None:
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        return int(shutil.disk_usage(probe).free)
    except OSError:
        return None


def _quarantine_part(part: Path) -> None:
    try:
        part.unlink(missing_ok=True)
    except OSError:
        pass


def _remaining_headers(response: httpx.Response) -> tuple[int | None, int | None]:
    """Parse Content-Range: bytes start-end/total."""
    raw = response.headers.get("content-range")
    if not raw or "/" not in raw:
        return None, None
    try:
        unit, span = raw.split(" ", 1)
        if unit.lower() != "bytes":
            return None, None
        _, total_raw = span.split("/", 1)
        total = None if total_raw == "*" else int(total_raw)
        return None, total
    except (ValueError, AttributeError):
        return None, None


async def download_resumable(
    url: str,
    destination: Path,
    *,
    expected_size: int,
    expected_sha256: str,
    on_progress: ProgressCallback | None = None,
    is_cancelled: CancelCallback | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = 60.0,
    chunk_size: int = 1024 * 1024,
) -> TransferProgress:
    """Download ``url`` to ``destination``, resuming an existing ``.part``.

    The partial file is preserved on cancellation and network/server failures.
    A checksum or size mismatch removes the corrupt partial so the next attempt
    starts clean. The destination is replaced atomically only after validation.
    """
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    part = destination.with_name(destination.name + ".part")

    if destination.exists():
        if verify_file(
            destination,
            expected_size=expected_size,
            expected_sha256=expected_sha256,
        ) and on_progress:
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
        if verify_file(
            destination,
            expected_size=expected_size,
            expected_sha256=expected_sha256,
        ):
            return TransferProgress(
                downloaded=expected_size,
                total=expected_size,
                percent=100.0,
                bytes_per_second=None,
                eta_seconds=0.0,
                status="completed",
            )
        # An invalid destination is the caller's cue to replace it; move it
        # aside only when no valid partial can be resumed.
        try:
            corrupt = destination.with_name(
                destination.name + f".invalid-{int(time.time())}"
            )
            destination.replace(corrupt)
        except OSError:
            try:
                destination.unlink()
            except OSError as exc:
                raise TransferError(
                    f"Could not remove invalid existing file {destination.name}: {exc}"
                ) from exc

    offset = part.stat().st_size if part.exists() else 0
    if offset > expected_size:
        _quarantine_part(part)
        offset = 0

    free = _free_bytes(destination.parent)
    required = max(0, expected_size - offset) + MIN_FREE_BUFFER_BYTES
    if free is not None and free < required:
        raise InsufficientDiskSpace(
            f"Not enough free disk space: {free} bytes available, "
            f"{required} bytes required."
        )

    # Fold an existing partial into the digest before appending new bytes.
    digest = hashlib.sha256()
    if offset:
        with part.open("rb") as handle:
            remaining = offset
            while remaining > 0:
                block = handle.read(min(1024 * 1024, remaining))
                if not block:
                    break
                digest.update(block)
                remaining -= len(block)

    started = time.monotonic()
    last_emit = 0.0
    downloaded = offset
    total: int | None = expected_size

    def emit(status: str = "downloading", *, force: bool = False) -> None:
        nonlocal last_emit
        now = time.monotonic()
        if not force and now - last_emit < PROGRESS_INTERVAL_SECONDS:
            return
        last_emit = now
        elapsed = max(now - started, 0.001)
        speed = (downloaded - offset) / elapsed if downloaded >= offset else None
        if speed is not None and speed <= 0:
            speed = None
        eta = None
        percent = None
        if total:
            percent = round(min(100.0, downloaded * 100.0 / total), 2)
            if speed:
                eta = max(0.0, (total - downloaded) / speed)
        if on_progress:
            on_progress(
                TransferProgress(
                    downloaded=downloaded,
                    total=total,
                    percent=percent,
                    bytes_per_second=round(speed, 1) if speed else None,
                    eta_seconds=round(eta, 1) if eta is not None else None,
                    status=status,
                )
            )

    def check_cancel() -> None:
        if is_cancelled and is_cancelled():
            raise TransferCancelled(
                "Setup was cancelled. Partial downloads were kept so you can resume."
            )

    headers: dict[str, str] = {"Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"

    check_cancel()
    emit(force=True)

    if offset == expected_size:
        # The partial is complete but not yet verified/finalized.
        pass
    else:
        client_timeout = httpx.Timeout(
            connect=30.0, read=timeout, write=30.0, pool=30.0
        )
        try:
            async with httpx.AsyncClient(
                timeout=client_timeout,
                follow_redirects=True,
                transport=transport,
            ) as client:
                async with client.stream("GET", url, headers=headers) as response:
                    if response.status_code == 416 and offset:
                        # The server says our range is already satisfied. The
                        # size check below decides whether the partial is whole.
                        pass
                    elif response.status_code not in {200, 206}:
                        raise TransferError(
                            f"Download server returned HTTP {response.status_code}.",
                            code="http_error",
                        )
                    else:
                        resuming = response.status_code == 206 and offset > 0
                        if response.status_code == 206:
                            _, range_total = _remaining_headers(response)
                            if range_total is not None:
                                total = range_total
                        elif response.status_code == 200 and offset > 0:
                            # Server ignored Range: restart cleanly.
                            _quarantine_part(part)
                            offset = 0
                            downloaded = 0
                            digest = hashlib.sha256()
                            headers = {}

                        if total is None:
                            raw_length = response.headers.get("content-length")
                            try:
                                total = int(raw_length) if raw_length else None
                            except ValueError:
                                total = None
                        if total and total != expected_size:
                            raise SizeMismatch(
                                f"Server reported {total} bytes but the pinned "
                                f"model/runtime is {expected_size} bytes."
                            )

                        mode = "ab" if resuming else "wb"
                        with part.open(mode) as handle:
                            # Read decoded chunks as they arrive (no re-chunking
                            # buffer), then slice them so cancellation checks and
                            # progress stay responsive even on large responses.
                            async for chunk in response.aiter_bytes():
                                if not chunk:
                                    continue
                                view = memoryview(chunk)
                                for start in range(0, len(view), chunk_size):
                                    check_cancel()
                                    piece = view[start : start + chunk_size]
                                    if downloaded + len(piece) > expected_size:
                                        raise SizeMismatch(
                                            "Download exceeded the pinned file size."
                                        )
                                    handle.write(piece)
                                    digest.update(piece)
                                    downloaded += len(piece)
                                    emit()
                            handle.flush()
                            os.fsync(handle.fileno())
        except TransferError:
            raise
        except httpx.HTTPError as exc:
            raise TransferError(
                f"Network error while downloading: {exc or type(exc).__name__}. "
                "Check your connection and retry; the partial download is saved.",
                code="network_error",
            ) from exc
        except OSError as exc:
            raise TransferError(
                f"Could not write the download: {exc}", code="write_error"
            ) from exc

    check_cancel()
    actual_size = part.stat().st_size if part.exists() else 0
    if actual_size != expected_size:
        # A partial left by an interrupted server response is resumable, not
        # corrupt, so keep it unless it overshot the pinned size.
        if actual_size > expected_size:
            _quarantine_part(part)
        raise SizeMismatch(
            f"Downloaded {actual_size} of {expected_size} bytes. Retry to resume."
        )

    emit("verifying", force=True)
    try:
        actual_hash = await asyncio.to_thread(sha256_file, part)
    except OSError as exc:
        raise TransferError(
            f"Could not verify the downloaded file: {exc}", code="verify_error"
        ) from exc
    if actual_hash.lower() != expected_sha256.lower():
        _quarantine_part(part)
        raise ChecksumMismatch(
            "The downloaded file failed SHA-256 verification and was discarded. "
            "Retry to download it again."
        )

    try:
        os.replace(part, destination)
    except OSError as exc:
        raise TransferError(
            f"Could not finalize the downloaded file: {exc}", code="write_error"
        ) from exc

    final = TransferProgress(
        downloaded=expected_size,
        total=expected_size,
        percent=100.0,
        bytes_per_second=None,
        eta_seconds=0.0,
        status="completed",
    )
    if on_progress:
        on_progress(final)
    return final
