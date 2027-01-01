"""Tests for resumable, checksum-verified desktop downloads."""

from __future__ import annotations

import asyncio
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import support  # noqa: F401  (sets up env before app imports)

import httpx  # noqa: E402

from desktop_transfer import (  # noqa: E402
    ChecksumMismatch,
    InsufficientDiskSpace,
    SizeMismatch,
    TransferCancelled,
    TransferError,
    download_resumable,
    sha256_file,
    verify_file,
)


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


class _FailingStream(httpx.AsyncByteStream):
    """Emits one chunk then raises a transport error."""

    def __init__(self, first: bytes) -> None:
        self.first = first

    async def __aiter__(self):
        yield self.first
        raise httpx.ReadError("connection dropped")


class DownloadResumableTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="transfer-test-", dir=support.TMP_DIR))
        self.destination = self.root / "model.gguf"
        self.payload = (b"0123456789abcdef" * 4096)
        self.size = len(self.payload)
        self.sha = _digest(self.payload)

    def _run(self, coro):
        return asyncio.run(coro)

    def test_full_download_verifies_and_moves_into_place(self) -> None:
        seen_progress = []

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertNotIn("Range", request.headers)
            return httpx.Response(
                200,
                headers={"Content-Length": str(self.size)},
                content=self.payload,
            )

        result = self._run(
            download_resumable(
                "https://example.invalid/model.gguf",
                self.destination,
                expected_size=self.size,
                expected_sha256=self.sha,
                on_progress=seen_progress.append,
                transport=httpx.MockTransport(handler),
            )
        )

        self.assertEqual(result.status, "completed")
        self.assertEqual(result.downloaded, self.size)
        self.assertEqual(result.percent, 100.0)
        self.assertEqual(self.destination.read_bytes(), self.payload)
        self.assertFalse(self.destination.with_name(self.destination.name + ".part").exists())
        self.assertTrue(any(item.status == "verifying" for item in seen_progress))
        self.assertEqual(seen_progress[-1].status, "completed")

    def test_resumes_existing_partial_with_range_request(self) -> None:
        half = self.size // 2
        part = self.destination.with_name(self.destination.name + ".part")
        part.write_bytes(self.payload[:half])
        requests: list[httpx.Request] = []
        progress = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            self.assertEqual(request.headers.get("range"), f"bytes={half}-")
            remaining = self.payload[half:]
            return httpx.Response(
                206,
                headers={
                    "Content-Range": f"bytes {half}-{self.size - 1}/{self.size}",
                    "Content-Length": str(len(remaining)),
                },
                content=remaining,
            )

        result = self._run(
            download_resumable(
                "https://example.invalid/model.gguf",
                self.destination,
                expected_size=self.size,
                expected_sha256=self.sha,
                on_progress=progress.append,
                transport=httpx.MockTransport(handler),
            )
        )

        self.assertEqual(len(requests), 1)
        self.assertEqual(result.downloaded, self.size)
        self.assertEqual(self.destination.read_bytes(), self.payload)
        self.assertFalse(part.exists())
        # Progress accounts for the bytes already on disk.
        self.assertEqual(progress[0].downloaded, half)
        self.assertEqual(progress[0].percent, 50.0)

    def test_server_ignoring_range_restarts_cleanly(self) -> None:
        part = self.destination.with_name(self.destination.name + ".part")
        part.write_bytes(b"stale partial bytes")
        requests = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(
                200,
                headers={"Content-Length": str(self.size)},
                content=self.payload,
            )

        self._run(
            download_resumable(
                "https://example.invalid/model.gguf",
                self.destination,
                expected_size=self.size,
                expected_sha256=self.sha,
                transport=httpx.MockTransport(handler),
            )
        )

        self.assertEqual(len(requests), 1)
        self.assertIn("Range", requests[0].headers)
        self.assertEqual(self.destination.read_bytes(), self.payload)

    def test_complete_partial_is_verified_without_network_call(self) -> None:
        part = self.destination.with_name(self.destination.name + ".part")
        part.write_bytes(self.payload)
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(500)

        self._run(
            download_resumable(
                "https://example.invalid/model.gguf",
                self.destination,
                expected_size=self.size,
                expected_sha256=self.sha,
                transport=httpx.MockTransport(handler),
            )
        )

        self.assertEqual(calls, 0)
        self.assertEqual(self.destination.read_bytes(), self.payload)

    def test_checksum_mismatch_discards_partial(self) -> None:
        wrong = b"x" * self.size
        part = self.destination.with_name(self.destination.name + ".part")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"Content-Length": str(self.size)},
                content=wrong,
            )

        with self.assertRaises(ChecksumMismatch) as ctx:
            self._run(
                download_resumable(
                    "https://example.invalid/model.gguf",
                    self.destination,
                    expected_size=self.size,
                    expected_sha256=self.sha,
                    transport=httpx.MockTransport(handler),
                )
            )

        self.assertEqual(ctx.exception.code, "checksum_mismatch")
        self.assertFalse(self.destination.exists())
        self.assertFalse(part.exists())

    def test_server_declared_size_mismatch_is_rejected(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"Content-Length": str(self.size + 5), "Content-Range": f"bytes 0-{self.size + 4}/{self.size + 5}"},
                content=b"y" * (self.size + 5),
            )

        with self.assertRaises(SizeMismatch):
            self._run(
                download_resumable(
                    "https://example.invalid/model.gguf",
                    self.destination,
                    expected_size=self.size,
                    expected_sha256=self.sha,
                    transport=httpx.MockTransport(handler),
                )
            )
        self.assertFalse(self.destination.exists())

    def test_network_failure_keeps_partial_for_resume(self) -> None:
        part = self.destination.with_name(self.destination.name + ".part")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"Content-Length": str(self.size)},
                stream=_FailingStream(self.payload[:1024]),
            )

        with self.assertRaises(TransferError) as ctx:
            self._run(
                download_resumable(
                    "https://example.invalid/model.gguf",
                    self.destination,
                    expected_size=self.size,
                    expected_sha256=self.sha,
                    transport=httpx.MockTransport(handler),
                )
            )

        self.assertEqual(ctx.exception.code, "network_error")
        self.assertEqual(part.read_bytes(), self.payload[:1024])
        self.assertFalse(self.destination.exists())

    def test_cancellation_keeps_partial_bytes(self) -> None:
        part = self.destination.with_name(self.destination.name + ".part")
        checks = 0

        def is_cancelled() -> bool:
            nonlocal checks
            checks += 1
            return checks > 2

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"Content-Length": str(self.size)},
                content=self.payload,
            )

        with self.assertRaises(TransferCancelled):
            self._run(
                download_resumable(
                    "https://example.invalid/model.gguf",
                    self.destination,
                    expected_size=self.size,
                    expected_sha256=self.sha,
                    is_cancelled=is_cancelled,
                    transport=httpx.MockTransport(handler),
                    chunk_size=1024,
                )
            )

        self.assertTrue(part.exists())
        self.assertGreater(part.stat().st_size, 0)
        self.assertLess(part.stat().st_size, self.size)
        self.assertFalse(self.destination.exists())

    def test_existing_verified_destination_is_reused(self) -> None:
        self.destination.write_bytes(self.payload)
        called = False

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal called
            called = True
            return httpx.Response(500)

        result = self._run(
            download_resumable(
                "https://example.invalid/model.gguf",
                self.destination,
                expected_size=self.size,
                expected_sha256=self.sha,
                transport=httpx.MockTransport(handler),
            )
        )

        self.assertFalse(called)
        self.assertEqual(result.status, "completed")
        self.assertEqual(self.destination.read_bytes(), self.payload)

    def test_invalid_existing_destination_is_replaced(self) -> None:
        self.destination.write_bytes(b"corrupt")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"Content-Length": str(self.size)},
                content=self.payload,
            )

        self._run(
            download_resumable(
                "https://example.invalid/model.gguf",
                self.destination,
                expected_size=self.size,
                expected_sha256=self.sha,
                transport=httpx.MockTransport(handler),
            )
        )

        self.assertEqual(self.destination.read_bytes(), self.payload)
        quarantined = list(self.root.glob("model.gguf.invalid-*"))
        self.assertEqual(len(quarantined), 1)

    def test_disk_space_check_runs_before_network(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("network should not be used when disk is full")

        with patch("desktop_transfer._free_bytes", return_value=1024):
            with self.assertRaises(InsufficientDiskSpace):
                self._run(
                    download_resumable(
                        "https://example.invalid/model.gguf",
                        self.destination,
                        expected_size=self.size,
                        expected_sha256=self.sha,
                        transport=httpx.MockTransport(handler),
                    )
                )

    def test_verify_file_and_sha256_file_helpers(self) -> None:
        self.destination.write_bytes(self.payload)
        self.assertEqual(sha256_file(self.destination), self.sha)
        self.assertTrue(
            verify_file(
                self.destination,
                expected_size=self.size,
                expected_sha256=self.sha,
            )
        )
        self.assertFalse(
            verify_file(
                self.destination,
                expected_size=self.size + 1,
                expected_sha256=self.sha,
            )
        )
        self.assertFalse(
            verify_file(
                self.root / "missing.gguf",
                expected_size=self.size,
                expected_sha256=self.sha,
            )
        )


if __name__ == "__main__":
    unittest.main()
