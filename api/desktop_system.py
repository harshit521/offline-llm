"""System capability detection for first-run setup and settings.

Only real values are reported. When a capability cannot be probed it is marked
unavailable rather than assumed, and every external command is optional and
bounded by a short timeout.
"""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

RECOMMENDED_RAM_BYTES = 8 * 1024**3
MINIMUM_RAM_BYTES = 2 * 1024**3


def normalize_arch(machine: str | None = None) -> str:
    raw = (machine or platform.machine() or "").strip().lower()
    if raw in {"arm64", "aarch64", "armv8l", "armv8b"}:
        return "arm64"
    if raw in {"x86_64", "amd64", "x64", "i686", "i386"}:
        return "x64"
    return raw or "unknown"


def platform_key() -> str:
    """Return a runtime catalog key such as ``darwin-arm64`` or ``win32-x64``."""
    return f"{sys.platform}-{normalize_arch()}"


def _memory_bytes() -> int | None:
    if os.name == "nt":
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        try:
            status = MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
                return int(status.ullTotalPhys)
        except (AttributeError, OSError):
            return None
    try:
        page_size = os.sysconf("SC_PAGE_SIZE")
        pages = os.sysconf("SC_PHYS_PAGES")
        if page_size > 0 and pages > 0:
            return int(page_size * pages)
    except (ValueError, OSError, AttributeError):
        pass
    return None


def _available_memory_bytes() -> int | None:
    if sys.platform == "darwin":
        try:
            output = subprocess.run(
                ["sysctl", "-n", "hw.memsize"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if output.returncode == 0:
                return int(output.stdout.strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    if sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
        except (OSError, ValueError, IndexError):
            pass
    return _memory_bytes()


def _cpu_model() -> str:
    if sys.platform == "darwin":
        for key in ("machdep.cpu.brand_string",):
            try:
                result = subprocess.run(
                    ["sysctl", "-n", key],
                    capture_output=True,
                    text=True,
                    timeout=2,
                    check=False,
                )
                if result.returncode == 0 and result.stdout.strip():
                    return result.stdout.strip()
            except (OSError, subprocess.SubprocessError):
                pass
    if sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
        except (OSError, IndexError):
            pass
    return platform.processor() or platform.machine() or "CPU"


def _cpu_features() -> list[str]:
    if sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.lower().startswith("flags"):
                    flags = set(line.split(":", 1)[1].split())
                    return sorted(flag for flag in ("avx", "avx2", "avx512f", "fma") if flag in flags)
        except (OSError, IndexError):
            return []
    if sys.platform == "darwin" and normalize_arch() == "x64":
        try:
            result = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.features"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if result.returncode == 0:
                flags = {item.lower() for item in result.stdout.split()}
                return sorted(flag for flag in ("avx", "avx2", "avx512f", "fma") if flag in flags)
        except (OSError, subprocess.SubprocessError):
            pass
    return []


def _nvidia_devices() -> list[dict[str, str]]:
    executable = shutil.which("nvidia-smi")
    if not executable:
        return []
    try:
        result = subprocess.run(
            [
                executable,
                "--query-gpu=name,driver_version",
                "--format=csv,noheader",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    devices: list[dict[str, str]] = []
    for line in result.stdout.splitlines():
        parts = [part.strip() for part in line.split(",", 1)]
        if not parts or not parts[0]:
            continue
        devices.append(
            {
                "name": parts[0],
                "driver": parts[1] if len(parts) > 1 else "",
                "backend": "cuda",
            }
        )
    return devices


def _vulkan_available() -> bool:
    if sys.platform.startswith("linux"):
        candidates = (
            Path("/usr/lib/x86_64-linux-gnu/libvulkan.so.1"),
            Path("/usr/lib/libvulkan.so.1"),
            Path("/usr/lib64/libvulkan.so.1"),
        )
        return any(path.exists() for path in candidates)
    if os.name == "nt":
        system_root = os.getenv("SystemRoot") or r"C:\Windows"
        return Path(system_root, "System32", "vulkan-1.dll").exists()
    return False


def _vulkan_devices() -> list[dict[str, str]]:
    executable = shutil.which("vulkaninfo")
    if not executable:
        return []
    try:
        result = subprocess.run(
            [executable, "--summary"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    devices: list[dict[str, str]] = []
    for line in result.stdout.splitlines():
        if "deviceName" in line and "=" in line:
            name = line.split("=", 1)[1].strip()
            if name:
                devices.append({"name": name, "driver": "", "backend": "vulkan"})
    return devices[:4]


def detect_acceleration() -> dict[str, Any]:
    arch = normalize_arch()
    metal = sys.platform == "darwin" and arch == "arm64"
    nvidia_devices = _nvidia_devices()
    cuda = bool(nvidia_devices)
    vulkan = _vulkan_available()
    vulkan_devices = _vulkan_devices() if vulkan else []
    devices = list(nvidia_devices)
    seen = {device["name"] for device in devices}
    for device in vulkan_devices:
        if device["name"] not in seen:
            devices.append(device)
            seen.add(device["name"])
    if metal:
        devices.insert(
            0,
            {
                "name": "Apple Silicon GPU",
                "driver": platform.mac_ver()[0] or "",
                "backend": "metal",
            },
        )
    return {
        "metal": metal,
        "cuda": cuda,
        "vulkan": vulkan,
        "devices": devices,
    }


def detect_system() -> dict[str, Any]:
    """Collect real OS, CPU, memory, and hardware acceleration information."""
    total_memory = _memory_bytes()
    available_memory = _available_memory_bytes()
    arch = normalize_arch()
    acceleration = detect_acceleration()
    warnings: list[str] = []
    if total_memory is not None and total_memory < MINIMUM_RAM_BYTES:
        warnings.append(
            "Less than 2 GB of RAM was detected; local models may fail to load."
        )
    elif total_memory is not None and total_memory < RECOMMENDED_RAM_BYTES:
        warnings.append(
            "8 GB of RAM is recommended for comfortable chat and document search."
        )
    return {
        "os": sys.platform,
        "os_name": platform.system(),
        "os_version": platform.mac_ver()[0] if sys.platform == "darwin" else platform.release(),
        "arch": arch,
        "platform_key": platform_key(),
        "cpu_model": _cpu_model(),
        "cpu_count": os.cpu_count(),
        "cpu_features": _cpu_features(),
        "memory_total_bytes": total_memory,
        "memory_available_bytes": available_memory,
        "acceleration": acceleration,
        "warnings": warnings,
    }


def disk_status(path: Path) -> dict[str, Any]:
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        usage = shutil.disk_usage(probe)
        return {
            "path": str(path),
            "total_bytes": int(usage.total),
            "used_bytes": int(usage.used),
            "free_bytes": int(usage.free),
        }
    except OSError:
        return {
            "path": str(path),
            "total_bytes": None,
            "used_bytes": None,
            "free_bytes": None,
        }
