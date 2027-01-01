"""Tests for the pinned llama.cpp runtime catalog, selection, and installation."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import stat
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import support  # noqa: F401  (sets up env before app imports)

import httpx  # noqa: E402

import desktop_models  # noqa: E402
import desktop_runtime  # noqa: E402


def _tar_bytes(entries: dict[str, bytes | tuple[str, str]]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, value in entries.items():
            if isinstance(value, tuple):
                kind, target = value
                info = tarfile.TarInfo(name)
                if kind == "symlink":
                    info.type = tarfile.SYMTYPE
                    info.linkname = target
                else:
                    info.type = tarfile.LNKTYPE
                    info.linkname = target
                archive.addfile(info)
            else:
                info = tarfile.TarInfo(name)
                info.size = len(value)
                info.mode = 0o755
                archive.addfile(info, io.BytesIO(value))
    return buffer.getvalue()


def _zip_bytes(entries: dict[str, bytes], *, symlink: tuple[str, str] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, value in entries.items():
            archive.writestr(name, value)
        if symlink is not None:
            name, target = symlink
            info = zipfile.ZipInfo(name)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, target)
    return buffer.getvalue()


class RuntimeCatalogTests(unittest.TestCase):
    def test_catalog_pins_official_release_and_checksums(self) -> None:
        catalog = desktop_runtime.load_catalog()
        self.assertEqual(catalog["release"], "b13885")
        self.assertEqual(
            catalog["base_url"],
            "https://github.com/ggml-org/llama.cpp/releases/download/b13885",
        )
        self.assertNotIn("darwin-x64", catalog["platforms"])
        for platform, entry in catalog["platforms"].items():
            self.assertIn("variants", entry)
            for variant, details in entry["variants"].items():
                self.assertIn("archives", details)
                for archive in details["archives"]:
                    self.assertGreater(archive["size"], 0)
                    self.assertEqual(len(archive["sha256"]), 64)
                    self.assertTrue(archive["name"])

    def test_pinned_model_descriptors_match_required_defaults(self) -> None:
        chat = desktop_models.CHAT_MODEL
        embedding = desktop_models.EMBEDDING_MODEL
        self.assertEqual(chat["repo_id"], "ggml-org/Qwen3.5-0.8B-GGUF")
        self.assertEqual(chat["filename"], "Qwen3.5-0.8B-Q8_0.gguf")
        self.assertEqual(chat["size"], 833590240)
        self.assertEqual(
            chat["sha256"],
            "49738991d8d1441056f9048043a518bf61ff8c83bb51eed9b621358f7797da30",
        )
        self.assertEqual(embedding["repo_id"], "nomic-ai/nomic-embed-text-v1.5-GGUF")
        self.assertEqual(
            embedding["filename"], "nomic-embed-text-v1.5.Q8_0.gguf"
        )
        self.assertEqual(embedding["size"], 146146432)
        self.assertEqual(
            embedding["sha256"],
            "3e24342164b3d94991ba9692fdc0dd08e3fd7362e0aacc396a9a5c54a544c3b7",
        )
        destination = desktop_models.destination_for(chat, Path("/tmp/models"))
        self.assertEqual(destination, Path("/tmp/models/chat/Qwen3.5-0.8B-Q8_0.gguf"))
        public = desktop_models.public_descriptor(chat)
        self.assertNotIn("path", public)
        self.assertEqual(public["id"], chat["id"])


class RuntimeSelectionTests(unittest.TestCase):
    def test_apple_silicon_selects_metal_and_intel_mac_is_unsupported(self) -> None:
        system = {"platform_key": "darwin-arm64", "acceleration": {"metal": True}}
        self.assertEqual(desktop_runtime.select_variant(system), "metal")
        with self.assertRaises(desktop_runtime.RuntimeUnsupported) as ctx:
            desktop_runtime.select_variant(
                {"platform_key": "darwin-x64", "acceleration": {"metal": False}}
            )
        self.assertIn("macOS Apple Silicon", str(ctx.exception))

    def test_windows_linux_defaults_and_explicit_overrides(self) -> None:
        cpu_system = {
            "platform_key": "win32-x64",
            "acceleration": {"metal": False, "vulkan": False, "cuda": False},
        }
        self.assertEqual(desktop_runtime.select_variant(cpu_system), "cpu")

        vulkan_system = {
            "platform_key": "win32-x64",
            "acceleration": {"metal": False, "vulkan": True, "cuda": False},
        }
        self.assertEqual(desktop_runtime.select_variant(vulkan_system), "vulkan")

        cuda_system = {
            "platform_key": "linux-x64",
            "acceleration": {"metal": False, "vulkan": False, "cuda": True},
        }
        self.assertEqual(desktop_runtime.select_variant(cuda_system), "cpu")
        with patch.dict(os.environ, {"OFFLINE_LLM_ENABLE_CUDA": "1"}):
            self.assertEqual(desktop_runtime.select_variant(cuda_system), "cuda")

        self.assertEqual(
            desktop_runtime.select_variant(cuda_system, requested="cuda"), "cuda"
        )
        with self.assertRaises(desktop_runtime.RuntimeUnsupported):
            desktop_runtime.select_variant(cuda_system, requested="metal")

    def test_descriptor_builds_official_urls_and_version_id(self) -> None:
        system = {"platform_key": "darwin-arm64", "acceleration": {"metal": True}}
        descriptor = desktop_runtime.runtime_descriptor(system)
        self.assertEqual(descriptor["release"], "b13885")
        self.assertEqual(descriptor["variant"], "metal")
        self.assertEqual(
            descriptor["version_id"], "b13885-darwin-arm64-metal"
        )
        self.assertTrue(
            descriptor["archives"][0]["url"].startswith(
                "https://github.com/ggml-org/llama.cpp/releases/download/b13885/"
            )
        )
        estimate = desktop_runtime.estimate_runtime_bytes(descriptor)
        self.assertEqual(
            estimate,
            int(descriptor["archives"][0]["size"] * 1.8)
            + desktop_runtime.RUNTIME_DOWNLOAD_BUFFER_BYTES,
        )


class RuntimeExtractionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(
            tempfile.mkdtemp(prefix="runtime-extract-", dir=support.TMP_DIR)
        )

    def _write(self, name: str, payload: bytes) -> Path:
        path = self.root / name
        path.write_bytes(payload)
        return path

    def test_rejects_tar_traversal_and_absolute_paths(self) -> None:
        traversal = self._write("traversal.tar.gz", _tar_bytes({"../evil": b"x"}))
        with self.assertRaises(desktop_runtime.RuntimeInstallError):
            desktop_runtime._extract_archive(traversal, self.root / "out1")
        self.assertFalse((self.root / "evil").exists())

        absolute = self._write("absolute.tar.gz", _tar_bytes({"/tmp/evil": b"x"}))
        with self.assertRaises(desktop_runtime.RuntimeInstallError):
            desktop_runtime._extract_archive(absolute, self.root / "out2")

    def test_rejects_escaping_symlinks_and_windows_zip_symlinks(self) -> None:
        symlink_tar = self._write(
            "link.tar.gz",
            _tar_bytes({"pkg/link": ("symlink", "../../outside")}),
        )
        with self.assertRaises(desktop_runtime.RuntimeInstallError):
            desktop_runtime._extract_archive(symlink_tar, self.root / "out3")

        traversal_zip = self._write(
            "traversal.zip", _zip_bytes({"../evil.txt": b"x"})
        )
        with self.assertRaises(desktop_runtime.RuntimeInstallError):
            desktop_runtime._extract_archive(traversal_zip, self.root / "out4")

        symlink_zip = self._write(
            "link.zip",
            _zip_bytes({"pkg/ok.txt": b"ok"}, symlink=("pkg/link", "/etc/passwd")),
        )
        with self.assertRaises(desktop_runtime.RuntimeInstallError):
            desktop_runtime._extract_archive(symlink_zip, self.root / "out5")

    def test_extracts_valid_tar_and_finds_shallowest_server(self) -> None:
        archive = self._write(
            "valid.tar.gz",
            _tar_bytes(
                {
                    "bundle/nested/llama-server": b"#!/bin/sh\necho nested\n",
                    "bundle/llama-server": b"#!/bin/sh\necho ok\n",
                    "bundle/README.md": b"docs",
                }
            ),
        )
        destination = self.root / "out-valid"
        desktop_runtime._extract_archive(archive, destination)
        server = desktop_runtime._find_server(destination)
        self.assertIsNotNone(server)
        assert server is not None
        self.assertEqual(server.relative_to(destination).as_posix(), "bundle/llama-server")

    def test_uninstalled_runtime_returns_none(self) -> None:
        self.assertIsNone(desktop_runtime.installed_runtime(self.root))
        broken = self.root / "broken"
        broken.mkdir()
        (broken / "active.json").write_text('{"directory": "missing", "server": "x"}')
        self.assertIsNone(desktop_runtime.installed_runtime(broken))


class RuntimeInstallationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(
            tempfile.mkdtemp(prefix="runtime-install-", dir=support.TMP_DIR)
        )
        self.payload = _tar_bytes(
            {"llama-b13885/llama-server": b"#!/bin/sh\necho fake server\n"}
        )
        self.digest = hashlib.sha256(self.payload).hexdigest()
        self.descriptor = {
            "release": "test-release",
            "platform": "test-platform",
            "variant": "cpu",
            "label": "Test CPU",
            "version_id": "test-release-test-platform-cpu",
            "archives": [
                {
                    "name": "runtime.tar.gz",
                    "size": len(self.payload),
                    "sha256": self.digest,
                    "url": "https://example.invalid/runtime.tar.gz",
                }
            ],
        }

    def _transport(self, payload: bytes | None = None, calls: list | None = None):
        body = self.payload if payload is None else payload

        def handler(request: httpx.Request) -> httpx.Response:
            if calls is not None:
                calls.append(request)
            return httpx.Response(
                200,
                headers={"Content-Length": str(len(body))},
                content=body,
            )

        return httpx.MockTransport(handler)

    def test_installs_verifies_activates_and_reuses_runtime(self) -> None:
        events: list[dict] = []
        calls: list[httpx.Request] = []

        with patch.object(desktop_runtime, "_validate_binary"):
            manifest = asyncio.run(
                desktop_runtime.install_runtime_async(
                    self.root / "llama",
                    descriptor=self.descriptor,
                    on_progress=events.append,
                    transport=self._transport(calls=calls),
                )
            )

        self.assertEqual(len(calls), 1)
        self.assertEqual(manifest["release"], "test-release")
        self.assertEqual(manifest["version_id"], "test-release-test-platform-cpu")
        server = Path(manifest["server_path"])
        self.assertTrue(server.is_file())
        self.assertIn("llama-server", manifest["server"])
        active = json.loads((self.root / "llama" / "active.json").read_text())
        self.assertEqual(active["release"], "test-release")
        phases = [event["phase"] for event in events]
        self.assertIn("downloading", phases)
        self.assertIn("extracting", phases)
        self.assertIn("verifying", phases)
        self.assertEqual(phases[-1], "ready")
        self.assertFalse((self.root / "llama" / "downloads").exists())

        # A second call reuses the verified installation with no download.
        reused_events: list[dict] = []
        with patch.object(desktop_runtime, "_validate_binary") as validate:
            reused = asyncio.run(
                desktop_runtime.install_runtime_async(
                    self.root / "llama",
                    descriptor=self.descriptor,
                    on_progress=reused_events.append,
                    transport=self._transport(
                        calls=[],
                    ),
                )
            )
        self.assertEqual(reused["server_path"], manifest["server_path"])
        self.assertEqual(reused["version_id"], self.descriptor["version_id"])
        validate.assert_called_once()
        self.assertEqual(reused_events[-1]["phase"], "ready")

    def test_checksum_mismatch_fails_without_activation(self) -> None:
        bad = self.descriptor | {
            "archives": [self.descriptor["archives"][0] | {"sha256": "0" * 64}]
        }
        with self.assertRaises(desktop_runtime.RuntimeInstallError):
            asyncio.run(
                desktop_runtime.install_runtime_async(
                    self.root / "llama",
                    descriptor=bad,
                    transport=self._transport(),
                )
            )
        self.assertFalse((self.root / "llama" / "active.json").exists())

    def test_unsafe_archive_never_activates(self) -> None:
        evil = _tar_bytes({"../escaped": b"bad"})
        evil_descriptor = self.descriptor | {
            "archives": [
                {
                    "name": "runtime.tar.gz",
                    "size": len(evil),
                    "sha256": hashlib.sha256(evil).hexdigest(),
                    "url": "https://example.invalid/runtime.tar.gz",
                }
            ]
        }
        with self.assertRaises(desktop_runtime.RuntimeInstallError):
            asyncio.run(
                desktop_runtime.install_runtime_async(
                    self.root / "llama",
                    descriptor=evil_descriptor,
                    transport=self._transport(evil),
                )
            )
        self.assertFalse((self.root / "llama" / "active.json").exists())
        self.assertFalse((self.root / "escaped").exists())

    def test_cancellation_before_download(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("should not download after cancellation")

        with self.assertRaises(desktop_runtime.TransferCancelled):
            asyncio.run(
                desktop_runtime.install_runtime_async(
                    self.root / "llama",
                    descriptor=self.descriptor,
                    is_cancelled=lambda: True,
                    transport=httpx.MockTransport(handler),
                )
            )

    def test_binary_validation_reports_missing_and_non_executable_server(self) -> None:
        missing = self.root / "missing-server"
        with self.assertRaises(desktop_runtime.RuntimeVerificationError):
            desktop_runtime._validate_binary(missing)

        bad = self.root / "bad-server"
        bad.write_text("#!/bin/sh\nexit 3\n")
        bad.chmod(0o755)
        with self.assertRaises(desktop_runtime.RuntimeVerificationError):
            desktop_runtime._validate_binary(bad)


if __name__ == "__main__":
    unittest.main()
