"""Pinned llama.cpp runtime installation.

Binary archives come only from the official ``ggml-org/llama.cpp`` GitHub
release pinned in ``desktop_assets/llama-runtime.json``. Every archive is
verified against its pinned SHA-256 before extraction, extraction rejects
absolute paths and traversal entries, and the resulting ``llama-server`` is
executed with ``--version`` before the installation is reported ready.

No package manager, compiler, or manual llama.cpp installation is required by
the end user.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Callable

import httpx

import desktop_paths
from desktop_system import detect_system, platform_key
from desktop_transfer import (
    TransferCancelled,
    TransferError,
    download_resumable,
    sha256_file,
    verify_file,
)

CATALOG_PATH = Path(__file__).resolve().parent / "desktop_assets" / "llama-runtime.json"
RUNTIME_DOWNLOAD_BUFFER_BYTES = 128 * 1024 * 1024


class RuntimeErrorBase(Exception):
    """Base for expected runtime installation failures."""

    code = "runtime_error"


class RuntimeUnsupported(RuntimeErrorBase):
    code = "runtime_unsupported"


class RuntimeInstallError(RuntimeErrorBase):
    code = "runtime_install_failed"


class RuntimeVerificationError(RuntimeErrorBase):
    code = "runtime_verification_failed"


def load_catalog() -> dict[str, Any]:
    try:
        return json.loads(CATALOG_PATH.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeInstallError(f"Runtime catalog is missing or invalid: {exc}") from exc


def requested_acceleration() -> str:
    raw = (os.getenv("OFFLINE_LLM_ACCELERATION") or "auto").strip().lower()
    return raw if raw in {"auto", "cpu", "metal", "vulkan", "cuda"} else "auto"


def variant_options(system: dict[str, Any] | None = None) -> list[str]:
    system = system or detect_system()
    platform = system.get("platform_key") or platform_key()
    catalog = load_catalog()
    variants = catalog.get("platforms", {}).get(platform, {}).get("variants", {})
    return list(variants)


def select_variant(
    system: dict[str, Any] | None = None,
    requested: str | None = None,
) -> str:
    """Pick the pinned runtime variant for this machine.

    Apple Silicon always uses Metal. On x64 Windows/Linux, CPU is the reliable
    default; a detected Vulkan loader selects the Vulkan runtime, and CUDA is
    available either explicitly or by setting ``OFFLINE_LLM_ENABLE_CUDA=1``
    (its CUDA redistributable archive is large, so it is opt-in).
    """
    system = system or detect_system()
    platform = system.get("platform_key") or platform_key()
    catalog = load_catalog()
    variants = catalog.get("platforms", {}).get(platform, {}).get("variants", {})
    if not variants:
        raise RuntimeUnsupported(
            f"No pinned llama.cpp runtime is available for {platform}. "
            "Supported platforms: macOS Apple Silicon, Windows x64, and Linux x64. "
            "You can still run from source or point LLAMA_SERVER_BIN at a compatible build."
        )

    requested = (requested or requested_acceleration()).strip().lower()
    if requested == "auto":
        acceleration = system.get("acceleration") or {}
        if "metal" in variants and acceleration.get("metal"):
            return "metal"
        cuda_opt_in = (os.getenv("OFFLINE_LLM_ENABLE_CUDA") or "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        if "cuda" in variants and acceleration.get("cuda") and cuda_opt_in:
            return "cuda"
        if "vulkan" in variants and acceleration.get("vulkan"):
            return "vulkan"
        return "cpu" if "cpu" in variants else next(iter(variants))

    aliases = {"metal": "metal", "vulkan": "vulkan", "cuda": "cuda", "cpu": "cpu"}
    variant = aliases.get(requested, requested)
    if variant not in variants:
        raise RuntimeUnsupported(
            f"Acceleration '{requested}' is not available for {platform}. "
            f"Available variants: {', '.join(variants)}."
        )
    return variant


def runtime_descriptor(
    system: dict[str, Any] | None = None, requested: str | None = None
) -> dict[str, Any]:
    system = system or detect_system()
    platform = system.get("platform_key") or platform_key()
    catalog = load_catalog()
    variant = select_variant(system, requested)
    entry = catalog["platforms"][platform]["variants"][variant]
    archives = [
        {
            **archive,
            "url": f"{catalog['base_url'].rstrip('/')}/{archive['name']}",
        }
        for archive in entry["archives"]
    ]
    return {
        "release": catalog["release"],
        "platform": platform,
        "variant": variant,
        "label": entry.get("label", variant),
        "archives": archives,
        "version_id": f"{catalog['release']}-{platform}-{variant}",
    }


def runtime_version() -> str:
    return load_catalog()["release"]


def estimate_runtime_bytes(descriptor: dict[str, Any]) -> int:
    """Download plus conservative extraction headroom for disk checks."""
    download = sum(int(archive["size"]) for archive in descriptor["archives"])
    # CUDA archives are already mostly shared libraries; a 1.8x estimate plus
    # the transfer buffer is a safe upper bound for extraction.
    return int(download * 1.8) + RUNTIME_DOWNLOAD_BUFFER_BYTES


def _safe_members_tar(archive: tarfile.TarFile, destination: Path) -> None:
    destination = destination.resolve()
    for member in archive.getmembers():
        name = member.name.replace("\\", "/")
        if name.startswith("/") or name.startswith("~"):
            raise RuntimeInstallError(f"Unsafe absolute path in runtime archive: {name}")
        target = (destination / name).resolve()
        if target != destination and destination not in target.parents:
            raise RuntimeInstallError(f"Unsafe path in runtime archive: {name}")
        if member.issym() or member.islnk():
            linkname = member.linkname.replace("\\", "/")
            if linkname.startswith("/"):
                raise RuntimeInstallError("Absolute link in runtime archive is not allowed.")
            link_target = (target.parent / linkname).resolve()
            if link_target != destination and destination not in link_target.parents:
                raise RuntimeInstallError("Runtime archive link escapes the install directory.")
        if member.isdev():
            raise RuntimeInstallError("Device files are not allowed in runtime archives.")


def _extract_archive(archive_path: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    name = archive_path.name.lower()
    if name.endswith(".tar.gz") or name.endswith(".tgz"):
        try:
            with tarfile.open(archive_path, "r:gz") as archive:
                _safe_members_tar(archive, destination)
                for member in archive.getmembers():
                    archive.extract(member, destination, filter="data")
        except (tarfile.TarError, OSError) as exc:
            raise RuntimeInstallError(f"Could not extract runtime archive: {exc}") from exc
        return
    if name.endswith(".zip"):
        try:
            with zipfile.ZipFile(archive_path) as archive:
                root = destination.resolve()
                for info in archive.infolist():
                    member_name = info.filename.replace("\\", "/")
                    if member_name.startswith("/"):
                        raise RuntimeInstallError(
                            f"Unsafe absolute path in runtime archive: {member_name}"
                        )
                    target = (root / member_name).resolve()
                    if target != root and root not in target.parents:
                        raise RuntimeInstallError(
                            f"Unsafe path in runtime archive: {member_name}"
                        )
                    mode = (info.external_attr >> 16) & 0o170000
                    if mode == stat.S_IFLNK:
                        raise RuntimeInstallError("Symlinks are not allowed in Windows archives.")
                archive.extractall(destination)
        except (zipfile.BadZipFile, OSError) as exc:
            raise RuntimeInstallError(f"Could not extract runtime archive: {exc}") from exc
        return
    raise RuntimeInstallError(f"Unsupported runtime archive format: {archive_path.name}")


def _find_server(root: Path) -> Path | None:
    names = {"llama-server.exe"} if os.name == "nt" else {"llama-server"}
    matches = [path for path in root.rglob("*") if path.is_file() and path.name in names]
    if not matches:
        return None
    # Prefer the shallowest match so bundled build/bin/llama-server wins over
    # any nested duplicate.
    matches.sort(key=lambda path: (len(path.relative_to(root).parts), len(str(path))))
    return matches[0]


def _validate_binary(server: Path) -> None:
    if not server.is_file():
        raise RuntimeVerificationError("The runtime archive did not contain llama-server.")
    if os.name != "nt":
        try:
            server.chmod(server.stat().st_mode | 0o111)
        except OSError:
            pass
        if not os.access(server, os.X_OK):
            raise RuntimeVerificationError("llama-server is not executable after extraction.")
    try:
        result = subprocess.run(
            [str(server), "--version"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            cwd=str(server.parent),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeVerificationError(
            f"llama-server could not be executed on this machine: {exc}"
        ) from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        tail = detail[-1] if detail else f"exit code {result.returncode}"
        raise RuntimeVerificationError(
            f"llama-server failed its compatibility check: {tail}"
        )


def installed_runtime(runtime_root: Path) -> dict[str, Any] | None:
    """Read the active manifest if a verified runtime exists."""
    manifest_path = runtime_root / "active.json"
    try:
        manifest = json.loads(manifest_path.read_text())
        directory = runtime_root / manifest["directory"]
        server = directory / manifest["server"]
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        return None
    if not server.is_file():
        return None
    if os.name != "nt" and not os.access(server, os.X_OK):
        try:
            server.chmod(server.stat().st_mode | 0o111)
        except OSError:
            pass
    return manifest | {"server_path": str(server)}


async def install_runtime_async(
    runtime_root: Path,
    *,
    descriptor: dict[str, Any],
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Async implementation used by the setup manager."""
    runtime_root = runtime_root.resolve()
    runtime_root.mkdir(parents=True, exist_ok=True)
    version_id = descriptor["version_id"]
    directory = runtime_root / version_id
    archives = descriptor["archives"]
    total_download = sum(int(archive["size"]) for archive in archives)
    completed_before = 0

    def progress(payload: dict[str, Any]) -> None:
        if on_progress:
            on_progress(payload)

    def cancelled() -> bool:
        return bool(is_cancelled and is_cancelled())

    existing = installed_runtime(runtime_root)
    if (
        existing
        and existing.get("release") == descriptor["release"]
        and existing.get("platform") == descriptor["platform"]
        and existing.get("variant") == descriptor["variant"]
        and existing.get("directory") == version_id
        and existing.get("archives") == [
            {"name": archive["name"], "sha256": archive["sha256"], "size": archive["size"]}
            for archive in archives
        ]
    ):
        try:
            _validate_binary(Path(existing["server_path"]))
        except RuntimeVerificationError:
            pass
        else:
            progress(
                {
                    "phase": "ready",
                    "percent": 100.0,
                    "downloaded": total_download,
                    "total": total_download,
                    "message": "Runtime already installed and verified.",
                    "version": descriptor["release"],
                    "variant": descriptor["variant"],
                    "label": descriptor["label"],
                }
            )
            return existing | {"version_id": descriptor["version_id"]}

    download_dir = runtime_root / "downloads" / version_id
    download_dir.mkdir(parents=True, exist_ok=True)

    # Download and verify every archive first. A resumed transfer can complete
    # without re-downloading verified bytes.
    for index, archive in enumerate(archives):
        if cancelled():
            raise TransferCancelled("Setup was cancelled.")
        archive_path = download_dir / archive["name"]
        base = completed_before

        def archive_progress(update, *, base=base, index=index, archive=archive) -> None:
            fraction = (update.downloaded / update.total) if update.total else 0.0
            overall = (base + fraction * int(archive["size"])) / max(total_download, 1)
            progress(
                {
                    "phase": "downloading",
                    "percent": round(overall * 100.0, 2),
                    "downloaded": int(base + update.downloaded),
                    "total": total_download,
                    "bytes_per_second": update.bytes_per_second,
                    "eta_seconds": update.eta_seconds,
                    "message": f"Downloading llama.cpp runtime ({index + 1}/{len(archives)})…",
                    "version": descriptor["release"],
                    "variant": descriptor["variant"],
                    "label": descriptor["label"],
                    "archive": archive["name"],
                }
            )

        try:
            await download_resumable(
                archive["url"],
                archive_path,
                expected_size=int(archive["size"]),
                expected_sha256=archive["sha256"],
                on_progress=archive_progress,
                is_cancelled=is_cancelled,
                transport=transport,
            )
        except TransferError as exc:
            if isinstance(exc, TransferCancelled):
                raise
            raise RuntimeInstallError(f"Runtime download failed: {exc}") from exc
        completed_before += int(archive["size"])

    if cancelled():
        raise TransferCancelled("Setup was cancelled.")

    progress(
        {
            "phase": "extracting",
            "percent": 0.0,
            "downloaded": total_download,
            "total": total_download,
            "message": "Extracting llama.cpp runtime…",
            "version": descriptor["release"],
            "variant": descriptor["variant"],
            "label": descriptor["label"],
        }
    )

    staging_parent = runtime_root / ".staging"
    staging_parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f"{version_id}-", dir=staging_parent))
    try:
        for archive in archives:
            if cancelled():
                raise TransferCancelled("Setup was cancelled.")
            _extract_archive(download_dir / archive["name"], staging)
        server = _find_server(staging)
        if server is None:
            raise RuntimeVerificationError(
                "The downloaded runtime did not contain a llama-server executable."
            )
        progress(
            {
                "phase": "verifying",
                "percent": 85.0,
                "downloaded": total_download,
                "total": total_download,
                "message": "Verifying llama-server compatibility…",
                "version": descriptor["release"],
                "variant": descriptor["variant"],
                "label": descriptor["label"],
            }
        )
        _validate_binary(server)
        relative_server = str(server.relative_to(staging))

        # Move the staging tree into its versioned directory. If updating the
        # same version (for example after repairing a broken install), move
        # the old directory aside first and restore it if activation fails.
        backup = None
        if directory.exists():
            backup = runtime_root / f".previous-{version_id}"
            if backup.exists():
                shutil.rmtree(backup, ignore_errors=True)
            os.replace(directory, backup)
        os.replace(staging, directory)
        try:
            manifest = {
                "release": descriptor["release"],
                "version_id": descriptor["version_id"],
                "platform": descriptor["platform"],
                "variant": descriptor["variant"],
                "label": descriptor["label"],
                "directory": version_id,
                "server": relative_server,
                "server_path": str(directory / relative_server),
                "archives": [
                    {
                        "name": archive["name"],
                        "sha256": archive["sha256"],
                        "size": archive["size"],
                    }
                    for archive in archives
                ],
                "installed_at": __import__("datetime").datetime.now(
                    __import__("datetime").timezone.utc
                ).isoformat(),
            }
            temp_manifest = runtime_root / "active.json.tmp"
            temp_manifest.write_text(json.dumps(manifest, indent=2))
            os.replace(temp_manifest, runtime_root / "active.json")
        except Exception:
            if backup and backup.exists():
                shutil.rmtree(directory, ignore_errors=True)
                os.replace(backup, directory)
            raise
        if backup and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        # Archives are no longer needed after successful extraction; remove
        # them so runtime updates do not accumulate gigabytes of installers.
        shutil.rmtree(download_dir, ignore_errors=True)
        progress(
            {
                "phase": "ready",
                "percent": 100.0,
                "downloaded": total_download,
                "total": total_download,
                "message": "Runtime installed and verified.",
                "version": descriptor["release"],
                "variant": descriptor["variant"],
                "label": descriptor["label"],
            }
        )
        return manifest
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def install_runtime_sync(
    runtime_root: Path,
    *,
    descriptor: dict[str, Any],
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Synchronous wrapper used by build scripts and smoke tests."""
    import asyncio

    return asyncio.run(
        install_runtime_async(
            runtime_root,
            descriptor=descriptor,
            on_progress=on_progress,
            is_cancelled=is_cancelled,
            transport=transport,
        )
    )


def current_runtime_root() -> Path:
    return desktop_paths.data_layout(desktop_paths.resolve_data_dir())["llama"]


def install_default_runtime_sync(runtime_root: Path | None = None) -> dict[str, Any]:
    """CLI helper: install the pinned runtime for this machine."""
    descriptor = runtime_descriptor()
    result = install_runtime_sync(
        runtime_root or current_runtime_root(),
        descriptor=descriptor,
    )
    print(json.dumps(result, indent=2))
    return result
