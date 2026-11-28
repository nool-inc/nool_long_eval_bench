"""Stable, non-identifying host provenance for benchmark run records."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import time
from pathlib import Path


def file_sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tree_sha256(root) -> str:
    """Hash paths and contents so task/oracle drift is externally visible."""
    root = Path(root)
    digest = hashlib.sha256()
    files = sorted(
        path for path in root.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
    )
    for path in files:
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _cpu_name() -> str:
    if platform.system() == "Darwin":
        try:
            value = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True, text=True, timeout=3, check=False,
            ).stdout.strip()
            if value:
                return value
        except (OSError, subprocess.SubprocessError):
            pass
    if platform.system() == "Linux":
        try:
            for line in open("/proc/cpuinfo", encoding="utf-8"):
                if line.lower().startswith(("model name", "hardware")):
                    return line.split(":", 1)[-1].strip()
        except OSError:
            pass
    return platform.processor() or "unknown"


def _memory_bytes() -> int | None:
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        value = int(pages) * int(page_size)
        return value if value > 0 else None
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def host_provenance() -> dict:
    """Return reproducibility facts without recording host/user identifiers."""
    clock = time.get_clock_info("monotonic")
    facts = {
        "os": platform.system().lower(),
        "os_release": platform.release(),
        "architecture": platform.machine(),
        "cpu": _cpu_name(),
        "logical_cpus": os.cpu_count(),
        "memory_bytes": _memory_bytes(),
        "python": platform.python_version(),
        "monotonic_clock": clock.implementation,
        "monotonic_resolution_s": clock.resolution,
    }
    stable = json.dumps(facts, sort_keys=True, separators=(",", ":"))
    facts["configuration_sha256"] = hashlib.sha256(stable.encode()).hexdigest()
    return facts
