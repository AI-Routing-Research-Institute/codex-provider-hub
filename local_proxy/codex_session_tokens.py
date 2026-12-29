"""Read the latest cumulative token counters of a local Codex thread on demand."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import BinaryIO

from local_proxy.codex_sessions import codex_home

_THREAD = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_MAX_BYTES = 1024 * 1024
_BLOCK = 16 * 1024


def _independent_thread(db: sqlite3.Connection, thread: str) -> bool:
    """Exclude known parent/child relationships before considering a write."""
    columns = {row[1] for row in db.execute("PRAGMA table_info(threads)")}
    if "attached_thread_parent_id" in columns and db.execute(
        "SELECT 1 FROM threads WHERE attached_thread_parent_id=? "
        "OR (id=? AND attached_thread_parent_id IS NOT NULL) LIMIT 1", (thread, thread),
    ).fetchone():
        return False
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='thread_spawn_edges'").fetchone():
        if db.execute(
            "SELECT 1 FROM thread_spawn_edges WHERE parent_thread_id=? OR child_thread_id=? LIMIT 1",
            (thread, thread),
        ).fetchone():
            return False
    return True


def _rollout(home: Path, thread: str, *, for_repair: bool = False) -> Path | None:
    databases = sorted(
        (p for p in home.glob("state_*.sqlite") if p.stem[6:].isdigit()),
        key=lambda p: int(p.stem[6:]), reverse=True,
    )
    # Never fall back to an obsolete state database for a write.
    for database in (databases[:1] if for_repair else databases):
        try:
            if not database.is_file() or database.resolve() != database:
                continue
            uri = database.as_uri() + "?mode=ro"
            # An idle WAL database can create -shm/-wal even in read-only mode.
            # Live databases need their existing WAL to see newly created threads.
            if not database.with_suffix(".sqlite-wal").exists():
                uri += "&immutable=1"
            elif not database.with_suffix(".sqlite-shm").exists():
                continue
            with closing(sqlite3.connect(uri, uri=True, timeout=0.05)) as db:
                row = db.execute("SELECT rollout_path FROM threads WHERE id=?", (thread,)).fetchone()
                if for_repair and row and not _independent_thread(db, thread):
                    return None
        except (OSError, sqlite3.Error):
            continue
        if not row:
            continue
        # Windows can store a short name or an extended path after a resume.
        name = row[0]
        if os.name == "nt":
            name = name.removeprefix("\\\\?\\")
        path = Path(name)
        if path.anchor.lower() != home.anchor.lower() or ".." in path.parts or path.is_symlink():
            return None
        path = path.resolve(strict=True)
        if for_repair and (not path.is_relative_to(home / "sessions")
                           or not path.name.endswith(f"-{thread}.jsonl")):
            return None
        # A reverted thread can append a separate rollout UUID to its filename.
        if (not re.fullmatch(rf"rollout-.+-{thread}(?:_{_THREAD.pattern})?\.jsonl", path.name)
                or not any(path.is_relative_to(home / d) for d in ("sessions", "archived_sessions"))
                or not path.is_file()):
            return None
        return path
    return None


def _recent_lines(stream: BinaryIO) -> Iterator[bytes]:
    """Read complete JSONL rows backwards, stopping as soon as a counter is found."""
    end = stream.seek(0, os.SEEK_END)
    limit = max(0, end - _MAX_BYTES)
    partial = []
    while end > limit:
        size = min(_BLOCK, end - limit)
        end -= size
        stream.seek(end)
        chunk = stream.read(size)
        if len(chunk) != size:
            return
        parts = chunk.split(b"\n")
        if len(parts) > 1:
            yield parts[-1] + b"".join(reversed(partial))
            yield from reversed(parts[1:-1])
            partial.clear()
        partial.append(parts[0])
    if end == 0:
        yield b"".join(reversed(partial))


def _latest_usage(stream: BinaryIO, thread: str) -> dict[str, int] | None:
    meta = json.loads(stream.readline(_MAX_BYTES))
    if meta.get("type") != "session_meta" or meta["payload"]["id"] != thread:
        return None
    for line in _recent_lines(stream):
        if b'"token_count"' not in line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            # The writer can still be appending the last line.
            continue
        if item.get("type") != "event_msg":
            continue
        payload = item["payload"]
        if payload.get("type") != "token_count" or payload.get("info") is None:
            continue
        # Both values must come from one snapshot. The last usage can be a
        # context estimate after compaction, and cached/reasoning tokens overlap.
        usage = payload["info"]["total_token_usage"]
        incoming, outgoing, logged = usage["input_tokens"], usage["output_tokens"], usage["total_tokens"]
        if not all(type(n) is int and 0 <= n < 2**53 for n in (incoming, outgoing, logged)):
            return None
        if incoming + outgoing >= 2**53:
            return None
        return {"actual": incoming + outgoing, "logged": logged}
    return None


def session_token_summary(thread: str) -> dict[str, int] | None:
    """Missing or incompatible local data must never break request details."""
    try:
        if _THREAD.fullmatch(thread):
            path = _rollout(codex_home().resolve(), thread)
            if path:
                with path.open("rb") as stream:
                    return _latest_usage(stream, thread)
    except (OSError, ValueError, KeyError, AttributeError, TypeError, RuntimeError):
        pass
    return None
