"""Schedule Codex corrections using only the retained proxy request history."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import TYPE_CHECKING

from local_proxy.codex_rollout_repair import repair_rollout
from local_proxy.codex_session_tokens import _THREAD
from local_proxy.protocols.responses_compaction import CompactionAdjustment

if TYPE_CHECKING:
    from local_proxy.core import TokenUsage


_INTERVAL = 60
_RETRY = (5 * 60, 15 * 60, 60 * 60)


def ensure_repair_schema(db: sqlite3.Connection, columns: set[str]) -> None:
    # No secondary ledger. Deleting a request deletes its evidence and queue entry.
    for name, kind in (
        ("compaction_response_hash", "TEXT"), ("compaction_delta", "INTEGER"),
        ("token_repair_status", "TEXT"), ("token_repair_due", "REAL"),
        ("token_repair_attempts", "INTEGER"), ("token_repair_last_at", "REAL"),
    ):
        if name not in columns:
            db.execute(f"ALTER TABLE request_history ADD COLUMN {name} {kind}")
    db.execute(
        "CREATE INDEX IF NOT EXISTS request_token_repairs ON request_history(thread_id, finished_at) "
        "WHERE token_repair_status IS NOT NULL"
    )


def request_repair_fields(
    thread: str | None, adjustment: CompactionAdjustment | None, usage: TokenUsage, finished: float,
) -> tuple:
    if (adjustment is None or not thread or not _THREAD.fullmatch(thread)
            or usage.source != "upstream" or usage.total_tokens != usage.input_tokens + usage.output_tokens
            or (usage.input_tokens, usage.output_tokens) != (adjustment.input_tokens, adjustment.output_tokens)):
        return None, None, None, None
    return adjustment.response_hash, adjustment.delta, "pending", finished + _INTERVAL


def repair_status(db: sqlite3.Connection, thread: str, cutoff: float) -> str | None:
    row = db.execute(
        "SELECT token_repair_status FROM request_history WHERE thread_id=? AND finished_at>=? "
        "AND token_repair_status IS NOT NULL ORDER BY finished_at DESC, id DESC LIMIT 1",
        (thread, cutoff),
    ).fetchone()
    return row[0] if row else None


def _next_thread(db: sqlite3.Connection, cutoff: float):
    # All pending signals for a thread must be ready, including the newest one.
    return db.execute(
        "SELECT thread_id, MAX(token_repair_due), COALESCE(MAX(token_repair_attempts),0) "
        "FROM request_history WHERE token_repair_status='pending' AND finished_at>=? "
        "GROUP BY thread_id ORDER BY MAX(token_repair_due), MIN(id) LIMIT 1", (cutoff,),
    ).fetchone()


def repair_next(path: Path, retention: float) -> float:
    """Claim at most one session. Never hold a database transaction during file I/O."""
    now = time.time()
    cutoff = now - retention
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=0.1)) as db:
        candidate = _next_thread(db, cutoff)
        if not candidate:
            return _INTERVAL
        if candidate[1] > now:
            return min(_INTERVAL, candidate[1] - now)
        with db:
            # Recheck after acquiring the write lock, including across proxy restarts.
            db.execute("BEGIN IMMEDIATE")
            candidate = _next_thread(db, cutoff)
            if not candidate or candidate[1] > now:
                return _INTERVAL
            last = db.execute(
                "SELECT MAX(token_repair_last_at) FROM request_history WHERE token_repair_status IS NOT NULL"
            ).fetchone()[0]
            if last is not None and now < last + _INTERVAL:
                return min(_INTERVAL, last + _INTERVAL - now)
            thread, _, attempts = candidate
            pending = "thread_id=? AND finished_at>=? AND token_repair_status='pending'"
            evidence = [
                CompactionAdjustment(*row) for row in db.execute(
                    "SELECT compaction_response_hash, input_tokens, output_tokens, compaction_delta "
                    f"FROM request_history WHERE {pending}", (thread, cutoff),
                )
            ]
            retry = _RETRY[min(attempts, len(_RETRY) - 1)]
            db.execute(
                "UPDATE request_history SET token_repair_last_at=?, token_repair_attempts=?, "
                f"token_repair_due=? WHERE {pending}", (now, attempts + 1, now + retry, thread, cutoff),
            )
        try:
            status = repair_rollout(thread, evidence)
        except Exception:
            # A failed repair must not stop other sessions or expose transcript data.
            status = "failed"
        if status != "pending":
            with db:
                # Signals arriving during repair belong to the next batch.
                db.execute(
                    "UPDATE request_history SET token_repair_status=?, token_repair_due=NULL "
                    f"WHERE {pending} AND token_repair_last_at=?", (status, thread, cutoff, now),
                )
    return _INTERVAL


async def _run(path: Path, retention: float, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            delay = await asyncio.to_thread(repair_next, path, retention)
        except (OSError, sqlite3.Error, ValueError, TypeError):
            delay = _INTERVAL
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
        except TimeoutError:
            pass


@asynccontextmanager
async def repair_worker(path: Path | None, retention: float):
    if path is None:
        yield
        return
    stop = asyncio.Event()
    worker = asyncio.create_task(_run(path, retention, stop))
    try:
        yield
    finally:
        stop.set()
        await worker
