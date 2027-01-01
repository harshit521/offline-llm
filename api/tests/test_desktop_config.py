"""Tests for desktop data paths, settings persistence, and system detection."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from unittest.mock import patch

import support  # noqa: F401  (sets up env before app imports)

import config  # noqa: E402
import desktop_paths  # noqa: E402
import desktop_settings  # noqa: E402
import desktop_system  # noqa: E402
import rag_config  # noqa: E402


class DesktopPathTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="desktop-path-", dir=support.TMP_DIR))

    def test_platform_default_data_directories_match_documented_locations(self) -> None:
        with (
            patch.object(desktop_paths.sys, "platform", "darwin"),
            patch.object(
                desktop_paths.Path, "home", return_value=Path("/Users/tester")
            ),
        ):
            self.assertEqual(
                desktop_paths.default_data_dir(),
                Path("/Users/tester/Library/Application Support/OfflineLLM"),
            )

        with (
            patch.object(desktop_paths.sys, "platform", "linux"),
            patch.object(
                desktop_paths.Path, "home", return_value=Path("/home/tester")
            ),
            patch.dict(os.environ, {"XDG_DATA_HOME": ""}),
        ):
            self.assertEqual(
                desktop_paths.default_data_dir(),
                Path("/home/tester/.local/share/offline-llm"),
            )

        with (
            patch.object(desktop_paths.sys, "platform", "linux"),
            patch.dict(os.environ, {"XDG_DATA_HOME": "/mnt/data"}),
        ):
            self.assertEqual(
                desktop_paths.default_data_dir(),
                Path("/mnt/data/offline-llm"),
            )

        with (
            patch.object(desktop_paths.sys, "platform", "win32"),
            patch.object(desktop_paths.os, "name", "nt"),
            patch.object(desktop_paths, "Path", PurePosixPath),
            patch.dict(os.environ, {"LOCALAPPDATA": "/Users/tester/AppData/Local"}),
        ):
            self.assertEqual(
                desktop_paths.default_data_dir(),
                PurePosixPath("/Users/tester/AppData/Local/OfflineLLM"),
            )

        with (
            patch.object(desktop_paths.sys, "platform", "win32"),
            patch.object(desktop_paths.os, "name", "nt"),
            patch.object(desktop_paths, "Path", PurePosixPath),
            patch.dict(
                os.environ,
                {"LOCALAPPDATA": "", "APPDATA": "/Users/tester/AppData/Roaming"},
            ),
        ):
            self.assertEqual(
                desktop_paths.default_data_dir(),
                PurePosixPath("/Users/tester/AppData/Roaming/OfflineLLM"),
            )

    def test_resolve_data_dir_prefers_explicit_override(self) -> None:
        target = self.root / "custom-data"
        with patch.dict(os.environ, {"OFFLINE_LLM_DATA_DIR": str(target)}):
            self.assertEqual(desktop_paths.resolve_data_dir(), target.resolve())
            self.assertTrue(desktop_paths.desktop_mode_enabled())

    def test_desktop_mode_flag(self) -> None:
        with patch.dict(
            os.environ, {"OFFLINE_LLM_DESKTOP": "1", "OFFLINE_LLM_DATA_DIR": ""}
        ):
            self.assertTrue(desktop_paths.desktop_mode_enabled())
        with patch.dict(
            os.environ, {"OFFLINE_LLM_DESKTOP": "", "OFFLINE_LLM_DATA_DIR": ""}
        ):
            self.assertFalse(desktop_paths.desktop_mode_enabled())

    def test_layout_paths_and_owner_only_directories(self) -> None:
        layout = desktop_paths.ensure_layout(self.root / "data")
        self.assertEqual(layout["models"], self.root / "data" / "models")
        self.assertEqual(
            layout["database_file"],
            self.root / "data" / "database" / "offline_llm.sqlite",
        )
        self.assertEqual(
            layout["installation_state"],
            self.root / "data" / "setup" / "installation-state.json",
        )
        for key in (
            "models",
            "chat_models",
            "embedding_models",
            "database",
            "documents",
            "vectordb",
            "logs",
            "config",
            "setup",
            "llama",
        ):
            self.assertTrue(layout[key].is_dir(), key)
        if os.name == "posix":
            mode = layout["config"].stat().st_mode & 0o777
            self.assertEqual(mode, 0o700)


class DesktopSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="desktop-settings-", dir=support.TMP_DIR))

    def test_save_load_update_and_corrupt_file_recovery(self) -> None:
        self.assertEqual(desktop_settings.load_settings(self.root), {})
        saved = desktop_settings.save_settings({"a": 1}, self.root)
        self.assertEqual(saved["a"], 1)
        self.assertIn("updated_at", saved)
        self.assertEqual(desktop_settings.load_settings(self.root)["a"], 1)
        self.assertFalse(list((self.root / "config").glob("*.tmp")))

        updated = desktop_settings.update_settings({"b": 2}, self.root)
        self.assertEqual(updated["a"], 1)
        self.assertEqual(updated["b"], 2)

        desktop_settings.settings_path(self.root).write_text("{broken")
        self.assertEqual(desktop_settings.load_settings(self.root), {})

    def test_apply_persisted_settings_loads_existing_paths(self) -> None:
        runtime_dir = self.root / "runtime"
        runtime_dir.mkdir()
        server = runtime_dir / "llama-server"
        server.write_text("#!/bin/sh\n")
        embedding = self.root / "embed.gguf"
        embedding.write_bytes(b"GGUF" + b"\0" * 16)
        desktop_settings.save_settings(
            {
                "runtime": {"server_path": str(server)},
                "embedding_model": {
                    "path": str(embedding),
                    "doc_prefix": "doc: ",
                    "query_prefix": "query: ",
                },
            },
            self.root,
        )

        with (
            patch.object(config, "LLAMA_SERVER_BIN", "/nonexistent/llama-server"),
            patch.object(rag_config, "EMBEDDING_MODEL_FILE", None),
            patch.object(rag_config, "EMBEDDING_DOC_PREFIX", ""),
            patch.object(rag_config, "EMBEDDING_QUERY_PREFIX", ""),
        ):
            desktop_settings.apply_persisted_settings(self.root)
            self.assertEqual(config.LLAMA_SERVER_BIN, str(server))
            self.assertEqual(rag_config.EMBEDDING_MODEL_FILE, str(embedding))
            self.assertEqual(rag_config.EMBEDDING_DOC_PREFIX, "doc: ")
            self.assertEqual(rag_config.EMBEDDING_QUERY_PREFIX, "query: ")

    def test_apply_ignores_missing_paths(self) -> None:
        desktop_settings.save_settings(
            {
                "runtime": {"server_path": str(self.root / "missing-server")},
                "embedding_model": {"path": str(self.root / "missing.gguf")},
            },
            self.root,
        )
        with (
            patch.object(config, "LLAMA_SERVER_BIN", "sentinel-runtime"),
            patch.object(rag_config, "EMBEDDING_MODEL_FILE", "sentinel-model"),
        ):
            desktop_settings.apply_persisted_settings(self.root)
            self.assertEqual(config.LLAMA_SERVER_BIN, "sentinel-runtime")
            self.assertEqual(rag_config.EMBEDDING_MODEL_FILE, "sentinel-model")

    def test_runtime_summary_reports_installed_state(self) -> None:
        summary = desktop_settings.runtime_summary(self.root)
        self.assertFalse(summary["installed"])
        server = self.root / "llama-server"
        server.write_text("#!/bin/sh\n")
        desktop_settings.save_settings(
            {
                "runtime": {
                    "release": "b13885",
                    "variant": "metal",
                    "label": "Apple Metal",
                    "server_path": str(server),
                    "installed_at": "2026-01-01T00:00:00+00:00",
                }
            },
            self.root,
        )
        summary = desktop_settings.runtime_summary(self.root)
        self.assertTrue(summary["installed"])
        self.assertEqual(summary["version"], "b13885")
        self.assertEqual(summary["variant"], "metal")


class DesktopSystemTests(unittest.TestCase):
    def test_normalize_arch_and_platform_key(self) -> None:
        self.assertEqual(desktop_system.normalize_arch("arm64"), "arm64")
        self.assertEqual(desktop_system.normalize_arch("aarch64"), "arm64")
        self.assertEqual(desktop_system.normalize_arch("x86_64"), "x64")
        self.assertEqual(desktop_system.normalize_arch("AMD64"), "x64")
        self.assertEqual(desktop_system.normalize_arch("riscv64"), "riscv64")
        with patch.object(desktop_system.sys, "platform", "linux"):
            with patch.object(desktop_system.platform, "machine", return_value="x86_64"):
                self.assertEqual(desktop_system.platform_key(), "linux-x64")

    def test_detect_system_reports_real_values(self) -> None:
        system = desktop_system.detect_system()
        self.assertIn("platform_key", system)
        self.assertIn("os", system)
        self.assertIn("arch", system)
        self.assertIn("cpu_model", system)
        self.assertIn("cpu_count", system)
        self.assertIsInstance(system["acceleration"], dict)
        for key in ("metal", "cuda", "vulkan", "devices"):
            self.assertIn(key, system["acceleration"])
        self.assertIsInstance(system["warnings"], list)
        if system["memory_total_bytes"] is not None:
            self.assertGreater(system["memory_total_bytes"], 0)

    def test_disk_status_handles_real_and_unavailable_paths(self) -> None:
        with tempfile.TemporaryDirectory(dir=support.TMP_DIR) as directory:
            status = desktop_system.disk_status(Path(directory))
            self.assertEqual(status["path"], directory)
            self.assertGreater(status["free_bytes"], 0)
            self.assertGreater(status["total_bytes"], 0)
            nested = Path(directory) / "not" / "created" / "yet"
            nested_status = desktop_system.disk_status(nested)
            self.assertGreater(nested_status["free_bytes"], 0)

        with patch.object(desktop_system.shutil, "disk_usage", side_effect=OSError("nope")):
            failure = desktop_system.disk_status(Path("/does-not-matter"))
            self.assertIsNone(failure["free_bytes"])
            self.assertIsNone(failure["total_bytes"])


if __name__ == "__main__":
    unittest.main()
