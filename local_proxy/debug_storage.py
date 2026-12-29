"""Cheap storage telemetry for the dedicated, local full request log."""

from __future__ import annotations

import errno
import shutil
import sqlite3
from pathlib import Path

GIB = 1024 ** 3
PAUSE_BELOW = 5 * GIB
RESUME_AT = 8 * GIB
WARN_AT = 10 * GIB
SPACE_CHECK_SECONDS = 5


def disk_full(error: Exception) -> bool:
    return (getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL
            or getattr(error, "errno", None) == errno.ENOSPC
            or getattr(error, "winerror", None) in (39, 112))


def free_space(path: Path) -> int | None:
    directory = path.parent
    # Before the first capture even the data directory may not exist yet.
    while True:
        try:
            return shutil.disk_usage(directory).free
        except FileNotFoundError:
            if directory.parent == directory:
                return None
            directory = directory.parent
        except OSError:
            return None


def file_status(path: Path) -> dict:
    # Do not open/migrate the log, inspect bodies or count records for polling.
    size = 0
    modified = 0
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            entry = path.with_name(path.name + suffix).stat()
        except FileNotFoundError:
            continue
        size += entry.st_size
        if suffix != "-shm" and entry.st_size:
            modified = max(modified, entry.st_mtime)
    level = ("critical" if size >= 10 * GIB else "high" if size >= 5 * GIB
             else "warning" if size >= GIB else "normal")
    return {"size_bytes": size, "last_write_at": round(modified * 1000) or None,
            "size_level": level}


def storage_summary(path: Path, free: int | None) -> dict:
    return {**file_status(path), "free_bytes": free,
            "low_space": free is not None and free <= WARN_AT,
            "pause_below_bytes": PAUSE_BELOW, "resume_at_bytes": RESUME_AT}
