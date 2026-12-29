"""Local request evidence, retained until explicitly cleared."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
import threading
import time
import contextlib
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any, Mapping


DEFAULT_DEBUG_PAGE_LIMIT = 300
DEFAULT_REQUEST_DEBUG_BODY_BYTES = 16 * 1024 * 1024
ATTEMPTS_PER_PAGE = 50
ATTEMPT_PAGE_BYTES = 32 * 1024 * 1024
REQUEST_DEBUG_FLUSH_BYTES = 64 * 1024
REQUEST_DEBUG_FLUSH_INTERVAL_SECONDS = 0.25
_SENSITIVE_HEADER_RE = re.compile(
    r"(?i)(authorization|api[-_ ]?key|access[-_ ]?token|token|secret|cookie|set-cookie)"
)
_QUERY_SECRET_RE = re.compile(
    r"(?i)((?:^|[?&])(?:api[-_]?key|access[-_]?token|token|key|secret)=)[^&\s]+"
)


def _safe_headers(headers: Mapping[str, Any] | None) -> dict[str, str]:
    if not headers:
        return {}
    result: dict[str, str] = {}
    for key, value in headers.items():
        name = str(key)
        result[name] = "<redacted>" if _SENSITIVE_HEADER_RE.search(name) else str(value)
    return result


def _safe_url(url: str) -> str:
    return _QUERY_SECRET_RE.sub(r"\1<redacted>", str(url))


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _bounded_body(body: bytes | bytearray | memoryview | None, limit: int) -> tuple[bytes, bool]:
    raw = bytes(body or b"")
    bounded = max(1, int(limit))
    return raw[:bounded], len(raw) > bounded


def _body_payload(body: bytes | None, truncated: bool) -> dict[str, Any]:
    raw = body.encode("utf-8") if isinstance(body, str) else bytes(body or b"")
    payload: dict[str, Any] = {
        "encoding": "base64",
        "base64": base64.b64encode(raw).decode("ascii"),
        "bytes": len(raw),
        "truncated": bool(truncated),
    }
    try:
        payload["text"] = raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    return payload


class RequestDebugStore:
    """Keep local request evidence with bounded bodies and paged reads."""

    def __init__(
        self,
        path: Path,
        *,
        service_id: str = "proxy",
        page_limit: int = DEFAULT_DEBUG_PAGE_LIMIT,
        max_body_bytes: int = DEFAULT_REQUEST_DEBUG_BODY_BYTES,
        initialize: bool = True,
    ) -> None:
        self.path = path.expanduser().resolve()
        self.service_id = str(service_id)[:32]
        self.run_id = uuid.uuid4().hex[:64]
        self.page_limit = max(1, int(page_limit))
        self.max_body_bytes = max(1024, int(max_body_bytes))
        self._lock = threading.RLock()
        self._batch_local = threading.local()
        self._identity = None
        if initialize:
            self._initialize()

    def _connect(self) -> sqlite3.Connection:
        batched = getattr(self._batch_local, "connection", None)
        if batched is not None:
            return _BorrowedConnection(batched)
        with self._lock:
            if self._identity is None or self._identity != self._file_identity():
                self._initialize()
            return self._open()

    def _file_identity(self):
        try:
            info = self.path.stat()
        except FileNotFoundError:
            return None
        return (info.st_dev, info.st_ino) if info.st_size else None

    def _open(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @contextlib.contextmanager
    def write_batch(self):
        """Run nested operations in one writer transaction."""
        with self._lock, closing(self._connect()) as connection, connection:
            self._batch_local.connection = connection
            try:
                yield
            finally:
                self._batch_local.connection = None

    def session_context_at(self, thread_id: str, started_at: float, model: str) -> dict[str, str]:
        """Read only bounded metadata from a uniquely matched retained request."""
        from local_proxy.session_attribution import clean_context, request_context

        # Backfill must not open a missing database for writing or run migrations.
        if not self.path.is_file():
            return {}
        with self._lock, closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as connection:
            rows = connection.execute(
                "SELECT substr(request_headers_json, 1, 262145) FROM debug_requests "
                "WHERE thread_id = ? AND model = ? AND started_at BETWEEN ? AND ? LIMIT 2",
                (thread_id, model, started_at - 0.5, started_at + 0.5),
            ).fetchall()
        if len(rows) != 1 or not isinstance(rows[0][0], str) or len(rows[0][0]) > 262144:
            return {}
        try:
            headers = json.loads(rows[0][0])
            return clean_context(request_context(headers)) if isinstance(headers, dict) else {}
        except (TypeError, ValueError):
            return {}

    @staticmethod
    def _key(run_id: str, request_id: int) -> str:
        return f"{str(run_id)[:64]}:{int(request_id)}"

    def _initialize(self) -> None:
        with self._lock, closing(self._open()) as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            self._prepare_schema(connection)
            self._identity = self._file_identity()

    def _prepare_schema(self, connection: sqlite3.Connection) -> None:
        with connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS debug_requests (
                    request_key TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    request_id INTEGER NOT NULL,
                    service_id TEXT NOT NULL,
                    started_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    finished_at REAL,
                    method TEXT NOT NULL,
                    path TEXT NOT NULL,
                    query TEXT,
                    thread_id TEXT,
                    session_name TEXT,
                    model TEXT,
                    upstream_model TEXT,
                    reasoning_effort TEXT,
                    provider_id TEXT,
                    phase TEXT NOT NULL,
                    state TEXT NOT NULL,
                    status_code INTEGER,
                    outcome TEXT,
                    error_kind TEXT,
                    error_summary TEXT,
                    request_headers_json TEXT NOT NULL,
                    request_body BLOB,
                    request_body_truncated INTEGER NOT NULL DEFAULT 0,
                    body_capture_state TEXT NOT NULL DEFAULT 'pending',
                    exception_type TEXT,
                    exception_message TEXT
                );
                CREATE INDEX IF NOT EXISTS debug_requests_started_at
                    ON debug_requests(started_at DESC);
                CREATE INDEX IF NOT EXISTS debug_requests_thread_id
                    ON debug_requests(thread_id, started_at DESC);
                CREATE INDEX IF NOT EXISTS debug_requests_running
                    ON debug_requests(request_key) WHERE state='running';
                CREATE TABLE IF NOT EXISTS debug_attempts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_key TEXT NOT NULL,
                    attempt INTEGER NOT NULL,
                    started_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    finished_at REAL,
                    provider_id TEXT NOT NULL,
                    url TEXT NOT NULL,
                    request_headers_json TEXT NOT NULL,
                    request_body BLOB,
                    request_body_truncated INTEGER NOT NULL DEFAULT 0,
                    response_status_code INTEGER,
                    response_headers_json TEXT,
                    response_body BLOB,
                    response_body_truncated INTEGER NOT NULL DEFAULT 0,
                    forwarded_body BLOB,
                    forwarded_body_truncated INTEGER NOT NULL DEFAULT 0,
                    state TEXT NOT NULL,
                    error_kind TEXT,
                    error_summary TEXT,
                    UNIQUE(request_key, attempt)
                );
                CREATE INDEX IF NOT EXISTS debug_attempts_request_key
                    ON debug_attempts(request_key, attempt);
                CREATE TABLE IF NOT EXISTS debug_request_payloads (
                    request_key TEXT NOT NULL,
                    digest BLOB NOT NULL,
                    attempt_id INTEGER NOT NULL,
                    PRIMARY KEY(request_key, digest)
                ) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS debug_body_chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_key TEXT NOT NULL,
                    attempt_id INTEGER NOT NULL,
                    direction TEXT NOT NULL,
                    data BLOB NOT NULL
                );
                CREATE INDEX IF NOT EXISTS debug_chunks_attempt
                    ON debug_body_chunks(attempt_id, direction, id);
                CREATE INDEX IF NOT EXISTS debug_chunks_request ON debug_body_chunks(request_key);
                """
            )
            attempt_columns = {
                str(row[1])
                for row in connection.execute("PRAGMA table_info(debug_attempts)")
            }
            if "forwarded_body" not in attempt_columns:
                connection.execute("ALTER TABLE debug_attempts ADD COLUMN forwarded_body BLOB")
            if "request_body_ref" not in attempt_columns:
                connection.execute("ALTER TABLE debug_attempts ADD COLUMN request_body_ref INTEGER")
            if "forwarded_body_truncated" not in attempt_columns:
                connection.execute(
                    "ALTER TABLE debug_attempts ADD COLUMN forwarded_body_truncated INTEGER NOT NULL DEFAULT 0"
                )
            request_columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(debug_requests)")}
            if "body_bytes" not in request_columns:
                connection.execute("ALTER TABLE debug_requests ADD COLUMN body_bytes INTEGER NOT NULL DEFAULT 0")
                connection.execute("UPDATE debug_requests SET body_bytes=COALESCE(length(CAST(request_body AS BLOB)),0)")
            if "capture_error" not in request_columns:
                connection.execute("ALTER TABLE debug_requests ADD COLUMN capture_error TEXT")
            for field, declaration in (
                ("body_capture_state", "TEXT NOT NULL DEFAULT 'unknown'"),
                ("exception_type", "TEXT"),
                ("exception_message", "TEXT"),
            ):
                if field not in request_columns:
                    connection.execute(f"ALTER TABLE debug_requests ADD COLUMN {field} {declaration}")
            for field in ("body_bytes", "response_bytes", "forwarded_bytes"):
                if field not in attempt_columns:
                    connection.execute(f"ALTER TABLE debug_attempts ADD COLUMN {field} INTEGER NOT NULL DEFAULT 0")
                    old_field = {"body_bytes": "request_body", "response_bytes": "response_body", "forwarded_bytes": "forwarded_body"}[field]
                    connection.execute(f"UPDATE debug_attempts SET {field}=COALESCE(length(CAST({old_field} AS BLOB)),0)")
            if connection.execute("SELECT 1 FROM debug_requests WHERE state='running' LIMIT 1").fetchone():
                now = time.time()
                # Only touch unfinished attempts for these parents, not all
                # interrupted history or orphaned attempts from earlier builds.
                connection.execute(
                    """
                    UPDATE debug_attempts
                    SET updated_at = ?, finished_at = COALESCE(finished_at, ?),
                        state = 'interrupted', error_kind = 'process_restarted',
                        error_summary = '本地中转在调试记录完成前退出或重启'
                    WHERE state='running' AND request_key IN
                        (SELECT request_key FROM debug_requests WHERE state='running')
                    """,
                    (now, now),
                )
                connection.execute(
                    """
                    UPDATE debug_requests
                    SET updated_at = ?, finished_at = COALESCE(finished_at, ?),
                        state = 'interrupted', outcome = 'interrupted',
                        error_kind = 'process_restarted',
                        error_summary = '本地中转在调试记录完成前退出或重启'
                    WHERE state = 'running'
                    """,
                    (now, now),
                )
            # Cover metadata reads without walking legacy multi-megabyte BLOB rows.
            connection.execute("CREATE INDEX IF NOT EXISTS debug_requests_retention_meta ON debug_requests(started_at DESC,request_key DESC,body_bytes)")
            connection.execute("CREATE INDEX IF NOT EXISTS debug_attempts_retention_meta ON debug_attempts(request_key,body_bytes,response_bytes,forwarded_bytes)")

    def clear(self) -> None:
        """Replace this database with a small empty schema under an exclusive lock."""
        def check_backup(status, remaining, total):
            if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise sqlite3.OperationalError("debug database is busy")

        with self._lock:
            if self._file_identity() is None:
                self._identity = None
                return
            # DELETE leaves the space allocated. A backup from an empty database
            # truncates the destination without making a second large file.
            with closing(self._open()) as dest, closing(sqlite3.connect(":memory:")) as empty:
                dest.execute("PRAGMA busy_timeout=1500")
                dest.execute("PRAGMA locking_mode=EXCLUSIVE")
                dest.execute("BEGIN EXCLUSIVE")
                dest.commit()
                tables = {row[0] for row in dest.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT GLOB 'sqlite_*'"
                )}
                allowed = {"debug_requests", "debug_attempts", "debug_body_chunks", "debug_request_payloads"}
                columns = {row[1] for row in dest.execute("PRAGMA table_info(debug_requests)")}
                if (not {"debug_requests", "debug_attempts"} <= tables <= allowed
                        or not {"request_key", "request_id", "request_headers_json", "request_body"} <= columns):
                    raise sqlite3.DatabaseError("not a dedicated debug store")
                page_size = int(dest.execute("PRAGMA page_size").fetchone()[0])
                empty.execute(f"PRAGMA page_size={page_size}")
                self._prepare_schema(empty)
                empty.backup(dest, progress=check_backup)
                dest.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            self._identity = None

    def is_empty_schema(self) -> bool:
        """Recognize a cleared database after restart without running migrations."""
        try:
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
                # Older builds could leave attempts or chunks without parents.
                # A single index lookup per table suffices. Never fetch a body.
                return not db.execute("""
                    SELECT EXISTS(SELECT 1 FROM debug_requests)
                        OR EXISTS(SELECT 1 FROM debug_attempts)
                        OR EXISTS(SELECT 1 FROM debug_body_chunks)
                        OR EXISTS(SELECT 1 FROM debug_request_payloads)
                """).fetchone()[0]
        except sqlite3.Error:
            # Older schemas, occupied or invalid files cannot be assumed empty.
            return False

    def interrupt_captures(self, message: str) -> int:
        """Close partial logs on a disk pause without changing proxy requests."""
        with self._lock:
            if self._identity is None or self._identity != self._file_identity():
                return 0
            now = time.time()
            with closing(self._connect()) as connection, connection:
                connection.execute("""
                    UPDATE debug_attempts SET updated_at=?, finished_at=?, state='incomplete',
                        error_summary=? WHERE state='running' AND request_key IN
                        (SELECT request_key FROM debug_requests WHERE state='running')
                """, (now, now, message))
                return connection.execute("""
                    UPDATE debug_requests SET updated_at=?, finished_at=?, state='incomplete',
                        phase='logging_incomplete', capture_error=? WHERE state='running'
                """, (now, now, message)).rowcount

    def start_request(
        self,
        *,
        run_id: str,
        request_id: int,
        service_id: str | None = None,
        started_at: float,
        method: str,
        path: str,
        query: str,
        thread_id: str | None,
        session_name: str,
        headers: Mapping[str, Any] | None,
    ) -> "RequestDebugSession":
        key = self._key(run_id, request_id)
        now = time.time()
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO debug_requests (
                    request_key, run_id, request_id, service_id, started_at, updated_at,
                    method, path, query, thread_id, session_name, phase, state,
                    request_headers_json, request_body, body_capture_state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'accepted', 'running', ?, ?, 'pending')
                ON CONFLICT(request_key) DO UPDATE SET updated_at = excluded.updated_at
                """,
                (
                    key,
                    str(run_id)[:64],
                    int(request_id),
                    str(service_id or self.service_id)[:32],
                    float(started_at),
                    now,
                    str(method)[:20],
                    _safe_url(path),
                    _safe_url(query),
                    thread_id,
                    str(session_name or "未知会话")[:240],
                    _json(_safe_headers(headers)),
                    sqlite3.Binary(b""),
                ),
            )
        return RequestDebugSession(self, key)

    def update_request(self, key: str, **fields: Any) -> None:
        allowed = {
            "phase", "state", "finished_at", "status_code", "outcome", "error_kind",
            "error_summary", "provider_id", "model", "upstream_model", "reasoning_effort",
            "thread_id", "session_name",
            "capture_error",
            "body_capture_state", "exception_type", "exception_message",
        }
        assignments: list[str] = ["updated_at = ?"]
        values: list[Any] = [time.time()]
        for name, value in fields.items():
            if name not in allowed:
                continue
            assignments.append(f"{name} = ?")
            if value is None:
                values.append(None)
            elif name == "finished_at":
                values.append(float(value))
            elif name == "status_code":
                values.append(int(value))
            else:
                values.append(str(value)[:1000])
        values.append(key)
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute(
                f"UPDATE debug_requests SET {', '.join(assignments)} WHERE request_key = ?",
                values,
            )

    def update_request_body(
        self,
        key: str,
        body: bytes,
        *,
        truncated: bool = False,
    ) -> None:
        bounded, body_truncated = _bounded_body(body, self.max_body_bytes)
        body_truncated = body_truncated or bool(truncated)
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute(
                "UPDATE debug_requests SET updated_at = ?, request_body = ?, request_body_truncated = ?, body_bytes=?, body_capture_state='complete' WHERE request_key = ?",
                (time.time(), sqlite3.Binary(bounded), int(body_truncated), len(bounded), key),
            )

    def set_request_body_capture_state(self, key: str, state: str) -> None:
        if state not in {"complete", "partial", "failed", "too_large"}:
            raise ValueError("invalid request body capture state")
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute(
                "UPDATE debug_requests SET updated_at = ?, body_capture_state = ? WHERE request_key = ?",
                (time.time(), state, key),
            )

    def start_attempt(
        self,
        key: str,
        *,
        attempt: int,
        provider_id: str,
        url: str,
        headers: Mapping[str, Any] | None,
        body: bytes,
        started_at: float | None = None,
    ) -> "RequestDebugAttempt":
        bounded, truncated = _bounded_body(body, self.max_body_bytes)
        now = time.time() if started_at is None else float(started_at)
        with self._lock, closing(self._connect()) as connection, connection:
            # Clearing or externally removing the parent invalidates late retries.
            if not connection.execute("SELECT 1 FROM debug_requests WHERE request_key=?", (key,)).fetchone():
                return RequestDebugAttempt(self, key, -1, self.max_body_bytes)
            digest = hashlib.sha256(bounded).digest()
            previous = connection.execute(
                "SELECT attempt_id FROM debug_request_payloads WHERE request_key=? AND digest=?",
                (key, digest),
            ).fetchone()
            row = connection.execute(
                """
                INSERT INTO debug_attempts (
                    request_key, attempt, started_at, updated_at, provider_id, url,
                    request_headers_json, request_body, request_body_ref, request_body_truncated, body_bytes, state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'running')
                ON CONFLICT(request_key, attempt) DO NOTHING RETURNING id
                """,
                (
                    key,
                    int(attempt),
                    now,
                    now,
                    str(provider_id)[:240],
                    _safe_url(url),
                    _json(_safe_headers(headers)),
                    None if previous else sqlite3.Binary(bounded),
                    previous[0] if previous else None,
                    int(truncated),
                    len(bounded),
                ),
            ).fetchone()
            if row is None:
                # Duplicate notifications never associate a different digest
                # with a previously stored attempt.
                existing = connection.execute(
                    "SELECT id FROM debug_attempts WHERE request_key=? AND attempt=?", (key, int(attempt))
                ).fetchone()
                return RequestDebugAttempt(self, key, int(existing[0]), self.max_body_bytes)
            attempt_id = int(row[0])
            if not previous:
                connection.execute(
                    "INSERT OR IGNORE INTO debug_request_payloads(request_key,digest,attempt_id) VALUES(?,?,?)",
                    (key, digest, attempt_id),
                )
            connection.execute(
                "UPDATE debug_requests SET updated_at = ?, provider_id = ?, phase = ? WHERE request_key = ?",
                (now, str(provider_id)[:240], "connecting", key),
            )
        return RequestDebugAttempt(self, key, attempt_id, self.max_body_bytes)

    def set_attempt_response(
        self,
        key: str,
        attempt_id: int,
        *,
        status_code: int,
        headers: Mapping[str, Any] | None,
    ) -> None:
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute(
                """
                UPDATE debug_attempts
                SET updated_at = ?, response_status_code = ?, response_headers_json = ?
                WHERE id = ? AND request_key = ?
                """,
                (time.time(), int(status_code), _json(_safe_headers(headers)), int(attempt_id), key),
            )

    def append_attempt_response(self, key: str, attempt_id: int, data: bytes) -> None:
        self._append_chunk(key, attempt_id, data, "response")

    def append_attempt_forwarded(self, key: str, attempt_id: int, data: bytes) -> None:
        self._append_chunk(key, attempt_id, data, "forwarded")

    def _append_chunk(self, key: str, attempt_id: int, data: bytes, direction: str) -> None:
        if not data:
            return
        with self._lock, closing(self._connect()) as connection, connection:
            row = connection.execute(
                f"SELECT {direction}_bytes, {direction}_body_truncated FROM debug_attempts WHERE id = ? AND request_key = ?",
                (int(attempt_id), key),
            ).fetchone()
            if row is None:
                return
            current = int(row[0] or 0)
            remaining = max(0, self.max_body_bytes - current)
            piece = bytes(data[:remaining])
            truncated = bool(row[1]) or len(data) > len(piece)
            if piece:
                connection.execute(
                    "INSERT INTO debug_body_chunks(request_key,attempt_id,direction,data) VALUES(?,?,?,?)",
                    (key, int(attempt_id), direction, sqlite3.Binary(piece)),
                )
            connection.execute(
                f"UPDATE debug_attempts SET updated_at=?, {direction}_bytes=?, {direction}_body_truncated=? WHERE id=? AND request_key=?",
                (time.time(), current + len(piece), int(truncated), int(attempt_id), key),
            )

    def finish_attempt(self, key: str, attempt_id: int, **fields: Any) -> None:
        allowed = {"finished_at", "state", "error_kind", "error_summary"}
        assignments = ["updated_at = ?"]
        values: list[Any] = [time.time()]
        for name, value in fields.items():
            if name in allowed:
                assignments.append(f"{name} = ?")
                if value is None:
                    values.append(None)
                elif name == "finished_at":
                    values.append(float(value))
                else:
                    values.append(str(value)[:1000])
        values.extend((int(attempt_id), key))
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute(
                f"UPDATE debug_attempts SET {', '.join(assignments)} WHERE id = ? AND request_key = ?",
                values,
            )

    def list(self, *, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        return self.page(limit=limit, offset=offset)["items"]

    def page(self, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        bounded = max(1, min(int(limit), self.page_limit))
        with self._lock, closing(self._connect()) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """
                SELECT request_key, run_id, request_id, service_id, started_at, updated_at,
                       finished_at, thread_id, session_name, model, upstream_model,
                       reasoning_effort, provider_id, phase, state, status_code, outcome,
                       error_kind, error_summary, body_bytes AS request_body_bytes,
                       request_body_truncated, capture_error, body_capture_state,
                       exception_type, exception_message
                FROM debug_requests ORDER BY started_at DESC, request_key DESC LIMIT ? OFFSET ?
                """,
                (bounded + 1, offset),
            ).fetchall()
        return {"items": [self._request_summary(row) for row in rows[:bounded]],
                "next_offset": offset + bounded if len(rows) > bounded else None}

    @staticmethod
    def _request_summary(row: sqlite3.Row) -> dict[str, Any]:
        body_bytes = (
            row["request_body_bytes"]
            if "request_body_bytes" in row.keys()
            else row["body_bytes"]
        )
        return {
            "debug_id": str(row["request_key"]),
            "run_id": str(row["run_id"]),
            "request_id": int(row["request_id"]),
            "service_id": str(row["service_id"]),
            "started_at": round(float(row["started_at"]) * 1000),
            "updated_at": round(float(row["updated_at"]) * 1000),
            "finished_at": None if row["finished_at"] is None else round(float(row["finished_at"]) * 1000),
            "thread_id": row["thread_id"],
            "session_name": row["session_name"],
            "model": row["model"],
            "upstream_model": row["upstream_model"],
            "reasoning_effort": row["reasoning_effort"],
            "provider_id": row["provider_id"],
            "phase": row["phase"],
            "state": row["state"],
            "status_code": row["status_code"],
            "outcome": row["outcome"],
            "error_kind": row["error_kind"],
            "error_summary": row["error_summary"],
            "request_body_bytes": int(body_bytes or 0),
            "request_body_truncated": bool(row["request_body_truncated"]),
            "capture_error": row["capture_error"],
            "body_capture_state": row["body_capture_state"] if "body_capture_state" in row.keys() else "unknown",
            "exception_type": row["exception_type"] if "exception_type" in row.keys() else None,
            "exception_message": row["exception_message"] if "exception_message" in row.keys() else None,
        }

    def get(self, debug_id: str, *, attempt_offset: int = 0) -> dict[str, Any] | None:
        key = str(debug_id)[:100]
        with self._lock, closing(self._connect()) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN")
            request = connection.execute(
                "SELECT * FROM debug_requests WHERE request_key = ?",
                (key,),
            ).fetchone()
            if request is None:
                return None
            # Long retries can reference the same payload thousands of times.
            # Bound the expanded response as well as the number of attempts.
            attempts = []
            next_offset = None
            expanded = 0
            for meta in connection.execute(
                "SELECT id,body_bytes+response_bytes+forwarded_bytes AS size FROM debug_attempts "
                "WHERE request_key=? ORDER BY attempt ASC LIMIT ? OFFSET ?",
                (key, ATTEMPTS_PER_PAGE + 1, attempt_offset),
            ):
                if attempts and (len(attempts) >= ATTEMPTS_PER_PAGE or expanded + meta["size"] > ATTEMPT_PAGE_BYTES):
                    next_offset = attempt_offset + len(attempts)
                    break
                expanded += meta["size"]
                row = dict(connection.execute("SELECT * FROM debug_attempts WHERE id=?", (meta["id"],)).fetchone())
                if row["request_body_ref"] is not None:
                    source = connection.execute(
                        "SELECT request_body FROM debug_attempts WHERE id=? AND request_key=?",
                        (row["request_body_ref"], key),
                    ).fetchone()
                    if source is None:
                        raise sqlite3.DatabaseError("missing debug payload")
                    row["request_body"] = source[0]
                attempts.append(row)
                for direction in ("response", "forwarded"):
                    legacy = row[direction + "_body"] or b""
                    legacy = legacy.encode("utf-8") if isinstance(legacy, str) else bytes(legacy)
                    pieces = connection.execute(
                        "SELECT data FROM debug_body_chunks WHERE attempt_id=? AND direction=? ORDER BY id",
                        (row["id"], direction),
                    ).fetchall()
                    row[direction + "_body"] = legacy + b"".join(bytes(piece[0]) for piece in pieces)
        result = self._request_summary(request)
        result.update(
            {
                "method": request["method"],
                "path": request["path"],
                "query": request["query"],
                "request_headers": json.loads(request["request_headers_json"] or "{}"),
                "request_body": _body_payload(request["request_body"], bool(request["request_body_truncated"])),
                "next_attempt_offset": next_offset,
                "attempts": [
                    {
                        "attempt": int(row["attempt"]),
                        "started_at": round(float(row["started_at"]) * 1000),
                        "updated_at": round(float(row["updated_at"]) * 1000),
                        "finished_at": None if row["finished_at"] is None else round(float(row["finished_at"]) * 1000),
                        "provider_id": row["provider_id"],
                        "url": row["url"],
                        "request_headers": json.loads(row["request_headers_json"] or "{}"),
                        "request_body": _body_payload(row["request_body"], bool(row["request_body_truncated"])),
                        "response_status_code": row["response_status_code"],
                        "response_headers": json.loads(row["response_headers_json"] or "{}"),
                        "response_body": _body_payload(row["response_body"], bool(row["response_body_truncated"])),
                        "forwarded_body": _body_payload(row["forwarded_body"], bool(row["forwarded_body_truncated"])),
                        "state": row["state"],
                        "error_kind": row["error_kind"],
                        "error_summary": row["error_summary"],
                    }
                    for row in attempts
                ],
            }
        )
        return result


class _BorrowedConnection:
    """A nested store operation participates in the writer's transaction."""
    def __init__(self, connection):
        object.__setattr__(self, "connection", connection)

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def __enter__(self):
        return self.connection

    def __exit__(self, *args):
        return False

    def close(self):
        pass


class RequestDebugSession:
    def __init__(self, store: RequestDebugStore, key: str) -> None:
        self.store = store
        self.key = key

    def update(self, **fields: Any) -> None:
        self.store.update_request(self.key, **fields)

    def body(self, value: bytes, *, truncated: bool = False) -> None:
        self.store.update_request_body(self.key, value, truncated=truncated)

    def body_capture_state(self, state: str) -> None:
        self.store.set_request_body_capture_state(self.key, state)

    def attempt(self, **kwargs: Any) -> "RequestDebugAttempt":
        return self.store.start_attempt(self.key, **kwargs)

    def finish(self, **fields: Any) -> None:
        self.store.update_request(self.key, **fields)


class RequestDebugAttempt:
    def __init__(self, store: RequestDebugStore, key: str, attempt_id: int, max_body_bytes: int) -> None:
        self.store = store
        self.key = key
        self.attempt_id = attempt_id
        self.max_body_bytes = max_body_bytes
        self._pending = bytearray()
        self._pending_forwarded = bytearray()
        self._last_flush_at = time.monotonic()
        self._finished = attempt_id < 0

    def response(self, data: bytes) -> None:
        if self._finished or not data:
            return
        self._pending.extend(data)

    def forwarded(self, data: bytes) -> None:
        if self._finished or not data:
            return
        self._pending_forwarded.extend(data)

    def should_flush(self) -> bool:
        return bool(self._pending or self._pending_forwarded) and (
            len(self._pending) >= REQUEST_DEBUG_FLUSH_BYTES
            or time.monotonic() - self._last_flush_at >= REQUEST_DEBUG_FLUSH_INTERVAL_SECONDS
        )

    def flush(self) -> None:
        if not self._pending or self._finished:
            payload = b""
        else:
            payload = bytes(self._pending)
            self._pending.clear()
        forwarded = bytes(self._pending_forwarded)
        self._pending_forwarded.clear()
        self._last_flush_at = time.monotonic()
        if payload:
            self.store.append_attempt_response(self.key, self.attempt_id, payload)
        if forwarded:
            self.store.append_attempt_forwarded(self.key, self.attempt_id, forwarded)

    def set_response(self, *, status_code: int, headers: Mapping[str, Any] | None) -> None:
        if not self._finished:
            self.store.set_attempt_response(self.key, self.attempt_id, status_code=status_code, headers=headers)

    def finish(self, *, state: str, error_kind: str | None = None, error_summary: str | None = None,
               finished_at: float | None = None) -> None:
        if self._finished:
            return
        self.flush()
        self._finished = True
        self.store.finish_attempt(
            self.key,
            self.attempt_id,
            finished_at=time.time() if finished_at is None else float(finished_at),
            state=state,
            error_kind=error_kind,
            error_summary=error_summary,
        )
