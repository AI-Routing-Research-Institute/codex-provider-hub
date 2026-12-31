from __future__ import annotations

import asyncio
import email.utils
import gzip
import hashlib
import io
import json
import math
import re
import sqlite3
import threading
import time
import traceback
import uuid
import zlib
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, replace
from contextlib import AsyncExitStack, asynccontextmanager, closing, suppress
from functools import partial
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit, urlunsplit

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from starlette.background import BackgroundTask

from local_proxy.control_ui import (
    CONTROL_ASSET_DIR,
    CONTROL_INDEX,
    resolve_control_asset,
)
from local_proxy.diagnostics import DiagnosticLog, EventLoopWatchdog
from local_proxy.debug_control import register_debug_routes
from local_proxy.client_sources import ClientSourceStore, register_source_routes
from local_proxy.network_access import ProxyNetworkMiddleware
from local_proxy.request_debug import RequestDebugAttempt, RequestDebugSession, RequestDebugStore
from local_proxy.request_reasoning import (
    RequestReasoning, explicit_codex_client, normalize_effort, reasoning_tooltip, request_reasoning,
)
from local_proxy.codex_compaction import compaction_threshold, is_compaction_request
from local_proxy.codex_role_settings import (
    PROVIDER_ROLES, RoleModelSettings, apply_role_model_settings,
    normalize_role_model_settings, role_model_options,
)
from local_proxy.codex_session_tokens import session_token_summary
from local_proxy.codex_subagent_session import SubagentSession
from local_proxy.codex_token_repair import (
    ensure_repair_schema, repair_status, repair_worker, request_repair_fields,
)
from local_proxy.protocols.responses_compaction import CompactionAdjustment, CompactionSignal
from local_proxy.protocols.responses_history import (
    ConversationTurnLimit, count_conversation_turns, limit_conversation_history, recover_oversized_history,
)
from local_proxy.protocols.responses_reasoning import (
    _sse_event_commits_response, _sse_event_payload, defer_reasoning,
)
from local_proxy.masking import MaskingService, restore_response
from local_proxy.response_models import (
    MAX_UPSTREAM_RESPONSE_MODEL_CHARS,
    UpstreamResponseModelObserver,
    upstream_model_mismatch,
)
from local_proxy.session_attribution import (
    ATTRIBUTION_COLUMNS, classify, clean_context, context_values, decode_context,
    display_attribution, request_context,
)


try:
    import tiktoken
except ImportError:  # The desktop installer installs it; keep diagnostics importable.
    tiktoken = None


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 17890
DEFAULT_DATABASE = Path.home() / ".cc-switch" / "cc-switch.db"
MAX_REQUEST_BODY_BYTES = 64 * 1024 * 1024
RETRY_ERROR_BODY_BYTES = 4 * 1024
RETRY_ERROR_HISTORY_LIMIT = 5


RETRY_ERROR_MESSAGE_CHARS = 220
RETRY_ERROR_READ_TIMEOUT_SECONDS = 0.25
PRE_RESPONSE_DISCONNECT_GRACE_SECONDS = 0.1
INPUT_ITEM_ID_COMPATIBILITY_TTL_SECONDS = 24 * 3600
INPUT_ITEM_ID_COMPATIBILITY_MAX_ENTRIES = 4096
MAX_INPUT_ITEM_ID_REPAIRS_PER_REQUEST = 8
HTML_ERROR_CONTENT_TYPES = frozenset({"text/html", "application/xhtml+xml"})
HISTORY_FILTERS = {
    "all", "succeeded", "failed", "first_success", "recovered", "retried", "cancelled", "stopped", "slow",
}
RECOVERY_HISTORY_HOURS = 24
RECOVERY_HISTORY_API_LIMIT = 500
RECOVERY_HISTORY_CLEANUP_INTERVAL_SECONDS = 3600
USAGE_HISTORY_PAGE_LIMIT = 50
REQUEST_HISTORY_HOURS = 7 * 24
REQUEST_HISTORY_CLEANUP_INTERVAL_SECONDS = 3600
REQUEST_HISTORY_PAGE_LIMIT = 50
REQUEST_HISTORY_WINDOWS = {"1h", "6h", "24h", "7d", "custom"}
_UNSET = object()
UPSTREAM_STREAM_IDLE_TIMEOUT_SECONDS = 120.0
UPSTREAM_RESPONSE_HEADERS_TIMEOUT_SECONDS = 120.0


class RequestBodyError(ValueError):
    """A request rejection with a safe, client-facing error message."""

    def __init__(self, status_code: int, kind: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.kind = kind


class RequestBodyTooLargeError(RequestBodyError):
    """Request body exceeded the proxy's configured read limit."""

    def __init__(self) -> None:
        super().__init__(413, "request_too_large", "请求体超过本地中转允许的大小")


SSE_RETRY_EVENT_PARSE_BYTES = 256 * 1024
SSE_RETRY_PREFLIGHT_BYTES = 8 * 1024 * 1024
SSE_RETRY_MARKER_TAIL_BYTES = 512
USAGE_RESPONSE_BUFFER_BYTES = 8 * 1024 * 1024
USAGE_WINDOWS = {"today", "24h", "7d", "30d", "all", "custom"}
TIMELINE_MAX_CUSTOM_SECONDS = 90 * 24 * 3600
TIMELINE_HOURLY_SPAN_SECONDS = 48 * 3600
TIMELINE_BUCKET_FIELDS = (
    "request_count",
    "successful_requests",
    "failed_requests",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "cached_tokens",
    "reasoning_tokens",
)
HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}
REQUEST_HEADERS_TO_REPLACE = HOP_BY_HOP_HEADERS | {
    "authorization",
    "x-api-key",
    "content-length",
    "host",
}
CODEX_TURN_METADATA_HEADER = "x-codex-turn-metadata"
MAX_CODEX_TURN_METADATA_CHARS = 32 * 1024
RESPONSE_HEADERS_TO_DROP = HOP_BY_HOP_HEADERS | {"content-length"}
RETRYABLE_STATUS_CODES = {402, 403, 500, 502, 503, 504}
DEFAULT_CIRCUIT_COOLDOWN_SECONDS = 300.0
MAX_CIRCUIT_COOLDOWN_SECONDS = 1800.0
SENSITIVE_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(authorization|api[-_ ]?key|access[-_ ]?token|token|secret)\b"
    r"[\"']?(\s*[:=]\s*)[\"']?(?:bearer\s+)?[^\s,;\"'}]+[\"']?"
)
BEARER_TOKEN_RE = re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/=-]+")
SECRET_QUERY_RE = re.compile(
    r"(?i)([?&](?:api[-_]?key|access[-_]?token|token|key|secret)=)[^&\s]+"
)
OPENAI_STYLE_KEY_RE = re.compile(r"\bsk-[a-zA-Z0-9_-]{8,}\b")
SSE_FAILURE_MARKER_RE = re.compile(
    rb"(?:\bevent\s*:\s*(?:response\.)?failed\b|"
    rb'(?<!\\)"type"\s*:\s*"(?:response\.)?failed"|'
    rb'(?<!\\)"status"\s*:\s*"failed"|'
    rb'(?<!\\)"error"\s*:\s*(?:\{|"))',
    re.IGNORECASE,
)
INPUT_ITEM_ID_ERROR_PARAM_RE = re.compile(r"^input\[(0|[1-9][0-9]*)\]\.id$")
class UpstreamStreamIdleTimeout(TimeoutError):
    """Raised when an upstream response produces no bytes for too long."""


class UpstreamResponseHeadersTimeout(TimeoutError):
    """Raised when an upstream response does not arrive in time."""


class RuntimeDiagnostics:
    """Small thread-safe snapshot of event-loop and request pressure."""

    def __init__(
        self,
        *,
        heartbeat_interval_seconds: float = 0.5,
        diagnostic_log_path: Path | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self.heartbeat_interval_seconds = float(heartbeat_interval_seconds)
        self._last_heartbeat_at = 0.0
        self._last_heartbeat_monotonic = 0.0
        self._last_lag_ms = 0.0
        self._max_lag_ms = 0.0
        self._watchdog_event_count = 0
        self._last_watchdog_at = 0.0
        self._last_watchdog_stall_ms = 0.0
        self._diagnostic_log_path = (
            str(diagnostic_log_path.expanduser().resolve())
            if diagnostic_log_path is not None
            else None
        )

    def arm(self) -> None:
        with self._lock:
            self._last_heartbeat_at = time.time()
            self._last_heartbeat_monotonic = time.monotonic()

    def observe_heartbeat(self, lag_ms: float) -> None:
        with self._lock:
            self._last_heartbeat_at = time.time()
            self._last_heartbeat_monotonic = time.monotonic()
            self._last_lag_ms = max(0.0, float(lag_ms))
            self._max_lag_ms = max(self._max_lag_ms, self._last_lag_ms)

    def stalled_for_ms(self) -> float:
        with self._lock:
            if not self._last_heartbeat_monotonic:
                return 0.0
            return max(
                0.0,
                (time.monotonic() - self._last_heartbeat_monotonic) * 1000,
            )

    def observe_watchdog_event(self, stalled_ms: float) -> None:
        with self._lock:
            self._watchdog_event_count += 1
            self._last_watchdog_at = time.time()
            self._last_watchdog_stall_ms = max(0.0, float(stalled_ms))

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "heartbeat_interval_ms": round(self.heartbeat_interval_seconds * 1000),
                "last_heartbeat_at": (
                    round(self._last_heartbeat_at * 1000)
                    if self._last_heartbeat_at
                    else None
                ),
                "event_loop_lag_ms": round(self._last_lag_ms),
                "event_loop_max_lag_ms": round(self._max_lag_ms),
                "watchdog_event_count": self._watchdog_event_count,
                "last_watchdog_at": (
                    round(self._last_watchdog_at * 1000)
                    if self._last_watchdog_at
                    else None
                ),
                "last_watchdog_stall_ms": (
                    round(self._last_watchdog_stall_ms)
                    if self._last_watchdog_at
                    else None
                ),
                "diagnostic_log_path": self._diagnostic_log_path,
            }


async def _event_loop_heartbeat(diagnostics: RuntimeDiagnostics) -> None:
    loop = asyncio.get_running_loop()
    interval = max(0.1, diagnostics.heartbeat_interval_seconds)
    expected = loop.time() + interval
    while True:
        await asyncio.sleep(max(0.0, expected - loop.time()))
        now = loop.time()
        diagnostics.observe_heartbeat(max(0.0, now - expected) * 1000)
        expected += interval


async def _next_stream_chunk(
    stream: AsyncIterator[bytes],
    *,
    timeout_seconds: float | None = UPSTREAM_STREAM_IDLE_TIMEOUT_SECONDS,
) -> bytes:
    if timeout_seconds is None:
        return await anext(stream)
    try:
        return await asyncio.wait_for(anext(stream), timeout=timeout_seconds)
    except TimeoutError as exc:
        raise UpstreamStreamIdleTimeout(
            f"上游响应连续 {timeout_seconds:g} 秒没有返回数据"
        ) from exc


async def _stream_with_idle_timeout(
    stream: AsyncIterator[bytes],
    *,
    timeout_seconds: float | None = UPSTREAM_STREAM_IDLE_TIMEOUT_SECONDS,
    on_bytes: Callable[[int], None] | None = None,
) -> AsyncIterator[bytes]:
    try:
        while True:
            try:
                chunk = await _next_stream_chunk(
                    stream,
                    timeout_seconds=timeout_seconds,
                )
            except StopAsyncIteration:
                return
            if chunk and on_bytes is not None:
                on_bytes(len(chunk))
            yield chunk
    finally:
        close = getattr(stream, "aclose", None)
        if close is not None:
            await close()


def _stream_idle_retry_summary(exc: UpstreamStreamIdleTimeout) -> str:
    return _sanitize_retry_summary(str(exc)) or _retry_kind_summary("stream_idle_timeout")


async def _send_upstream_response(
    client: Any,
    request: Any,
    *,
    timeout_seconds: float | None = UPSTREAM_RESPONSE_HEADERS_TIMEOUT_SECONDS,
) -> Any:
    if timeout_seconds is None:
        return await client.send(request, stream=True)
    try:
        return await asyncio.wait_for(
            client.send(request, stream=True),
            timeout=timeout_seconds,
        )
    except TimeoutError as exc:
        raise UpstreamResponseHeadersTimeout(
            f"上游响应头连续 {timeout_seconds:g} 秒没有返回"
        ) from exc


def _resolve_upstream_timeouts(
    settings: Mapping[str, Any] | None,
    *,
    stream_default: float | None,
    response_headers_default: float | None,
) -> tuple[float | None, float | None]:
    """Read validated shared timeout settings while keeping direct app tests compatible."""
    values: list[float | None] = []
    for field_name, default in (
        ("upstream_stream_idle_timeout_seconds", stream_default),
        ("upstream_response_headers_timeout_seconds", response_headers_default),
    ):
        value = settings.get(field_name, default) if isinstance(settings, Mapping) else default
        if value is None:
            values.append(None)
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            values.append(default)
            continue
        numeric = float(value)
        values.append(numeric if numeric > 0 else default)
    return values[0], values[1]


def _active_request_debug_store(store, settings):
    # Explicit synchronous stores remain supported for embedded callers. The
    # application profiles use background stores and default to no body capture.
    enabled = (settings or {}).get("full_request_logging_enabled", not getattr(store, "background", False))
    return store if enabled is True else None


def _finalize_stream_captures(
    usage_capture: Any | None,
    failure_capture: Any | None,
    status_code: int,
) -> tuple[TokenUsage | None, tuple[str, str] | None]:
    """Finalize CPU-heavy response parsing away from the ASGI event loop."""
    embedded_failure = (
        failure_capture.finalize()
        if failure_capture is not None
        else None
    )
    usage = (
        usage_capture.finalize(status_code)
        if usage_capture is not None
        else None
    )
    return usage, embedded_failure


def _feed_stream_captures(
    usage_capture: Any | None,
    failure_capture: Any | None,
    terminal_capture: Any | None,
    chunk: bytes,
    signal: CompactionSignal | None,
) -> tuple[str | None, bytes]:
    if usage_capture is not None:
        usage_capture.feed(chunk)
    if failure_capture is not None:
        failure_capture.feed(chunk)
    terminal = terminal_capture.feed(chunk) if terminal_capture is not None else None
    # Keep the upstream usage in the proxy. Only the client-facing copy signals Codex.
    if signal is not None:
        chunk = signal.feed(chunk, final=terminal is not None)
    return terminal, chunk


class DisconnectAwareStreamingResponse(StreamingResponse):
    """Stop a stalled upstream iterator as soon as the ASGI client disconnects."""

    def __init__(
        self,
        *args: Any,
        session_request_lease: "SessionRequestLease | None" = None,
        lifecycle: "ForwardRequestLifecycle | None" = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._session_request_lease = session_request_lease
        self._lifecycle = lifecycle

    async def _send_stream(self, scope, receive, send) -> None:
        lifecycle = self._lifecycle
        if lifecycle is not None:
            if lifecycle.stop_requested:
                await _manual_stop_response()(scope, receive, send)
                return
            lifecycle.stop_target = asyncio.current_task()
        # Cancellation after the response headers must interrupt the stream.
        # Never append a successful end marker to a partially forwarded body.
        await self.stream_response(send)

    async def __call__(self, scope: dict[str, Any], receive, send) -> None:
        if scope["type"] == "websocket":
            await super().__call__(scope, receive, send)
            return

        stream_task = asyncio.create_task(self._send_stream(scope, receive, send))
        disconnect_task = asyncio.create_task(self.listen_for_disconnect(receive))
        tasks = {stream_task, disconnect_task}
        try:
            done, pending = await asyncio.wait(
                tasks,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

            if stream_task in done:
                try:
                    await stream_task
                except asyncio.CancelledError:
                    if self._lifecycle is not None and self._lifecycle.stop_requested:
                        raise asyncio.CancelledError("用户已在本地中转手动结束响应流") from None
                    raise
            else:
                await disconnect_task
        finally:
            try:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                await self._close_body_iterator()
                if self._lifecycle is not None and self._lifecycle.stop_requested:
                    # An iterator cancelled before its first yield may never run its finally.
                    await _await_cancellation_safe(self._lifecycle.record_cancelled())
            finally:
                if self._session_request_lease is not None:
                    await self._session_request_lease.release()

        if self.background is not None:
            await self.background()

    async def _close_body_iterator(self) -> None:
        close = getattr(self.body_iterator, "aclose", None)
        if close is None:
            return
        close_task = asyncio.create_task(close())
        try:
            await asyncio.shield(close_task)
        except asyncio.CancelledError:
            with suppress(asyncio.CancelledError, Exception):
                await close_task
            raise


class PreResponseClientDisconnected(Exception):
    """Raised when the downstream closes before a response object is returned."""


async def _await_cancellation_safe(awaitable: Awaitable[Any]) -> Any:
    """Let a required cleanup operation finish before propagating cancellation."""
    task = asyncio.create_task(awaitable)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        with suppress(asyncio.CancelledError, Exception):
            await task
        raise


class PreResponseDisconnectMonitor:
    """Watch ASGI disconnects while the proxy is still preparing a response."""

    def __init__(self, receive: Callable[[], Awaitable[dict[str, Any]]]) -> None:
        self._receive = receive
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._wait_for_disconnect())

    async def _wait_for_disconnect(self) -> None:
        await asyncio.sleep(PRE_RESPONSE_DISCONNECT_GRACE_SECONDS)
        while True:
            message = await self._receive()
            if message.get("type") == "http.disconnect":
                return

    async def run(self, awaitable: Awaitable[Any]) -> Any:
        disconnect_task = self._task
        if disconnect_task is None:
            return await awaitable
        operation = asyncio.ensure_future(awaitable)
        try:
            done, _ = await asyncio.wait(
                {operation, disconnect_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if disconnect_task in done:
                if not operation.done():
                    operation.cancel()
                await asyncio.gather(operation, return_exceptions=True)
                raise PreResponseClientDisconnected
            return await operation
        except BaseException:
            if not operation.done():
                operation.cancel()
            await asyncio.gather(operation, return_exceptions=True)
            raise

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is None:
            return
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def _debug_capture_stream(
    stream: AsyncIterator[bytes],
    attempt: RequestDebugAttempt,
) -> AsyncIterator[bytes]:
    """Capture raw upstream bytes while keeping persistence off the event loop."""
    try:
        async for chunk in stream:
            attempt.response(chunk)
            if attempt.should_flush():
                try:
                    await _debug_io(attempt.flush)
                except Exception:
                    pass
            yield chunk
    finally:
        try:
            await _debug_io(attempt.flush)
        except Exception:
            pass


class SessionRequestLease:
    def __init__(
        self,
        coordinator: "SessionRequestCoordinator",
        thread_id: str | None,
        task: asyncio.Task[Any],
    ) -> None:
        self._coordinator = coordinator
        self.thread_id = thread_id
        self.task = task
        self.superseded = False
        self._released = False
        self._superseded_cleanup: Callable[[], Awaitable[None]] | None = None

    def set_superseded_cleanup(
        self,
        cleanup: Callable[[], Awaitable[None]],
    ) -> None:
        self._superseded_cleanup = cleanup

    async def cleanup_superseded(self) -> None:
        if self._superseded_cleanup is not None:
            await self._superseded_cleanup()

    async def release(self) -> None:
        if self._released:
            return
        self._released = True
        await self._coordinator.release(self)


class SessionRequestCoordinator:
    """Keep one live ASGI request for each real Codex thread id."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._active: dict[str, SessionRequestLease] = {}

    async def acquire(self, thread_id: str | None) -> SessionRequestLease:
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("同会话请求协调必须运行在 asyncio 任务中")
        lease = SessionRequestLease(self, thread_id, task)
        previous: SessionRequestLease | None = None
        if thread_id:
            async with self._lock:
                previous = self._active.get(thread_id)
                self._active[thread_id] = lease
                if previous is not None and previous.task is not task:
                    previous.superseded = True
        try:
            if previous is not None and previous.task is not task:
                if not previous.task.done():
                    previous.task.cancel()
                await asyncio.gather(previous.task, return_exceptions=True)
                await previous.cleanup_superseded()
            return lease
        except BaseException:
            await lease.release()
            raise

    async def release(self, lease: SessionRequestLease) -> None:
        if not lease.thread_id:
            return
        async with self._lock:
            if self._active.get(lease.thread_id) is lease:
                self._active.pop(lease.thread_id, None)


SSE_MODEL_CAPACITY_CODE_RE = re.compile(
    rb"\bmodel(?:_at)?_capacity(?:_error)?\b",
    re.IGNORECASE,
)
SSE_MODEL_CAPACITY_MESSAGE_RE = re.compile(
    rb"\b(?:selected|requested|this)\s+model\s+is\s+"
    rb"(?:currently\s+)?at\s+capacity\b",
    re.IGNORECASE,
)


class ProviderConfigurationError(ValueError):
    pass


@dataclass(frozen=True)
class ProxyProvider:
    provider_id: str
    name: str
    base_url: str
    is_cc_switch_current: bool
    wire_api: str = "responses"
    transport: str = "httpx"
    api_key: str | None = field(default=None, repr=False)
    api_keys: tuple[str, ...] = field(default_factory=tuple, repr=False)
    configured_headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    default_query: Mapping[str, str] = field(default_factory=dict)
    model: str | None = None
    model_mappings: Mapping[str, str] = field(default_factory=dict)

    @property
    def has_credentials(self) -> bool:
        return bool(self.credentials or self.configured_headers)

    @property
    def credentials(self) -> tuple[str, ...]:
        values = tuple(value for value in self.api_keys if isinstance(value, str) and value.strip())
        if values:
            return values
        return (self.api_key,) if isinstance(self.api_key, str) and self.api_key.strip() else ()

    def with_credential(self, index: int) -> "ProxyProvider":
        values = self.credentials
        if index < 0 or index >= len(values):
            raise IndexError(index)
        return replace(self, api_key=values[index], api_keys=values)

    @property
    def display_endpoint(self) -> str:
        parsed = urlsplit(self.base_url)
        path = parsed.path.rstrip("/")
        return f"{parsed.netloc}{path}"


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int
    output_tokens: int
    total_tokens: int
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    source: str = "upstream"
    estimate_method: str | None = None
    # Preserve explicit cache reads, including zero, separately from the
    # aggregate counters that default to zero even when usage is missing.
    prompt_cache: tuple[int, int] | None = field(default=None, compare=False)


def _ensure_recovery_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS recovery_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recorded_at REAL NOT NULL,
            request_started_at REAL,
            request_id INTEGER NOT NULL,
            provider_id TEXT NOT NULL,
            attempt INTEGER NOT NULL,
            max_attempts INTEGER NOT NULL,
            delay_seconds REAL,
            kind TEXT NOT NULL,
            summary TEXT NOT NULL,
            stage TEXT NOT NULL,
            outcome TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS recovery_events_recorded_at
            ON recovery_events(recorded_at);
        CREATE INDEX IF NOT EXISTS recovery_events_provider_time
            ON recovery_events(provider_id, recorded_at);
        """
    )
    columns = {
        str(row[1])
        for row in connection.execute("PRAGMA table_info(recovery_events)")
    }
    if "request_started_at" not in columns:
        connection.execute(
            "ALTER TABLE recovery_events ADD COLUMN request_started_at REAL"
        )
    if "attempt_started_at" not in columns:
        connection.execute("ALTER TABLE recovery_events ADD COLUMN attempt_started_at REAL")
    if "response_status" not in columns:
        connection.execute("ALTER TABLE recovery_events ADD COLUMN response_status INTEGER")
    if "request_body_bytes" not in columns:
        connection.execute("ALTER TABLE recovery_events ADD COLUMN request_body_bytes INTEGER")
    if "response_body_bytes" not in columns:
        connection.execute("ALTER TABLE recovery_events ADD COLUMN response_body_bytes INTEGER")
    if "response_complete" not in columns:
        connection.execute("ALTER TABLE recovery_events ADD COLUMN response_complete INTEGER")
    connection.execute(
        "CREATE INDEX IF NOT EXISTS recovery_request_events "
        "ON recovery_events(request_started_at, request_id, id)"
    )


def _milliseconds(timestamp: float | None) -> int | None:
    return None if timestamp is None else round(timestamp * 1000)


def _safe_json_mapping(value: Mapping[str, Any] | None) -> str | None:
    if not isinstance(value, Mapping):
        return None
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        return None


def _decode_json_mapping(value: str | None) -> dict[str, Any] | None:
    if not isinstance(value, str) or len(value) > 4096:
        return None
    try:
        decoded = json.loads(value)
    except (TypeError, ValueError):
        return None
    return decoded if isinstance(decoded, dict) else None


def _history_turns(parts_json: str | None) -> int | None:
    turns = (_decode_json_mapping(parts_json) or {}).get("history_turns")
    return turns if type(turns) is int and turns >= 0 else None


def _timeline_key(started: float, request_id: int | None, row_id: int = 0) -> str:
    # Keep the exact SQLite REAL for correlation. Millisecond timestamps collide.
    if request_id is None:
        return f"history-{row_id}"
    return f"{float(started).hex()}@{request_id}"


class UsageStore:
    """Persist aggregate-safe request usage without request or response content."""

    def __init__(
        self, path: Path, *, run_id: str | None = None,
        session_attribution_resolver: Callable[[str | None, Mapping[str, Any]], Mapping[str, Any]] | None = None,
        session_search_resolver: Callable[[str], Iterable[str]] | None = None,
        historical_context_resolver: Callable[[str, float, str], Mapping[str, Any]] | None = None,
    ) -> None:
        self.path = path
        self.session_attribution_resolver = session_attribution_resolver
        self.session_search_resolver = session_search_resolver
        self.historical_context_resolver = historical_context_resolver
        self._attribution_refresh_at = 0.0
        self._attribution_cursor: int | None = None
        self._attribution_unknown_phase = True
        self._attribution_refresh_lock = threading.Lock()
        self.run_id = str(run_id or uuid.uuid4().hex)[:64]
        self._lock = threading.Lock()
        self._inflight_lock = threading.Lock()
        self._last_request_history_cleanup_at = 0.0
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def _connect_inflight(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=0.1)
        connection.execute("PRAGMA busy_timeout = 100")
        return connection

    def _initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS request_usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recorded_at REAL NOT NULL,
                    provider_id TEXT NOT NULL,
                    model TEXT NOT NULL,
                    input_tokens INTEGER NOT NULL,
                    output_tokens INTEGER NOT NULL,
                    total_tokens INTEGER NOT NULL,
                    cached_tokens INTEGER NOT NULL,
                    reasoning_tokens INTEGER NOT NULL,
                    usage_source TEXT NOT NULL,
                    estimate_method TEXT,
                    status_code INTEGER NOT NULL,
                    succeeded INTEGER
                );
                CREATE INDEX IF NOT EXISTS request_usage_recorded_at
                    ON request_usage(recorded_at);
                CREATE INDEX IF NOT EXISTS request_usage_provider_time
                    ON request_usage(provider_id, recorded_at);
                CREATE TABLE IF NOT EXISTS request_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at REAL NOT NULL,
                    finished_at REAL NOT NULL,
                    last_activity_at REAL,
                    provider_id TEXT NOT NULL,
                    thread_id TEXT,
                    session_key TEXT,
                    session_name TEXT NOT NULL,
                    model TEXT NOT NULL,
                    upstream_model TEXT,
                    upstream_response_model TEXT,
                    upstream_model_mismatch INTEGER,
                    reasoning_effort TEXT,
                    status_code INTEGER,
                    succeeded INTEGER NOT NULL,
                    outcome TEXT NOT NULL,
                    duration_ms INTEGER NOT NULL,
                    retry_count INTEGER NOT NULL,
                    error_kind TEXT,
                    error_summary TEXT,
                    usage_id INTEGER,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_tokens INTEGER NOT NULL DEFAULT 0,
                    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
                    usage_source TEXT,
                    estimate_method TEXT,
                    request_body_bytes INTEGER,
                    request_parts_json TEXT,
                    attempt_request_bytes INTEGER,
                    attempt_response_bytes INTEGER,
                    attempt_response_complete INTEGER
                );
                CREATE INDEX IF NOT EXISTS request_history_finished_at
                    ON request_history(finished_at);
                CREATE INDEX IF NOT EXISTS request_history_provider_time
                    ON request_history(provider_id, finished_at);
                CREATE INDEX IF NOT EXISTS request_history_session_key
                    ON request_history(session_key);
                CREATE INDEX IF NOT EXISTS request_history_usage_id
                    ON request_history(usage_id);
                CREATE TABLE IF NOT EXISTS inflight_requests (
                    run_id TEXT NOT NULL,
                    request_id INTEGER NOT NULL,
                    started_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    provider_id TEXT NOT NULL,
                    thread_id TEXT,
                    session_key TEXT,
                    session_name TEXT NOT NULL,
                    model TEXT NOT NULL,
                    upstream_model TEXT,
                    upstream_response_model TEXT,
                    upstream_model_mismatch INTEGER,
                    reasoning_effort TEXT,
                    phase TEXT NOT NULL,
                    request_body_bytes INTEGER NOT NULL DEFAULT 0,
                    request_parts_json TEXT,
                    attempt_request_bytes INTEGER,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (run_id, request_id)
                );
                CREATE INDEX IF NOT EXISTS inflight_requests_updated_at
                    ON inflight_requests(updated_at);
                """
            )
            columns = {
                str(row[1])
                for row in connection.execute("PRAGMA table_info(request_usage)")
            }
            if "succeeded" not in columns:
                connection.execute("ALTER TABLE request_usage ADD COLUMN succeeded INTEGER")
            _ensure_recovery_schema(connection)
            history_columns = {
                str(row[1])
                for row in connection.execute("PRAGMA table_info(request_history)")
            }
            ensure_repair_schema(connection, history_columns)
            if "upstream_model" not in history_columns:
                connection.execute(
                    "ALTER TABLE request_history ADD COLUMN upstream_model TEXT"
                )
            if "upstream_response_model" not in history_columns:
                connection.execute(
                    "ALTER TABLE request_history ADD COLUMN upstream_response_model TEXT"
                )
            if "upstream_model_mismatch" not in history_columns:
                connection.execute(
                    "ALTER TABLE request_history ADD COLUMN upstream_model_mismatch INTEGER"
                )
            if "last_activity_at" not in history_columns:
                connection.execute(
                    "ALTER TABLE request_history ADD COLUMN last_activity_at REAL"
                )
            if "origin_request_id" not in history_columns:
                connection.execute("ALTER TABLE request_history ADD COLUMN origin_request_id INTEGER")
            if "attempt_started_at" not in history_columns:
                connection.execute("ALTER TABLE request_history ADD COLUMN attempt_started_at REAL")
            for column, sql_type in (
                ("request_body_bytes", "INTEGER"),
                ("request_parts_json", "TEXT"),
                ("attempt_request_bytes", "INTEGER"),
                ("attempt_response_bytes", "INTEGER"),
                ("attempt_response_complete", "INTEGER"),
            ):
                if column not in history_columns:
                    connection.execute(
                        f"ALTER TABLE request_history ADD COLUMN {column} {sql_type}"
                    )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS request_history_origin "
                "ON request_history(started_at, origin_request_id)"
            )
            inflight_columns = {
                str(row[1])
                for row in connection.execute("PRAGMA table_info(inflight_requests)")
            }
            if "upstream_model" not in inflight_columns:
                connection.execute(
                    "ALTER TABLE inflight_requests ADD COLUMN upstream_model TEXT"
                )
            if "upstream_response_model" not in inflight_columns:
                connection.execute(
                    "ALTER TABLE inflight_requests ADD COLUMN upstream_response_model TEXT"
                )
            if "upstream_model_mismatch" not in inflight_columns:
                connection.execute(
                    "ALTER TABLE inflight_requests ADD COLUMN upstream_model_mismatch INTEGER"
                )
            if "request_parts_json" not in inflight_columns:
                connection.execute(
                    "ALTER TABLE inflight_requests ADD COLUMN request_parts_json TEXT"
                )
            if "attempt_request_bytes" not in inflight_columns:
                connection.execute(
                    "ALTER TABLE inflight_requests ADD COLUMN attempt_request_bytes INTEGER"
                )
            for table, existing in (("request_history", history_columns), ("inflight_requests", inflight_columns)):
                for column in (*ATTRIBUTION_COLUMNS, "reasoning_effort", "reasoning_effort_update", "reasoning_mode", "reasoning_effort_override"):
                    if column not in existing:
                        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS request_history_root_session_time "
                "ON request_history(root_thread_id, finished_at)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS request_history_upstream_model_mismatch "
                "ON request_history(upstream_model_mismatch, finished_at)"
            )
            connection.execute(
                """
                UPDATE request_usage
                SET succeeded = CASE WHEN status_code BETWEEN 200 AND 299 THEN 1 ELSE 0 END
                WHERE succeeded IS NULL
                """
            )
            self._initialize_source_usage(connection)
            self._recover_interrupted_requests(connection)

    def _initialize_source_usage(self, connection: sqlite3.Connection) -> None:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='client_source_usage'"
        ).fetchone()
        if exists:
            return
        connection.execute(
            "CREATE TABLE client_source_usage (source_id TEXT PRIMARY KEY, "
            "request_count INTEGER NOT NULL, input_tokens INTEGER NOT NULL, "
            "output_tokens INTEGER NOT NULL, total_tokens INTEGER NOT NULL, last_requested_at REAL NOT NULL)"
        )
        # Backfill only when creating the aggregate table. History is regularly
        # pruned, while these content-free counters survive pruning and restarts.
        connection.execute(
            """INSERT INTO client_source_usage
            SELECT source_id, COUNT(*), SUM(input_tokens), SUM(output_tokens),
                   SUM(total_tokens), MAX(started_at)
            FROM (SELECT *, json_extract(CASE WHEN json_valid(session_context_json)
                 THEN session_context_json ELSE '{}' END, '$.source_id') AS source_id
                 FROM request_history)
            WHERE typeof(source_id) = 'text' AND source_id != '' GROUP BY source_id"""
        )

    @staticmethod
    def _add_source_usage(connection, source_id, started_at, usage=None) -> None:
        if not source_id:
            return
        connection.execute(
            """INSERT INTO client_source_usage VALUES (?, 1, ?, ?, ?, ?)
            ON CONFLICT(source_id) DO UPDATE SET
              request_count = request_count + 1,
              input_tokens = input_tokens + excluded.input_tokens,
              output_tokens = output_tokens + excluded.output_tokens,
              total_tokens = total_tokens + excluded.total_tokens,
              last_requested_at = MAX(last_requested_at, excluded.last_requested_at)""",
            (source_id, max(0, usage.input_tokens) if usage else 0,
             max(0, usage.output_tokens) if usage else 0,
             max(0, usage.total_tokens) if usage else 0, started_at),
        )

    def source_usage(self) -> dict[str, dict[str, Any]]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """SELECT source_id, SUM(request_count), SUM(input_tokens), SUM(output_tokens),
                          SUM(total_tokens), MAX(last_requested_at)
                FROM (SELECT * FROM client_source_usage UNION ALL
                      SELECT json_extract(CASE WHEN json_valid(session_context_json)
                        THEN session_context_json ELSE '{}' END, '$.source_id'),
                        1, 0, 0, 0, started_at FROM inflight_requests)
                WHERE typeof(source_id) = 'text' AND source_id != '' GROUP BY source_id"""
            ).fetchall()
        return {row[0]: {"request_count": row[1], "input_tokens": row[2], "output_tokens": row[3],
                         "total_tokens": row[4], "last_requested_at": round(row[5] * 1000)} for row in rows}

    def source_usage_trend(self, *, end_at: float) -> dict[str, list[int]]:
        start_at = end_at - 24 * 3600
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """SELECT source_id, bucket, SUM(total_tokens) FROM (
                    SELECT json_extract(CASE WHEN json_valid(session_context_json)
                      THEN session_context_json ELSE '{}' END, '$.source_id') AS source_id,
                      CAST((finished_at - ?) / 7200 AS INTEGER) AS bucket, total_tokens
                    FROM request_history WHERE finished_at >= ? AND finished_at < ?
                ) WHERE typeof(source_id) = 'text' AND source_id != ''
                GROUP BY source_id, bucket""",
                (start_at, start_at, end_at),
            ).fetchall()
        totals: dict[str, list[int]] = {}
        for source_id, bucket, tokens in rows:
            if 0 <= bucket < 12:
                totals.setdefault(source_id, [0] * 12)[bucket] = max(0, int(tokens))
        return totals

    def _recover_interrupted_requests(self, connection: sqlite3.Connection) -> None:
        recovered_at = time.time()
        connection.execute(
            """
            INSERT INTO request_history (
                origin_request_id, started_at, finished_at, last_activity_at, provider_id, thread_id, session_key,
                session_name, model, upstream_model, upstream_response_model,
                upstream_model_mismatch, reasoning_effort, reasoning_effort_update, reasoning_mode, reasoning_effort_override,
                status_code, succeeded,
                outcome, duration_ms, retry_count, error_kind, error_summary,
                usage_id, input_tokens, output_tokens, total_tokens,
                cached_tokens, reasoning_tokens, usage_source, estimate_method,
                request_body_bytes, request_parts_json,
                attempt_request_bytes,
                parent_thread_id, root_thread_id, root_session_name, session_kind,
                request_kind, agent_name, agent_nickname, session_context_json
            )
            SELECT
                request_id, started_at, ?, MIN(MAX(updated_at, started_at), ?), provider_id,
                thread_id, session_key,
                session_name, model, upstream_model, upstream_response_model,
                upstream_model_mismatch, reasoning_effort, reasoning_effort_update, reasoning_mode, reasoning_effort_override, NULL, 0,
                'interrupted',
                CAST(MAX(0, (MIN(MAX(updated_at, started_at), ?) - started_at) * 1000) AS INTEGER),
                retry_count, 'process_restarted',
                '本地中转在请求完成前退出或重启（阶段：' || phase ||
                    '，请求体：' || request_body_bytes || ' 字节）',
                NULL, 0, 0, 0, 0, 0, NULL, NULL,
                request_body_bytes, request_parts_json, attempt_request_bytes,
                parent_thread_id, root_thread_id, root_session_name, session_kind,
                request_kind, agent_name, agent_nickname, session_context_json
            FROM inflight_requests
            """,
            (recovered_at, recovered_at, recovered_at),
        )
        for context, started in connection.execute("SELECT session_context_json, started_at FROM inflight_requests"):
            self._add_source_usage(connection, decode_context(context).get("source_id"), started)
        connection.execute("DELETE FROM inflight_requests")

    def start_inflight_request(
        self,
        *,
        request_id: int,
        started_at: float,
        provider_id: str,
        thread_id: str | None,
        session_name: str = "未知会话",
        model: str = "unknown",
        upstream_model: str | None = None,
        upstream_response_model: str | None = None,
        upstream_model_mismatch: bool | None = None,
        reasoning_effort: str | None = None,
        phase: str = "accepted",
        request_body_bytes: int = 0,
        request_parts_json: str | None = None,
        attempt_request_bytes: int | None = None,
        retry_count: int = 0,
        session_context: Mapping[str, Any] | None = None,
    ) -> None:
        timestamp = time.time()
        safe_thread_id = thread_id if isinstance(thread_id, str) and thread_id else None
        values = (
            self.run_id,
            int(request_id),
            min(float(started_at), timestamp),
            timestamp,
            str(provider_id)[:240],
            safe_thread_id,
            _session_key(safe_thread_id),
            str(session_name or "未知会话")[:240],
            str(model or "unknown")[:240],
            None if not upstream_model else str(upstream_model)[:240],
            _safe_upstream_response_model(upstream_response_model),
            _mismatch_db_value(upstream_model_mismatch),
            normalize_effort(reasoning_effort),
            str(phase or "accepted")[:40],
            max(0, int(request_body_bytes)),
            request_parts_json,
            attempt_request_bytes,
            max(0, int(retry_count)),
            *context_values(self.attribute(thread_id, session_context or {})),
        )
        with (
            self._inflight_lock,
            closing(self._connect_inflight()) as connection,
            connection,
        ):
            connection.execute(
                """
                INSERT OR REPLACE INTO inflight_requests (
                    run_id, request_id, started_at, updated_at, provider_id,
                    thread_id, session_key, session_name, model,
                    upstream_model, upstream_response_model, upstream_model_mismatch,
                    reasoning_effort, phase, request_body_bytes, request_parts_json,
                    attempt_request_bytes,
                    retry_count,
                    parent_thread_id, root_thread_id, root_session_name, session_kind,
                    request_kind, agent_name, agent_nickname, session_context_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                values,
            )

    def update_inflight_request(
        self,
        request_id: int,
        *,
        provider_id: str | None = None,
        model: str | None = None,
        upstream_model: str | None | object = _UNSET,
        upstream_response_model: str | None | object = _UNSET,
        upstream_model_mismatch: bool | None | object = _UNSET,
        reasoning_effort: str | None = None,
        reasoning_effort_update: str | None = None,
        reasoning_mode: str | None = None,
        reasoning_effort_override: str | None = None,
        phase: str | None = None,
        request_body_bytes: int | None = None,
        request_parts_json: str | None = None,
        attempt_request_bytes: int | None | object = _UNSET,
        retry_count: int | None = None,
    ) -> None:
        assignments = ["updated_at = ?"]
        values: list[Any] = [time.time()]
        optional_values = (
            ("provider_id", None if provider_id is None else str(provider_id)[:240]),
            ("model", None if model is None else str(model or "unknown")[:240]),
            ("reasoning_effort", normalize_effort(reasoning_effort)),
            ("reasoning_effort_update", normalize_effort(reasoning_effort_update)),
            ("reasoning_mode", reasoning_mode),
            ("reasoning_effort_override", normalize_effort(reasoning_effort_override)),
            ("phase", None if phase is None else str(phase or "requesting")[:40]),
            (
                "request_body_bytes",
                None if request_body_bytes is None else max(0, int(request_body_bytes)),
            ),
            ("request_parts_json", request_parts_json),
            ("retry_count", None if retry_count is None else max(0, int(retry_count))),
        )
        for column, value in optional_values:
            if value is None:
                continue
            assignments.append(f"{column} = ?")
            values.append(value)
        if attempt_request_bytes is not _UNSET:
            assignments.append("attempt_request_bytes = ?")
            values.append(
                None
                if attempt_request_bytes is None
                else max(0, int(attempt_request_bytes))
            )
        if upstream_model is not _UNSET:
            assignments.append("upstream_model = ?")
            values.append(
                None if not upstream_model else str(upstream_model)[:240]
            )
        if upstream_response_model is not _UNSET:
            assignments.append("upstream_response_model = ?")
            values.append(_safe_upstream_response_model(upstream_response_model))
        if upstream_model_mismatch is not _UNSET:
            assignments.append("upstream_model_mismatch = ?")
            values.append(_mismatch_db_value(upstream_model_mismatch))
        values.extend((self.run_id, int(request_id)))
        with (
            self._inflight_lock,
            closing(self._connect_inflight()) as connection,
            connection,
        ):
            connection.execute(
                f"UPDATE inflight_requests SET {', '.join(assignments)} "
                "WHERE run_id = ? AND request_id = ?",
                values,
            )

    def record(
        self,
        *,
        provider_id: str,
        model: str,
        usage: TokenUsage,
        status_code: int,
        recorded_at: float | None = None,
        successful: bool | None = None,
    ) -> int:
        timestamp = time.time() if recorded_at is None else float(recorded_at)
        status = int(status_code)
        values = (
            timestamp,
            provider_id,
            model,
            max(0, usage.input_tokens),
            max(0, usage.output_tokens),
            max(0, usage.total_tokens),
            max(0, usage.cached_tokens),
            max(0, usage.reasoning_tokens),
            usage.source,
            usage.estimate_method,
            status,
            int(200 <= status < 300 if successful is None else bool(successful)),
        )
        with self._lock, closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                """
                INSERT INTO request_usage (
                    recorded_at, provider_id, model, input_tokens, output_tokens,
                    total_tokens, cached_tokens, reasoning_tokens, usage_source,
                    estimate_method, status_code, succeeded
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                values,
            )
            return int(cursor.lastrowid)

    def record_request(
        self,
        *,
        request_id: int | None = None,
        attempt_started_at: float | None = None,
        started_at: float,
        provider_id: str,
        thread_id: str | None,
        session_name: str,
        model: str,
        status_code: int | None,
        successful: bool,
        outcome: str,
        retry_count: int,
        upstream_model: str | None = None,
        upstream_response_model: str | None = None,
        upstream_model_mismatch: bool | None = None,
        error_kind: str | None = None,
        error_summary: str | None = None,
        usage: TokenUsage | None = None,
        usage_id: int | None = None,
        adjustment: CompactionAdjustment | None = None,
        finished_at: float | None = None,
        reasoning_effort: str | None = None,
        reasoning_effort_update: str | None = None,
        reasoning_mode: str | None = None,
        reasoning_effort_override: str | None = None,
        last_activity_at: float | None = None,
        session_context: Mapping[str, Any] | None = None,
        request_body_bytes: int | None = None,
        request_parts: Mapping[str, Any] | None = None,
        attempt_request_bytes: int | None = None,
        attempt_response_bytes: int | None = None,
        attempt_response_complete: bool | None = None,
    ) -> None:
        completed_at = time.time() if finished_at is None else float(finished_at)
        started = min(float(started_at), completed_at)
        activity = completed_at if last_activity_at is None else min(
            completed_at,
            max(started, float(last_activity_at)),
        )
        safe_thread_id = thread_id if isinstance(thread_id, str) and thread_id else None
        safe_session_name = str(session_name or "未知会话")[:240]
        safe_model = str(model or "unknown")[:240]
        safe_upstream_model = (
            None
            if not upstream_model or str(upstream_model) == safe_model
            else str(upstream_model)[:240]
        )
        safe_upstream_response_model = _safe_upstream_response_model(
            upstream_response_model
        )
        safe_model_mismatch = _mismatch_db_value(upstream_model_mismatch)
        if session_context is None and request_id is not None:
            with self._inflight_lock, closing(self._connect_inflight()) as inflight:
                row = inflight.execute(
                    "SELECT session_context_json FROM inflight_requests WHERE run_id = ? AND request_id = ?",
                    (self.run_id, int(request_id)),
                ).fetchone()
            session_context = decode_context(row[0]) if row else {}
        attribution = self.attribute(thread_id, session_context or {})
        safe_summary = (
            _sanitize_retry_summary(error_summary) if error_summary else None
        )
        token_usage = usage or TokenUsage(0, 0, 0, source="none")
        if token_usage.source == "upstream" and token_usage.prompt_cache is not None:
            read, total = token_usage.prompt_cache
            if 0 <= read <= total and total > 0:
                request_parts = dict(request_parts or {}, prompt_cache={"read_tokens": read, "input_tokens": total})
        values = (
            request_id,
            attempt_started_at,
            started,
            completed_at,
            activity,
            str(provider_id),
            safe_thread_id,
            _session_key(safe_thread_id),
            safe_session_name,
            safe_model,
            safe_upstream_model,
            safe_upstream_response_model,
            safe_model_mismatch,
            normalize_effort(reasoning_effort),
            normalize_effort(reasoning_effort_update),
            reasoning_mode,
            normalize_effort(reasoning_effort_override),
            None if status_code is None else int(status_code),
            int(bool(successful)),
            str(outcome)[:64],
            max(0, round((completed_at - started) * 1000)),
            max(0, int(retry_count)),
            None if error_kind is None else str(error_kind)[:80],
            safe_summary,
            usage_id,
            max(0, token_usage.input_tokens),
            max(0, token_usage.output_tokens),
            max(0, token_usage.total_tokens),
            max(0, token_usage.cached_tokens),
            max(0, token_usage.reasoning_tokens),
            None if usage is None else token_usage.source,
            None if usage is None else token_usage.estimate_method,
            None if request_body_bytes is None else max(0, int(request_body_bytes)),
            _safe_json_mapping(request_parts),
            None if attempt_request_bytes is None else max(0, int(attempt_request_bytes)),
            None if attempt_response_bytes is None else max(0, int(attempt_response_bytes)),
            None if attempt_response_complete is None else int(bool(attempt_response_complete)),
            *context_values(attribution),
            *request_repair_fields(
                safe_thread_id, adjustment if successful and status_code == 200 else None,
                token_usage, completed_at,
            ),
        )
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute(
                f"""
                INSERT INTO request_history (
                    origin_request_id, attempt_started_at, started_at, finished_at, last_activity_at, provider_id,
                    thread_id, session_key,
                    session_name, model, upstream_model, upstream_response_model,
                    upstream_model_mismatch, reasoning_effort, reasoning_effort_update, reasoning_mode, reasoning_effort_override,
                    status_code, succeeded, outcome,
                    duration_ms, retry_count, error_kind, error_summary, usage_id,
                    input_tokens, output_tokens, total_tokens, cached_tokens,
                    reasoning_tokens, usage_source, estimate_method,
                    request_body_bytes, request_parts_json, attempt_request_bytes,
                    attempt_response_bytes, attempt_response_complete,
                    parent_thread_id, root_thread_id, root_session_name, session_kind,
                    request_kind, agent_name, agent_nickname, session_context_json,
                    compaction_response_hash, compaction_delta, token_repair_status, token_repair_due
                ) VALUES ({','.join('?' for _ in values)})
                """,
                values,
            )
            self._add_source_usage(connection, attribution.get("source_id"), started, token_usage)
            if request_id is not None:
                connection.execute(
                    "DELETE FROM inflight_requests WHERE run_id = ? AND request_id = ?",
                    (self.run_id, int(request_id)),
                )
            self._cleanup_request_history_if_due(connection, completed_at)

    def attribute(self, thread_id: str | None, context: Mapping[str, Any]) -> dict[str, str]:
        safe = clean_context(context)
        if self.session_attribution_resolver is not None:
            try:
                return clean_context(self.session_attribution_resolver(thread_id, safe))
            except (OSError, sqlite3.Error, TypeError, ValueError):
                pass
        return safe

    def _refresh_session_attributions(self) -> None:
        if self.session_attribution_resolver is None or not self._attribution_refresh_lock.acquire(False):
            return
        try:
            now = time.monotonic()
            if now < self._attribution_refresh_at:
                return
            self._attribution_refresh_at = now + 2.0
            with self._lock, closing(self._connect()) as conn:
                conn.row_factory = sqlite3.Row
                params: list[Any] = [time.time() - REQUEST_HISTORY_HOURS * 3600]
                clauses = ["finished_at >= ?", "thread_id IS NOT NULL"]
                if self._attribution_unknown_phase:
                    clauses.append("session_name = '未知会话' AND root_session_name IS NULL")
                else:
                    clauses.append("session_context_json IS NULL")
                if self._attribution_cursor is not None:
                    clauses.append("id < ?")
                    params.append(self._attribution_cursor)
                rows = conn.execute(
                    f"SELECT id,thread_id,started_at,model,session_context_json FROM request_history "
                    f"WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT 200", params,
                ).fetchall()
            if not rows:
                self._attribution_cursor = None
                if self._attribution_unknown_phase:
                    self._attribution_unknown_phase = False
                else:
                    self._attribution_unknown_phase = True
                    self._attribution_refresh_at = now + 60.0
                return
            updates = []
            processed_id = self._attribution_cursor
            deadline = time.monotonic() + 0.25
            for row in rows:
                context = decode_context(row["session_context_json"])
                if not context.get("attribution_origin") and self.historical_context_resolver is not None:
                    try:
                        recovered = clean_context(self.historical_context_resolver(
                            row["thread_id"], row["started_at"], row["model"],
                        ))
                        if recovered:
                            context.update(recovered)
                            context["attribution_origin"] = "request_debug"
                    except (OSError, sqlite3.Error, ValueError, TypeError):
                        pass
                context = self.attribute(row["thread_id"], context)
                values = context_values(context)
                if values[-1] != row["session_context_json"]:
                    updates.append((*values, row["id"]))
                processed_id = int(row["id"])
                if time.monotonic() >= deadline:
                    break
            if updates:
                with self._lock, closing(self._connect()) as conn, conn:
                    assignments = ",".join(f"{k} = ?" for k in ATTRIBUTION_COLUMNS)
                    conn.executemany(f"UPDATE request_history SET {assignments} WHERE id = ?", updates)
            self._attribution_cursor = processed_id
        finally:
            self._attribution_refresh_lock.release()

    def request_history(
        self,
        *,
        window: str = "24h",
        start_at: float | None = None,
        end_at: float | None = None,
        status: str = "all",
        provider_id: str | None = None,
        source_id: str | None = None,
        query: str = "",
        cursor: str | None = None,
        limit: int = REQUEST_HISTORY_PAGE_LIMIT,
        now: float | None = None,
    ) -> dict[str, Any]:
        normalized_window = window.strip().lower()
        if normalized_window not in REQUEST_HISTORY_WINDOWS:
            raise ValueError("请求记录时间范围无效")
        normalized_status = status.strip().lower()
        if normalized_status not in HISTORY_FILTERS:
            raise ValueError("请求记录状态无效")
        timestamp = time.time() if now is None else float(now)
        self._refresh_session_attributions()
        if normalized_window == "custom":
            cutoff, upper_bound = _custom_time_bounds(
                start_at,
                end_at,
                max_seconds=REQUEST_HISTORY_HOURS * 3600,
            )
            if cutoff < timestamp - REQUEST_HISTORY_HOURS * 3600:
                raise ValueError("自定义时间不能早于最近 7 天的保留范围")
        else:
            hours = {"1h": 1, "6h": 6, "24h": 24, "7d": 7 * 24}[
                normalized_window
            ]
            cutoff = timestamp - hours * 3600
            upper_bound = None
        bounded_limit = max(1, min(int(limit), REQUEST_HISTORY_PAGE_LIMIT))
        clauses = ["sort_at >= ?"]
        params: list[Any] = [cutoff]
        if upper_bound is not None:
            clauses.append("sort_at < ?")
            params.append(upper_bound)
        if normalized_status == "succeeded":
            clauses.append("succeeded = 1")
        elif normalized_status == "failed":
            clauses.append("succeeded = 0 AND COALESCE(error_kind, '') NOT IN ('client_disconnected','session_superseded','manual_stop')")
        elif normalized_status == "stopped":
            clauses.append("error_kind = 'manual_stop'")
        elif normalized_status == "cancelled":
            clauses.append("error_kind IN ('client_disconnected','session_superseded')")
        elif normalized_status == "first_success":
            clauses.append("succeeded = 1 AND retry_count = 0 AND cursor_id % 2 = 0")
        elif normalized_status == "recovered":
            clauses.append("succeeded = 1 AND retry_count > 0")
        elif normalized_status == "retried":
            clauses.append("retry_count > 0")
        elif normalized_status == "slow":
            clauses.append("duration_ms > 60000")
        if provider_id:
            clauses.append("provider_id = ?")
            params.append(str(provider_id))
        if source_id:
            source_expression = "COALESCE(json_extract(CASE WHEN json_valid(session_context_json) THEN session_context_json ELSE '{}' END, '$.source_id'), '')"
            clauses.append(f"{source_expression} = ?")
            params.append("" if source_id == "__none__" else source_id)
        normalized_query = query.strip()[:100]
        matched: tuple[str, ...] = ()
        if normalized_query:
            clauses.append(
                "(session_name LIKE ? ESCAPE '\\' OR model LIKE ? ESCAPE '\\' "
                "OR COALESCE(upstream_model, '') LIKE ? ESCAPE '\\' "
                "OR COALESCE(upstream_response_model, '') LIKE ? ESCAPE '\\' "
                "OR COALESCE(root_session_name, '') LIKE ? ESCAPE '\\' "
                "OR COALESCE(agent_name, '') LIKE ? ESCAPE '\\' "
                "OR COALESCE(agent_nickname, '') LIKE ? ESCAPE '\\' "
                "OR COALESCE(json_extract(session_context_json, '$.source_name'), '') LIKE ? ESCAPE '\\' "
                "OR CASE session_kind WHEN 'thread_description' THEN '会话摘要' "
                "WHEN 'thread_title' THEN '会话命名' WHEN 'subagent' THEN '子 agent' "
                "WHEN 'guardian' THEN '自动审查' WHEN 'side_chat' THEN '侧边聊天' "
                "WHEN 'fork' THEN '关联分支' ELSE '' END LIKE ? ESCAPE '\\' "
                "OR CASE WHEN root_session_name IS NULL AND session_kind NOT IN ('main','unknown') "
                "THEN '所属会话未识别' WHEN root_session_name IS NULL AND session_name = '未知会话' "
                "AND session_context_json IS NOT NULL THEN '未识别会话 来源信息不足' ELSE '' END LIKE ? ESCAPE '\\' "
                "OR CASE request_kind WHEN 'compaction' THEN '上下文压缩' ELSE '' END LIKE ? ESCAPE '\\' "
                "OR provider_id LIKE ? ESCAPE '\\' OR COALESCE(error_summary, '') LIKE ? ESCAPE '\\')"
            )
            escaped = normalized_query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            params.extend((pattern,) * 13)
            clauses[-1] = (
                f"({clauses[-1]} OR error_kind LIKE ? ESCAPE '\\' OR CAST(status_code AS TEXT) = ? "
                "OR (cursor_id % 2 = 0 AND EXISTS ("
                "SELECT 1 FROM recovery_events e WHERE e.request_started_at = items.started_at "
                "AND (e.request_id = items.origin_request_id OR (items.origin_request_id IS NULL "
                "AND (SELECT COUNT(*) FROM request_history h WHERE h.started_at = items.started_at) = 1 "
                "AND NOT EXISTS (SELECT 1 FROM recovery_events x WHERE x.request_started_at = items.started_at "
                "AND x.request_id != e.request_id))) AND e.recorded_at >= ? "
                "AND (e.summary LIKE ? ESCAPE '\\' OR e.kind LIKE ? ESCAPE '\\' "
                "OR CAST(e.response_status AS TEXT) = ?))))"
            )
            params.extend((pattern, normalized_query, timestamp - REQUEST_HISTORY_HOURS * 3600,
                           pattern, pattern, normalized_query))
            request_number = normalized_query.removeprefix("#")
            if request_number.isascii() and request_number.isdecimal():
                clauses[-1] = f"({clauses[-1]} OR CAST(origin_request_id AS TEXT) = ?)"
                params.append(request_number)
            if self.session_search_resolver is not None:
                try:
                    matched = tuple(thread for thread in self.session_search_resolver(normalized_query)
                                    if isinstance(thread, str) and thread)
                except (OSError, sqlite3.Error, TypeError, ValueError):
                    matched = ()
                if matched:
                    clauses[-1] = (
                        f"({clauses[-1]} OR thread_id IN (SELECT thread_id FROM matched_session_threads) "
                        "OR root_thread_id IN (SELECT thread_id FROM matched_session_threads))"
                    )
        if cursor:
            try:
                cursor_time_hex, cursor_id_text = cursor.rsplit("@", 1)
                cursor_time = float.fromhex(cursor_time_hex)
                cursor_id = int(cursor_id_text)
                if not math.isfinite(cursor_time) or cursor_id < 0:
                    raise ValueError
            except (AttributeError, OverflowError, TypeError, ValueError) as exc:
                raise ValueError("请求记录游标无效") from exc
            clauses.append("(sort_at < ? OR (sort_at = ? AND cursor_id < ?))")
            params.extend((cursor_time, cursor_time, cursor_id))
        where = " AND ".join(clauses)
        # Older databases stored a missing cache count as zero. Only a recorded
        # upstream zero is a miss. Read that field lazily and fetch the
        # metadata for history turns only after pagination.
        common_table = """
            WITH items AS (
                SELECT finished_at AS sort_at, id * 2 AS cursor_id,
                       origin_request_id, attempt_started_at,
                       started_at, finished_at, last_activity_at, provider_id, thread_id,
                       session_key, session_name, model, upstream_model,
                       upstream_response_model, upstream_model_mismatch,
                       reasoning_effort, reasoning_effort_update, reasoning_mode, reasoning_effort_override,
                       status_code, succeeded,
                       outcome, duration_ms, retry_count, error_kind, error_summary,
                       input_tokens, output_tokens, total_tokens, cached_tokens,
                       CASE
                           WHEN usage_source = 'upstream' AND cached_tokens BETWEEN 1 AND input_tokens
                               THEN input_tokens
                           WHEN usage_source = 'upstream' AND input_tokens > 0 AND cached_tokens = 0
                                AND json_valid(request_parts_json)
                               THEN CASE WHEN json_type(request_parts_json, '$.prompt_cache.read_tokens') = 'integer'
                                         AND json_extract(request_parts_json, '$.prompt_cache.read_tokens') = 0
                                         AND json_type(request_parts_json, '$.prompt_cache.input_tokens') = 'integer'
                                         AND json_extract(request_parts_json, '$.prompt_cache.input_tokens') = input_tokens
                                    THEN input_tokens END
                       END AS cache_input,
                       reasoning_tokens, usage_source, estimate_method,
                       parent_thread_id, root_thread_id, root_session_name, session_kind,
                       request_kind, agent_name, agent_nickname, session_context_json
                FROM request_history
                UNION ALL
                SELECT recorded_at AS sort_at, id * 2 + 1 AS cursor_id,
                       NULL AS origin_request_id, NULL AS attempt_started_at,
                       recorded_at AS started_at, recorded_at AS finished_at,
                       NULL AS last_activity_at,
                       provider_id, NULL AS thread_id, NULL AS session_key,
                       '未知会话' AS session_name, model,
                       NULL AS upstream_model, NULL AS upstream_response_model,
                       NULL AS upstream_model_mismatch, NULL AS reasoning_effort,
                       NULL AS reasoning_effort_update, NULL AS reasoning_mode, NULL AS reasoning_effort_override,
                       status_code, succeeded,
                       CASE WHEN succeeded = 1 THEN 'succeeded' ELSE 'failed' END AS outcome,
                       NULL AS duration_ms, 0 AS retry_count, NULL AS error_kind,
                       NULL AS error_summary, input_tokens, output_tokens,
                       total_tokens, cached_tokens,
                       CASE WHEN usage_source = 'upstream' AND cached_tokens BETWEEN 1 AND input_tokens
                            THEN input_tokens END AS cache_input,
                       reasoning_tokens,
                       usage_source, estimate_method,
                       NULL AS parent_thread_id, NULL AS root_thread_id,
                       NULL AS root_session_name, NULL AS session_kind,
                       NULL AS request_kind, NULL AS agent_name, NULL AS agent_nickname,
                       NULL AS session_context_json
                FROM request_usage AS legacy
                WHERE NOT EXISTS (
                    SELECT 1 FROM request_history AS history
                    WHERE history.usage_id = legacy.id
                )
            )
        """
        count_clauses = [clause for clause in clauses if not clause.startswith("(sort_at <")]
        count_params = params[:-3] if cursor else params
        with self._lock, closing(self._connect()) as connection:
            connection.row_factory = sqlite3.Row
            if matched:
                # Connection-local data avoids variable limits and silently truncated searches.
                connection.execute("CREATE TEMP TABLE matched_session_threads (thread_id TEXT PRIMARY KEY)")
                connection.executemany("INSERT OR IGNORE INTO matched_session_threads VALUES (?)", ((thread,) for thread in matched))
            if self._request_history_cleanup_due(timestamp):
                with connection:
                    self._delete_expired_request_history(connection, timestamp)
            # Aggregate the whole filtered result, before the page cursor.
            totals = connection.execute(
                f"""{common_table}
                    SELECT COUNT(*) AS row_count, COUNT(cache_input) AS samples,
                           SUM(cache_input) AS inputs,
                           SUM(cached_tokens) FILTER (WHERE cache_input IS NOT NULL) AS reads
                    FROM items WHERE {' AND '.join(count_clauses)}""",
                count_params,
            ).fetchone()
            rows = connection.execute(
                f"""
                {common_table}, page AS (
                    SELECT * FROM items
                    WHERE {where}
                    ORDER BY sort_at DESC, cursor_id DESC
                    LIMIT ?
                )
                SELECT page.*, history.request_parts_json
                FROM page LEFT JOIN request_history history
                  ON page.cursor_id % 2 = 0 AND history.id = page.cursor_id / 2
                ORDER BY page.sort_at DESC, page.cursor_id DESC
                """,
                (*params, bounded_limit + 1),
            ).fetchall()
        has_more = len(rows) > bounded_limit
        visible_rows = rows[:bounded_limit]
        last_row = visible_rows[-1] if has_more and visible_rows else None
        return {
            "window": normalized_window,
            "start_at": round(cutoff * 1000),
            "end_at": None if upper_bound is None else round(upper_bound * 1000) - 1,
            "total_count": int(totals["row_count"]),
            "cache_summary": {
                "request_count": totals["samples"],
                "input_tokens": totals["inputs"],
                "cached_tokens": totals["reads"],
            } if totals["samples"] else None,
            "items": [
                {
                    "timeline_key": (
                        None if row["cursor_id"] % 2 else _timeline_key(
                            row["started_at"], row["origin_request_id"], row["cursor_id"] // 2
                        )
                    ),
                    "attempt_started_at": _milliseconds(row["attempt_started_at"]),
                    "started_at": round(float(row["started_at"]) * 1000),
                    "finished_at": round(float(row["finished_at"]) * 1000),
                    "last_activity_at": (
                        None
                        if row["last_activity_at"] is None
                        else round(float(row["last_activity_at"]) * 1000)
                    ),
                    "provider_id": str(row["provider_id"]),
                    "_thread_id": row["thread_id"],
                    "_session_context": decode_context(row["session_context_json"]),
                    "session_key": row["session_key"],
                    "history_turns": _history_turns(row["request_parts_json"]),
                    "session_name": str(row["session_name"]),
                    "model": str(row["model"]),
                    "upstream_model": row["upstream_model"],
                    "upstream_response_model": row["upstream_response_model"],
                    "upstream_model_mismatch": (
                        None
                        if row["upstream_model_mismatch"] is None
                        else bool(row["upstream_model_mismatch"])
                    ),
                    "reasoning_effort": row["reasoning_effort"],
                    "reasoning_effort_update": row["reasoning_effort_update"],
                    "reasoning_mode": row["reasoning_mode"],
                    "reasoning_effort_override": row["reasoning_effort_override"],
                    "status_code": None if row["status_code"] is None else int(row["status_code"]),
                    "succeeded": bool(row["succeeded"]),
                    "outcome": str(row["outcome"]),
                    "duration_ms": (
                        None
                        if row["duration_ms"] is None
                        else int(row["duration_ms"])
                    ),
                    "retry_count": int(row["retry_count"]),
                    "error_kind": row["error_kind"],
                    "error_summary": row["error_summary"],
                    "input_tokens": int(row["input_tokens"]),
                    "output_tokens": int(row["output_tokens"]),
                    "total_tokens": int(row["total_tokens"]),
                    "cached_tokens": int(row["cached_tokens"]),
                    "cache_reported": row["cache_input"] is not None,
                    "reasoning_tokens": int(row["reasoning_tokens"]),
                    "usage_source": row["usage_source"],
                    "estimate_method": row["estimate_method"],
                }
                for row in visible_rows
            ],
            "next_cursor": (
                None
                if last_row is None
                else f"{float(last_row['sort_at']).hex()}@{int(last_row['cursor_id'])}"
            ),
        }

    def matches_retry(self, detail: ActiveRequest, query: str) -> bool:
        with closing(self._connect()) as db:
            return db.execute(
                "SELECT 1 FROM recovery_events WHERE request_started_at=? AND request_id=? "
                "AND recorded_at>=? AND (instr(lower(kind || ' ' || summary), ?) OR response_status=?) LIMIT 1",
                (detail.started_wall_at, detail.request_id, time.time() - REQUEST_HISTORY_HOURS * 3600,
                 query, query),
            ).fetchone() is not None

    def request_timeline(
        self, key: str, router: ProviderRouter, before: int | None = None,
        *, codex: bool = False,
    ) -> dict[str, Any] | None:
        cutoff = time.time() - REQUEST_HISTORY_HOURS * 3600
        status = router.status()
        active = next((r for r in status.active_request_details
                       if _timeline_key(r.started_wall_at, r.request_id) == key), None)
        providers = {p.provider_id: p.name for p in router.providers()}
        with closing(self._connect()) as db:
            db.row_factory = sqlite3.Row
            if active:
                started, request_id = active.started_wall_at, active.request_id
                thread_id = active.thread_id
                current = _live_timing(active, status.retrying_by_request.get(request_id))
                current.update(provider_id=active.provider_id, started_at=_milliseconds(started))
                current.update(
                    traffic_available=active.traffic_available,
                    request_body_bytes=(active.request_body_bytes if active.traffic_available else None),
                    request_parts=_decode_json_mapping(active.request_parts_json),
                    attempt_request_bytes=active.attempt_request_bytes,
                    attempt_response_complete=active.attempt_response_complete,
                )
            else:
                if re.fullmatch(r"history-[0-9]{1,18}", key):
                    where, values = "id=? AND origin_request_id IS NULL", (int(key[8:]),)
                elif re.fullmatch(r"0x[01]\.[0-9a-f]{1,13}p[+-][0-9]{1,3}@[0-9]{1,18}", key):
                    clock, number = key.split("@")
                    where = "started_at=? AND origin_request_id=?"
                    values = (float.fromhex(clock), int(number))
                else:
                    return None
                row = db.execute(
                    "SELECT started_at, finished_at, provider_id, origin_request_id, attempt_started_at, thread_id, "
                    "status_code, succeeded, outcome, duration_ms, retry_count, error_kind, error_summary, "
                    "input_tokens, cached_tokens, usage_source, request_body_bytes, request_parts_json, attempt_request_bytes, "
                    "attempt_response_bytes, attempt_response_complete "
                    f"FROM request_history WHERE {where} AND finished_at>=?", (*values, cutoff)
                ).fetchone()
                if not row:
                    return None
                started, request_id = row["started_at"], row["origin_request_id"]
                current = dict(row)
                thread_id = current.pop("thread_id")
                current.pop("origin_request_id")
                current["succeeded"] = bool(row["succeeded"])
                current["state"] = "succeeded" if row["succeeded"] else "failed"
                current["request_parts"] = _decode_json_mapping(row["request_parts_json"])
                current.pop("request_parts_json", None)
                current["traffic_available"] = row["request_body_bytes"] is not None
                current["attempt_response_complete"] = (
                    None if row["attempt_response_complete"] is None
                    else bool(row["attempt_response_complete"])
                )
                for name in ("started_at", "finished_at", "attempt_started_at"):
                    current[name] = _milliseconds(row[name])
                if request_id is None:
                    # Legacy history has no request sequence. Never guess on a collision.
                    unique = db.execute(
                        "SELECT COUNT(*)=1 FROM request_history WHERE started_at=?", (started,)
                    ).fetchone()[0]
                    ids = db.execute(
                        "SELECT DISTINCT request_id FROM recovery_events WHERE request_started_at=? LIMIT 2",
                        (started,),
                    ).fetchall()
                    if unique and len(ids) == 1:
                        request_id = ids[0][0]
            current["provider_name"] = providers.get(current["provider_id"], current["provider_id"])
            criteria = "request_started_at=? AND request_id=? AND recorded_at>=?"
            params = (started, request_id, cutoff)
            totals = db.execute(
                "SELECT kind, COUNT(*) AS n, "
                "SUM(CASE WHEN kind != 'request_item_id_repair' THEN delay_seconds END) AS delay "
                "FROM recovery_events "
                f"WHERE {criteria} GROUP BY kind ORDER BY n DESC", params,
            ).fetchall()
            traffic_totals = db.execute(
                "SELECT SUM(request_body_bytes), SUM(response_body_bytes), "
                "COUNT(request_body_bytes), COUNT(response_body_bytes) "
                f"FROM recovery_events WHERE {criteria} AND outcome='retrying'",
                params,
            ).fetchone()
            page_size = 50 if before else 5
            rows = db.execute(
                "SELECT id, recorded_at, attempt_started_at, provider_id, attempt, kind, summary, "
                f"delay_seconds, response_status, outcome, "
                "request_body_bytes AS attempt_request_bytes, "
                "response_body_bytes AS attempt_response_bytes, "
                "response_complete AS attempt_response_complete "
                f"FROM recovery_events WHERE {criteria} "
                + ("AND id<? " if before else "") + "ORDER BY id DESC LIMIT ?",
                (*params, *((before,) if before else ()), page_size + 1),
            ).fetchall()
            if codex and thread_id:
                current["session_token_repair"] = repair_status(db, thread_id, cutoff)
        if codex and thread_id:
            current["session_tokens"] = session_token_summary(thread_id)
        events = []
        for row in rows[:page_size]:
            event = dict(row)
            event["summary"] = _sanitize_retry_summary(row["summary"])
            event["provider_name"] = providers.get(row["provider_id"], row["provider_id"])
            event["recorded_at"] = _milliseconds(row["recorded_at"])
            event["attempt_started_at"] = _milliseconds(row["attempt_started_at"])
            event["attempt_response_complete"] = (
                None
                if row["attempt_response_complete"] is None
                else bool(row["attempt_response_complete"])
            )
            events.append(event)
        send_count, receive_count = int(traffic_totals[2]), int(traffic_totals[3])
        send_total = int(traffic_totals[0]) if send_count else 0
        receive_total = int(traffic_totals[1]) if receive_count else 0
        if active:
            if active.attempt_request_bytes is not None:
                send_total += active.attempt_request_bytes
                send_count += 1
                receive_total += active.attempt_response_bytes
                receive_count += 1
        else:
            if current.get("attempt_request_bytes") is not None:
                send_total += int(current["attempt_request_bytes"])
                send_count += 1
            if current.get("attempt_response_bytes") is not None:
                receive_total += int(current["attempt_response_bytes"])
                receive_count += 1
        return {
            "current": current,
            "events": events,
            "traffic": {
                "attempt_send_bytes": send_total if send_count else None,
                "response_read_bytes": receive_total if receive_count else None,
                "recorded_attempts": max(send_count, receive_count),
            },
            "counts": {row["kind"]: row["n"] for row in totals},
            "planned_delay_ms": round(sum(row["delay"] or 0 for row in totals) * 1000),
            "before": events[-1]["id"] if len(rows) > page_size else None,
        }

    def _request_history_cleanup_due(self, now: float) -> bool:
        return (
            now < self._last_request_history_cleanup_at
            or now - self._last_request_history_cleanup_at
            >= REQUEST_HISTORY_CLEANUP_INTERVAL_SECONDS
        )

    def _cleanup_request_history_if_due(
        self,
        connection: sqlite3.Connection,
        now: float,
    ) -> None:
        if self._request_history_cleanup_due(now):
            self._delete_expired_request_history(connection, now)

    def _delete_expired_request_history(
        self,
        connection: sqlite3.Connection,
        now: float,
    ) -> None:
        connection.execute(
            "DELETE FROM request_history WHERE finished_at < ?",
            (now - REQUEST_HISTORY_HOURS * 3600,),
        )
        self._last_request_history_cleanup_at = now

    def historical_report_titles(self, items: list[dict]) -> dict[str, str]:
        """Match legacy reports only within the lifetime of a single numbered request."""
        rows = [(item["id"], int(item["request_id"]), item["at"]) for item in items
                if not item.get("session_name") and str(item.get("request_id", "")).isdecimal()]
        if not rows:
            return {}
        values = ",".join("(?,?,?)" for _ in rows)
        with closing(self._connect()) as connection:
            matches = connection.execute(f"""
                WITH reports(id, request_id, at) AS (VALUES {values})
                SELECT r.id, MIN(h.session_name)
                FROM reports r JOIN request_history h
                  ON h.started_at BETWEEN r.at - 3600 AND r.at
                 AND h.origin_request_id = r.request_id AND h.finished_at >= r.at
                GROUP BY r.id HAVING COUNT(*) = 1
            """, [value for row in rows for value in row])
            return {key: name for key, name in matches if name and name != "未知会话"}

    def thread_id_for_session_key(self, session_key: str) -> str | None:
        with self._lock, closing(self._connect()) as connection:
            row = connection.execute(
                """
                SELECT thread_id FROM request_history
                WHERE session_key = ? AND thread_id IS NOT NULL
                ORDER BY finished_at DESC LIMIT 1
                """,
                (session_key,),
            ).fetchone()
        return None if row is None else str(row[0])

    def recent_sessions(self, since: float) -> tuple[dict[str, Any], ...]:
        """Return sessions represented by recent request history.

        The Codex session index is authoritative for names when available, but
        requests can arrive before that index is updated. Keep this fallback
        small and internal: only thread IDs, names, and last activity are
        returned to the profile merger.
        """
        cutoff = float(since)
        with self._lock, closing(self._connect()) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """
                SELECT thread_id, session_name, finished_at
                FROM request_history
                WHERE finished_at >= ? AND thread_id IS NOT NULL
                ORDER BY finished_at DESC, id DESC
                """,
                (cutoff,),
            ).fetchall()

        sessions: dict[str, dict[str, Any]] = {}
        for row in rows:
            thread_id = str(row["thread_id"])
            if thread_id in sessions:
                continue
            sessions[thread_id] = {
                "thread_id": thread_id,
                "name": str(row["session_name"] or "未知会话").strip() or "未知会话",
                "updated_at": float(row["finished_at"]),
            }
        return tuple(sessions.values())

    def summary(
        self,
        window: str,
        *,
        start_at: float | None = None,
        end_at: float | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        normalized = window.strip().lower()
        if normalized not in USAGE_WINDOWS:
            raise ValueError("不支持的 Token 统计时间范围")
        timestamp = time.time() if now is None else float(now)
        if normalized == "custom":
            cutoff, upper_bound = _custom_time_bounds(start_at, end_at)
        else:
            cutoff = _usage_window_cutoff(normalized, timestamp)
            upper_bound = None
        clauses: list[str] = []
        params: list[float] = []
        if cutoff is not None:
            clauses.append("recorded_at >= ?")
            params.append(cutoff)
        if upper_bound is not None:
            clauses.append("recorded_at < ?")
            params.append(upper_bound)
        where = "" if not clauses else f"WHERE {' AND '.join(clauses)}"
        aggregate = """
            COUNT(*) AS request_count,
            COALESCE(SUM(CASE WHEN succeeded = 1 THEN 1 ELSE 0 END), 0)
                AS successful_requests,
            COALESCE(SUM(CASE WHEN succeeded = 1 THEN 0 ELSE 1 END), 0)
                AS failed_requests,
            COALESCE(SUM(input_tokens), 0) AS input_tokens,
            COALESCE(SUM(output_tokens), 0) AS output_tokens,
            COALESCE(SUM(total_tokens), 0) AS total_tokens,
            COALESCE(SUM(CASE WHEN succeeded = 1 THEN total_tokens ELSE 0 END), 0)
                AS successful_tokens,
            COALESCE(SUM(CASE WHEN succeeded = 1 THEN 0 ELSE total_tokens END), 0)
                AS failed_tokens,
            COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
            COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens,
            COALESCE(SUM(CASE WHEN usage_source = 'estimated' THEN 1 ELSE 0 END), 0)
                AS estimated_requests,
            MAX(recorded_at) AS last_request_at,
            MAX(CASE WHEN succeeded = 1 THEN recorded_at END)
                AS last_success_at
        """
        with self._lock, closing(self._connect()) as connection:
            connection.row_factory = sqlite3.Row
            total = connection.execute(
                f"SELECT {aggregate} FROM request_usage {where}", params
            ).fetchone()
            rows = connection.execute(
                f"""
                SELECT provider_id, {aggregate}
                FROM request_usage {where}
                GROUP BY provider_id
                """,
                params,
            ).fetchall()
        return {
            "window": normalized,
            "cutoff": cutoff,
            "start_at": None if cutoff is None else round(cutoff * 1000),
            "end_at": None if upper_bound is None else round(upper_bound * 1000) - 1,
            "total": _usage_summary_row(total),
            "by_provider": {
                str(row["provider_id"]): _usage_summary_row(row) for row in rows
            },
        }

    def history(
        self,
        *,
        provider_id: str,
        window: str,
        start_at: float | None = None,
        end_at: float | None = None,
        cursor: str | None = None,
        limit: int = USAGE_HISTORY_PAGE_LIMIT,
        now: float | None = None,
    ) -> dict[str, Any]:
        normalized = window.strip().lower()
        if normalized not in USAGE_WINDOWS:
            raise ValueError("不支持的 Token 统计时间范围")
        timestamp = time.time() if now is None else float(now)
        if normalized == "custom":
            cutoff, upper_bound = _custom_time_bounds(start_at, end_at)
        else:
            cutoff = _usage_window_cutoff(normalized, timestamp)
            upper_bound = None
        bounded_limit = max(1, min(int(limit), USAGE_HISTORY_PAGE_LIMIT))
        clauses = ["provider_id = ?"]
        params: list[Any] = [str(provider_id)]
        if cutoff is not None:
            clauses.append("recorded_at >= ?")
            params.append(cutoff)
        if upper_bound is not None:
            clauses.append("recorded_at < ?")
            params.append(upper_bound)
        count_clauses = list(clauses)
        count_params = list(params)
        if cursor:
            try:
                cursor_time_hex, cursor_id_text = cursor.rsplit("@", 1)
                cursor_time = float.fromhex(cursor_time_hex)
                cursor_id = int(cursor_id_text)
                if not math.isfinite(cursor_time) or cursor_id < 0:
                    raise ValueError
            except (AttributeError, OverflowError, TypeError, ValueError) as exc:
                raise ValueError("请求记录游标无效") from exc
            clauses.append("(recorded_at < ? OR (recorded_at = ? AND id < ?))")
            params.extend((cursor_time, cursor_time, cursor_id))
        where = " AND ".join(clauses)
        count_where = " AND ".join(count_clauses)
        with self._lock, closing(self._connect()) as connection:
            connection.row_factory = sqlite3.Row
            total = connection.execute(
                f"""
                SELECT COUNT(*) AS request_count,
                       COALESCE(SUM(CASE WHEN succeeded = 1 THEN 1 ELSE 0 END), 0)
                           AS successful_requests,
                       COALESCE(SUM(CASE WHEN succeeded = 1 THEN 0 ELSE 1 END), 0)
                           AS failed_requests,
                       COALESCE(SUM(input_tokens), 0) AS input_tokens,
                       COALESCE(SUM(output_tokens), 0) AS output_tokens,
                       COALESCE(SUM(total_tokens), 0) AS total_tokens,
                       COALESCE(SUM(CASE WHEN succeeded = 1 THEN total_tokens ELSE 0 END), 0)
                           AS successful_tokens,
                       COALESCE(SUM(CASE WHEN succeeded = 1 THEN 0 ELSE total_tokens END), 0)
                           AS failed_tokens,
                       COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                       COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens,
                       COALESCE(SUM(CASE WHEN usage_source = 'estimated' THEN 1 ELSE 0 END), 0)
                           AS estimated_requests,
                       MAX(recorded_at) AS last_request_at,
                       MAX(CASE WHEN succeeded = 1 THEN recorded_at END)
                           AS last_success_at
                FROM request_usage
                WHERE {count_where}
                """,
                count_params,
            ).fetchone()
            total_count = int(total["request_count"])
            rows = connection.execute(
                f"""
                SELECT id, recorded_at, model, input_tokens, output_tokens,
                       total_tokens, cached_tokens, reasoning_tokens,
                       usage_source, estimate_method, status_code, succeeded
                FROM request_usage
                WHERE {where}
                ORDER BY recorded_at DESC, id DESC
                LIMIT ?
                """,
                (*params, bounded_limit + 1),
            ).fetchall()
        has_more = len(rows) > bounded_limit
        visible_rows = rows[:bounded_limit]
        last_row = visible_rows[-1] if has_more and visible_rows else None
        return {
            "window": normalized,
            "start_at": None if cutoff is None else round(cutoff * 1000),
            "end_at": None if upper_bound is None else round(upper_bound * 1000) - 1,
            "provider_id": str(provider_id),
            "total_count": total_count,
            "total": _usage_summary_row(total),
            "items": [
                {
                    "recorded_at": round(float(row["recorded_at"]) * 1000),
                    "model": str(row["model"]),
                    "input_tokens": int(row["input_tokens"]),
                    "output_tokens": int(row["output_tokens"]),
                    "total_tokens": int(row["total_tokens"]),
                    "cached_tokens": int(row["cached_tokens"]),
                    "reasoning_tokens": int(row["reasoning_tokens"]),
                    "usage_source": str(row["usage_source"]),
                    "estimate_method": (
                        None
                        if row["estimate_method"] is None
                        else str(row["estimate_method"])
                    ),
                    "status_code": int(row["status_code"]),
                    "succeeded": bool(row["succeeded"]),
                }
                for row in visible_rows
            ],
            "next_cursor": (
                None
                if last_row is None
                else f"{float(last_row['recorded_at']).hex()}@{int(last_row['id'])}"
            ),
        }

    def timeline(
        self,
        window: str,
        *,
        start_at: float | None = None,
        end_at: float | None = None,
        provider_id: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        normalized = window.strip().lower()
        if normalized not in USAGE_WINDOWS:
            raise ValueError("不支持的 Token 统计时间范围")
        timestamp = time.time() if now is None else float(now)
        if normalized == "custom":
            raw_lower, upper = _custom_time_bounds(
                start_at,
                end_at,
                max_seconds=TIMELINE_MAX_CUSTOM_SECONDS,
            )
        else:
            raw_lower = _usage_window_cutoff(normalized, timestamp)
            upper = timestamp
        clauses: list[str] = []
        params: list[Any] = []
        if provider_id is not None:
            clauses.append("provider_id = ?")
            params.append(str(provider_id))
        with self._lock, closing(self._connect()) as connection:
            connection.row_factory = sqlite3.Row
            if raw_lower is None:
                earliest = connection.execute(
                    "SELECT MIN(recorded_at) AS earliest FROM request_usage"
                ).fetchone()["earliest"]
                raw_lower = None if earliest is None else float(earliest)
            if raw_lower is None:
                return {
                    "window": normalized,
                    "granularity": "day",
                    "start_at": None,
                    "end_at": round(upper * 1000) - 1,
                    "provider_id": None if provider_id is None else str(provider_id),
                    "buckets": [],
                    "total": dict.fromkeys(TIMELINE_BUCKET_FIELDS, 0),
                }
            granularity = _timeline_granularity(upper - raw_lower)
            step = _timeline_bucket_seconds(granularity)
            anchor = _align_timeline_start(raw_lower, granularity)
            clauses.insert(0, "recorded_at >= ?")
            params.insert(0, raw_lower)
            clauses.append("recorded_at < ?")
            params.append(upper)
            rows = connection.execute(
                f"""
                SELECT CAST((recorded_at - ?) / ? AS INTEGER) AS bucket_index,
                       COUNT(*) AS request_count,
                       COALESCE(
                           SUM(CASE WHEN succeeded = 1 THEN 1 ELSE 0 END), 0
                       ) AS successful_requests,
                       COALESCE(
                           SUM(CASE WHEN succeeded = 1 THEN 0 ELSE 1 END), 0
                       ) AS failed_requests,
                       COALESCE(SUM(input_tokens), 0) AS input_tokens,
                       COALESCE(SUM(output_tokens), 0) AS output_tokens,
                       COALESCE(SUM(total_tokens), 0) AS total_tokens,
                       COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                       COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens
                FROM request_usage
                WHERE {" AND ".join(clauses)}
                GROUP BY bucket_index
                """,
                (anchor, step, *params),
            ).fetchall()
        grouped = {int(row["bucket_index"]): row for row in rows}
        buckets: list[dict[str, Any]] = []
        total = dict.fromkeys(TIMELINE_BUCKET_FIELDS, 0)
        index = 0
        bucket_start = anchor
        while bucket_start < upper:
            row = grouped.get(index)
            bucket = {
                "start_at": round(bucket_start * 1000),
                "end_at": round((bucket_start + step) * 1000) - 1,
            }
            for field in TIMELINE_BUCKET_FIELDS:
                value = int(row[field]) if row is not None else 0
                bucket[field] = value
                total[field] += value
            buckets.append(bucket)
            index += 1
            bucket_start += step
        return {
            "window": normalized,
            "granularity": granularity,
            "start_at": round(anchor * 1000),
            "end_at": round(upper * 1000) - 1,
            "provider_id": None if provider_id is None else str(provider_id),
            "buckets": buckets,
            "total": total,
        }

    def weekday_hour(
        self,
        window: str,
        *,
        start_at: float | None = None,
        end_at: float | None = None,
        provider_id: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Aggregate usage into a 7×24 (Monday-first weekday × hour) matrix."""
        normalized = window.strip().lower()
        if normalized not in USAGE_WINDOWS:
            raise ValueError("不支持的 Token 统计时间范围")
        timestamp = time.time() if now is None else float(now)
        if normalized == "custom":
            raw_lower, upper = _custom_time_bounds(
                start_at,
                end_at,
                max_seconds=TIMELINE_MAX_CUSTOM_SECONDS,
            )
        else:
            raw_lower = _usage_window_cutoff(normalized, timestamp)
            upper = timestamp
        matrix: list[list[dict[str, int]]] = [
            [dict.fromkeys(TIMELINE_BUCKET_FIELDS, 0) for _ in range(24)]
            for _ in range(7)
        ]
        total = dict.fromkeys(TIMELINE_BUCKET_FIELDS, 0)
        clauses: list[str] = []
        params: list[Any] = []
        if provider_id is not None:
            clauses.append("provider_id = ?")
            params.append(str(provider_id))
        with self._lock, closing(self._connect()) as connection:
            connection.row_factory = sqlite3.Row
            if raw_lower is None:
                earliest = connection.execute(
                    "SELECT MIN(recorded_at) AS earliest FROM request_usage"
                ).fetchone()["earliest"]
                raw_lower = None if earliest is None else float(earliest)
            rows: list[sqlite3.Row] = []
            if raw_lower is not None:
                clauses.extend(["recorded_at >= ?", "recorded_at < ?"])
                params.extend([raw_lower, upper])
                rows = connection.execute(
                    f"""
                    SELECT (CAST(strftime('%w', recorded_at, 'unixepoch', 'localtime')
                            AS INTEGER) + 6) % 7 AS weekday,
                           CAST(strftime('%H', recorded_at, 'unixepoch', 'localtime')
                            AS INTEGER) AS hour,
                           COUNT(*) AS request_count,
                           COALESCE(
                               SUM(CASE WHEN succeeded = 1 THEN 1 ELSE 0 END), 0
                           ) AS successful_requests,
                           COALESCE(
                               SUM(CASE WHEN succeeded = 1 THEN 0 ELSE 1 END), 0
                           ) AS failed_requests,
                           COALESCE(SUM(input_tokens), 0) AS input_tokens,
                           COALESCE(SUM(output_tokens), 0) AS output_tokens,
                           COALESCE(SUM(total_tokens), 0) AS total_tokens,
                           COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                           COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens
                    FROM request_usage
                    WHERE {" AND ".join(clauses)}
                    GROUP BY weekday, hour
                    """,
                    params,
                ).fetchall()
        for row in rows:
            cell = matrix[int(row["weekday"])][int(row["hour"])]
            for field in TIMELINE_BUCKET_FIELDS:
                value = int(row[field])
                cell[field] = value
                total[field] += value
        return {
            "window": normalized,
            "start_at": None if raw_lower is None else round(raw_lower * 1000),
            "end_at": round(upper * 1000) - 1,
            "provider_id": None if provider_id is None else str(provider_id),
            "matrix": matrix,
            "total": total,
        }


class RecoveryHistoryStore:
    """Persist sanitized recovery events without request or response content."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._last_cleanup_at = 0.0
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def _initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute("PRAGMA journal_mode = WAL")
            _ensure_recovery_schema(connection)
            self._delete_expired(connection, time.time())

    def record(
        self,
        *,
        request_id: int,
        provider_id: str,
        attempt: int,
        max_attempts: int,
        delay_seconds: float | None,
        kind: str,
        summary: str,
        stage: str,
        outcome: str,
        recorded_at: float | None = None,
        request_started_at: float | None = None,
        attempt_started_at: float | None = None,
        response_status: int | None = None,
        request_body_bytes: int | None = None,
        response_body_bytes: int | None = None,
        response_complete: bool | None = None,
    ) -> None:
        timestamp = time.time() if recorded_at is None else float(recorded_at)
        values = (
            timestamp,
            None if request_started_at is None else float(request_started_at),
            max(0, int(request_id)),
            str(provider_id),
            max(1, int(attempt)),
            int(max_attempts),
            None if delay_seconds is None else max(0.0, float(delay_seconds)),
            str(kind),
            _sanitize_retry_summary(summary),
            str(stage),
            str(outcome),
            attempt_started_at,
            response_status,
            None if request_body_bytes is None else max(0, int(request_body_bytes)),
            None if response_body_bytes is None else max(0, int(response_body_bytes)),
            None if response_complete is None else int(bool(response_complete)),
        )
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO recovery_events (
                    recorded_at, request_started_at, request_id, provider_id,
                    attempt, max_attempts, delay_seconds, kind, summary, stage, outcome,
                    attempt_started_at, response_status, request_body_bytes,
                    response_body_bytes, response_complete
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                values,
            )
            self._cleanup_if_due(connection, timestamp)

    def history(
        self,
        *,
        now: float | None = None,
        limit: int = RECOVERY_HISTORY_API_LIMIT,
        cursor: str | None = None,
        grouped: bool = False,
    ) -> dict[str, Any]:
        if grouped:
            return self.grouped_history(now=now, limit=limit, cursor=cursor)
        timestamp = time.time() if now is None else float(now)
        cutoff = timestamp - RECOVERY_HISTORY_HOURS * 3600
        bounded_limit = max(1, min(int(limit), RECOVERY_HISTORY_API_LIMIT))
        clauses = ["recorded_at >= ?"]
        params: list[Any] = [cutoff]
        if cursor:
            try:
                cursor_time_hex, cursor_id_text = cursor.rsplit("@", 1)
                cursor_time = float.fromhex(cursor_time_hex)
                cursor_id = int(cursor_id_text)
                if not math.isfinite(cursor_time) or cursor_id < 0:
                    raise ValueError
            except (AttributeError, OverflowError, TypeError, ValueError) as exc:
                raise ValueError("恢复记录游标无效") from exc
            clauses.append("(recorded_at < ? OR (recorded_at = ? AND id < ?))")
            params.extend((cursor_time, cursor_time, cursor_id))
        where = " AND ".join(clauses)
        with self._lock, closing(self._connect()) as connection:
            connection.row_factory = sqlite3.Row
            if self._cleanup_due(timestamp):
                with connection:
                    self._delete_expired(connection, timestamp)
            total_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM recovery_events WHERE recorded_at >= ?",
                    (cutoff,),
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"""
                SELECT id, recorded_at, request_started_at, request_id, provider_id,
                       attempt, max_attempts, delay_seconds, kind, summary, stage, outcome
                FROM recovery_events
                WHERE {where}
                ORDER BY recorded_at DESC, id DESC
                LIMIT ?
                """,
                (*params, bounded_limit + 1),
            ).fetchall()
        has_more = len(rows) > bounded_limit
        visible_rows = rows[:bounded_limit]
        last_row = visible_rows[-1] if has_more and visible_rows else None
        return {
            "window_hours": RECOVERY_HISTORY_HOURS,
            "total_count": total_count,
            "truncated": has_more,
            "items": [
                {
                    "request_id": int(row["request_id"]),
                    "provider_id": str(row["provider_id"]),
                    "attempt": int(row["attempt"]),
                    "max_attempts": int(row["max_attempts"]),
                    "delay_seconds": (
                        None
                        if row["delay_seconds"] is None
                        else round(float(row["delay_seconds"]), 1)
                    ),
                    "kind": str(row["kind"]),
                    "summary": _sanitize_retry_summary(str(row["summary"])),
                    "stage": str(row["stage"]),
                    "outcome": str(row["outcome"]),
                    "recorded_at": round(float(row["recorded_at"]) * 1000),
                    "request_started_at": (
                        None
                        if row["request_started_at"] is None
                        else round(float(row["request_started_at"]) * 1000)
                    ),
                }
                for row in visible_rows
            ],
            "next_cursor": (
                None
                if last_row is None
                else f"{float(last_row['recorded_at']).hex()}@{int(last_row['id'])}"
            ),
        }

    def grouped_history(
        self,
        *,
        now: float | None = None,
        limit: int = RECOVERY_HISTORY_API_LIMIT,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Return one latest summary for each retry request lifecycle."""
        timestamp = time.time() if now is None else float(now)
        cutoff = timestamp - RECOVERY_HISTORY_HOURS * 3600
        bounded_limit = max(1, min(int(limit), RECOVERY_HISTORY_API_LIMIT))
        cursor_clauses: list[str] = []
        cursor_params: list[Any] = []
        if cursor:
            try:
                cursor_time_hex, cursor_id_text = cursor.rsplit("@", 1)
                cursor_time = float.fromhex(cursor_time_hex)
                cursor_id = int(cursor_id_text)
                if not math.isfinite(cursor_time) or cursor_id < 0:
                    raise ValueError
            except (AttributeError, OverflowError, TypeError, ValueError) as exc:
                raise ValueError("恢复记录游标无效") from exc
            cursor_clauses.append(
                "(recorded_at < ? OR (recorded_at = ? AND id < ?))"
            )
            cursor_params.extend((cursor_time, cursor_time, cursor_id))
        cursor_where = "" if not cursor_clauses else " AND " + " AND ".join(cursor_clauses)
        ranked = """
            WITH ranked AS (
                SELECT id, recorded_at, request_started_at, request_id,
                       provider_id, attempt, max_attempts, delay_seconds,
                       kind, summary, stage, outcome,
                       MIN(recorded_at) OVER (
                           PARTITION BY request_id, request_started_at
                       ) AS first_recorded_at,
                       COUNT(*) OVER (
                           PARTITION BY request_id, request_started_at
                       ) AS event_count,
                       MAX(attempt) OVER (
                           PARTITION BY request_id, request_started_at
                       ) AS max_attempt,
                       ROW_NUMBER() OVER (
                           PARTITION BY request_id, request_started_at
                           ORDER BY recorded_at DESC, id DESC
                       ) AS latest_rank
                FROM recovery_events
                WHERE recorded_at >= ?
            )
        """
        with self._lock, closing(self._connect()) as connection:
            connection.row_factory = sqlite3.Row
            if self._cleanup_due(timestamp):
                with connection:
                    self._delete_expired(connection, timestamp)
            total_count = int(
                connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM (
                        SELECT request_id, request_started_at
                        FROM recovery_events
                        WHERE recorded_at >= ?
                        GROUP BY request_id, request_started_at
                    )
                    """,
                    (cutoff,),
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"""
                {ranked}
                SELECT * FROM ranked
                WHERE latest_rank = 1{cursor_where}
                ORDER BY recorded_at DESC, id DESC
                LIMIT ?
                """,
                (cutoff, *cursor_params, bounded_limit + 1),
            ).fetchall()
        has_more = len(rows) > bounded_limit
        visible_rows = rows[:bounded_limit]
        last_row = visible_rows[-1] if has_more and visible_rows else None
        return {
            "window_hours": RECOVERY_HISTORY_HOURS,
            "grouped": True,
            "total_count": total_count,
            "truncated": has_more,
            "items": [
                {
                    "request_id": int(row["request_id"]),
                    "provider_id": str(row["provider_id"]),
                    "attempt": int(row["max_attempt"]),
                    "max_attempts": int(row["max_attempts"]),
                    "delay_seconds": (
                        None
                        if row["delay_seconds"] is None
                        else round(float(row["delay_seconds"]), 1)
                    ),
                    "kind": str(row["kind"]),
                    "summary": _sanitize_retry_summary(str(row["summary"])),
                    "stage": str(row["stage"]),
                    "outcome": str(row["outcome"]),
                    "recorded_at": round(float(row["recorded_at"]) * 1000),
                    "request_started_at": (
                        None
                        if row["request_started_at"] is None
                        else round(float(row["request_started_at"]) * 1000)
                    ),
                    "first_recorded_at": round(float(row["first_recorded_at"]) * 1000),
                    "last_recorded_at": round(float(row["recorded_at"]) * 1000),
                    "event_count": int(row["event_count"]),
                    "retry_count": max(0, int(row["max_attempt"]) - 1),
                }
                for row in visible_rows
            ],
            "next_cursor": (
                None
                if last_row is None
                else f"{float(last_row['recorded_at']).hex()}@{int(last_row['id'])}"
            ),
        }

    def _cleanup_due(self, now: float) -> bool:
        return (
            now < self._last_cleanup_at
            or now - self._last_cleanup_at
            >= RECOVERY_HISTORY_CLEANUP_INTERVAL_SECONDS
        )

    def _cleanup_if_due(self, connection: sqlite3.Connection, now: float) -> None:
        if self._cleanup_due(now):
            self._delete_expired(connection, now)

    def _delete_expired(self, connection: sqlite3.Connection, now: float) -> None:
        # Uncorrelated legacy errors only belong to the 24-hour recovery panel.
        connection.execute(
            "DELETE FROM recovery_events WHERE recorded_at < ? "
            "OR (request_started_at IS NULL AND recorded_at < ?)",
            (now - REQUEST_HISTORY_HOURS * 3600, now - RECOVERY_HISTORY_HOURS * 3600),
        )
        self._last_cleanup_at = now


def _usage_summary_row(row: sqlite3.Row | None) -> dict[str, Any]:
    fields = (
        "request_count",
        "successful_requests",
        "failed_requests",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "successful_tokens",
        "failed_tokens",
        "cached_tokens",
        "reasoning_tokens",
        "estimated_requests",
    )
    summary: dict[str, Any] = {
        field: int(row[field] or 0) if row is not None else 0 for field in fields
    }
    summary["last_success_at"] = (
        None
        if row is None or row["last_success_at"] is None
        else round(float(row["last_success_at"]) * 1000)
    )
    summary["last_request_at"] = (
        None
        if row is None or row["last_request_at"] is None
        else round(float(row["last_request_at"]) * 1000)
    )
    return summary


def _usage_window_cutoff(window: str, now: float) -> float | None:
    if window == "all":
        return None
    if window == "today":
        local = time.localtime(now)
        return time.mktime(
            (local.tm_year, local.tm_mon, local.tm_mday, 0, 0, 0, 0, 0, -1)
        )
    seconds = {"24h": 24 * 3600, "7d": 7 * 24 * 3600, "30d": 30 * 24 * 3600}
    return now - seconds[window]


def _custom_time_bounds(
    start_at: float | None,
    end_at: float | None,
    *,
    max_seconds: float | None = None,
) -> tuple[float, float]:
    try:
        start = float(start_at)
        end = float(end_at)
    except (TypeError, ValueError) as exc:
        raise ValueError("自定义时间必须同时提供开始和结束时间") from exc
    if not math.isfinite(start) or not math.isfinite(end):
        raise ValueError("自定义时间格式无效")
    if start >= end:
        raise ValueError("开始时间必须早于结束时间")
    if max_seconds is not None and end - start > max_seconds:
        raise ValueError(f"自定义时间范围不能超过 {round(max_seconds / 86400)} 天")
    return start, end


def _timeline_granularity(span_seconds: float) -> str:
    return "hour" if span_seconds <= TIMELINE_HOURLY_SPAN_SECONDS else "day"


def _timeline_bucket_seconds(granularity: str) -> int:
    return 3600 if granularity == "hour" else 24 * 3600


def _align_timeline_start(timestamp: float, granularity: str) -> float:
    if granularity == "hour":
        return math.floor(timestamp / 3600) * 3600
    local = time.localtime(timestamp)
    return time.mktime(
        (local.tm_year, local.tm_mon, local.tm_mday, 0, 0, 0, 0, 0, -1)
    )


def _query_time_range(
    request: Request,
    *,
    window_param: str,
    default_window: str,
    allowed_windows: set[str],
    max_custom_seconds: float | None = None,
) -> tuple[str, float | None, float | None]:
    window = request.query_params.get(window_param, default_window).strip().lower()
    if window not in allowed_windows:
        raise ValueError("时间范围无效")
    if window != "custom":
        return window, None, None
    try:
        start_ms = int(request.query_params.get("start_at", ""))
        end_ms = int(request.query_params.get("end_at", ""))
    except ValueError as exc:
        raise ValueError("自定义时间必须同时提供开始和结束时间") from exc
    start, end_inclusive = _custom_time_bounds(
        start_ms / 1000,
        end_ms / 1000,
        max_seconds=max_custom_seconds,
    )
    return window, start, end_inclusive + 0.001


class UsageCapture:
    """Observe a streamed upstream response and resolve one final usage record."""

    def __init__(self, request_body: bytes, upstream_path: str) -> None:
        self.request_body = request_body
        self.upstream_path = upstream_path
        self.model = _request_model(request_body)
        self._response = bytearray()
        self._line_buffer = bytearray()
        self._output_segments: list[str] = []
        self._saw_output_delta = False
        self._upstream_usage: TokenUsage | None = None
        self._saw_successful_terminal_event = False
        self._finalized = False
        self._response_model_observer = UpstreamResponseModelObserver(
            protocol="openai"
        )

    @property
    def upstream_response_model(self) -> str | None:
        return self._response_model_observer.model

    @property
    def upstream_response_model_conflict(self) -> bool:
        return self._response_model_observer.conflict

    @property
    def saw_successful_terminal_event(self) -> bool:
        return self._saw_successful_terminal_event

    def feed(self, chunk: bytes) -> None:
        if self._finalized or not chunk:
            return
        remaining = USAGE_RESPONSE_BUFFER_BYTES - len(self._response)
        if remaining > 0:
            self._response.extend(chunk[:remaining])
        self._line_buffer.extend(chunk)
        while True:
            newline = self._line_buffer.find(b"\n")
            if newline < 0:
                break
            line = bytes(self._line_buffer[:newline]).strip()
            del self._line_buffer[: newline + 1]
            self._observe_sse_line(line)
        if len(self._line_buffer) > USAGE_RESPONSE_BUFFER_BYTES:
            del self._line_buffer[:-USAGE_RESPONSE_BUFFER_BYTES]

    def finalize(self, status_code: int) -> TokenUsage | None:
        if self._finalized:
            return None
        self._finalized = True
        if self._line_buffer:
            self._observe_sse_line(bytes(self._line_buffer).strip())
            self._line_buffer.clear()
        root = _decode_json(bytes(self._response))
        if root is not None:
            self._observe_json(root)
        if self._upstream_usage is not None:
            return self._upstream_usage
        if not 200 <= status_code < 300 or not _is_generation_path(self.upstream_path):
            return None
        if root is not None and not self._saw_output_delta:
            self._output_segments.extend(_response_output_segments(root))
        input_text = "\n".join(_request_token_segments(self.request_body))
        output_text = "\n".join(self._output_segments)
        input_tokens, input_method = _estimate_text_tokens(input_text, self.model)
        output_tokens, output_method = _estimate_text_tokens(output_text, self.model)
        method = input_method if input_method == output_method else f"{input_method}+{output_method}"
        return TokenUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
            source="estimated",
            estimate_method=method,
        )

    def _observe_sse_line(self, line: bytes) -> None:
        if not line.startswith(b"data:"):
            return
        payload = line[5:].strip()
        if not payload or payload == b"[DONE]":
            return
        root = _decode_json(payload)
        if root is not None:
            self._observe_json(root)

    def _observe_json(self, root: Any) -> None:
        if not isinstance(root, dict):
            return
        self._response_model_observer.observe(root)
        usage = _usage_from_payload(root)
        if usage is not None:
            self._upstream_usage = usage
        event_type = root.get("type")
        response = root.get("response") if isinstance(root.get("response"), dict) else {}
        if (
            event_type == "response.completed"
            and root.get("status") != "failed"
            and response.get("status") != "failed"
        ):
            self._saw_successful_terminal_event = True
        if event_type in {
            "response.output_text.delta",
            "response.function_call_arguments.delta",
            "response.reasoning_summary_text.delta",
            "response.reasoning_text.delta",
        }:
            delta = root.get("delta")
            if isinstance(delta, str) and delta:
                self._output_segments.append(delta)
                self._saw_output_delta = True


def _decode_json(payload: bytes) -> Any | None:
    try:
        return json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def _input_item_id_error_index(root: Any) -> int | None:
    """Return the rejected input index only for the exact upstream error shape."""
    if not isinstance(root, dict):
        return None
    response = root.get("response") if isinstance(root.get("response"), dict) else {}
    candidates = (root, root.get("error"), response, response.get("error"))
    for node in candidates:
        if not isinstance(node, dict):
            continue
        if (
            node.get("type") != "invalid_request_error"
            or node.get("code") != "invalid_value"
        ):
            continue
        match = INPUT_ITEM_ID_ERROR_PARAM_RE.fullmatch(str(node.get("param", "")))
        if match is not None:
            return int(match.group(1))
    return None


def _input_item_id_error_index_from_body(body: bytes) -> int | None:
    return _input_item_id_error_index(_decode_json(body))


def _strip_input_item_ids(
    payload: bytes,
    *,
    only_indexes: Iterable[int] | None = None,
) -> tuple[bytes | None, int]:
    """Remove safe top-level Responses input item IDs from a fresh JSON copy."""
    root = _decode_json(payload)
    if not isinstance(root, dict) or not isinstance(root.get("input"), list):
        return None, 0
    items = root["input"]
    changed = 0
    indexes = range(len(items)) if only_indexes is None else tuple(only_indexes)
    for index in indexes:
        if not isinstance(index, int) or index < 0 or index >= len(items):
            continue
        item = items[index]
        if not isinstance(item, dict):
            continue
        if item.get("type") == "item_reference":
            continue
        if isinstance(item.get("id"), str):
            item.pop("id", None)
            changed += 1
    if not changed:
        return None, 0
    try:
        return json.dumps(root, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), changed
    except (TypeError, ValueError):
        return None, 0


def _rewrite_request_model(
    payload: bytes,
    target: str | Mapping[str, str],
) -> bytes | None:
    """Rewrite the top-level model using either a fixed name or an exact mapping."""
    if isinstance(target, str):
        if not target.strip():
            return None
        root = _decode_json(payload)
        if not isinstance(root, dict):
            return None
        current = root.get("model")
        if not isinstance(current, str) or not current.strip() or current == target:
            return None
        root["model"] = target
    else:
        if not target:
            return payload
        root = _decode_json(payload)
        if not isinstance(root, dict) or not isinstance(root.get("model"), str):
            return payload
        local_model = root["model"].strip()
        if not local_model:
            return payload
        upstream_model = target.get(local_model, target.get("*"))
        if not isinstance(upstream_model, str) or not upstream_model.strip():
            return payload
        upstream_model = upstream_model.strip()
        if local_model == upstream_model:
            return payload
        root["model"] = upstream_model
    try:
        return json.dumps(root, ensure_ascii=False, separators=(",", ":")).encode("utf-8", errors="backslashreplace")
    except (TypeError, ValueError):
        return None if isinstance(target, str) else payload


def _safe_upstream_response_model(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    return normalized[:MAX_UPSTREAM_RESPONSE_MODEL_CHARS] or None


def _mismatch_db_value(value: Any) -> int | None:
    if value is None:
        return None
    return int(bool(value))


def _request_metadata(
    payload: bytes,
    responses_headers: Mapping[str, str] | None = None,
    *,
    decoded: Any | None = None,
) -> tuple[str, RequestReasoning]:
    root = _decode_json(payload) if decoded is None else decoded
    if not isinstance(root, dict):
        return "unknown", RequestReasoning()
    model = root["model"].strip() if isinstance(root.get("model"), str) else "unknown"
    return model, request_reasoning(root, responses_headers)


def _request_traffic_parts(payload: bytes, root: Any | None = None) -> dict[str, Any]:
    """Return bounded numeric request composition metadata, never body content."""
    if root is None:
        root = _decode_json(payload)
    result: dict[str, Any] = {
        "parsed": isinstance(root, dict),
        "components": {},
        "image_count": None,
        "history_items": None,
        "user_messages": None,
    }
    if not isinstance(root, dict):
        return result

    def encoded_string_size(value: str) -> int:
        # Count in bounded chunks: re-serializing a large input/image field here
        # would briefly allocate another copy of the request body. Escaping and
        # whitespace differences are absorbed by the "other" estimate below.
        if value.isascii():
            return len(value) + 2
        utf8_size = sum(
            len(value[offset : offset + 32768].encode("utf-8", errors="surrogatepass"))
            for offset in range(0, len(value), 32768)
        )
        return 2 + utf8_size

    def encoded_size(value: Any) -> int:
        size = 0
        pending = [value]
        while pending:
            item = pending.pop()
            if isinstance(item, dict):
                size += 2 + max(0, len(item) - 1)
                for key, nested in item.items():
                    size += encoded_string_size(key) + 1
                    pending.append(nested)
            elif isinstance(item, list):
                size += 2 + max(0, len(item) - 1)
                pending.extend(item)
            elif isinstance(item, str):
                size += encoded_string_size(item)
            elif item is None:
                size += 4
            elif item is True:
                size += 4
            elif item is False:
                size += 5
            elif isinstance(item, (int, float)):
                try:
                    size += len(json.dumps(item, allow_nan=False).encode("ascii"))
                except (TypeError, ValueError):
                    pass
        return size

    groups: dict[str, int] = {
        "system": 0,
        "tools": 0,
        "conversation": 0,
        "images": 0,
        "other": 0,
    }
    image_count = 0

    def encoded_size_without_image_nodes(value: Any) -> tuple[int, int, int]:
        plain_size = image_size = count = 0
        pending = [value]
        while pending:
            item = pending.pop()
            if isinstance(item, dict):
                item_type = item.get("type")
                if (
                    isinstance(item_type, str)
                    and item_type in {"input_image", "image_url", "image"}
                ) or "image_url" in item:
                    image_size += encoded_size(item)
                    count += 1
                    continue
                plain_size += 2 + max(0, len(item) - 1)
                for key, nested in item.items():
                    plain_size += encoded_string_size(key) + 1
                    pending.append(nested)
            elif isinstance(item, list):
                plain_size += 2 + max(0, len(item) - 1)
                pending.extend(item)
            elif isinstance(item, str):
                plain_size += encoded_string_size(item)
            elif item is None:
                plain_size += 4
            elif item is True:
                plain_size += 4
            elif item is False:
                plain_size += 5
            elif isinstance(item, (int, float)):
                try:
                    plain_size += len(json.dumps(item, allow_nan=False).encode("ascii"))
                except (TypeError, ValueError):
                    pass
        return plain_size, image_size, count

    for key, value in root.items():
        normalized = str(key).casefold()
        if normalized in {"input", "messages", "prompt"} and isinstance(value, list):
            # Split explicit system/developer messages from the rest without
            # serializing or copying the full conversation array.
            groups["conversation"] += (
                encoded_string_size(key) + 1 + 2 + max(0, len(value) - 1)
            )
            for item in value:
                role = (
                    str(item.get("role", "")).casefold()
                    if isinstance(item, dict) else ""
                )
                group = "system" if role in {"system", "developer"} else "conversation"
                plain_size, image_size, count = encoded_size_without_image_nodes(item)
                groups[group] += plain_size
                groups["images"] += image_size
                image_count += count
            continue
        plain_size, image_size, count = encoded_size_without_image_nodes(value)
        property_size = encoded_string_size(key) + 1 + plain_size
        target = (
            "system" if normalized in {"instructions", "system"}
            else "tools" if normalized in {"tools", "tool_choice", "functions"}
            else "conversation" if normalized in {"input", "messages", "prompt"}
            else "other"
        )
        groups[target] += property_size
        groups["images"] += image_size
        if normalized in {"input", "messages", "prompt"}:
            image_count += count
    groups["other"] += 2 + max(0, len(root) - 1)  # top-level braces and separators
    estimated_total = sum(groups.values())
    if estimated_total > len(payload) and estimated_total:
        scale = len(payload) / estimated_total
        groups = {key: int(value * scale) for key, value in groups.items()}
    groups["other"] += max(0, len(payload) - sum(groups.values()))
    result["components"] = groups

    result["image_count"] = image_count
    messages = root.get("input", root.get("messages"))
    if isinstance(messages, list):
        history_items = user_messages = 0
        for item in messages:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role", "")).casefold()
            item_type = str(item.get("type", "")).casefold()
            if role in {"system", "developer", "user", "assistant"} or item_type == "message":
                history_items += 1
                user_messages += role == "user"
        result["history_items"] = history_items
        result["user_messages"] = user_messages
        result["history_turns"] = count_conversation_turns(messages)
    elif isinstance(messages, str):
        result["history_items"] = 1 if messages else 0
        result["user_messages"] = None
        result["history_turns"] = 0
    return result


def _request_model(payload: bytes) -> str:
    return _request_metadata(payload)[0]


def _request_reasoning_effort(payload: bytes) -> str | None:
    return _request_metadata(payload)[1].effort


def _usage_from_payload(root: dict[str, Any]) -> TokenUsage | None:
    candidates: list[Any] = []
    response = root.get("response")
    if isinstance(response, dict):
        candidates.append(response.get("usage"))
    candidates.append(root.get("usage"))
    for node in candidates:
        if not isinstance(node, dict):
            continue
        known = any(
            key in node
            for key in (
                "input_tokens",
                "prompt_tokens",
                "output_tokens",
                "completion_tokens",
                "total_tokens",
            )
        )
        if not known:
            continue
        raw_input = node.get("input_tokens", node.get("prompt_tokens"))
        input_tokens = _token_int(raw_input)
        output_tokens = _token_int(node.get("output_tokens", node.get("completion_tokens", 0)))
        total_tokens = _token_int(node.get("total_tokens", input_tokens + output_tokens))
        input_details = node.get("input_tokens_details", node.get("prompt_tokens_details", {}))
        output_details = node.get("output_tokens_details", node.get("completion_tokens_details", {}))
        reported = input_details.get("cached_tokens") if isinstance(input_details, dict) else None
        reasoning_tokens = _token_int(output_details.get("reasoning_tokens", 0)) if isinstance(output_details, dict) else 0
        return TokenUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens or input_tokens + output_tokens,
            cached_tokens=_token_int(reported),
            reasoning_tokens=reasoning_tokens,
            source="upstream",
            prompt_cache=((reported, input_tokens)
                          if type(reported) is int and type(raw_input) is int and 0 <= reported <= input_tokens
                          else None),
        )
    return None


def _token_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    return 0


def _request_token_segments(payload: bytes) -> list[str]:
    root = _decode_json(payload)
    if not isinstance(root, dict):
        return []
    segments: list[str] = []
    _append_text(segments, root.get("instructions"))
    request_input = root.get("input")
    if isinstance(request_input, str):
        _append_text(segments, request_input)
    elif isinstance(request_input, list):
        for item in request_input:
            if not isinstance(item, dict):
                continue
            item_type = item.get("type")
            if item_type == "function_call":
                _append_text(segments, item.get("name"))
                _append_text(segments, item.get("arguments"))
            elif item_type == "function_call_output":
                _append_text(segments, item.get("output"))
            else:
                _append_text(segments, item.get("text"))
                _append_content_segments(segments, item.get("content"))
    tools = root.get("tools")
    if isinstance(tools, list):
        for tool in tools:
            if not isinstance(tool, dict):
                continue
            function = tool.get("function") if isinstance(tool.get("function"), dict) else tool
            _append_text(segments, function.get("name"))
            _append_text(segments, function.get("description"))
            _append_json(segments, function.get("parameters"))
    text_format = root.get("text")
    if isinstance(text_format, dict) and isinstance(text_format.get("format"), dict):
        text_format = text_format["format"]
        _append_text(segments, text_format.get("name"))
        _append_json(segments, text_format.get("schema"))
    return segments


def _append_content_segments(segments: list[str], content: Any) -> None:
    if isinstance(content, str):
        _append_text(segments, content)
        return
    if not isinstance(content, list):
        return
    for part in content:
        if isinstance(part, dict):
            _append_text(segments, part.get("text"))
            _append_text(segments, part.get("refusal"))


def _append_text(segments: list[str], value: Any) -> None:
    if isinstance(value, str) and value.strip():
        segments.append(value.strip())


def _append_json(segments: list[str], value: Any) -> None:
    if value is None:
        return
    if isinstance(value, str):
        _append_text(segments, value)
        return
    try:
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return
    _append_text(segments, encoded)


def _response_output_segments(root: dict[str, Any]) -> list[str]:
    response = root.get("response")
    if isinstance(response, dict):
        root = response
    segments: list[str] = []
    output = root.get("output")
    if not isinstance(output, list):
        return segments
    for item in output:
        if not isinstance(item, dict):
            continue
        _append_text(segments, item.get("name"))
        _append_text(segments, item.get("arguments"))
        _append_content_segments(segments, item.get("content"))
        summary = item.get("summary")
        if isinstance(summary, list):
            _append_content_segments(segments, summary)
    return segments


def _estimate_text_tokens(text: str, model: str) -> tuple[int, str]:
    if not text:
        return 0, "tiktoken" if tiktoken is not None else "utf8_heuristic"
    if tiktoken is not None:
        lowered = model.strip().lower()
        encoding_name = "o200k_base" if lowered.startswith(("gpt-5", "gpt-4.1", "gpt-4o", "o1", "o3", "o4")) else "cl100k_base"
        encoding = tiktoken.get_encoding(encoding_name)
        return len(encoding.encode(text)), "tiktoken"
    return max(1, (len(text.encode("utf-8")) + 3) // 4), "utf8_heuristic"


def _is_generation_path(upstream_path: str) -> bool:
    path = upstream_path.strip("/").lower()
    return path.endswith("responses") or path.endswith("chat/completions")


def order_proxy_providers(
    providers: Iterable[ProxyProvider], provider_order: Iterable[str]
) -> tuple[ProxyProvider, ...]:
    ordered = tuple(providers)
    positions = {
        provider_id: index
        for index, provider_id in enumerate(provider_order)
        if isinstance(provider_id, str)
    }
    original = {provider.provider_id: index for index, provider in enumerate(ordered)}
    return tuple(
        sorted(
            ordered,
            key=lambda provider: (
                positions.get(provider.provider_id, len(positions) + original[provider.provider_id]),
                original[provider.provider_id],
            ),
        )
    )


def filter_self_referencing_providers(
    providers: Iterable[ProxyProvider], port: int
) -> tuple[ProxyProvider, ...]:
    loopback_names = {"127.0.0.1", "localhost", "::1"}
    result: list[ProxyProvider] = []
    for provider in providers:
        parsed = urlsplit(provider.base_url)
        parsed_port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if parsed.hostname in loopback_names and parsed_port == port:
            continue
        result.append(provider)
    return tuple(result)


@dataclass(frozen=True)
class RouteSnapshot:
    request_id: int
    provider: ProxyProvider
    started_at: float
    started_wall_at: float
    session_provider_id: str | None = None
    source_provider_id: str | None = None
    attempt_started_at: float | None = None
    failover_provider_ids: tuple[str, ...] = ()
    failover_cursor: int = -1
    failover_enabled: bool = False
    credential_index: int = 0
    cooldown_wait_seconds: float = 0.0
    masking_route: tuple[str, ...] = ()
    role_provider_id: str | None = None
    role_model_settings: RoleModelSettings = RoleModelSettings()


@dataclass(frozen=True)
class ActiveRequest:
    request_id: int
    provider_id: str
    thread_id: str | None
    started_wall_at: float
    model: str = "unknown"
    upstream_model: str | None = None
    upstream_response_model: str | None = None
    upstream_model_mismatch: bool | None = None
    reasoning: RequestReasoning = RequestReasoning()
    request_body_bytes: int = 0
    request_parts_json: str | None = None
    traffic_available: bool = False
    attempt_request_bytes: int | None = None
    attempt_response_bytes: int = 0
    attempt_response_complete: bool | None = None
    phase: str = "requesting"
    stream_activity: str | None = None
    last_activity_wall_at: float | None = None
    attempt_started_at: float | None = None
    retry_at: float | None = None
    stopping: bool = False
    provider_role: str | None = None


@dataclass
class ForwardRequestLifecycle:
    router: "ProviderRouter"
    usage_store: UsageStore | None
    request_debug: RequestDebugSession | None
    session_name_resolver: Callable[[Iterable[str]], Mapping[str, str]] | None
    thread_id: str | None
    debug_attempt: RequestDebugAttempt | None = None
    snapshot: RouteSnapshot | None = None
    model: str = "unknown"
    upstream_model: str | None = None
    upstream_response_model: str | None = None
    upstream_model_mismatch: bool | None = None
    reasoning: RequestReasoning = RequestReasoning()
    retry_count: int = 0
    failure_stage: str = "准备请求"
    request_body_bytes: int | None = None
    request_body_received_bytes: int = 0
    request_parts: dict[str, Any] | None = None
    attempt_request_bytes: int | None = None
    attempt_response_bytes: int = 0
    attempt_response_complete: bool | None = None
    upstream_response: httpx.Response | None = None
    stream: AsyncIterator[bytes] | None = None
    cleaned: bool = False
    cleanup_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    shutdown: Any = None
    stop_target: asyncio.Task[Any] | None = None
    stop_requested: bool = False
    settling: bool = False

    def request_stop(self) -> bool:
        # Called on the same ASGI loop. During the handover to the response
        # iterator the flag alone is enough: no parent ASGI task is cancelled.
        if self.cleaned or self.settling:
            return False
        if not self.stop_requested:
            self.stop_requested = True
            if self.stop_target is not None and not self.stop_target.done():
                self.stop_target.cancel()
        return True

    @property
    def restarting(self) -> bool:
        return bool(self.shutdown is not None and self.shutdown.restarting)

    async def record_superseded(self) -> None:
        await self._record_cancelled(
            kind="session_superseded",
            summary="已由同会话新请求接管",
        )

    async def record_cancelled(
        self,
        *,
        kind: str = "client_disconnected",
        summary: str = "客户端取消",
    ) -> None:
        if self.restarting:
            kind, summary = "process_restarted", "用户手动重启本地中转，请求已中断"
        await self._record_cancelled(kind=kind, summary=summary)

    async def _record_cancelled(self, *, kind: str, summary: str) -> None:
        async with self.cleanup_lock:
            if self.cleaned:
                return
            if self.stop_requested:
                kind, summary = "manual_stop", "用户主动结束"
            response = self.upstream_response
            snapshot = self.snapshot
            status_code = None if response is None else response.status_code
            interrupted = kind == "process_restarted"
            cancelled = kind in {
                "client_disconnected",
                "session_superseded",
                "manual_stop",
            }
            outcome = "interrupted" if interrupted else "cancelled" if cancelled else "failed"
            state = "interrupted" if interrupted else "cancelled" if cancelled else "failed"

            if snapshot is not None:
                self.router.finish_request(
                    snapshot,
                    status_code=status_code,
                    error=kind,
                )
            self.cleaned = True

            if snapshot is not None:
                await _record_request_event_async(
                    self.usage_store,
                    snapshot=snapshot,
                    thread_id=self.thread_id,
                    session_name_resolver=self.session_name_resolver,
                    model=self.model,
                    upstream_model=self.upstream_model,
                    upstream_response_model=self.upstream_response_model,
                    upstream_model_mismatch=self.upstream_model_mismatch,
                    reasoning=self.reasoning,
                    status_code=status_code,
                    successful=False,
                    outcome=outcome,
                    retry_count=self.retry_count,
                    error_kind=kind,
                    error_summary=summary,
                    request_body_bytes=self.request_body_bytes,
                    request_parts=self.request_parts,
                    attempt_request_bytes=self.attempt_request_bytes,
                    attempt_response_bytes=(
                        self.attempt_response_bytes
                        if self.attempt_request_bytes is not None else None
                    ),
                    attempt_response_complete=self.attempt_response_complete,
                )

            close_stream = getattr(self.stream, "aclose", None)
            if close_stream is not None:
                with suppress(asyncio.CancelledError, Exception):
                    await close_stream()
            if response is not None:
                with suppress(asyncio.CancelledError, Exception):
                    await response.aclose()

            await _debug_attempt_finish_async(
                self.debug_attempt,
                state=state,
                error_kind=kind,
                error_summary=summary,
            )
            await _debug_finish_async(
                self.request_debug,
                finished_at=time.time(),
                state=state,
                outcome=outcome,
                status_code=status_code,
                provider_id=(
                    None if snapshot is None else snapshot.provider.provider_id
                ),
                model=self.model,
                upstream_model=self.upstream_model,
                reasoning_effort=self.reasoning.effort,
                phase="failed",
                error_kind=kind,
                error_summary=summary,
            )


@dataclass(frozen=True)
class ProxyStatus:
    current_provider_id: str | None
    active_by_provider: dict[str, int]
    active_request_details: tuple[ActiveRequest, ...]
    total_requests: int
    last_provider_id: str | None
    last_status_code: int | None
    last_error: str | None
    retrying_by_request: dict[int, "RetryProgress"]
    total_retries: int
    last_retry_kind: str | None
    last_retry_attempt: int | None
    recent_retry_errors: tuple["RetryErrorRecord", ...]
    circuit_open_by_provider: dict[str, float]


@dataclass(frozen=True)
class RetryProgress:
    provider_id: str
    attempt: int
    max_attempts: int
    delay_seconds: float
    kind: str
    summary: str
    credential_index: int = 0


@dataclass(frozen=True)
class RetryErrorRecord:
    request_id: int
    provider_id: str
    attempt: int
    kind: str
    summary: str
    recorded_at: float
    request_started_at: float


@dataclass(frozen=True)
class RetryPolicy:
    enabled: bool = True
    max_attempts: int = 4
    delay_seconds: float = 1.0
    strategy: str = "exponential"
    max_delay_seconds: float = 30.0
    circuit_failure_threshold: int = 3
    circuit_cooldown_seconds: float = DEFAULT_CIRCUIT_COOLDOWN_SECONDS
    failover_enabled: bool = False
    failover_attempts_per_provider: int = 2

    def backoff(self, retry_index: int) -> float:
        multiplier = 2 ** min(retry_index, 32) if self.strategy == "exponential" else 1
        return min(self.max_delay_seconds, self.delay_seconds * multiplier)

    def allows_attempt(self, attempt: int) -> bool:
        return self.enabled and (self.max_attempts == -1 or attempt <= self.max_attempts)

    def as_public_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "max_attempts": self.max_attempts,
            "delay_seconds": self.delay_seconds,
            "strategy": self.strategy,
            "max_delay_seconds": self.max_delay_seconds,
            "circuit_failure_threshold": self.circuit_failure_threshold,
            "circuit_cooldown_seconds": self.circuit_cooldown_seconds,
            "failover_enabled": self.failover_enabled,
            "failover_attempts_per_provider": self.failover_attempts_per_provider,
        }


class RetryPolicyStore:
    def __init__(self, policy: RetryPolicy | None = None) -> None:
        self._lock = threading.RLock()
        self._policy = policy or RetryPolicy()

    def get(self) -> RetryPolicy:
        with self._lock:
            return self._policy

    def replace(self, policy: RetryPolicy) -> None:
        with self._lock:
            self._policy = policy


class HealthStatusUrlStore:
    def __init__(self, url: str | None = None) -> None:
        self._lock = threading.RLock()
        self._url = normalize_health_status_url(url)

    def get(self) -> str | None:
        with self._lock:
            return self._url

    def replace(self, url: str | None) -> None:
        normalized = normalize_health_status_url(url)
        with self._lock:
            self._url = normalized


class InputItemIdCompatibilityStore:
    """Remember providers that reject replayed Responses input item IDs."""

    def __init__(
        self,
        *,
        ttl_seconds: float = INPUT_ITEM_ID_COMPATIBILITY_TTL_SECONDS,
        max_entries: int = INPUT_ITEM_ID_COMPATIBILITY_MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock = threading.RLock()
        self._ttl_seconds = max(1.0, float(ttl_seconds))
        self._max_entries = max(1, int(max_entries))
        self._clock = clock
        self._expires_at: dict[tuple[str, str], float] = {}

    def should_strip(self, thread_id: str | None, provider_id: str) -> bool:
        key = self._key(thread_id, provider_id)
        if key is None:
            return False
        now = self._clock()
        with self._lock:
            expires_at = self._expires_at.get(key)
            if expires_at is None:
                return False
            if expires_at <= now:
                self._expires_at.pop(key, None)
                return False
            return True

    def remember(self, thread_id: str | None, provider_id: str) -> None:
        key = self._key(thread_id, provider_id)
        if key is None:
            return
        now = self._clock()
        with self._lock:
            self._remove_expired(now)
            if key not in self._expires_at and len(self._expires_at) >= self._max_entries:
                oldest = min(self._expires_at, key=self._expires_at.__getitem__)
                self._expires_at.pop(oldest, None)
            self._expires_at[key] = now + self._ttl_seconds

    def _remove_expired(self, now: float) -> None:
        for key, expires_at in tuple(self._expires_at.items()):
            if expires_at <= now:
                self._expires_at.pop(key, None)

    @staticmethod
    def _key(thread_id: str | None, provider_id: str) -> tuple[str, str] | None:
        session_key = _session_key(thread_id)
        if session_key is None or not provider_id:
            return None
        return session_key, provider_id


def retry_policy_from_mapping(payload: Any) -> RetryPolicy:
    if not isinstance(payload, dict):
        raise ValueError("retry policy must be an object")
    enabled = payload.get("enabled", True)
    max_attempts = payload.get("max_attempts", 4)
    delay_seconds = payload.get("delay_seconds", 1.0)
    strategy = payload.get("strategy", "exponential")
    max_delay_seconds = payload.get("max_delay_seconds", 30.0)
    failure_threshold = payload.get("circuit_failure_threshold", 3)
    cooldown_seconds = payload.get(
        "circuit_cooldown_seconds", DEFAULT_CIRCUIT_COOLDOWN_SECONDS
    )
    failover_enabled = payload.get("failover_enabled", False)
    failover_attempts_per_provider = payload.get("failover_attempts_per_provider", 2)
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean")
    if not isinstance(failover_enabled, bool):
        raise ValueError("failover_enabled must be a boolean")
    if (
        isinstance(failover_attempts_per_provider, bool)
        or not isinstance(failover_attempts_per_provider, int)
        or not 1 <= failover_attempts_per_provider <= 20
    ):
        raise ValueError("failover_attempts_per_provider is out of range")
    if (
        isinstance(max_attempts, bool)
        or not isinstance(max_attempts, int)
        or (max_attempts != -1 and not 1 <= max_attempts <= 100)
    ):
        raise ValueError("max_attempts is out of range")
    if strategy not in {"fixed", "exponential"}:
        raise ValueError("strategy is invalid")
    delay = _bounded_number(delay_seconds, minimum=0.1, maximum=300.0)
    max_delay = _bounded_number(max_delay_seconds, minimum=delay, maximum=3600.0)
    if (
        isinstance(failure_threshold, bool)
        or not isinstance(failure_threshold, int)
        or not 1 <= failure_threshold <= 100
    ):
        raise ValueError("circuit_failure_threshold is out of range")
    # Normalize legacy short cooldown values to the new five-minute baseline.
    cooldown = min(
        MAX_CIRCUIT_COOLDOWN_SECONDS,
        max(
            DEFAULT_CIRCUIT_COOLDOWN_SECONDS,
            _bounded_number(cooldown_seconds, minimum=1.0, maximum=3600.0),
        ),
    )
    return RetryPolicy(
        enabled=enabled,
        max_attempts=max_attempts,
        delay_seconds=delay,
        strategy=strategy,
        max_delay_seconds=max_delay,
        circuit_failure_threshold=failure_threshold,
        circuit_cooldown_seconds=cooldown,
        failover_enabled=failover_enabled,
        failover_attempts_per_provider=failover_attempts_per_provider,
    )


def _bounded_number(value: Any, *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("expected a number")
    number = float(value)
    if not minimum <= number <= maximum:
        raise ValueError("number is out of range")
    return number


def normalize_provider_roles(value: Any) -> dict[str, str]:
    if not isinstance(value, Mapping):
        return {}
    return {
        role: provider_id.strip()
        for role in PROVIDER_ROLES
        if isinstance(provider_id := value.get(role), str) and provider_id.strip()
    }


class ProviderRouter:
    def __init__(
        self,
        providers: Iterable[ProxyProvider],
        current_provider_id: str | None = None,
        session_provider_overrides: Mapping[str, str] | None = None,
        source_provider_overrides: Mapping[str, str] | None = None,
        backup_provider_ids: Iterable[str] = (),
        provider_roles: Mapping[str, str] | None = None,
        on_provider_roles_changed: Callable[[dict[str, str]], None] | None = None,
        role_model_settings: Mapping[str, Any] | None = None,
        on_role_settings_changed: Callable[[dict[str, str], dict[str, dict[str, str]]], None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._providers: dict[str, ProxyProvider] = {}
        self._current_provider_id: str | None = None
        self._active: dict[str, int] = {}
        self._active_request_details: dict[int, ActiveRequest] = {}
        self._request_controls: dict[str, ForwardRequestLifecycle] = {}
        self._active_session_contexts: dict[int, dict[str, str]] = {}
        self._total_requests = 0
        self._last_provider_id: str | None = None
        self._last_status_code: int | None = None
        self._last_error: str | None = None
        self._retrying: dict[int, RetryProgress] = {}
        self._request_sequence = 0
        self._total_retries = 0
        self._last_retry_kind: str | None = None
        self._last_retry_attempt: int | None = None
        self._recent_retry_errors: deque[RetryErrorRecord] = deque(
            maxlen=RETRY_ERROR_HISTORY_LIMIT
        )
        self._consecutive_failures: dict[str, int] = {}
        self._circuit_cooldown_levels: dict[str, int] = {}
        self._circuit_open_until: dict[str, float] = {}
        self._backup_provider_ids = tuple(
            dict.fromkeys(
                provider_id
                for provider_id in backup_provider_ids
                if isinstance(provider_id, str) and provider_id
            )
        )
        self._session_provider_overrides = {
            str(thread_id): str(provider_id)
            for thread_id, provider_id in (session_provider_overrides or {}).items()
            if isinstance(thread_id, str)
            and thread_id
            and isinstance(provider_id, str)
            and provider_id
        }
        self._source_provider_overrides = {
            str(source_id): str(provider_id)
            for source_id, provider_id in (source_provider_overrides or {}).items()
            if isinstance(source_id, str)
            and source_id
            and isinstance(provider_id, str)
            and provider_id
        }
        self._provider_roles = normalize_provider_roles(provider_roles)
        self._on_provider_roles_changed = on_provider_roles_changed
        self._role_model_settings = normalize_role_model_settings(role_model_settings)
        self._on_role_settings_changed = on_role_settings_changed
        self._history_repairs: dict[tuple[str, str], tuple[float, bytes]] = {}
        self.replace_providers(providers, preferred_id=current_provider_id)

    def history_repair(self, thread_id: str, provider_id: str) -> bytes | None:
        with self._lock:
            key = (thread_id, provider_id)
            entry = self._history_repairs.get(key)
            if entry and entry[0] > time.monotonic():
                return entry[1]
            self._history_repairs.pop(key, None)
            return None

    def remember_history_repair(self, thread_id: str, provider_id: str, signature: bytes) -> None:
        # No body, rollout or configuration is persisted. Scope to this router.
        with self._lock:
            key = (thread_id, provider_id)
            self._history_repairs.pop(key, None)
            if len(self._history_repairs) >= 256:
                self._history_repairs.pop(next(iter(self._history_repairs)))
            self._history_repairs[key] = (time.monotonic() + 3600, signature)

    @staticmethod
    def _credential_state_key(provider_id: str, credential_index: int = 0) -> str:
        return f"{provider_id}:{max(0, credential_index)}"

    @classmethod
    def _provider_state_key(cls, snapshot: RouteSnapshot) -> str:
        return cls._credential_state_key(snapshot.provider.provider_id, snapshot.credential_index)

    def _has_backup_provider_locked(
        self,
        current_provider_id: str,
        provider_ids: Iterable[str],
    ) -> bool:
        return any(
            provider_id != current_provider_id
            and (provider := self._providers.get(provider_id)) is not None
            and provider.has_credentials
            for provider_id in provider_ids
        )

    def set_request_session_context(self, snapshot: RouteSnapshot, context: Mapping[str, Any]) -> None:
        with self._lock:
            if snapshot.request_id in self._active_request_details:
                self._active_session_contexts[snapshot.request_id] = clean_context(context)

    def request_session_context(self, request_id: int) -> dict[str, str]:
        with self._lock:
            return dict(self._active_session_contexts.get(request_id, {}))

    def providers(self) -> tuple[ProxyProvider, ...]:
        with self._lock:
            return tuple(self._providers.values())

    def provider_roles(self) -> dict[str, str]:
        with self._lock:
            return dict(self._provider_roles)

    def _save_roles_locked(self, updated: dict[str, str]) -> None:
        self._save_role_settings_locked(updated, self._role_model_settings)

    def role_model_settings(self) -> dict[str, dict[str, str]]:
        with self._lock:
            return {role: dict(settings) for role, settings in self._role_model_settings.items()}

    def configured_roles(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(role for role in PROVIDER_ROLES
                         if role in self._provider_roles or role in self._role_model_settings)

    def _save_role_settings_locked(
        self, roles: dict[str, str], models: dict[str, dict[str, str]],
    ) -> None:
        if roles == self._provider_roles and models == self._role_model_settings:
            return
        if self._on_role_settings_changed is not None:
            self._on_role_settings_changed(roles.copy(), {role: dict(entry) for role, entry in models.items()})
        elif self._on_provider_roles_changed is not None and roles != self._provider_roles:
            self._on_provider_roles_changed(roles.copy())
        self._provider_roles = roles.copy()
        self._role_model_settings = {role: dict(entry) for role, entry in models.items()}

    def set_provider_role(
        self, role: str, provider_id: str | None | object = _UNSET, *,
        selectable: Callable[[ProxyProvider], bool] | None = None,
        model: str | None | object = _UNSET,
        reasoning_effort: str | None | object = _UNSET,
    ) -> None:
        with self._lock:
            if role not in PROVIDER_ROLES:
                raise ValueError("供应商角色无效")
            updated = self._provider_roles.copy()
            if provider_id is None:
                updated.pop(role, None)
            elif provider_id is not _UNSET:
                provider = self._providers.get(provider_id)
                if (provider is None or not provider.has_credentials
                        or (selectable is not None and not selectable(provider))):
                    raise ValueError("请选择已配置认证且支持当前协议的供应商")
                updated[role] = provider_id
            models = self.role_model_settings()
            entry = models.get(role, {})
            for key, value in (("model", model), ("reasoning_effort", reasoning_effort)):
                if value is _UNSET:
                    continue
                if value is None:
                    entry.pop(key, None)
                elif not isinstance(value, str) or not value.strip():
                    raise ValueError("模型与推理强度必须为有效选项或 null")
                else:
                    entry[key] = value.strip()
            RoleModelSettings(**entry).validate()
            if entry:
                models[role] = entry
            else:
                models.pop(role, None)
            self._save_role_settings_locked(updated, models)

    def backup_provider_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(
                provider_id
                for provider_id in self._backup_provider_ids
                if provider_id in self._providers
            )

    def set_backup_provider_ids(self, provider_ids: Iterable[str]) -> tuple[str, ...]:
        with self._lock:
            self._backup_provider_ids = tuple(
                dict.fromkeys(
                    provider_id
                    for provider_id in provider_ids
                    if isinstance(provider_id, str)
                    and provider_id in self._providers
                )
            )
            return self._backup_provider_ids

    def current_provider(self) -> ProxyProvider | None:
        with self._lock:
            if self._current_provider_id is None:
                return None
            return self._providers.get(self._current_provider_id)

    def replace_providers(
        self,
        providers: Iterable[ProxyProvider],
        *,
        preferred_id: str | None = None,
    ) -> ProxyProvider | None:
        ordered = tuple(providers)
        by_id = {provider.provider_id: provider for provider in ordered}
        if len(by_id) != len(ordered):
            raise ProviderConfigurationError("CC Switch 包含重复的供应商 ID")
        with self._lock:
            previous_id = self._current_provider_id
            self._save_roles_locked({
                role: provider_id for role, provider_id in self._provider_roles.items()
                if provider_id in by_id
            })
            self._providers = by_id
            candidates = (
                preferred_id,
                previous_id,
                next(
                    (provider.provider_id for provider in ordered if provider.is_cc_switch_current),
                    None,
                ),
                ordered[0].provider_id if ordered else None,
            )
            self._current_provider_id = next(
                (provider_id for provider_id in candidates if provider_id in by_id),
                None,
            )
            return self.current_provider()

    def select(self, provider_id: str) -> ProxyProvider:
        with self._lock:
            provider = self._providers.get(provider_id)
            if provider is None:
                raise KeyError(provider_id)
            self._current_provider_id = provider_id
            return provider

    def stop_request(self, key: str) -> bool:
        with self._lock:
            lifecycle = self._request_controls.get(key)
            if lifecycle is None or lifecycle.snapshot is None or not lifecycle.request_stop():
                return False
            request_id = lifecycle.snapshot.request_id
            self._active_request_details[request_id] = replace(
                self._active_request_details[request_id], stopping=True,
            )
            return True

    def begin_request(
        self,
        *,
        thread_id: str | None = None,
        source_id: str | None = None,
        role: str | None = None,
        lifecycle: ForwardRequestLifecycle | None = None,
        failover_enabled: bool = False,
        eligible_provider_ids: Iterable[str] | None = None,
    ) -> RouteSnapshot:
        with self._lock:
            eligible_ids = (
                None
                if eligible_provider_ids is None
                else frozenset(eligible_provider_ids)
            )
            session_override_id = self._session_provider_overrides.get(thread_id or "")
            source_override_id = (
                None
                if session_override_id is not None
                else self._source_provider_overrides.get(source_id or "")
            )
            role_provider_id = self._provider_roles.get(role or "")
            override_id = role_provider_id or session_override_id or source_override_id
            selected_provider = (
                self._providers.get(override_id)
                if override_id is not None
                else self.current_provider()
            )
            if selected_provider is None:
                if override_id is not None:
                    raise ProviderConfigurationError("会话指定的供应商当前不可用")
                raise ProviderConfigurationError("没有可用于转发的 CC Switch 供应商")
            configured_backups = tuple(
                provider_id
                for provider_id in self._backup_provider_ids
                if provider_id in self._providers
                and (eligible_ids is None or provider_id in eligible_ids)
            )
            if eligible_ids is not None and selected_provider.provider_id not in eligible_ids:
                if not failover_enabled:
                    raise ProviderConfigurationError("当前供应商与请求协议不兼容")
                selected_provider = next(
                    (
                        self._providers[provider_id]
                        for provider_id in configured_backups
                        if self._providers[provider_id].has_credentials
                    ),
                    None,
                )
                if selected_provider is None:
                    raise ProviderConfigurationError("没有与请求协议兼容的备用供应商")
            if selected_provider.provider_id in configured_backups:
                selected_index = configured_backups.index(selected_provider.provider_id)
                configured_backups = (
                    configured_backups[selected_index:]
                    + configured_backups[:selected_index]
                )
            elif configured_backups and selected_provider.provider_id == override_id:
                # An explicit binding rejoins the cycle after the backups.
                configured_backups = (override_id,) + configured_backups
            failover_provider_ids = configured_backups if failover_enabled else ()
            provider = selected_provider
            failover_cursor = (
                failover_provider_ids.index(provider.provider_id)
                if provider.provider_id in failover_provider_ids else -1
            )
            now = time.monotonic()
            if failover_provider_ids:
                open_delays: list[tuple[float, int, ProxyProvider, int]] = []
                available: list[tuple[int, ProxyProvider, int]] = []
                initial_candidates = ((failover_cursor, provider.provider_id),) + tuple(
                    (index, provider_id)
                    for index, provider_id in enumerate(failover_provider_ids)
                    if provider_id != provider.provider_id
                )
                for index, provider_id in initial_candidates:
                    candidate = self._providers.get(provider_id)
                    if candidate is None or not candidate.has_credentials:
                        continue
                    for credential_index in range(max(1, len(candidate.credentials))):
                        open_until = self._circuit_open_until.get(
                            self._credential_state_key(provider_id, credential_index),
                            0.0,
                        )
                        if open_until > now:
                            open_delays.append((open_until - now, index, candidate, credential_index))
                            continue
                        available.append((index, candidate, credential_index))
                        break
                if not available:
                    if open_delays:
                        cooldown_wait, failover_cursor, provider, credential_index = min(
                            open_delays, key=lambda item: item[0]
                        )
                        if not self._has_backup_provider_locked(
                            selected_provider.provider_id,
                            configured_backups,
                        ):
                            cooldown_wait = 0.0
                    else:
                        raise ProviderConfigurationError("备用供应商中没有可用的认证配置")
                else:
                    failover_cursor, provider, credential_index = available[0]
                    cooldown_wait = 0.0
            else:
                credential_index = 0
                cooldown_wait = 0.0
                for candidate_index in range(max(1, len(provider.credentials))):
                    open_until = self._circuit_open_until.get(
                        self._credential_state_key(provider.provider_id, candidate_index),
                        0.0,
                    )
                    if open_until > now:
                        continue
                    credential_index = candidate_index
                    break
                else:
                    credential_index = min(
                        range(max(1, len(provider.credentials))),
                        key=lambda index: self._circuit_open_until.get(
                            self._credential_state_key(provider.provider_id, index), now
                        ),
                    )
                    # A cooling credential alone must not extend the normal retry
                    # cadence when no distinct backup provider can take over.
                    cooldown_wait = 0.0
            provider = provider.with_credential(credential_index) if provider.credentials else provider
            self._active[provider.provider_id] = self._active.get(provider.provider_id, 0) + 1
            self._total_requests += 1
            self._request_sequence += 1
            snapshot = RouteSnapshot(
                request_id=self._request_sequence,
                provider=provider,
                started_at=time.monotonic(),
                started_wall_at=time.time(),
                role_provider_id=role_provider_id,
                role_model_settings=RoleModelSettings(**self._role_model_settings.get(role or "", {})),
                session_provider_id=session_override_id,
                source_provider_id=source_override_id,
                failover_provider_ids=failover_provider_ids,
                failover_cursor=failover_cursor,
                failover_enabled=failover_enabled,
                credential_index=credential_index,
                cooldown_wait_seconds=cooldown_wait,
                # Keep the configured primary in the scope even if a cooling
                # credential made this request start on another pool member.
                masking_route=tuple(sorted({selected_provider.provider_id, *failover_provider_ids})),
            )
            if lifecycle is not None:
                lifecycle.snapshot = snapshot
                lifecycle.stop_target = asyncio.current_task()
                self._request_controls[_timeline_key(snapshot.started_wall_at, snapshot.request_id)] = lifecycle
            self._active_request_details[snapshot.request_id] = ActiveRequest(
                request_id=snapshot.request_id,
                provider_id=provider.provider_id,
                provider_role=role,
                thread_id=thread_id,
                started_wall_at=snapshot.started_wall_at,
                last_activity_wall_at=snapshot.started_wall_at,
            )
            return snapshot

    def update_request_model(
        self,
        snapshot: RouteSnapshot,
        model: str,
        reasoning_effort: str | RequestReasoning | None = None,
        request_body_bytes: int | None = None,
    ) -> None:
        reasoning = (
            reasoning_effort if isinstance(reasoning_effort, RequestReasoning)
            else RequestReasoning(normalize_effort(reasoning_effort))
        )
        with self._lock:
            detail = self._active_request_details.get(snapshot.request_id)
            if detail is None:
                return
            self._active_request_details[snapshot.request_id] = replace(
                detail,
                model=str(model or "unknown")[:240],
                reasoning=reasoning,
                request_body_bytes=(
                    detail.request_body_bytes
                    if request_body_bytes is None
                    else max(0, int(request_body_bytes))
                ),
            )

    def update_request_traffic(
        self,
        snapshot: RouteSnapshot,
        *,
        request_body_bytes: int | None = None,
        request_parts_json: str | None = None,
        attempt_request_bytes: int | None = None,
        attempt_response_bytes: int | None = None,
        attempt_response_complete: bool | None = None,
    ) -> None:
        with self._lock:
            detail = self._active_request_details.get(snapshot.request_id)
            if detail is None:
                return
            changes: dict[str, Any] = {"traffic_available": True}
            if request_body_bytes is not None:
                changes["request_body_bytes"] = max(0, int(request_body_bytes))
            if request_parts_json is not None:
                changes["request_parts_json"] = request_parts_json
            if attempt_request_bytes is not None:
                changes["attempt_request_bytes"] = max(0, int(attempt_request_bytes))
            if attempt_response_bytes is not None:
                changes["attempt_response_bytes"] = max(0, int(attempt_response_bytes))
                if attempt_response_bytes > detail.attempt_response_bytes:
                    changes["last_activity_wall_at"] = time.time()
            if attempt_response_complete is not None:
                changes["attempt_response_complete"] = bool(attempt_response_complete)
            self._active_request_details[snapshot.request_id] = replace(detail, **changes)

    def update_request_upstream_model(
        self,
        snapshot: RouteSnapshot,
        upstream_model: str | None,
    ) -> None:
        with self._lock:
            detail = self._active_request_details.get(snapshot.request_id)
            if detail is None:
                return
            normalized = (
                str(upstream_model)[:240]
                if isinstance(upstream_model, str) and upstream_model
                else None
            )
            self._active_request_details[snapshot.request_id] = replace(
                detail, upstream_model=normalized,
            )

    def update_request_upstream_response_model(
        self,
        snapshot: RouteSnapshot,
        response_model: str | None,
        mismatch: bool | None,
    ) -> None:
        with self._lock:
            detail = self._active_request_details.get(snapshot.request_id)
            if detail is None:
                return
            normalized = (
                str(response_model)[:MAX_UPSTREAM_RESPONSE_MODEL_CHARS]
                if isinstance(response_model, str) and response_model.strip()
                else None
            )
            self._active_request_details[snapshot.request_id] = replace(
                detail,
                upstream_response_model=normalized,
                upstream_model_mismatch=None if mismatch is None else bool(mismatch),
            )

    def update_request_phase(
        self,
        snapshot: RouteSnapshot,
        phase: str,
        *,
        stream_activity: str | None = None,
    ) -> None:
        with self._lock:
            detail = self._active_request_details.get(snapshot.request_id)
            if detail is None:
                return
            if (
                phase in {"preflighting_sse", "receiving"}
                and detail.phase == phase and detail.stream_activity == stream_activity
            ):
                return
            reset = phase in {"connecting", "retrying"}
            self._active_request_details[snapshot.request_id] = replace(
                detail,
                phase=str(phase or "requesting")[:40],
                stream_activity=stream_activity,
                attempt_request_bytes=None if reset else detail.attempt_request_bytes,
                attempt_response_bytes=0 if reset else detail.attempt_response_bytes,
                attempt_response_complete=None if reset else detail.attempt_response_complete,
                last_activity_wall_at=snapshot.attempt_started_at if reset else detail.last_activity_wall_at,
                attempt_started_at=snapshot.attempt_started_at,
                retry_at=None,
            )

    def session_provider_override(self, thread_id: str | None) -> str | None:
        if not thread_id:
            return None
        with self._lock:
            return self._session_provider_overrides.get(thread_id)

    def set_session_provider_override(
        self,
        thread_id: str,
        provider_id: str | None,
    ) -> None:
        with self._lock:
            if provider_id is None:
                self._session_provider_overrides.pop(thread_id, None)
                return
            if provider_id not in self._providers:
                raise KeyError(provider_id)
            self._session_provider_overrides[thread_id] = provider_id

    def session_provider_overrides(self) -> dict[str, str]:
        with self._lock:
            return dict(self._session_provider_overrides)

    def source_provider_override(self, source_id: str | None) -> str | None:
        if not source_id:
            return None
        with self._lock:
            return self._source_provider_overrides.get(source_id)

    def set_source_provider_override(
        self,
        source_id: str,
        provider_id: str | None,
    ) -> None:
        with self._lock:
            if provider_id is None:
                self._source_provider_overrides.pop(source_id, None)
                return
            if provider_id not in self._providers:
                raise KeyError(provider_id)
            self._source_provider_overrides[source_id] = provider_id

    def source_provider_overrides(self) -> dict[str, str]:
        with self._lock:
            return dict(self._source_provider_overrides)

    def effective_provider_override(
        self,
        thread_id: str | None,
        source_id: str | None = None,
    ) -> str | None:
        with self._lock:
            session_override_id = self._session_provider_overrides.get(thread_id or "")
            if session_override_id is not None:
                return session_override_id
            return self._source_provider_overrides.get(source_id or "")

    def thread_id_for_session_key(self, session_key: str) -> str | None:
        with self._lock:
            for detail in self._active_request_details.values():
                if _session_key(detail.thread_id) == session_key:
                    return detail.thread_id
        return None

    def route_retry_to_current(
        self,
        snapshot: RouteSnapshot,
    ) -> tuple[RouteSnapshot, bool]:
        with self._lock:
            detail = self._active_request_details.get(snapshot.request_id)
            context = self._active_session_contexts.get(snapshot.request_id, {})
            thread_id = detail.thread_id if detail is not None else None
            session_override_id = self._session_provider_overrides.get(thread_id or "")
            source_override_id = (
                None
                if session_override_id is not None
                else self._source_provider_overrides.get(context.get("source_id", ""))
            )
            # Keep the role chosen for this request across ordinary retries.
            override_id = snapshot.role_provider_id or session_override_id or source_override_id
            if detail is None and override_id is None:
                override_id = snapshot.session_provider_id or snapshot.source_provider_id
                source_override_id = snapshot.source_provider_id
            provider = (
                self._providers.get(override_id)
                if override_id is not None
                else self.current_provider()
            )
            if provider is None:
                return snapshot, False
            now = time.monotonic()
            credential_count = max(1, len(provider.credentials))
            start_index = (
                (snapshot.credential_index + 1) % credential_count
                if provider.provider_id == snapshot.provider.provider_id
                else 0
            )
            for offset in range(credential_count):
                credential_index = (start_index + offset) % credential_count
                open_until = self._circuit_open_until.get(
                    self._credential_state_key(provider.provider_id, credential_index), 0.0
                )
                if open_until > now:
                    continue
                selected = provider.with_credential(credential_index) if provider.credentials else provider
                if provider.provider_id == snapshot.provider.provider_id:
                    changed = credential_index != snapshot.credential_index
                    return replace(
                        snapshot,
                        provider=selected,
                        credential_index=credential_index,
                        session_provider_id=session_override_id,
                        source_provider_id=source_override_id,
                        cooldown_wait_seconds=0.0,
                    ), changed
                routed = self._move_request_provider(
                    snapshot,
                    selected,
                    session_provider_id=session_override_id,
                )
                return replace(
                    routed,
                    provider=selected,
                    credential_index=credential_index,
                    session_provider_id=session_override_id,
                    source_provider_id=source_override_id,
                    cooldown_wait_seconds=0.0,
                ), True
            return replace(
                snapshot,
                # With no configured backup pool, this router path is a key
                # rotation check. Let the normal retry delay drive the next try.
                cooldown_wait_seconds=0.0,
            ), False

    def route_retry_to_backup(
        self,
        snapshot: RouteSnapshot,
        *,
        attempts_on_provider: int,
        max_attempts_per_provider: int,
        allow_current_after_cooldown: bool = False,
    ) -> tuple[RouteSnapshot, bool]:
        with self._lock:
            now = time.monotonic()
            open_delays = []
            current_open_until = self._circuit_open_until.get(
                self._credential_state_key(
                    snapshot.provider.provider_id, snapshot.credential_index,
                ),
                0.0,
            )
            current_is_open = current_open_until > now
            if current_is_open:
                open_delays.append(current_open_until - now)
            elif attempts_on_provider < max_attempts_per_provider:
                return snapshot, False
            if snapshot.provider.credentials:
                credential_count = len(snapshot.provider.credentials)
                for credential_index in range(snapshot.credential_index + 1, credential_count):
                    open_until = self._circuit_open_until.get(
                        self._credential_state_key(snapshot.provider.provider_id, credential_index),
                        0.0,
                    )
                    if open_until > now:
                        open_delays.append(open_until - now)
                        continue
                    return replace(
                        snapshot,
                        provider=snapshot.provider.with_credential(credential_index),
                        credential_index=credential_index,
                        cooldown_wait_seconds=0.0,
                    ), True
            if (
                not snapshot.failover_enabled
                or not self._has_backup_provider_locked(
                    snapshot.provider.provider_id,
                    snapshot.failover_provider_ids,
                )
            ):
                return replace(
                    snapshot,
                    cooldown_wait_seconds=0.0,
                ), False
            count = len(snapshot.failover_provider_ids)
            for offset in range(1, count + 1):
                cursor = (snapshot.failover_cursor + offset) % count
                provider_id = snapshot.failover_provider_ids[cursor]
                if provider_id == snapshot.provider.provider_id:
                    if not current_is_open and allow_current_after_cooldown:
                        return replace(snapshot, cooldown_wait_seconds=0.0), False
                    continue
                provider = self._providers.get(provider_id)
                if provider is None or not provider.has_credentials:
                    continue
                for credential_index in range(max(1, len(provider.credentials))):
                    open_until = self._circuit_open_until.get(
                        self._credential_state_key(provider_id, credential_index), 0.0,
                    )
                    if open_until > now:
                        open_delays.append(open_until - now)
                        continue
                    selected = provider.with_credential(credential_index) if provider.credentials else provider
                    return self._move_request_provider(
                        snapshot,
                        selected,
                        failover_cursor=cursor,
                    ), True
            if not current_is_open:
                # The active route is still healthy enough to retry. Do not
                # stall it just because every configured backup is cooling.
                return replace(snapshot, cooldown_wait_seconds=0.0), False
            return replace(
                snapshot,
                cooldown_wait_seconds=0.0,
            ), False

    def _move_request_provider(
        self,
        snapshot: RouteSnapshot,
        provider: ProxyProvider,
        *,
        session_provider_id: str | None = None,
        failover_cursor: int | None = None,
    ) -> RouteSnapshot:
        previous_id = snapshot.provider.provider_id
        if provider.provider_id != previous_id:
            remaining = max(0, self._active.get(previous_id, 1) - 1)
            if remaining:
                self._active[previous_id] = remaining
            else:
                self._active.pop(previous_id, None)
            self._active[provider.provider_id] = self._active.get(provider.provider_id, 0) + 1
            detail = self._active_request_details.get(snapshot.request_id)
            if detail is not None:
                self._active_request_details[snapshot.request_id] = replace(
                    detail, provider_id=provider.provider_id,
                )

            progress = self._retrying.get(snapshot.request_id)
            if progress is not None:
                self._retrying[snapshot.request_id] = RetryProgress(
                    provider_id=provider.provider_id,
                    attempt=progress.attempt,
                    max_attempts=progress.max_attempts,
                    delay_seconds=progress.delay_seconds,
                    kind=progress.kind,
                    summary=progress.summary,
                    credential_index=0,
                )
        return replace(
            snapshot,
            provider=provider,
            session_provider_id=(
                snapshot.session_provider_id
                if session_provider_id is None
                else session_provider_id
            ),
            failover_cursor=(
                snapshot.failover_cursor
                if failover_cursor is None
                else failover_cursor
            ),
            credential_index=(
                0
                if provider.provider_id != previous_id
                else snapshot.credential_index
            ),
        )

    def finish_request(
        self,
        snapshot: RouteSnapshot,
        *,
        status_code: int | None,
        error: str | None = None,
    ) -> None:
        with self._lock:
            self._request_controls.pop(_timeline_key(snapshot.started_wall_at, snapshot.request_id), None)
            detail = self._active_request_details.pop(snapshot.request_id, None)
            self._active_session_contexts.pop(snapshot.request_id, None)
            if detail is None:
                return
            provider_id = detail.provider_id
            remaining = max(0, self._active.get(provider_id, 1) - 1)
            if remaining:
                self._active[provider_id] = remaining
            else:
                self._active.pop(provider_id, None)
            self._last_provider_id = provider_id
            self._last_status_code = status_code
            self._last_error = error
            self._retrying.pop(snapshot.request_id, None)

    def record_retry(
        self,
        snapshot: RouteSnapshot,
        *,
        attempt: int,
        max_attempts: int,
        delay_seconds: float,
        kind: str,
        error_summary: str | None = None,
        error_provider_id: str | None = None,
    ) -> None:
        summary = _sanitize_retry_summary(error_summary or _retry_kind_summary(kind))
        with self._lock:
            self._retrying[snapshot.request_id] = RetryProgress(
                provider_id=snapshot.provider.provider_id,
                attempt=attempt,
                max_attempts=max_attempts,
                delay_seconds=delay_seconds,
                kind=kind,
                summary=summary,
                credential_index=snapshot.credential_index,
            )
            detail = self._active_request_details.get(snapshot.request_id)
            if detail is not None:
                self._active_request_details[snapshot.request_id] = replace(
                    detail, phase="retrying", attempt_started_at=None,
                    stream_activity=None, attempt_request_bytes=None, attempt_response_bytes=0,
                    attempt_response_complete=None, last_activity_wall_at=None,
                    retry_at=time.time() + delay_seconds,
                )
            self._recent_retry_errors.appendleft(
                RetryErrorRecord(
                    request_id=snapshot.request_id,
                    provider_id=error_provider_id or snapshot.provider.provider_id,
                    attempt=max(1, attempt - 1),
                    kind=kind,
                    summary=summary,
                    recorded_at=time.time(),
                    request_started_at=snapshot.started_wall_at,
                )
            )
            self._total_retries += 1
            self._last_retry_kind = kind
            self._last_retry_attempt = attempt

    def record_outcome(
        self,
        snapshot: RouteSnapshot,
        *,
        transient_failure: bool,
        policy: RetryPolicy,
    ) -> None:
        with self._lock:
            if not transient_failure:
                self._clear_provider_failure_locked(snapshot)
                return
            self._record_provider_failure_locked(snapshot, policy)

    def record_retry_failure(
        self,
        snapshot: RouteSnapshot,
        *,
        policy: RetryPolicy,
    ) -> None:
        """Remember a retryable failure before an infinite request ends."""
        with self._lock:
            self._record_provider_failure_locked(snapshot, policy)

    def _clear_provider_failure_locked(self, snapshot: RouteSnapshot) -> None:
        provider_id = self._provider_state_key(snapshot)
        self._consecutive_failures.pop(provider_id, None)
        self._circuit_cooldown_levels.pop(provider_id, None)
        self._circuit_open_until.pop(provider_id, None)

    def _record_provider_failure_locked(
        self,
        snapshot: RouteSnapshot,
        policy: RetryPolicy,
    ) -> None:
        provider_id = self._provider_state_key(snapshot)
        failures = self._consecutive_failures.get(provider_id, 0) + 1
        self._consecutive_failures[provider_id] = failures
        if failures < policy.circuit_failure_threshold:
            return
        level = self._circuit_cooldown_levels.get(provider_id, 0)
        cooldown = min(
            MAX_CIRCUIT_COOLDOWN_SECONDS,
            max(DEFAULT_CIRCUIT_COOLDOWN_SECONDS, policy.circuit_cooldown_seconds)
            * (3 ** level),
        )
        self._circuit_open_until[provider_id] = time.monotonic() + cooldown
        self._circuit_cooldown_levels[provider_id] = min(level + 1, 2)
        self._consecutive_failures[provider_id] = 0

    def status(self) -> ProxyStatus:
        with self._lock:
            circuit_open_by_provider: dict[str, float] = {}
            now = time.monotonic()
            for state_key, open_until in self._circuit_open_until.items():
                if open_until <= now:
                    continue
                provider_id = state_key.rsplit(":", 1)[0]
                circuit_open_by_provider[provider_id] = max(
                    circuit_open_by_provider.get(provider_id, 0.0),
                    open_until - now,
                )
            return ProxyStatus(
                current_provider_id=self._current_provider_id,
                active_by_provider=dict(self._active),
                active_request_details=tuple(self._active_request_details.values()),
                total_requests=self._total_requests,
                last_provider_id=self._last_provider_id,
                last_status_code=self._last_status_code,
                last_error=self._last_error,
                retrying_by_request=dict(self._retrying),
                total_retries=self._total_retries,
                last_retry_kind=self._last_retry_kind,
                last_retry_attempt=self._last_retry_attempt,
                recent_retry_errors=tuple(self._recent_retry_errors),
                circuit_open_by_provider=circuit_open_by_provider,
            )


class ProviderCircuitOpenError(ProviderConfigurationError):
    def __init__(self, retry_after_seconds: float) -> None:
        super().__init__("当前供应商正在短暂熔断")
        self.retry_after_seconds = retry_after_seconds


def _normalize_base_url(value: str) -> str:
    parsed = urlsplit(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ProviderConfigurationError("base_url 必须是 HTTP 或 HTTPS 地址")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ProviderConfigurationError("base_url 不能包含凭据、查询参数或片段")
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))


def normalize_health_status_url(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("health_status_url must be an HTTP or HTTPS URL")
    raw = value.strip()
    if not raw:
        return None
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("health_status_url must be an HTTP or HTTPS URL")
    if parsed.username or parsed.password or parsed.fragment:
        raise ValueError("health_status_url cannot contain credentials or a fragment")
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, ""))


def _default_ui_config(service_name: str) -> dict[str, Any]:
    claude = service_name == "claude-local-proxy"
    client_name = "Claude Code" if claude else "Codex"
    return {
        "service_id": "claude" if claude else "codex",
        "display_name": f"{client_name} 本地中转",
        "brand_mark": "CC" if claude else "CX",
        "client_name": client_name,
        "protocol_label": "Messages · SSE" if claude else "Responses · SSE",
        "proxy_url": f"http://127.0.0.1:{DEFAULT_PORT}" if claude else f"http://127.0.0.1:{DEFAULT_PORT}/v1",
        "peer_console_label": "Codex 控制台" if claude else "Claude Code 控制台",
        "peer_console_url": f"http://127.0.0.1:{DEFAULT_PORT}/control/{'codex' if claude else 'claude'}/",
        "config_endpoint": f"/control/api/{'claude' if claude else 'codex'}-config",
        "config_button_label": "导入到 CCS",
        "config_location_label": "Claude Code 配置位置" if claude else "Codex 配置文件",
        "config_location_hint": (
            "“导入到 CCS”会将本地中转注册为 Claude Code 供应商"
            if claude else
            "“导入到 CCS”会将本地中转注册为 Codex 供应商"
        ),
        "data_directory": "~/.codex-local-proxy",
        "config_location": "~/.claude/settings.json" if claude else "~/.codex/config.toml",
        "restart_config_text": "端口将在退出并重新启动本地中转后生效；届时需要重新导入到 CCS。",
        "copy_config_success_title": f"{client_name} 配置已复制",
        "copy_config_success_detail": "在当前终端运行配置后启动 Claude Code。" if claude else "首次配置后重启一次 Codex，后续切换不再需要重启。",
        "shutdown_client_name": client_name,
        "provider_label": "Claude Code" if claude else "Codex API",
        "theme_storage_key": "local-proxy-theme",
        "features": {
            "usage_history": True,
            "session_routing": not claude,
            "provider_launch_command": False,
        },
    }


def _diagnostic_active_requests(
    services: Iterable[tuple[str, ProviderRouter]],
) -> tuple[dict[str, Any], ...]:
    now = time.time()
    return tuple(
        {
            "service": service_name,
            "request_id": detail.request_id,
            "provider_id": detail.provider_id,
            "model": detail.model,
            "upstream_model": detail.upstream_model,
            "upstream_response_model": detail.upstream_response_model,
            "upstream_model_mismatch": detail.upstream_model_mismatch,
            "phase": detail.phase,
            "request_body_bytes": detail.request_body_bytes,
            "age_ms": max(0, round((now - detail.started_wall_at) * 1000)),
        }
        for service_name, router in services
        for detail in router.status().active_request_details
    )


def register_provider_role_route(
    app: FastAPI, prefix: str, router: ProviderRouter,
    selectable: Callable[[ProxyProvider], bool] | None,
    status_for_request: Callable[[Request], dict[str, Any]],
) -> None:
    @app.post(f"{prefix}/api/providers/roles", include_in_schema=False)
    async def control_provider_role(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        try:
            payload = await request.json()
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = None
        fields = ("provider_id", "model", "reasoning_effort")
        if (not isinstance(payload, dict) or payload.get("role") not in PROVIDER_ROLES
                or not any(key in payload for key in fields)
                or any(payload[key] is not None and not isinstance(payload[key], str)
                       for key in fields if key in payload)):
            return JSONResponse(status_code=422, content={"detail": "供应商角色设置格式无效"})
        try:
            router.set_provider_role(payload["role"], selectable=selectable,
                                     **{key: payload[key] for key in fields if key in payload})
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except OSError:
            return JSONResponse(status_code=503, content={"detail": "供应商角色设置保存失败"})
        return status_for_request(request)


def create_proxy_app(
    router: ProviderRouter | None = None,
    *,
    client: Any | None = None,
    allow_lan_access: bool = False,
    client_source_store: ClientSourceStore | None = None,
    client_factory: Callable[[], Any] | None = None,
    client_selector: Callable[[ProxyProvider], Any] | None = None,
    protocol_adapter: Any | None = None,
    protocol_adapter_resolver: Callable[[ProxyProvider], Any | None] | None = None,
    reload_providers: Callable[[], tuple[ProxyProvider, ...]] | None = None,
    on_provider_selected: Callable[[str], None] | None = None,
    on_session_provider_override_changed: Callable[[str, str | None], None] | None = None,
    on_source_provider_override_changed: Callable[[str, str | None], None] | None = None,
    hidden_provider_ids: Iterable[str] = (),
    backup_provider_ids: Iterable[str] | None = None,
    provider_order: Iterable[str] = (),
    on_hidden_provider_ids_changed: Callable[[tuple[str, ...]], None] | None = None,
    on_backup_provider_ids_changed: Callable[[tuple[str, ...]], None] | None = None,
    on_provider_order_changed: Callable[[tuple[str, ...]], None] | None = None,
    on_shutdown_requested: Callable[[], None] | None = None,
    config_fragment: Callable[[], str] | None = None,
    retry_policy: RetryPolicy | None = None,
    retry_policy_store: RetryPolicyStore | None = None,
    on_retry_policy_changed: Callable[[RetryPolicy], None] | None = None,
    usage_store: UsageStore | None = None,
    request_debug_store: RequestDebugStore | None = None,
    recovery_history_store: RecoveryHistoryStore | None = None,
    health_status_url: str | None = None,
    health_status_url_store: HealthStatusUrlStore | None = None,
    runtime_settings_snapshot: Callable[[], dict[str, Any]] | None = None,
    on_runtime_settings_changed: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    validate_runtime_database: Callable[[str], dict[str, Any]] | None = None,
    ui_config: Callable[[], Mapping[str, Any]] | None = None,
    retry_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    stream_idle_timeout_seconds: float | None = UPSTREAM_STREAM_IDLE_TIMEOUT_SECONDS,
    upstream_response_headers_timeout_seconds: float | None = UPSTREAM_RESPONSE_HEADERS_TIMEOUT_SECONDS,
    service_name: str = "codex-local-proxy",
    control_asset_dir: Path = CONTROL_ASSET_DIR,
    allowed_proxy_paths: frozenset[str] | None = None,
    provider_selectable: Callable[[ProxyProvider], bool] | None = None,
    provider_public_fields: Callable[[ProxyProvider], Mapping[str, Any]] | None = None,
    session_name_resolver: Callable[[Iterable[str]], Mapping[str, str]] | None = None,
    session_catalog: Callable[[float], Iterable[Mapping[str, Any]]] | None = None,
    session_key_resolver: Callable[[str], str | None] | None = None,
    input_item_id_compatibility_store: InputItemIdCompatibilityStore | None = None,
    config_endpoint_name: str = "codex-config",
    codex_profile: Any | None = None,
    claude_profile: Any | None = None,
    update_controller: Any | None = None,
    diagnostic_log: DiagnosticLog | None = None,
) -> FastAPI:
    if codex_profile is not None or claude_profile is not None:
        if codex_profile is None or claude_profile is None:
            raise ValueError("统一中转必须同时提供 Codex 和 Claude 协议配置")
        from local_proxy.server import create_unified_proxy_app

        return create_unified_proxy_app(
            codex_profile,
            claude_profile,
            control_asset_dir=control_asset_dir,
            on_shutdown_requested=on_shutdown_requested,
            update_controller=update_controller,
            stream_idle_timeout_seconds=stream_idle_timeout_seconds,
            upstream_response_headers_timeout_seconds=upstream_response_headers_timeout_seconds,
            diagnostic_log=diagnostic_log,
            allow_lan_access=allow_lan_access,
            client_source_store=client_source_store,
        )
    if router is None:
        raise ValueError("必须提供供应商路由器")
    active_retry_policy_store = retry_policy_store or RetryPolicyStore(retry_policy)
    preferences_lock = threading.RLock()
    active_hidden_provider_ids = {
        provider_id for provider_id in hidden_provider_ids if isinstance(provider_id, str)
    }
    active_provider_order = [
        provider_id for provider_id in provider_order if isinstance(provider_id, str)
    ]
    if backup_provider_ids is not None:
        router.set_backup_provider_ids(backup_provider_ids)
    upstream_client = client
    if upstream_client is None:
        upstream_client = (
            client_factory()
            if client_factory is not None
            else httpx.AsyncClient(
                timeout=httpx.Timeout(
                    connect=30.0,
                    read=None,
                    write=120.0,
                    pool=30.0,
                ),
                follow_redirects=False,
            )
        )
    owns_client = client is None
    active_health_status_url_store = health_status_url_store or HealthStatusUrlStore(
        health_status_url
    )
    active_input_item_id_compatibility_store = input_item_id_compatibility_store
    session_request_coordinator = SessionRequestCoordinator()
    runtime_diagnostics = RuntimeDiagnostics(
        diagnostic_log_path=(diagnostic_log.path if diagnostic_log is not None else None)
    )
    if (
        active_input_item_id_compatibility_store is None
        and service_name == "codex-local-proxy"
        and protocol_adapter is None
    ):
        active_input_item_id_compatibility_store = InputItemIdCompatibilityStore()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        runtime_diagnostics.arm()
        heartbeat_task = asyncio.create_task(_event_loop_heartbeat(runtime_diagnostics))
        watchdog = (
            EventLoopWatchdog(
                runtime_diagnostics,
                diagnostic_log,
                active_requests=lambda: _diagnostic_active_requests(
                    ((service_name, router),)
                ),
            )
            if diagnostic_log is not None
            else None
        )
        if diagnostic_log is not None:
            diagnostic_log.write_event("service_started", service=service_name)
        if watchdog is not None:
            watchdog.start()
        try:
            repair_path = usage_store.path if service_name == "codex-local-proxy" and usage_store else None
            async with repair_worker(repair_path, REQUEST_HISTORY_HOURS * 3600):
                yield
        finally:
            if watchdog is not None:
                watchdog.stop()
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)
            from local_proxy.shutdown import close_resource, close_debug_resource
            if owns_client:
                await close_resource(_, upstream_client.aclose)
            if getattr(request_debug_store, "background", False):
                await close_debug_resource(_, request_debug_store)
            if diagnostic_log is not None:
                diagnostic_log.write_event("service_stopped", service=service_name)
                diagnostic_log.close()

    app = FastAPI(
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    source_store = client_source_store or ClientSourceStore()
    app.add_middleware(ProxyNetworkMiddleware, allow_lan_access=allow_lan_access, client_source_store=source_store)

    def clear_deleted_source_route(source_id: str) -> None:
        if router.source_provider_override(source_id) is None:
            return
        router.set_source_provider_override(source_id, None)
        if on_source_provider_override_changed is not None:
            on_source_provider_override_changed(source_id, None)

    register_source_routes(
        app,
        "/control",
        source_store,
        (usage_store,),
        clear_deleted_source_route,
    )

    @app.get("/healthz")
    async def health() -> dict[str, Any]:
        current = router.current_provider()
        status = router.status()
        return {
            "service": service_name,
            "status": "ok" if current is not None else "not_configured",
            "current_provider": current.name if current else None,
            "active_requests": sum(status.active_by_provider.values()),
            "diagnostics": runtime_diagnostics.snapshot(),
        }

    @app.get("/control", include_in_schema=False)
    async def control_redirect() -> RedirectResponse:
        return RedirectResponse("/control/", status_code=307)

    @app.get("/control/", include_in_schema=False)
    async def control_page() -> FileResponse:
        return FileResponse(control_asset_dir / CONTROL_INDEX, headers={"Cache-Control": "no-store"})

    @app.get("/control/api/ui-config", include_in_schema=False)
    async def control_ui_config():
        payload = dict(ui_config() if ui_config is not None else _default_ui_config(service_name))
        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    @app.get("/control/static/{asset_name:path}", include_in_schema=False)
    async def control_asset(asset_name: str):
        asset_path = resolve_control_asset(control_asset_dir, asset_name)
        if asset_path is None:
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        response = FileResponse(asset_path)
        response.headers["Cache-Control"] = "no-store"
        return response

    if usage_store is not None and recovery_history_store is None:
        recovery_history_store = RecoveryHistoryStore(usage_store.path)

    def public_status(
        window: str = "today",
        start_at: float | None = None,
        end_at: float | None = None,
    ) -> dict[str, Any]:
        with preferences_lock:
            hidden = set(active_hidden_provider_ids)
        usage = (
            usage_store.summary(window, start_at=start_at, end_at=end_at)
            if usage_store is not None
            else _empty_usage_summary(window)
        )
        recovery_history = None
        if recovery_history_store is not None:
            try:
                recovery_history = recovery_history_store.history(
                    limit=1,
                    grouped=True,
                )
            except (OSError, sqlite3.Error):
                recovery_history = None
        return _public_control_status(
            router,
            active_retry_policy_store.get(),
            hidden_provider_ids=hidden,
            usage_summary=usage,
            recovery_history=recovery_history,
            health_status_url=active_health_status_url_store.get(),
            service_name=service_name,
            provider_public_fields=provider_public_fields,
            session_name_resolver=session_name_resolver,
            runtime_diagnostics=runtime_diagnostics,
        )

    def public_status_for_request(request: Request) -> dict[str, Any]:
        try:
            window, start_at, end_at = _query_time_range(
                request,
                window_param="usage_window",
                default_window="today",
                allowed_windows=USAGE_WINDOWS,
            )
        except ValueError:
            return public_status("today")
        return public_status(window, start_at, end_at)

    @app.get("/control/api/status", include_in_schema=False)
    async def control_status(request: Request):
        try:
            window, start_at, end_at = _query_time_range(
                request,
                window_param="usage_window",
                default_window="today",
                allowed_windows=USAGE_WINDOWS,
            )
            return await asyncio.to_thread(public_status, window, start_at, end_at)
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.get("/control/api/recovery-history", include_in_schema=False)
    async def control_recovery_history(request: Request):
        if recovery_history_store is None:
            status = await asyncio.to_thread(public_status)
            history = status["retry"]["history"]
        else:
            try:
                view = request.query_params.get("view", "raw").strip().lower()
                if view not in {"raw", "summary"}:
                    raise ValueError("恢复记录视图无效")
                limit = int(
                    request.query_params.get("limit", str(RECOVERY_HISTORY_API_LIMIT))
                )
                history = await asyncio.to_thread(
                    recovery_history_store.history,
                    limit=limit,
                    cursor=request.query_params.get("cursor"),
                    grouped=view == "summary",
                )
            except ValueError as exc:
                return JSONResponse(status_code=422, content={"detail": str(exc)})
            except (OSError, sqlite3.Error):
                return JSONResponse(
                    status_code=503,
                    content={"detail": "无法读取本地恢复记录"},
                )
        return JSONResponse(content=history, headers={"Cache-Control": "no-store"})

    @app.get("/control/api/usage-history", include_in_schema=False)
    async def control_usage_history(request: Request):
        provider_id = request.query_params.get("provider_id", "").strip()
        cursor = request.query_params.get("cursor")
        try:
            window, start_at, end_at = _query_time_range(
                request,
                window_param="usage_window",
                default_window="today",
                allowed_windows=USAGE_WINDOWS,
            )
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        if not provider_id or not any(
            provider.provider_id == provider_id for provider in router.providers()
        ):
            return JSONResponse(status_code=404, content={"detail": "供应商不存在"})
        if usage_store is None:
            return JSONResponse(status_code=503, content={"detail": "Token 记录功能不可用"})
        try:
            history = await asyncio.to_thread(
                usage_store.history,
                provider_id=provider_id,
                window=window,
                start_at=start_at,
                end_at=end_at,
                cursor=cursor,
            )
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except (OSError, sqlite3.Error):
            return JSONResponse(status_code=503, content={"detail": "无法读取请求记录"})
        return JSONResponse(content=history, headers={"Cache-Control": "no-store"})

    @app.get("/control/api/usage-timeline", include_in_schema=False)
    async def control_usage_timeline(request: Request):
        provider_id = request.query_params.get("provider_id", "").strip() or None
        try:
            window, start_at, end_at = _query_time_range(
                request,
                window_param="usage_window",
                default_window="24h",
                allowed_windows=USAGE_WINDOWS,
                max_custom_seconds=TIMELINE_MAX_CUSTOM_SECONDS,
            )
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        if provider_id and not any(
            provider.provider_id == provider_id for provider in router.providers()
        ):
            return JSONResponse(status_code=404, content={"detail": "供应商不存在"})
        if usage_store is None:
            return JSONResponse(status_code=503, content={"detail": "Token 记录功能不可用"})
        try:
            payload = await asyncio.to_thread(
                usage_store.timeline,
                window,
                start_at=start_at,
                end_at=end_at,
                provider_id=provider_id,
            )
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except (OSError, sqlite3.Error):
            return JSONResponse(status_code=503, content={"detail": "无法读取用量趋势"})
        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    @app.get("/control/api/usage-weekday-hour", include_in_schema=False)
    async def control_usage_weekday_hour(request: Request):
        provider_id = request.query_params.get("provider_id", "").strip() or None
        try:
            window, start_at, end_at = _query_time_range(
                request,
                window_param="usage_window",
                default_window="30d",
                allowed_windows=USAGE_WINDOWS,
                max_custom_seconds=TIMELINE_MAX_CUSTOM_SECONDS,
            )
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        if provider_id and not any(
            provider.provider_id == provider_id for provider in router.providers()
        ):
            return JSONResponse(status_code=404, content={"detail": "供应商不存在"})
        if usage_store is None:
            return JSONResponse(status_code=503, content={"detail": "Token 记录功能不可用"})
        try:
            payload = await asyncio.to_thread(
                usage_store.weekday_hour,
                window,
                start_at=start_at,
                end_at=end_at,
                provider_id=provider_id,
            )
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except (OSError, sqlite3.Error):
            return JSONResponse(status_code=503, content={"detail": "无法读取时段节律"})
        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    @app.post("/control/api/requests/{key}/stop", include_in_schema=False)
    async def control_stop_request(key: str, request: Request):
        return stop_request_response(request, router, key)

    @app.get("/control/api/requests/{key}/attempts", include_in_schema=False)
    async def control_request_attempts(key: str, before: int | None = None):
        return await request_attempts_response(
            usage_store, router, key, before, codex=service_name == "codex-local-proxy",
        )

    @app.get("/control/api/requests", include_in_schema=False)
    async def control_requests(request: Request):
        if usage_store is None:
            return JSONResponse(status_code=503, content={"detail": "请求记录功能不可用"})
        try:
            window, start_at, end_at = _query_time_range(
                request,
                window_param="window",
                default_window="24h",
                allowed_windows=REQUEST_HISTORY_WINDOWS,
                max_custom_seconds=REQUEST_HISTORY_HOURS * 3600,
            )
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        status_filter = request.query_params.get("status", "all").strip().lower()
        provider_id = request.query_params.get("provider_id", "").strip() or None
        query = request.query_params.get("query", "")
        if provider_id and not any(
            provider.provider_id == provider_id for provider in router.providers()
        ):
            return JSONResponse(status_code=404, content={"detail": "供应商不存在"})
        try:
            payload = await asyncio.to_thread(
                _public_requests,
                router,
                usage_store,
                window=window,
                start_at=start_at,
                end_at=end_at,
                status_filter=status_filter,
                provider_id=provider_id,
                source_id=request.query_params.get("source_id", "").strip() or None,
                query=query,
                cursor=request.query_params.get("cursor"),
                session_name_resolver=session_name_resolver,
            )
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except (OSError, sqlite3.Error):
            return JSONResponse(status_code=503, content={"detail": "无法读取本地请求记录"})
        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    register_debug_routes(app, "/control", request_debug_store, _valid_control_request)

    @app.get("/control/api/sessions", include_in_schema=False)
    async def control_sessions():
        if session_catalog is None:
            return JSONResponse(status_code=503, content={"detail": "会话路由功能不可用"})
        try:
            sessions = await asyncio.to_thread(
                session_catalog,
                time.time() - 7 * 24 * 3600,
            )
            payload = await asyncio.to_thread(
                _public_sessions,
                router,
                sessions,
                session_name_resolver=session_name_resolver,
            )
        except (OSError, TypeError, ValueError):
            return JSONResponse(status_code=503, content={"detail": "无法读取 Codex 会话列表"})
        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    @app.post("/control/api/session-routes/{session_key}", include_in_schema=False)
    async def control_session_route(session_key: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if usage_store is None or not re.fullmatch(r"[0-9a-f]{24}", session_key):
            return JSONResponse(status_code=404, content={"detail": "未找到该会话"})
        try:
            payload = await request.json()
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JSONResponse(status_code=422, content={"detail": "会话路由格式无效"})
        provider_id = payload.get("provider_id") if isinstance(payload, dict) else ...
        if provider_id is not None and not isinstance(provider_id, str):
            return JSONResponse(status_code=422, content={"detail": "provider_id 必须是字符串或 null"})
        thread_id = router.thread_id_for_session_key(session_key)
        if thread_id is None:
            thread_id = await asyncio.to_thread(
                usage_store.thread_id_for_session_key,
                session_key,
            )
        if thread_id is None and session_key_resolver is not None:
            thread_id = await asyncio.to_thread(session_key_resolver, session_key)
        if thread_id is None:
            return JSONResponse(status_code=404, content={"detail": "未找到该会话"})
        if provider_id is not None:
            candidate = next(
                (provider for provider in router.providers() if provider.provider_id == provider_id),
                None,
            )
            if candidate is None:
                return JSONResponse(status_code=404, content={"detail": "供应商不存在"})
            if provider_selectable is not None and not provider_selectable(candidate):
                return JSONResponse(status_code=409, content={"detail": "该供应商与当前协议不兼容"})
        previous = router.session_provider_override(thread_id)
        try:
            router.set_session_provider_override(thread_id, provider_id)
            if on_session_provider_override_changed is not None:
                on_session_provider_override_changed(thread_id, provider_id)
        except (OSError, ValueError, sqlite3.Error):
            router.set_session_provider_override(thread_id, previous)
            return JSONResponse(status_code=503, content={"detail": "无法保存会话路由"})
        return JSONResponse(
            content={"session_key": session_key, "provider_id": provider_id},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/control/api/source-routes", include_in_schema=False)
    async def control_source_routes():
        overrides = router.source_provider_overrides()
        return JSONResponse(
            content={
                "items": [
                    {**item, "provider_id": overrides.get(item["id"])}
                    for item in source_store.list()
                ]
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/control/api/source-routes/{source_id}", include_in_schema=False)
    async def control_source_route(source_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if not re.fullmatch(r"[0-9a-f]{32}", source_id):
            return JSONResponse(status_code=404, content={"detail": "未找到该调用来源"})
        source = next((item for item in source_store.list() if item["id"] == source_id), None)
        if source is None:
            return JSONResponse(status_code=404, content={"detail": "未找到该调用来源"})
        try:
            payload = await request.json()
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JSONResponse(status_code=422, content={"detail": "调用来源路由格式无效"})
        provider_id = payload.get("provider_id") if isinstance(payload, dict) else ...
        if provider_id is ... or (provider_id is not None and not isinstance(provider_id, str)):
            return JSONResponse(status_code=422, content={"detail": "provider_id 必须是字符串或 null"})
        if provider_id is not None:
            candidate = next(
                (provider for provider in router.providers() if provider.provider_id == provider_id),
                None,
            )
            if candidate is None:
                return JSONResponse(status_code=404, content={"detail": "供应商不存在"})
            if provider_selectable is not None and not provider_selectable(candidate):
                return JSONResponse(status_code=409, content={"detail": "该供应商与当前协议不兼容"})
        previous = router.source_provider_override(source_id)
        try:
            router.set_source_provider_override(source_id, provider_id)
            if on_source_provider_override_changed is not None:
                on_source_provider_override_changed(source_id, provider_id)
        except (KeyError, OSError, ValueError, sqlite3.Error):
            router.set_source_provider_override(source_id, previous)
            return JSONResponse(status_code=503, content={"detail": "无法保存调用来源路由"})
        return JSONResponse(
            content={"source_id": source_id, "provider_id": provider_id},
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/control/api/retry-policy", include_in_schema=False)
    async def control_retry_policy(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        try:
            payload = await request.json()
            policy = retry_policy_from_mapping(payload)
        except (ValueError, TypeError):
            return JSONResponse(status_code=422, content={"detail": "重试设置格式无效"})
        active_retry_policy_store.replace(policy)
        if on_retry_policy_changed is not None:
            on_retry_policy_changed(policy)
        return public_status_for_request(request)

    @app.get("/control/api/runtime-settings", include_in_schema=False)
    async def control_runtime_settings():
        if runtime_settings_snapshot is None:
            return JSONResponse(status_code=503, content={"detail": "运行设置功能不可用"})
        return JSONResponse(
            content=runtime_settings_snapshot(),
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/control/api/runtime-settings", include_in_schema=False)
    async def control_update_runtime_settings(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if on_runtime_settings_changed is None:
            return JSONResponse(status_code=503, content={"detail": "运行设置功能不可用"})
        try:
            payload = await request.json()
            if not isinstance(payload, dict):
                raise ValueError("运行设置必须是对象")
            updated = on_runtime_settings_changed(payload)
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            return JSONResponse(
                status_code=422,
                content={"detail": str(exc) or "运行设置格式无效"},
            )
        except (OSError, sqlite3.Error):
            return JSONResponse(status_code=503, content={"detail": "无法保存运行设置"})
        return JSONResponse(content=updated, headers={"Cache-Control": "no-store"})

    @app.post("/control/api/runtime-settings/validate-database", include_in_schema=False)
    async def control_validate_runtime_database(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if validate_runtime_database is None:
            return JSONResponse(status_code=503, content={"detail": "数据源验证功能不可用"})
        try:
            payload = await request.json()
            database_path = payload.get("database_path") if isinstance(payload, dict) else None
            if not isinstance(database_path, str) or not database_path.strip():
                raise ValueError("数据来源不能为空")
            result = validate_runtime_database(database_path)
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            return JSONResponse(
                status_code=422,
                content={"detail": str(exc) or "数据来源无效"},
            )
        except (OSError, sqlite3.Error):
            return JSONResponse(status_code=422, content={"detail": "无法读取供应商数据库"})
        return JSONResponse(content=result, headers={"Cache-Control": "no-store"})

    @app.post("/control/api/providers/{provider_id}/select", include_in_schema=False)
    async def control_select(provider_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        candidate = next(
            (provider for provider in router.providers() if provider.provider_id == provider_id),
            None,
        )
        if candidate is None:
            return JSONResponse(status_code=404, content={"detail": "未找到该供应商"})
        if provider_selectable is not None and not provider_selectable(candidate):
            return JSONResponse(status_code=409, content={"detail": "该供应商与当前协议不兼容"})
        try:
            selected = router.select(provider_id)
        except KeyError:
            return JSONResponse(status_code=404, content={"detail": "未找到该供应商"})
        if on_provider_selected is not None:
            on_provider_selected(selected.provider_id)
        return public_status_for_request(request)

    @app.post("/control/api/providers/{provider_id}/visibility", include_in_schema=False)
    async def control_visibility(provider_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        provider_ids = {provider.provider_id for provider in router.providers()}
        if provider_id not in provider_ids:
            return JSONResponse(status_code=404, content={"detail": "未找到该供应商"})
        try:
            payload = await request.json()
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JSONResponse(status_code=422, content={"detail": "显示设置格式无效"})
        hidden = payload.get("hidden") if isinstance(payload, dict) else None
        if not isinstance(hidden, bool):
            return JSONResponse(status_code=422, content={"detail": "hidden 必须是布尔值"})
        current = router.current_provider()
        if hidden and current is not None and current.provider_id == provider_id:
            return JSONResponse(status_code=409, content={"detail": "当前供应商不能隐藏，请先切换"})
        with preferences_lock:
            if hidden:
                active_hidden_provider_ids.add(provider_id)
            else:
                active_hidden_provider_ids.discard(provider_id)
            saved_hidden = tuple(
                item.provider_id
                for item in router.providers()
                if item.provider_id in active_hidden_provider_ids
            )
        if on_hidden_provider_ids_changed is not None:
            on_hidden_provider_ids_changed(saved_hidden)
        return public_status_for_request(request)

    @app.post("/control/api/providers/order", include_in_schema=False)
    async def control_provider_order(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        try:
            payload = await request.json()
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JSONResponse(status_code=422, content={"detail": "排序设置格式无效"})
        requested = payload.get("provider_ids") if isinstance(payload, dict) else None
        current_ids = [provider.provider_id for provider in router.providers()]
        if (
            not isinstance(requested, list)
            or any(not isinstance(item, str) for item in requested)
            or len(set(requested)) != len(requested)
            or set(requested) != set(current_ids)
        ):
            return JSONResponse(status_code=422, content={"detail": "供应商排序必须完整且不能重复"})
        current = router.current_provider()
        by_id = {provider.provider_id: provider for provider in router.providers()}
        router.replace_providers(
            tuple(by_id[provider_id] for provider_id in requested),
            preferred_id=current.provider_id if current else None,
        )
        with preferences_lock:
            active_provider_order[:] = requested
            saved_order = tuple(active_provider_order)
            backup_set = set(router.backup_provider_ids())
            saved_backups = router.set_backup_provider_ids(
                item for item in requested if item in backup_set
            )
        if on_provider_order_changed is not None:
            on_provider_order_changed(saved_order)
        if on_backup_provider_ids_changed is not None:
            on_backup_provider_ids_changed(saved_backups)
        return public_status_for_request(request)

    if service_name == "codex-local-proxy":
        register_provider_role_route(app, "/control", router, provider_selectable, public_status_for_request)

    @app.post("/control/api/providers/backups", include_in_schema=False)
    async def control_provider_backups(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        try:
            payload = await request.json()
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JSONResponse(status_code=422, content={"detail": "备用供应商设置格式无效"})
        requested = payload.get("provider_ids") if isinstance(payload, dict) else None
        providers = router.providers()
        by_id = {provider.provider_id: provider for provider in providers}
        if (
            not isinstance(requested, list)
            or any(not isinstance(item, str) for item in requested)
            or len(set(requested)) != len(requested)
            or any(item not in by_id for item in requested)
            or any(
                provider_selectable is not None
                and not provider_selectable(by_id[item])
                for item in requested
            )
        ):
            return JSONResponse(status_code=422, content={"detail": "备用列表只能包含当前协议可用且不重复的供应商"})
        backup_set = set(requested)
        with preferences_lock:
            saved_backups = router.set_backup_provider_ids(
                item.provider_id for item in providers if item.provider_id in backup_set
            )
        if on_backup_provider_ids_changed is not None:
            on_backup_provider_ids_changed(saved_backups)
        return public_status_for_request(request)

    @app.post("/control/api/refresh", include_in_schema=False)
    async def control_refresh(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if reload_providers is None:
            return JSONResponse(status_code=503, content={"detail": "刷新功能不可用"})
        current = router.current_provider()
        try:
            providers = reload_providers()
            with preferences_lock:
                providers = order_proxy_providers(providers, active_provider_order)
            router.replace_providers(
                providers,
                preferred_id=current.provider_id if current else None,
            )
        except (OSError, ValueError, sqlite3.Error):
            return JSONResponse(status_code=503, content={"detail": "无法读取 CC Switch 数据库"})
        return public_status_for_request(request)

    @app.get(f"/control/api/{config_endpoint_name}", include_in_schema=False)
    async def control_config():
        if config_fragment is None:
            return JSONResponse(status_code=503, content={"detail": "配置生成功能不可用"})
        return PlainTextResponse(config_fragment(), headers={"Cache-Control": "no-store"})

    @app.post("/control/api/shutdown", include_in_schema=False)
    async def control_shutdown(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if on_shutdown_requested is None:
            return JSONResponse(status_code=503, content={"detail": "退出功能不可用"})
        return JSONResponse(
            content={"status": "stopping"},
            background=BackgroundTask(on_shutdown_requested),
        )

    @app.api_route(
        "/v1/{upstream_path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    )
    async def proxy_v1(upstream_path: str, request: Request):
        if allowed_proxy_paths is not None and upstream_path.strip("/") not in allowed_proxy_paths:
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        current_provider = router.current_provider()
        policy = active_retry_policy_store.get()
        eligible_ids = (
            tuple(provider.provider_id for provider in router.providers() if provider_selectable(provider))
            if provider_selectable is not None else None
        )
        if (
            current_provider is not None
            and provider_selectable is not None
            and not provider_selectable(current_provider)
            and not (
                policy.enabled and policy.failover_enabled
                and set(router.backup_provider_ids()).intersection(eligible_ids or ())
            )
        ):
            return JSONResponse(
                status_code=503,
                content={"error": {"message": "当前供应商与请求协议不兼容"}},
            )
        runtime_timeouts = (
            runtime_settings_snapshot()
            if runtime_settings_snapshot is not None
            else None
        )
        active_stream_idle_timeout, active_response_headers_timeout = (
            _resolve_upstream_timeouts(
                runtime_timeouts,
                stream_default=stream_idle_timeout_seconds,
                response_headers_default=upstream_response_headers_timeout_seconds,
            )
        )
        return await _forward_request(
            router,
            upstream_client,
            request,
            upstream_path,
            client_selector=client_selector,
            retry_policy=policy,
            retry_sleep=retry_sleep,
            usage_store=usage_store,
            request_debug_store=_active_request_debug_store(request_debug_store, runtime_timeouts),
            recovery_history_store=recovery_history_store,
            protocol_adapter=protocol_adapter,
            protocol_adapter_resolver=protocol_adapter_resolver,
            session_name_resolver=session_name_resolver,
            input_item_id_compatibility_store=active_input_item_id_compatibility_store,
            session_request_coordinator=session_request_coordinator,
            conversation_turn_limit=(
                ConversationTurnLimit.from_settings(runtime_timeouts)
                if service_name == "codex-local-proxy" else None
            ),
            stream_idle_timeout_seconds=active_stream_idle_timeout,
            upstream_response_headers_timeout_seconds=active_response_headers_timeout,
            eligible_provider_ids=eligible_ids,
            masking_service_id="codex" if service_name == "codex-local-proxy" else "claude",
            diagnostic_log=diagnostic_log,
        )

    return app


def _valid_control_request(request: Request) -> bool:
    return request.headers.get("X-Local-Proxy-Control") == "1"


def _codex_thread_id(headers: Mapping[str, str]) -> str | None:
    raw = headers.get(CODEX_TURN_METADATA_HEADER)
    if not isinstance(raw, str) or not raw or len(raw) > MAX_CODEX_TURN_METADATA_CHARS:
        return None
    try:
        metadata = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(metadata, dict):
        return None
    thread_id = metadata.get("thread_id")
    if not isinstance(thread_id, str) or not 1 <= len(thread_id) <= 256:
        return None
    if any(ord(character) < 32 for character in thread_id):
        return None
    return thread_id


def _session_key(thread_id: str | None) -> str | None:
    if not thread_id:
        return None
    return hashlib.sha256(thread_id.encode("utf-8")).hexdigest()[:24]


def _public_control_status(
    router: ProviderRouter,
    retry_policy: RetryPolicy | None = None,
    *,
    hidden_provider_ids: Iterable[str] = (),
    usage_summary: dict[str, Any] | None = None,
    recovery_history: dict[str, Any] | None = None,
    health_status_url: str | None = None,
    service_name: str = "codex-local-proxy",
    provider_public_fields: Callable[[ProxyProvider], Mapping[str, Any]] | None = None,
    session_name_resolver: Callable[[Iterable[str]], Mapping[str, str]] | None = None,
    runtime_diagnostics: RuntimeDiagnostics | None = None,
) -> dict[str, Any]:
    status = router.status()
    policy = retry_policy or RetryPolicy()
    current_id = status.current_provider_id
    roles = router.provider_roles() if service_name == "codex-local-proxy" else {}
    draining_by_provider: dict[str, int] = {}
    for detail in status.active_request_details:
        context = router.request_session_context(detail.request_id)
        expected_provider_id = roles.get(detail.provider_role or "") or router.effective_provider_override(
            detail.thread_id,
            context.get("source_id"),
        ) or current_id
        if expected_provider_id == detail.provider_id:
            continue
        draining_by_provider[detail.provider_id] = (
            draining_by_provider.get(detail.provider_id, 0) + 1
        )
    hidden = set(hidden_provider_ids)
    backup_ids = set(router.backup_provider_ids())
    recent_errors = [
        {
            "request_id": error.request_id,
            "provider_id": error.provider_id,
            "attempt": error.attempt,
            "max_attempts": policy.max_attempts,
            "delay_seconds": None,
            "kind": error.kind,
            "summary": error.summary,
            "stage": "before_output",
            "outcome": "retrying",
            "recorded_at": round(error.recorded_at * 1000),
            "request_started_at": round(error.request_started_at * 1000),
        }
        for error in status.recent_retry_errors
    ]
    history = recovery_history or {
        "window_hours": RECOVERY_HISTORY_HOURS,
        "total_count": len(recent_errors),
        "truncated": False,
        "items": recent_errors,
    }
    active_thread_ids = {
        detail.thread_id
        for detail in status.active_request_details
        if detail.thread_id is not None
    }
    session_names: Mapping[str, str] = {}
    if session_name_resolver is not None and active_thread_ids:
        try:
            session_names = session_name_resolver(active_thread_ids)
        except (OSError, ValueError, TypeError):
            session_names = {}

    def active_sessions(provider_id: str) -> list[dict[str, str]]:
        return [
            {
                "name": session_names.get(detail.thread_id, "未知会话")
                if detail.thread_id is not None
                else "未知会话"
            }
            for detail in status.active_request_details
            if detail.provider_id == provider_id
        ]

    now = time.time()
    active_details = [
        {
            "request_id": detail.request_id,
            "provider_id": detail.provider_id,
            "model": detail.model,
            "upstream_model": detail.upstream_model,
            "phase": detail.phase,
            "request_body_bytes": detail.request_body_bytes,
            "started_at": round(detail.started_wall_at * 1000),
            "age_ms": max(0, round((now - detail.started_wall_at) * 1000)),
            "last_activity_at": (
                round(detail.last_activity_wall_at * 1000)
                if detail.last_activity_wall_at is not None
                else None
            ),
        }
        for detail in status.active_request_details
    ]

    return {
        "service": service_name,
        "current_provider_id": current_id,
        **({"provider_roles": roles, "role_model_settings": router.role_model_settings(),
            "role_model_options": role_model_options()} if service_name == "codex-local-proxy" else {}),
        "active_requests": sum(status.active_by_provider.values()),
        "active_by_provider": status.active_by_provider,
        "total_requests": status.total_requests,
        "last_provider_id": status.last_provider_id,
        "last_status_code": status.last_status_code,
        "last_error": status.last_error,
        "active_request_details": active_details,
        "diagnostics": (
            runtime_diagnostics.snapshot()
            if runtime_diagnostics is not None
            else None
        ),
        "health_status_url": health_status_url,
        "usage": usage_summary or _empty_usage_summary("today"),
        "retry": {
            **policy.as_public_dict(),
            "total_retries": status.total_retries,
            "last_kind": status.last_retry_kind,
            "last_attempt": status.last_retry_attempt,
            "active": [
                {
                    "request_id": request_id,
                    "provider_id": progress.provider_id,
                    "attempt": progress.attempt,
                    "max_attempts": progress.max_attempts,
                    "delay_seconds": progress.delay_seconds,
                    "kind": progress.kind,
                    "summary": progress.summary,
                    "credential_index": progress.credential_index,
                }
                for request_id, progress in status.retrying_by_request.items()
            ],
            "recent_errors": recent_errors,
            "history": history,
            "circuit_open": [
                {
                    "provider_id": provider_id,
                    "retry_after_seconds": round(seconds, 1),
                }
                for provider_id, seconds in status.circuit_open_by_provider.items()
            ],
        },
        "providers": [
            {
                "provider_id": provider.provider_id,
                "name": provider.name,
                "endpoint": provider.display_endpoint,
                "current": provider.provider_id == current_id,
                "backup_enabled": provider.provider_id in backup_ids,
                "has_credentials": provider.has_credentials,
                "wire_api": provider.wire_api,
                "active_requests": status.active_by_provider.get(provider.provider_id, 0),
                "draining_requests": draining_by_provider.get(provider.provider_id, 0),
                "active_sessions": active_sessions(provider.provider_id),
                "hidden": provider.provider_id in hidden,
                **(
                    dict(provider_public_fields(provider))
                    if provider_public_fields is not None
                    else {}
                ),
            }
            for provider in router.providers()
        ],
    }


def stop_request_response(request: Request, router: ProviderRouter, key: str) -> JSONResponse:
    if not _valid_control_request(request):
        return JSONResponse(status_code=403, content={"detail": "Forbidden"})
    stopping = router.stop_request(key)
    return JSONResponse(
        content={"stopping": stopping}, status_code=202 if stopping else 200,
        headers={"Cache-Control": "no-store"},
    )


def _manual_stop_response() -> JSONResponse:
    return JSONResponse(
        status_code=503, headers={"Connection": "close"},
        content={"error": {"type": "request_stopped", "message": "用户已在本地中转结束本次请求"}},
    )


async def request_attempts_response(
    usage_store: UsageStore | None, router: ProviderRouter, key: str, before: int | None,
    *, codex: bool = False,
) -> JSONResponse:
    if usage_store is None:
        return JSONResponse(status_code=503, content={"detail": "请求记录功能不可用"})
    if before is not None and not 0 < before < 2**63:
        return JSONResponse(status_code=422, content={"detail": "无效的时间线游标"})
    try:
        payload = await asyncio.to_thread(usage_store.request_timeline, key, router, before, codex=codex)
    except (OSError, sqlite3.Error):
        return JSONResponse(status_code=503, content={"detail": "无法读取请求详情"})
    if payload is None:
        return JSONResponse(status_code=404, content={"detail": "请求记录暂不可用或已过期"})
    return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})


def _live_timing(detail: ActiveRequest, retry: RetryProgress | None) -> dict[str, Any]:
    waiting = detail.phase == "retrying"
    return {
        "state": "running",
        "timeline_key": _timeline_key(detail.started_wall_at, detail.request_id),
        "phase": detail.phase,
        "stopping": detail.stopping,
        "stream_activity": detail.stream_activity,
        "attempt_response_bytes": (
            detail.attempt_response_bytes if detail.attempt_request_bytes is not None else None
        ),
        "last_activity_at": _milliseconds(detail.last_activity_wall_at),
        "attempt_started_at": _milliseconds(detail.attempt_started_at),
        "retry_at": _milliseconds(detail.retry_at),
        "outcome": "retrying" if waiting else "receiving",
        "retry_count": max(0, retry.attempt - 1) if retry else 0,
        "error_kind": retry.kind if retry else None,
        "error_summary": retry.summary if retry else None,
    }


def _public_requests(
    router: ProviderRouter,
    usage_store: UsageStore,
    *,
    window: str = "24h",
    start_at: float | None = None,
    end_at: float | None = None,
    status_filter: str = "all",
    provider_id: str | None = None,
    source_id: str | None = None,
    query: str = "",
    cursor: str | None = None,
    session_name_resolver: Callable[[Iterable[str]], Mapping[str, str]] | None = None,
) -> dict[str, Any]:
    normalized_status = status_filter.strip().lower()
    if normalized_status not in HISTORY_FILTERS | {"running", "retrying"}:
        raise ValueError("请求记录状态无效")
    providers = {provider.provider_id: provider for provider in router.providers()}
    router_status = router.status()
    active_details = list(router_status.active_request_details)
    thread_ids = {
        detail.thread_id for detail in active_details if detail.thread_id is not None
    }
    resolved_names: Mapping[str, str] = {}
    if session_name_resolver is not None and thread_ids:
        try:
            resolved_names = session_name_resolver(thread_ids)
        except (OSError, TypeError, ValueError):
            resolved_names = {}
    normalized_query = query.strip().casefold()[:100]
    active: list[dict[str, Any]] = []
    if normalized_status in {"all", "running", "retrying", "retried", "slow"} and cursor is None:
        for detail in active_details:
            if provider_id and detail.provider_id != provider_id:
                continue
            session_name = (
                resolved_names.get(detail.thread_id, "未知会话")
                if detail.thread_id is not None
                else "未知会话"
            )
            context = router.request_session_context(detail.request_id)
            if usage_store is not None:
                context = usage_store.attribute(detail.thread_id, context)
            if source_id and (context.get("source_id") or "") != ("" if source_id == "__none__" else source_id):
                continue
            attribution = display_attribution(detail.thread_id, session_name, context) if (
                context or (usage_store is not None and usage_store.session_attribution_resolver is not None)
            ) else {}
            provider = providers.get(detail.provider_id)
            searchable = " ".join(
                (
                    session_name,
                    attribution.get("session_display_name", ""),
                    attribution.get("session_label", ""),
                    attribution.get("root_session_name") or "",
                    attribution.get("agent_name") or "",
                    attribution.get("agent_nickname") or "",
                    context.get("agent_path") or context.get("agent_name") or "",
                    detail.model,
                    detail.upstream_model or "",
                    detail.provider_id,
                    provider.name if provider else "",
                )
            ).casefold()
            retry = router_status.retrying_by_request.get(detail.request_id)
            if normalized_status in {"retrying", "retried"} and retry is None:
                continue
            if normalized_status == "slow" and time.time() - detail.started_wall_at <= 60:
                continue
            matches_id = normalized_query.removeprefix("#") == str(detail.request_id)
            if normalized_query and not matches_id and normalized_query not in searchable:
                if not retry or (
                    normalized_query not in f"{retry.kind} {retry.summary}".casefold()
                    and not usage_store.matches_retry(detail, normalized_query)
                ):
                    continue
            route_provider_id = router.effective_provider_override(
                detail.thread_id,
                context.get("source_id"),
            )
            active.append(
                {
                    **_live_timing(detail, retry),
                    "started_at": round(detail.started_wall_at * 1000),
                    "finished_at": None,
                    "provider_id": detail.provider_id,
                    "provider_name": provider.name if provider else detail.provider_id,
                    "session_key": _session_key(detail.thread_id),
                    "history_turns": _history_turns(detail.request_parts_json),
                    "session_name": session_name,
                    **attribution,
                    "route_provider_id": route_provider_id,
                    "model": detail.model,
                    "upstream_model": detail.upstream_model,
                    "upstream_response_model": detail.upstream_response_model,
                    "upstream_model_mismatch": detail.upstream_model_mismatch,
                    "reasoning_effort": detail.reasoning.effort,
                    "reasoning_effort_update": detail.reasoning.update,
                    "reasoning_mode": detail.reasoning.mode,
                    "reasoning_effort_override": detail.reasoning.override,
                    "status_code": None,
                    "succeeded": None,
                    "duration_ms": None,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "total_tokens": 0,
                    "cached_tokens": 0,
                    "reasoning_tokens": 0,
                    "usage_source": None,
                    "estimate_method": None,
                }
            )
        active.sort(key=lambda item: item["started_at"], reverse=True)

    if normalized_status in {"running", "retrying"}:
        history = {
            "window": window,
            "total_count": 0,
            "items": [],
            "next_cursor": None,
        }
    else:
        history = usage_store.request_history(
            window=window,
            start_at=start_at,
            end_at=end_at,
            status=normalized_status,
            provider_id=provider_id,
            source_id=source_id,
            query=query,
            cursor=cursor,
        )
    history_thread_ids = {
        raw.get("_thread_id")
        for raw in history["items"]
        if raw.get("_thread_id") is not None
    }
    history_session_names: Mapping[str, str] = {}
    if session_name_resolver is not None and history_thread_ids:
        try:
            history_session_names = session_name_resolver(history_thread_ids)
        except (OSError, TypeError, ValueError):
            history_session_names = {}

    items: list[dict[str, Any]] = []
    for raw in history["items"]:
        item = dict(raw)
        thread_id = item.pop("_thread_id", None)
        context = item.pop("_session_context", {})
        if context.get("client_hint"):
            item["client_hint"] = context["client_hint"]
        current_name = history_session_names.get(thread_id)
        if current_name:
            item["session_name"] = current_name
        context = usage_store.attribute(thread_id, context) if usage_store is not None else context
        if context or (usage_store is not None and usage_store.session_attribution_resolver is not None):
            item.update(display_attribution(thread_id, item["session_name"], context))
        provider = providers.get(item["provider_id"])
        item["provider_name"] = provider.name if provider else item["provider_id"]
        item["route_provider_id"] = router.effective_provider_override(
            thread_id,
            context.get("source_id"),
        )
        item["state"] = "succeeded" if item["succeeded"] else "failed"
        if (
            item["state"] == "failed"
            and item.get("error_kind") == "upstream_error"
            and re.search(r"\baccess (?:forbidden|denied)\b", item.get("error_summary") or "", re.IGNORECASE)
        ):
            status = item.get("status_code")
            item["failure_label"] = f"{status} · 上游拒绝访问" if status else "上游拒绝访问"
        items.append(item)
    # A request can finish between the router snapshot and the history read.
    completed_keys = {item["timeline_key"] for item in items}
    active = [item for item in active if item["timeline_key"] not in completed_keys]
    for item in (*active, *items):
        item["reasoning_tooltip"] = reasoning_tooltip(item)
    return {
        "window": history["window"],
        "active": active,
        "items": items,
        "next_cursor": history["next_cursor"],
        "total_count": len(active) + int(history["total_count"]),
        "cache_summary": history.get("cache_summary"),
    }


def _public_sessions(
    router: ProviderRouter,
    sessions: Iterable[Mapping[str, Any]],
    *,
    session_name_resolver: Callable[[Iterable[str]], Mapping[str, str]] | None = None,
) -> dict[str, Any]:
    indexed: dict[str, dict[str, Any]] = {}
    for raw in sessions:
        if not isinstance(raw, Mapping):
            continue
        thread_id = raw.get("thread_id")
        name = raw.get("name")
        updated_at = raw.get("updated_at")
        if not isinstance(thread_id, str) or not thread_id:
            continue
        if not isinstance(name, str) or not name.strip():
            name = "未知会话"
        try:
            timestamp = float(updated_at)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(timestamp):
            continue
        indexed[thread_id] = {
            "thread_id": thread_id,
            "name": name.strip(),
            "updated_at": timestamp,
            "active_requests": 0,
        }

    status = router.status()
    active_thread_ids = {
        detail.thread_id
        for detail in status.active_request_details
        if detail.thread_id is not None
    }
    resolved_names: Mapping[str, str] = {}
    if session_name_resolver is not None and active_thread_ids:
        try:
            resolved_names = session_name_resolver(active_thread_ids)
        except (OSError, TypeError, ValueError):
            resolved_names = {}
    for detail in status.active_request_details:
        if detail.thread_id is None:
            continue
        entry = indexed.setdefault(
            detail.thread_id,
            {
                "thread_id": detail.thread_id,
                "name": resolved_names.get(detail.thread_id, "未知会话"),
                "updated_at": detail.started_wall_at,
                "active_requests": 0,
            },
        )
        entry["updated_at"] = max(float(entry["updated_at"]), detail.started_wall_at)
        entry["active_requests"] = int(entry["active_requests"]) + 1

    items = [
        {
            "session_key": _session_key(entry["thread_id"]),
            "name": entry["name"],
            "updated_at": round(float(entry["updated_at"]) * 1000),
            "active": int(entry["active_requests"]) > 0,
            "active_requests": int(entry["active_requests"]),
            "route_provider_id": router.session_provider_override(entry["thread_id"]),
        }
        for entry in indexed.values()
    ]
    items.sort(
        key=lambda item: (
            not item["active"],
            -int(item["updated_at"]),
            str(item["name"]).casefold(),
            str(item["session_key"]),
        )
    )
    return {
        "window_days": 7,
        "total_count": len(items),
        "items": items[:500],
    }


def _empty_usage_summary(window: str) -> dict[str, Any]:
    return {
        "window": window,
        "cutoff": None,
        "total": _usage_summary_row(None),
        "by_provider": {},
    }


def _record_recovery_event(
    store: RecoveryHistoryStore | None,
    *,
    snapshot: RouteSnapshot,
    provider_id: str,
    attempt: int,
    max_attempts: int,
    delay_seconds: float | None,
    kind: str,
    summary: str | None,
    stage: str,
    outcome: str,
    response_status: int | None = None,
    request_body_bytes: int | None = None,
    response_body_bytes: int | None = None,
    response_complete: bool | None = None,
) -> None:
    if store is None:
        return
    try:
        store.record(
            request_id=snapshot.request_id,
            request_started_at=snapshot.started_wall_at,
            attempt_started_at=snapshot.attempt_started_at,
            response_status=response_status,
            request_body_bytes=request_body_bytes,
            response_body_bytes=response_body_bytes,
            response_complete=response_complete,
            provider_id=provider_id,
            attempt=attempt,
            max_attempts=max_attempts,
            delay_seconds=delay_seconds,
            kind=kind,
            summary=summary or _retry_kind_summary(kind),
            stage=stage,
            outcome=outcome,
        )
    except (OSError, sqlite3.Error):
        pass


def _start_inflight_request(
    store: UsageStore | None,
    *,
    snapshot: RouteSnapshot,
    thread_id: str | None,
    session_name_resolver: Callable[[Iterable[str]], Mapping[str, str]] | None,
    session_context: Mapping[str, Any] | None = None,
) -> str:
    if store is None:
        return ""
    session_name = "未知会话"
    if thread_id is not None and session_name_resolver is not None:
        try:
            session_name = session_name_resolver((thread_id,)).get(
                thread_id,
                session_name,
            )
        except (OSError, TypeError, ValueError):
            pass
    try:
        store.start_inflight_request(
            request_id=snapshot.request_id,
            started_at=snapshot.started_wall_at,
            provider_id=snapshot.provider.provider_id,
            thread_id=thread_id,
            session_name=session_name,
            session_context=session_context,
        )
    except (OSError, sqlite3.Error):
        pass
    return session_name


def _update_inflight_request(
    store: UsageStore | None,
    request_id: int,
    **changes: Any,
) -> None:
    if store is None:
        return
    try:
        store.update_inflight_request(request_id, **changes)
    except (OSError, sqlite3.Error):
        pass


def _record_request_event(
    store: UsageStore | None,
    *,
    snapshot: RouteSnapshot,
    thread_id: str | None,
    session_name_resolver: Callable[[Iterable[str]], Mapping[str, str]] | None,
    model: str,
    status_code: int | None,
    successful: bool,
    outcome: str,
    retry_count: int,
    upstream_model: str | None = None,
    upstream_response_model: str | None = None,
    upstream_model_mismatch: bool | None = None,
    error_kind: str | None = None,
    error_summary: str | None = None,
    usage: TokenUsage | None = None,
    usage_id: int | None = None,
    adjustment: CompactionAdjustment | None = None,
    reasoning: RequestReasoning = RequestReasoning(),
    request_body_bytes: int | None = None,
    request_parts: Mapping[str, Any] | None = None,
    attempt_request_bytes: int | None = None,
    attempt_response_bytes: int | None = None,
    attempt_response_complete: bool | None = None,
) -> None:
    if store is None:
        return
    session_name = "未知会话"
    if thread_id is not None and session_name_resolver is not None:
        try:
            session_name = session_name_resolver((thread_id,)).get(
                thread_id,
                session_name,
            )
        except (OSError, TypeError, ValueError):
            pass
    try:
        store.record_request(
            request_id=snapshot.request_id,
            attempt_started_at=snapshot.attempt_started_at,
            started_at=snapshot.started_wall_at,
            provider_id=snapshot.provider.provider_id,
            thread_id=thread_id,
            session_name=session_name,
            model=model,
            upstream_model=upstream_model,
            upstream_response_model=upstream_response_model,
            upstream_model_mismatch=upstream_model_mismatch,
            reasoning_effort=reasoning.effort,
            reasoning_effort_update=reasoning.update,
            reasoning_mode=reasoning.mode,
            reasoning_effort_override=reasoning.override,
            status_code=status_code,
            successful=successful,
            outcome=outcome,
            retry_count=retry_count,
            error_kind=error_kind,
            error_summary=error_summary,
            usage=usage,
            usage_id=usage_id,
            adjustment=adjustment,
            request_body_bytes=request_body_bytes,
            request_parts=request_parts,
            attempt_request_bytes=attempt_request_bytes,
            attempt_response_bytes=attempt_response_bytes,
            attempt_response_complete=attempt_response_complete,
        )
    except (OSError, sqlite3.Error):
        pass


async def _record_recovery_event_async(
    store: RecoveryHistoryStore | None,
    **event: Any,
) -> None:
    if store is None:
        return
    await asyncio.to_thread(_record_recovery_event, store, **event)


async def _start_inflight_request_async(
    store: UsageStore | None,
    **event: Any,
) -> str:
    if store is None:
        return ""
    task = asyncio.create_task(
        asyncio.to_thread(_start_inflight_request, store, **event)
    )
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        with suppress(Exception):
            await task
        raise


async def _update_inflight_request_async(
    store: UsageStore | None,
    request_id: int,
    **changes: Any,
) -> None:
    if store is None:
        return
    await asyncio.to_thread(
        _update_inflight_request,
        store,
        request_id,
        **changes,
    )


async def _record_request_event_async(
    store: UsageStore | None,
    **event: Any,
) -> None:
    if store is None:
        return
    await _await_cancellation_safe(
        asyncio.to_thread(_record_request_event, store, **event)
    )


async def _debug_io(function, *args, **kwargs):
    if getattr(getattr(function, "__self__", None), "background", False):
        return function(*args, **kwargs)
    return await asyncio.to_thread(function, *args, **kwargs)


async def _debug_update_async(
    session: RequestDebugSession | None,
    **fields: Any,
) -> None:
    if session is None:
        return
    try:
        await _debug_io(session.update, **fields)
    except Exception:
        pass


async def _debug_finish_async(
    session: RequestDebugSession | None,
    **fields: Any,
) -> None:
    if session is None:
        return
    try:
        await _debug_io(session.finish, **fields)
    except Exception:
        pass


async def _debug_body_async(
    session: RequestDebugSession | None,
    body: bytes,
    *,
    truncated: bool = False,
) -> None:
    if session is None:
        return
    try:
        await _debug_io(session.body, body, truncated=truncated)
    except Exception:
        pass


async def _debug_body_capture_state_async(
    session: RequestDebugSession | None,
    state: str,
) -> None:
    if session is None:
        return
    try:
        await _debug_io(session.body_capture_state, state)
    except Exception:
        pass


async def _debug_attempt_finish_async(
    attempt: RequestDebugAttempt | None,
    **fields: Any,
) -> None:
    if attempt is None:
        return
    try:
        await _debug_io(attempt.finish, **fields)
    except Exception:
        pass


def _record_stream_completion(
    usage_store: UsageStore | None,
    recovery_history_store: RecoveryHistoryStore | None,
    *,
    snapshot: RouteSnapshot,
    thread_id: str | None,
    session_name_resolver: Callable[[Iterable[str]], Mapping[str, str]] | None,
    model: str,
    upstream_model: str | None,
    upstream_response_model: str | None,
    upstream_model_mismatch: bool | None,
    reasoning: RequestReasoning,
    usage: TokenUsage | None,
    status_code: int,
    outcome: str,
    retry_count: int,
    error_kind: str | None,
    error_summary: str | None,
    stream_failure: tuple[str, str] | None,
    attempt: int,
    max_attempts: int,
    adjustment: CompactionAdjustment | None = None,
    request_body_bytes: int | None = None,
    request_parts: Mapping[str, Any] | None = None,
    attempt_request_bytes: int | None = None,
    attempt_response_bytes: int | None = None,
    attempt_response_complete: bool | None = None,
) -> None:
    successful = outcome == "succeeded"
    if stream_failure is not None:
        kind, summary = stream_failure
        _record_recovery_event(
            recovery_history_store,
            snapshot=snapshot,
            provider_id=snapshot.provider.provider_id,
            attempt=attempt,
            max_attempts=max_attempts,
            delay_seconds=None,
            kind=kind,
            summary=summary,
            stage="after_output",
            response_status=status_code,
            outcome="passed_through",
            request_body_bytes=attempt_request_bytes,
            response_body_bytes=attempt_response_bytes,
            response_complete=attempt_response_complete,
        )
    usage_id: int | None = None
    if usage_store is not None and usage is not None:
        try:
            usage_id = usage_store.record(
                provider_id=snapshot.provider.provider_id,
                model=model,
                usage=usage,
                status_code=status_code,
                successful=successful,
            )
        except (OSError, sqlite3.Error):
            pass
    _record_request_event(
        usage_store,
        snapshot=snapshot,
        thread_id=thread_id,
        session_name_resolver=session_name_resolver,
        model=model,
        upstream_model=upstream_model,
        upstream_response_model=upstream_response_model,
        upstream_model_mismatch=upstream_model_mismatch,
        reasoning=reasoning,
        status_code=status_code,
        successful=successful,
        outcome=outcome,
        retry_count=retry_count,
        error_kind=error_kind,
        error_summary=error_summary,
        usage=usage,
        usage_id=usage_id,
        adjustment=adjustment,
        request_body_bytes=request_body_bytes,
        request_parts=request_parts,
        attempt_request_bytes=attempt_request_bytes,
        attempt_response_bytes=attempt_response_bytes,
        attempt_response_complete=attempt_response_complete,
    )


async def _record_stream_completion_async(
    usage_store: UsageStore | None,
    recovery_history_store: RecoveryHistoryStore | None,
    **event: Any,
) -> None:
    if usage_store is None and recovery_history_store is None:
        return
    await asyncio.to_thread(
        _record_stream_completion,
        usage_store,
        recovery_history_store,
        **event,
    )


async def _forward_request(
    router: ProviderRouter,
    client: Any,
    request: Request,
    upstream_path: str,
    *,
    client_selector: Callable[[ProxyProvider], Any] | None = None,
    retry_policy: RetryPolicy,
    retry_sleep: Callable[[float], Awaitable[None]],
    usage_store: UsageStore | None = None,
    request_debug_store: RequestDebugStore | None = None,
    recovery_history_store: RecoveryHistoryStore | None = None,
    protocol_adapter: Any | None = None,
    protocol_adapter_resolver: Callable[[ProxyProvider], Any | None] | None = None,
    session_name_resolver: Callable[[Iterable[str]], Mapping[str, str]] | None = None,
    input_item_id_compatibility_store: InputItemIdCompatibilityStore | None = None,
    session_request_coordinator: SessionRequestCoordinator | None = None,
    conversation_turn_limit: ConversationTurnLimit | None = None,
    stream_idle_timeout_seconds: float | None = UPSTREAM_STREAM_IDLE_TIMEOUT_SECONDS,
    upstream_response_headers_timeout_seconds: float | None = UPSTREAM_RESPONSE_HEADERS_TIMEOUT_SECONDS,
    eligible_provider_ids: Iterable[str] | None = None,
    masking_service: MaskingService | None = None,
    masking_service_id: str = "codex",
    diagnostic_log: DiagnosticLog | None = None,
):
    thread_id = _codex_thread_id(request.headers)
    coordinator = session_request_coordinator or SessionRequestCoordinator()
    lease = await coordinator.acquire(thread_id)
    disconnect_monitor = PreResponseDisconnectMonitor(request.receive)
    lifecycle = ForwardRequestLifecycle(
        router=router,
        usage_store=usage_store,
        request_debug=None,
        session_name_resolver=session_name_resolver,
        thread_id=thread_id,
        shutdown=request.scope.get("state", {}).get("proxy_shutdown"),
    )
    lease.set_superseded_cleanup(lifecycle.record_superseded)
    try:
        # Keep cancellation of a single attempt separate from the ASGI task so
        # the client can receive a 503 while no response has been sent yet.
        forward = _forward_request_with_lease(
            router,
            client,
            request,
            upstream_path,
            thread_id=thread_id,
            lease=lease,
            lifecycle=lifecycle,
            disconnect_monitor=disconnect_monitor,
            client_selector=client_selector,
            retry_policy=retry_policy,
            retry_sleep=retry_sleep,
            usage_store=usage_store,
            request_debug_store=request_debug_store,
            recovery_history_store=recovery_history_store,
            protocol_adapter=protocol_adapter,
            protocol_adapter_resolver=protocol_adapter_resolver,
            session_name_resolver=session_name_resolver,
            input_item_id_compatibility_store=input_item_id_compatibility_store,
            conversation_turn_limit=conversation_turn_limit,
            stream_idle_timeout_seconds=stream_idle_timeout_seconds,
            upstream_response_headers_timeout_seconds=upstream_response_headers_timeout_seconds,
            eligible_provider_ids=eligible_provider_ids,
            masking_service=masking_service,
            masking_service_id=masking_service_id,
        )
        response = await asyncio.create_task(forward)
    except PreResponseClientDisconnected:
        await _await_cancellation_safe(lifecycle.record_cancelled())
        await lease.release()
        raise asyncio.CancelledError
    except asyncio.CancelledError:
        if lease.superseded:
            await _await_cancellation_safe(lifecycle.record_superseded())
        else:
            await _await_cancellation_safe(lifecycle.record_cancelled())
        await lease.release()
        if lifecycle.stop_requested and not lease.superseded and not lifecycle.restarting:
            return _manual_stop_response()
        raise
    except BaseException as exc:
        if isinstance(exc, Exception):
            safe_exception_message = _request_diagnostic_exception_message(exc)
            await _debug_update_async(
                lifecycle.request_debug,
                exception_type=type(exc).__name__,
                exception_message=safe_exception_message,
            )
            if diagnostic_log is not None:
                try:
                    _write_request_exception_diagnostic(
                        diagnostic_log,
                        request,
                        lifecycle,
                        exc,
                    )
                except Exception:
                    # Incident logging must never change the response path.
                    pass
        await _await_cancellation_safe(
            lifecycle.record_cancelled(
                kind="request_aborted",
                summary=_unexpected_request_summary(
                    lifecycle.failure_stage,
                    exc,
                    status_code=(
                        None
                        if lifecycle.upstream_response is None
                        else lifecycle.upstream_response.status_code
                    ),
                ),
            )
        )
        await lease.release()
        raise
    finally:
        lifecycle.stop_target = None
        await disconnect_monitor.stop()
    if not isinstance(response, DisconnectAwareStreamingResponse):
        await lease.release()
    masking_context = getattr(request.state, "masking_context", None)
    if masking_service is not None and masking_context is not None:
        try:
            response = restore_response(response, masking_context, masking_service)
        except Exception:
            with suppress(Exception):
                await asyncio.to_thread(
                    masking_service.warning,
                    masking_context,
                    "回复还原处理异常，已继续转发上游响应，请检查内容",
                )
    return response


def _decode_role_request_body(payload: bytes, encoding: str) -> tuple[bytes | None, Any]:
    """Decode for role detection without replacing the original wire bytes."""
    if encoding in {"", "identity"}:
        expanded = None
    elif encoding in {"gzip", "x-gzip"}:
        try:
            # Bound the combined size of all gzip members, including retries'
            # shared input. Reading one extra byte also validates the trailer
            # when the uncompressed size exactly matches the limit.
            with gzip.GzipFile(fileobj=io.BytesIO(payload), mode="rb") as stream:
                expanded = stream.read(MAX_REQUEST_BODY_BYTES + 1)
        except (gzip.BadGzipFile, EOFError, zlib.error) as exc:
            raise RequestBodyError(400, "invalid_gzip", "请求体不是有效的 gzip 数据") from exc
        if len(expanded) > MAX_REQUEST_BODY_BYTES:
            raise RequestBodyTooLargeError()
    else:
        raise RequestBodyError(415, "unsupported_request_encoding", "角色路由仅支持未压缩或 gzip 请求体")
    try:
        decoded = json.loads(payload if expanded is None else expanded)
    except (ValueError, RecursionError):
        decoded = None
    if expanded is not None and not isinstance(decoded, dict):
        raise RequestBodyError(400, "invalid_role_request", "角色路由需要 JSON 对象请求体")
    return expanded, decoded


async def _codex_provider_role(
    path: str, context: dict[str, str], body: Any, usage_store: UsageStore | None,
    roles: Iterable[str],
) -> str | None:
    payload = body if isinstance(body, dict) else {}
    # A child compacting its own history must never fall through to the agent route.
    if path == "responses/compact" or is_compaction_request(context, payload):
        context["request_kind"] = "compaction"
        return "compaction"
    if "subagent" not in roles:
        return None
    thread_id = context.get("thread_id")
    metadata = payload.get("client_metadata")
    if isinstance(metadata, dict):
        nested = request_context(metadata)
        if not thread_id or nested.get("thread_id", thread_id) == thread_id:
            for key in ("thread_source", "turn_trigger", "agent_name", "agent_path"):
                if key in nested:
                    context.setdefault(key, nested[key])
    evidence = context
    if thread_id and usage_store is not None and usage_store.session_attribution_resolver is not None:
        evidence = await asyncio.to_thread(usage_store.attribute, thread_id, context)
    return "subagent" if classify(evidence) == "subagent" else None


async def _forward_request_with_lease(
    router: ProviderRouter,
    client: Any,
    request: Request,
    upstream_path: str,
    *,
    thread_id: str | None,
    lease: SessionRequestLease,
    lifecycle: ForwardRequestLifecycle,
    disconnect_monitor: PreResponseDisconnectMonitor,
    client_selector: Callable[[ProxyProvider], Any] | None = None,
    retry_policy: RetryPolicy,
    retry_sleep: Callable[[float], Awaitable[None]],
    usage_store: UsageStore | None = None,
    request_debug_store: RequestDebugStore | None = None,
    recovery_history_store: RecoveryHistoryStore | None = None,
    protocol_adapter: Any | None = None,
    protocol_adapter_resolver: Callable[[ProxyProvider], Any | None] | None = None,
    session_name_resolver: Callable[[Iterable[str]], Mapping[str, str]] | None = None,
    input_item_id_compatibility_store: InputItemIdCompatibilityStore | None = None,
    conversation_turn_limit: ConversationTurnLimit | None = None,
    stream_idle_timeout_seconds: float | None = UPSTREAM_STREAM_IDLE_TIMEOUT_SECONDS,
    upstream_response_headers_timeout_seconds: float | None = UPSTREAM_RESPONSE_HEADERS_TIMEOUT_SECONDS,
    eligible_provider_ids: Iterable[str] | None = None,
    masking_service: MaskingService | None = None,
    masking_service_id: str = "codex",
):
    context = {**request_context(request.headers), **getattr(request.state, "client_source", {})}
    # Store only explicit client hints, never raw headers. Generic CLI can be either mode.
    origin = request.headers.get("originator", "").casefold()
    if origin in {"codex-tui", "codex_exec", "codex-exec"}:
        context["client_hint"] = origin
    responses_path = upstream_path.strip("/").casefold()
    responses_request = responses_path == "responses"
    captured_request_body = bytearray()
    debug_body_limit = max(0, int(getattr(request_debug_store, "max_body_bytes", 0)))

    async def capture_request_chunk(chunk: bytes, received_bytes: int) -> None:
        lifecycle.request_body_received_bytes = received_bytes
        remaining = max(0, debug_body_limit - len(captured_request_body))
        if remaining:
            captured_request_body.extend(chunk[:remaining])

    role = None
    request_body = None
    expanded_body = None
    decoded_request = _UNSET
    read_error = None
    if (masking_service_id == "codex" and request.method == "POST"
            and responses_path in {"responses", "responses/compact"}
            and (roles := router.configured_roles())):
        # Only these requests may require body metadata before selecting the first
        # provider. Reuse the bounded read and decoded object throughout forwarding.
        known_compaction = responses_path == "responses/compact" or context.get("request_kind") == "compaction"
        if not known_compaction or "compaction" in roles:
            lifecycle.failure_stage = "读取客户端请求体"
            try:
                request_body = await _read_request_body(
                    request, limit=MAX_REQUEST_BODY_BYTES, on_chunk=capture_request_chunk,
                )
                encoding = ",".join(request.headers.getlist("content-encoding")).strip().casefold()
                expanded_body, decoded_request = await asyncio.to_thread(
                    _decode_role_request_body, request_body, encoding,
                )
            except Exception as exc:
                # Keep the normal 413, partial capture and error accounting paths.
                read_error = exc
        role = await _codex_provider_role(responses_path, context, decoded_request, usage_store, roles)
    try:
        snapshot = router.begin_request(
            thread_id=thread_id,
            source_id=context.get("source_id"),
            role=role,
            lifecycle=lifecycle,
            failover_enabled=(
                retry_policy.enabled and retry_policy.failover_enabled
            ),
            eligible_provider_ids=eligible_provider_ids,
        )
    except ProviderCircuitOpenError as exc:
        return JSONResponse(
            status_code=503,
            content={"error": {"message": "当前供应商暂时不可用，请稍后重试"}},
            headers={"Retry-After": str(max(1, int(exc.retry_after_seconds)))},
        )
    except ProviderConfigurationError:
        return JSONResponse(
            status_code=503,
            content={"error": {"message": "本地中转尚未配置可用供应商"}},
        )
    if expanded_body is not None and not (
        snapshot.role_provider_id or snapshot.role_model_settings.model
        or snapshot.role_model_settings.reasoning_effort
    ):
        # Configuration can change during the read. Only the immutable routing
        # snapshot decides whether to replace the original wire body/encoding.
        expanded_body = None
        decoded_request = None
    router.set_request_session_context(snapshot, context)
    provider = snapshot.provider
    if request_debug_store is not None:
        try:
            debug_session_name = "未知会话"
            if thread_id is not None and session_name_resolver is not None:
                debug_session_name = session_name_resolver((thread_id,)).get(
                    thread_id,
                    debug_session_name,
                )
            lifecycle.request_debug = await _debug_io(
                request_debug_store.start_request,
                run_id=request_debug_store.run_id,
                request_id=snapshot.request_id,
                started_at=snapshot.started_wall_at,
                method=request.method,
                path=request.url.path,
                query=request.url.query,
                thread_id=thread_id,
                session_name=debug_session_name,
                headers=request.headers,
            )
        except Exception:
            lifecycle.request_debug = None
    report_session_name = await _start_inflight_request_async(
        usage_store,
        snapshot=snapshot,
        thread_id=thread_id,
        session_name_resolver=session_name_resolver,
        session_context=context,
    )
    if not provider.has_credentials:
        router.finish_request(snapshot, status_code=503, error="credential_missing")
        await _debug_finish_async(
            lifecycle.request_debug,
            finished_at=time.time(),
            state="failed",
            outcome="rejected",
            status_code=503,
            error_kind="credential_missing",
            error_summary="当前供应商没有可用认证配置",
        )
        await _record_request_event_async(
            usage_store,
            snapshot=snapshot,
            thread_id=thread_id,
            session_name_resolver=session_name_resolver,
            model="unknown",
            status_code=503,
            successful=False,
            outcome="rejected",
            retry_count=0,
            error_kind="credential_missing",
            error_summary="当前供应商没有可用认证配置",
        )
        return JSONResponse(
            status_code=503,
            content={"error": {"message": "当前供应商没有可用认证配置"}},
        )

    if _would_proxy_to_itself(provider, request):
        router.finish_request(snapshot, status_code=508, error="proxy_loop")
        await _debug_finish_async(
            lifecycle.request_debug,
            finished_at=time.time(),
            state="failed",
            outcome="rejected",
            status_code=508,
            error_kind="proxy_loop",
            error_summary="当前供应商地址指向本地中转自身",
        )
        await _record_request_event_async(
            usage_store,
            snapshot=snapshot,
            thread_id=thread_id,
            session_name_resolver=session_name_resolver,
            model="unknown",
            status_code=508,
            successful=False,
            outcome="rejected",
            retry_count=0,
            error_kind="proxy_loop",
            error_summary="当前供应商地址指向本地中转自身",
        )
        return JSONResponse(
            status_code=508,
            content={"error": {"message": "当前供应商地址指向本地中转自身"}},
        )

    lifecycle.failure_stage = "读取客户端请求体"
    try:
        if read_error is not None:
            raise read_error
        if request_body is None:
            request_body = await _read_request_body(
                request, limit=MAX_REQUEST_BODY_BYTES, on_chunk=capture_request_chunk,
            )
        if ((snapshot.role_model_settings.model or snapshot.role_model_settings.reasoning_effort)
                and not isinstance(decoded_request, dict)):
            raise RequestBodyError(400, "invalid_role_request", "角色覆盖需要 JSON 对象请求体")
    except RequestBodyError as exc:
        await _debug_body_async(
            lifecycle.request_debug,
            bytes(captured_request_body),
            truncated=(
                lifecycle.request_body_received_bytes > len(captured_request_body)
            ),
        )
        if isinstance(exc, RequestBodyTooLargeError):
            await _debug_body_capture_state_async(lifecycle.request_debug, "too_large")
        router.finish_request(snapshot, status_code=exc.status_code, error=exc.kind)
        await _debug_finish_async(
            lifecycle.request_debug,
            finished_at=time.time(),
            state="failed",
            outcome="rejected",
            status_code=exc.status_code,
            error_kind=exc.kind,
            error_summary=str(exc),
        )
        await _record_request_event_async(
            usage_store,
            snapshot=snapshot,
            thread_id=thread_id,
            session_name_resolver=session_name_resolver,
            model="unknown",
            status_code=exc.status_code,
            successful=False,
            outcome="rejected",
            retry_count=0,
            error_kind=exc.kind,
            error_summary=str(exc),
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"message": str(exc)}},
        )
    except Exception as exc:
        capture_state = (
            "partial" if lifecycle.request_body_received_bytes > 0 else "failed"
        )
        await _debug_body_async(
            lifecycle.request_debug,
            bytes(captured_request_body),
            truncated=(
                lifecycle.request_body_received_bytes > len(captured_request_body)
            ),
        )
        await _debug_update_async(
            lifecycle.request_debug,
            body_capture_state=capture_state,
            exception_type=type(exc).__name__,
            exception_message=_request_diagnostic_exception_message(exc),
            phase=lifecycle.failure_stage,
        )
        raise
    lifecycle.request_body_bytes = len(request_body)
    lifecycle.failure_stage = "解析请求体及元数据"
    await _debug_body_async(lifecycle.request_debug, request_body)
    if decoded_request is _UNSET:
        decoded_request = await asyncio.to_thread(_decode_json, request_body)
    request_parts = _request_traffic_parts(request_body, decoded_request)
    if expanded_body is not None:
        request_body = expanded_body
    model, reasoning = await asyncio.to_thread(
        _request_metadata,
        request_body,
        request.headers if responses_request else None,
        decoded=decoded_request,
    )
    reasoning = replace(reasoning, override=snapshot.role_model_settings.reasoning_effort)
    lifecycle.request_parts = request_parts
    reasoning_effort = reasoning.effort
    if lifecycle.request_debug is not None:
        with suppress(Exception):
            await asyncio.to_thread(
                lifecycle.request_debug.update,
                model=model,
                reasoning_effort=reasoning_effort,
                phase="connecting",
            )
    lifecycle.model = model
    lifecycle.reasoning = reasoning
    router.update_request_model(
        snapshot,
        model,
        reasoning,
        request_body_bytes=lifecycle.request_body_bytes,
    )
    await _update_inflight_request_async(
        usage_store,
        snapshot.request_id,
        model=model,
        reasoning_effort=reasoning_effort,
        reasoning_effort_update=reasoning.update,
        reasoning_mode=reasoning.mode,
        reasoning_effort_override=reasoning.override,
        phase="connecting",
        request_body_bytes=lifecycle.request_body_bytes,
        request_parts_json=_safe_json_mapping(request_parts),
    )
    router.update_request_traffic(
        snapshot,
        request_body_bytes=lifecycle.request_body_bytes,
        request_parts_json=_safe_json_mapping(request_parts),
    )
    upstream_response: httpx.Response | None = None
    first_chunk: bytes | None = None
    stream: AsyncIterator[bytes] | None = None
    codex_retry = (
        retry_policy.enabled and responses_request and request.method == "POST"
        and isinstance(decoded_request, dict) and decoded_request.get("stream") is True
        and explicit_codex_client(decoded_request, request.headers)
    )
    response_status: int | None = None
    denial_status: int | None = None
    final_error = "upstream_unavailable"
    final_summary: str | None = None
    upstream_model: str | None = None
    response_body_decoded = False
    attempt = 1
    item_id_repairs = 0
    repaired_item_indexes_by_provider: dict[str, set[int]] = {}
    upstream_request_body = request_body
    threshold = None
    if (responses_path in {"responses", "responses/compact"}
            and request.method == "POST" and conversation_turn_limit is not None):
        turns = request_parts.get("history_turns")
        if conversation_turn_limit.mode == "delete":
            if turns is not None and turns > conversation_turn_limit.count:
                trimmed = await asyncio.to_thread(
                    limit_conversation_history, request_body, request.headers, conversation_turn_limit.count,
                )
                if trimmed is not None:
                    upstream_request_body = trimmed
        elif (
            responses_request and turns is not None and turns >= conversation_turn_limit.count - 1
            and isinstance(decoded_request.get("input"), list)
            and not is_compaction_request(context, decoded_request)
        ):
            # History excludes this reply. Leave one slot for it before Codex sends /compact.
            threshold = await asyncio.to_thread(compaction_threshold, model)
    mask_request = masking_service is not None and masking_service.enabled and request.method == "POST"
    subagent_session = None
    if role == "subagent" and snapshot.role_provider_id is not None:
        # Freeze the original wire identity with this request's role settings.
        # Local attribution and all response handling keep the real identities.
        subagent_session = await asyncio.to_thread(SubagentSession.from_request, request.headers, decoded_request)
    history_repair = None
    rejected_provider = None
    if codex_retry and thread_id:
        expected = router.history_repair(thread_id, snapshot.provider.provider_id)
        if expected is not None:
            repair = await asyncio.to_thread(recover_oversized_history, upstream_request_body, expected=expected)
            if repair is not None:
                upstream_request_body, history_repair = repair
    before_masking = upstream_request_body
    prepared_route = None
    reroute_before_attempt = True
    attempts_on_provider = 0
    recorded_model = model
    while True:
        if lifecycle.stop_requested:
            raise asyncio.CancelledError
        lifecycle.failure_stage = "构建上游请求"
        debug_attempt: RequestDebugAttempt | None = None
        lifecycle.retry_count = max(0, attempt - 1)
        response_body_decoded = False
        if attempt > 1 and reroute_before_attempt and not snapshot.failover_enabled:
            snapshot, _ = router.route_retry_to_current(snapshot)
            lifecycle.snapshot = snapshot
        if snapshot.cooldown_wait_seconds > 0:
            cooldown_wait = snapshot.cooldown_wait_seconds
            snapshot = replace(snapshot, cooldown_wait_seconds=0.0)
            lifecycle.snapshot = replace(snapshot, attempt_started_at=None)
            router.update_request_phase(snapshot, "retrying")
            await disconnect_monitor.run(retry_sleep(cooldown_wait))
            if snapshot.failover_enabled and snapshot.failover_provider_ids:
                snapshot, _ = router.route_retry_to_backup(
                    snapshot,
                    attempts_on_provider=retry_policy.failover_attempts_per_provider,
                    max_attempts_per_provider=retry_policy.failover_attempts_per_provider,
                    allow_current_after_cooldown=True,
                )
            else:
                snapshot, _ = router.route_retry_to_current(snapshot)
            lifecycle.snapshot = snapshot
        reroute_before_attempt = True
        provider = snapshot.provider
        attempt_protocol_adapter = (
            protocol_adapter_resolver(provider)
            if protocol_adapter_resolver is not None
            else protocol_adapter
        )
        snapshot = replace(snapshot, attempt_started_at=time.time())
        lifecycle.snapshot = snapshot
        lifecycle.attempt_request_bytes = None
        lifecycle.attempt_response_bytes = 0
        lifecycle.attempt_response_complete = None
        router.update_request_phase(snapshot, "connecting")
        await _update_inflight_request_async(
            usage_store,
            snapshot.request_id,
            provider_id=provider.provider_id,
            phase="connecting",
            retry_count=max(0, attempt - 1),
            attempt_request_bytes=None if attempt > 1 else _UNSET,
        )
        attempt_client = (
            client_selector(provider) if client_selector is not None else client
        )
        if not provider.has_credentials:
            final_error = "credential_missing"
            break
        if _would_proxy_to_itself(provider, request):
            final_error = "proxy_loop"
            break

        url = (
            attempt_protocol_adapter.upstream_url(provider, upstream_path)
            if attempt_protocol_adapter is not None
            and hasattr(attempt_protocol_adapter, "upstream_url")
            else _upstream_url(provider, upstream_path)
        )
        headers = (
            attempt_protocol_adapter.request_headers(request.headers, provider)
            if attempt_protocol_adapter is not None
            else _upstream_request_headers(request.headers, provider)
        )
        if expanded_body is not None:
            # Let either transport compute length from this attempt's final bytes.
            headers = {key: value for key, value in headers.items()
                       if key.casefold() not in {"content-encoding", "content-length"}}
        query_items = list(request.query_params.multi_items())
        existing_keys = {key for key, _ in query_items}
        query_items.extend(
            (key, value)
            for key, value in provider.default_query.items()
            if key not in existing_keys
        )
        # Retries in the configured pool share the same bytes, even on a
        # different credential. A manual switch outside the pool is a new
        # destination and must start from the original body.
        route = (snapshot.masking_route if provider.provider_id in snapshot.masking_route
                 else (provider.provider_id,))
        if mask_request and route != prepared_route:
            prior = getattr(request.state, "masking_context", None)
            prepared_route = route
            upstream_request_body = before_masking
            request.state.masking_context = None
            try:
                upstream_request_body, request.state.masking_context = await asyncio.to_thread(
                    masking_service.prepare, before_masking, session_name=report_session_name,
                    path=upstream_path, service=masking_service_id, request_id=snapshot.request_id,
                    client=context.get("source_name") or context.get("name") or request.headers.get("originator") or "未识别客户端",
                    provider=provider.name, route=route, source_id=context.get("source_id"),
                    thread_id=(thread_id or request.headers.get("thread-id") or request.headers.get("thread_id")
                               or request.headers.get("session-id") or request.headers.get("session_id")),
                    previous=prior,
                )
            except Exception:
                with suppress(Exception):
                    request.state.masking_context = await asyncio.to_thread(
                        masking_service.failure, service=masking_service_id, session_name=report_session_name,
                        request_id=snapshot.request_id, provider=provider.name,
                    )
            masked = request.state.masking_context
            if masked is not None:
                request_parts["masking"] = masked.metrics()
            else:
                request_parts.pop("masking", None)
        request_body_for_attempt = upstream_request_body
        if snapshot.role_model_settings.model or snapshot.role_model_settings.reasoning_effort:
            request_body_for_attempt = await asyncio.to_thread(
                apply_role_model_settings, request_body_for_attempt, snapshot.role_model_settings,
            )
        attempt_model = model
        mapping_applied = False
        map_model = responses_request or (role == "compaction" and snapshot.role_provider_id is not None)
        if snapshot.role_model_settings.model:
            attempt_model = await asyncio.to_thread(_request_model, request_body_for_attempt)
            mapping_applied = attempt_model != model
        elif map_model and provider.model_mappings:
            mapped_body = await asyncio.to_thread(
                _rewrite_request_model,
                request_body_for_attempt,
                provider.model_mappings,
            )
            if mapped_body is not None and mapped_body != request_body_for_attempt:
                request_body_for_attempt = mapped_body
                attempt_model = await asyncio.to_thread(_request_model, mapped_body)
                mapping_applied = True
        if mapping_applied:
            upstream_model = attempt_model if attempt_model != model else None
            lifecycle.upstream_model = upstream_model
            router.update_request_upstream_model(snapshot, upstream_model)
            if recorded_model != model:
                recorded_model = model
                router.update_request_model(snapshot, model, reasoning)
                await _update_inflight_request_async(
                    usage_store,
                    snapshot.request_id,
                    model=model,
                    reasoning_effort=reasoning_effort,
                )
            await _update_inflight_request_async(
                usage_store,
                snapshot.request_id,
                upstream_model=upstream_model,
            )
        else:
            upstream_model = None
            lifecycle.upstream_model = None
            router.update_request_upstream_model(snapshot, None)
            if attempt_model != recorded_model:
                recorded_model = attempt_model
                router.update_request_model(
                    snapshot,
                    attempt_model,
                    reasoning,
                )
                await _update_inflight_request_async(
                    usage_store,
                    snapshot.request_id,
                    model=attempt_model,
                    reasoning_effort=reasoning_effort,
                )
        if subagent_session is not None:
            headers, request_body_for_attempt = await asyncio.to_thread(
                subagent_session.apply, headers, request_body_for_attempt,
            )
        prepare_request_body = getattr(attempt_protocol_adapter, "prepare_request_body", None)
        if responses_request and prepare_request_body is not None:
            transformed_body = await asyncio.to_thread(
                prepare_request_body, request_body_for_attempt, model=attempt_model,
            )
            if transformed_body is not None:
                request_body_for_attempt = transformed_body
        repaired_indexes = repaired_item_indexes_by_provider.get(provider.provider_id, set())
        strip_all_input_item_ids = (
            responses_request
            and not repaired_indexes
            and input_item_id_compatibility_store is not None
            and input_item_id_compatibility_store.should_strip(
                thread_id,
                provider.provider_id,
            )
        )
        if strip_all_input_item_ids or repaired_indexes:
            transformed_body, _ = await asyncio.to_thread(
                _strip_input_item_ids,
                request_body_for_attempt,
                only_indexes=None if strip_all_input_item_ids else repaired_indexes,
            )
            if transformed_body is not None:
                request_body_for_attempt = transformed_body
        lifecycle.attempt_request_bytes = len(request_body_for_attempt)
        router.update_request_traffic(
            snapshot,
            request_body_bytes=lifecycle.request_body_bytes,
            request_parts_json=_safe_json_mapping(lifecycle.request_parts),
            attempt_request_bytes=lifecycle.attempt_request_bytes,
            attempt_response_bytes=0,
        )
        await _update_inflight_request_async(
            usage_store,
            snapshot.request_id,
            request_parts_json=_safe_json_mapping(lifecycle.request_parts),
            attempt_request_bytes=lifecycle.attempt_request_bytes,
        )
        if lifecycle.request_debug is not None:
            try:
                debug_attempt = await _debug_io(
                    lifecycle.request_debug.attempt,
                    attempt=attempt,
                    provider_id=provider.provider_id,
                    url=str(httpx.URL(url, params=query_items)),
                    headers=headers,
                    body=request_body_for_attempt,
                )
                await _debug_update_async(
                    lifecycle.request_debug,
                    provider_id=provider.provider_id,
                    model=model,
                    upstream_model=upstream_model,
                    reasoning_effort=reasoning_effort,
                    phase="connecting",
                )
            except Exception:
                debug_attempt = None
        lifecycle.debug_attempt = debug_attempt
        retry_kind: str | None = None
        retry_summary: str | None = None
        retry_delay = retry_policy.backoff(attempt - 1)

        def note_response_bytes(amount: int) -> None:
            if amount <= 0:
                return
            lifecycle.attempt_response_bytes += amount
            # A short burst may be followed by minutes of silence. Publish only
            # the in-memory count, without serializing request metadata again.
            router.update_request_traffic(
                snapshot, attempt_response_bytes=lifecycle.attempt_response_bytes,
                attempt_response_complete=lifecycle.attempt_response_complete,
            )

        try:
            upstream_request = attempt_client.build_request(
                request.method,
                url,
                params=query_items,
                headers=headers,
                content=request_body_for_attempt,
            )
            configure_upstream_request = getattr(
                attempt_client,
                "configure_upstream_request",
                None,
            )
            if configure_upstream_request is not None:
                upstream_request = configure_upstream_request(
                    upstream_request,
                    response_headers_timeout_seconds=upstream_response_headers_timeout_seconds,
                    stream_idle_timeout_seconds=stream_idle_timeout_seconds,
                )
            if lifecycle.stop_requested:
                raise asyncio.CancelledError
            lifecycle.failure_stage = "等待上游响应"
            disconnect_monitor.start()
            attempts_on_provider += 1
            upstream_response = await disconnect_monitor.run(
                _send_upstream_response(
                    attempt_client,
                    upstream_request,
                    timeout_seconds=upstream_response_headers_timeout_seconds,
                )
            )
            lifecycle.upstream_response = upstream_response
            lifecycle.failure_stage = "检查上游响应"
            if debug_attempt is not None:
                with suppress(Exception):
                    await _debug_io(
                        debug_attempt.set_response,
                        status_code=upstream_response.status_code,
                        headers=upstream_response.headers,
                    )
            await _debug_update_async(
                lifecycle.request_debug,
                phase="waiting_first_chunk",
                status_code=upstream_response.status_code,
            )
            router.update_request_phase(snapshot, "waiting_first_chunk")
            await _update_inflight_request_async(
                usage_store,
                snapshot.request_id,
                phase="waiting_first_chunk",
            )
            retry_kind = None
            if retry_policy.enabled:
                retry_kind = (
                    attempt_protocol_adapter.retry_kind(upstream_response)
                    if attempt_protocol_adapter is not None
                    else _retry_kind(upstream_response)
                )
                if codex_retry and upstream_response.status_code > 400:
                    # HTTP 400 has its own bounded inspection and item-ID repair.
                    # Do not let generic failover turn a permanent error into a loop.
                    code = upstream_response.status_code
                    retry_kind = "rate_limited" if code == 429 else f"http_{code}"
                    if code not in (408, 429) and (code < 500 or code in (501, 505)):
                        denial_status = code
                elif retry_kind is None and snapshot.failover_enabled:
                    retry_kind = _retry_kind(
                        upstream_response,
                        retry_all_http_errors=True,
                    )
            if (
                retry_kind is not None
                and (snapshot.failover_enabled or codex_retry or upstream_response.status_code in (401, 402, 403))
                and upstream_response.status_code >= 400
                and upstream_response.status_code != 400
            ):
                failure_kind, response_summary = await _response_retry_details(
                    upstream_response,
                    on_bytes=note_response_bytes,
                )
                lifecycle.attempt_response_complete = bool(
                    upstream_response.is_stream_consumed
                )
                router.update_request_traffic(
                    snapshot,
                    attempt_response_bytes=lifecycle.attempt_response_bytes,
                    attempt_response_complete=lifecycle.attempt_response_complete,
                )
                retry_summary = response_summary
                if failure_kind == "upstream_denied":
                    denial_status = upstream_response.status_code
                    retry_kind = failure_kind
                elif (snapshot.failover_enabled or codex_retry) and failure_kind == "provider_quota_exhausted":
                    retry_kind = failure_kind
            if (codex_retry and denial_status == 413 and history_repair is None
                    and attempt_protocol_adapter is None and not item_id_repairs):
                # Retry once only with a strictly smaller history, never with
                # the rejected body. Reapply masking and routing transforms.
                repair = await asyncio.to_thread(recover_oversized_history, before_masking)
                if repair is not None and len(repair[0]) < len(request_body_for_attempt):
                    before_masking, history_repair = repair
                    upstream_request_body = before_masking
                    prepared_route = None
                    rejected_provider = provider.provider_id
                    denial_status = None
                    retry_kind = "request_history_repair"
                    retry_summary = "HTTP 413：仅对出站副本精简旧轮次的重复不透明推理项"
                    retry_delay = 0.0
            if retry_kind is None:
                if upstream_response.is_stream_consumed:
                    first_chunk = upstream_response.content or None
                    lifecycle.attempt_response_bytes = len(upstream_response.content)
                    lifecycle.attempt_response_complete = True
                    router.update_request_traffic(
                        snapshot,
                        attempt_response_bytes=lifecycle.attempt_response_bytes,
                        attempt_response_complete=True,
                    )
                    stream = _empty_async_iterator()
                    lifecycle.stream = stream
                    if debug_attempt is not None and first_chunk:
                        await _debug_io(debug_attempt.response, first_chunk)
                    response_body_decoded = "content-encoding" in upstream_response.headers
                else:
                    response_body_decoded = "content-encoding" in upstream_response.headers
                    if response_body_decoded:
                        stream = upstream_response.aiter_bytes()
                    else:
                        stream = upstream_response.aiter_raw()
                    stream = _stream_with_idle_timeout(
                        stream,
                        timeout_seconds=stream_idle_timeout_seconds,
                        on_bytes=note_response_bytes,
                    )
                    if debug_attempt is not None:
                        stream = _debug_capture_stream(stream, debug_attempt)
                    lifecycle.attempt_response_complete = False
                    # Count at the upstream read, never when replaying the preflight buffer.
                    lifecycle.stream = stream
                    lifecycle.failure_stage = "读取上游首包"
                    try:
                        first_chunk = await disconnect_monitor.run(anext(stream))
                    except StopAsyncIteration:
                        first_chunk = None
                    except httpx.HTTPError as exc:
                        retry_kind = "stream_start"
                        final_error = "stream_start_failed"
                        retry_summary = _exception_retry_summary(retry_kind, exc)
                if (
                    retry_kind is None
                    and first_chunk is None
                    and retry_policy.enabled
                    and attempt_protocol_adapter is not None
                    and hasattr(attempt_protocol_adapter, "empty_response_decision")
                ):
                    action, retry_kind, retry_summary = (
                        attempt_protocol_adapter.empty_response_decision(upstream_response)
                    )
                    if action != "retry":
                        retry_kind = None
                    else:
                        final_error = retry_kind or "malformed_response"
                if (
                    retry_kind is None
                    and first_chunk is None
                    and snapshot.failover_enabled
                    and 200 <= upstream_response.status_code < 300
                    and _is_generation_path(upstream_path)
                ):
                    retry_kind = "empty_response"
                    retry_summary = "上游返回成功状态，但响应内容为空"
                    final_error = retry_kind
                if (
                    retry_kind is None
                    and first_chunk is not None
                    and upstream_response.status_code == 400
                    and (
                        retry_policy.enabled
                        or (
                            responses_request
                            and input_item_id_compatibility_store is not None
                        )
                    )
                ):
                    assert stream is not None
                    lifecycle.failure_stage = "检查 HTTP 400 响应"
                    first_chunk, stream, retry_kind, retry_summary, repair_index = (
                        await disconnect_monitor.run(
                            _inspect_http_400_before_output(
                                upstream_response,
                                first_chunk,
                                stream,
                                detect_retryable=retry_policy.enabled,
                            )
                        )
                    )
                    lifecycle.stream = stream
                    repair_applied = False
                    if (
                        responses_request
                        and repair_index is not None
                        and item_id_repairs < MAX_INPUT_ITEM_ID_REPAIRS_PER_REQUEST
                        and repair_index not in repaired_indexes
                    ):
                        transformed_body, changed = await asyncio.to_thread(
                            _strip_input_item_ids,
                            request_body_for_attempt,
                            only_indexes=(repair_index,),
                        )
                        if transformed_body is not None and changed == 1:
                            repaired_item_indexes_by_provider.setdefault(
                                provider.provider_id,
                                set(),
                            ).add(repair_index)
                            item_id_repairs += 1
                            if input_item_id_compatibility_store is not None:
                                input_item_id_compatibility_store.remember(
                                    thread_id,
                                    provider.provider_id,
                                )
                            retry_kind = "request_item_id_repair"
                            retry_summary = (
                                f"请求体兼容修复：已移除 input[{repair_index}].id"
                            )
                            final_error = retry_kind
                            retry_delay = 0.0
                            repair_applied = True
                    if repair_index is not None and not repair_applied:
                        retry_kind = None
                        retry_summary = None
                    if retry_kind is not None:
                        final_error = retry_kind
                if (
                    retry_kind is None
                    and retry_policy.enabled
                    and upstream_response.status_code == 400
                    and not codex_retry
                ):
                    retry_kind = "http_400"
                    retry_summary = _http_400_retry_summary(
                        upstream_response,
                        first_chunk or b"",
                    )
                    final_error = retry_kind
                if (
                    retry_kind is None
                    and snapshot.failover_enabled and not codex_retry
                    and upstream_response.status_code >= 400
                ):
                    retry_kind = (
                        "rate_limited"
                        if upstream_response.status_code == 429
                        else f"http_{upstream_response.status_code}"
                    )
                    final_error = retry_kind
                if (
                    retry_kind is None
                    and first_chunk is not None
                    and (snapshot.failover_enabled or codex_retry)
                    and (not codex_retry or 200 <= upstream_response.status_code < 300)
                    and (
                        upstream_response.headers.get("content-type", "")
                        .partition(";")[0].strip().casefold()
                        in {"application/json", "application/problem+json"}
                        or first_chunk.lstrip().startswith(b"{")
                    )
                ):
                    assert stream is not None
                    first_chunk, stream, retry_kind, retry_summary = (
                        await disconnect_monitor.run(
                            _inspect_json_error_before_output(first_chunk, stream, classify_permanent=codex_retry)
                        )
                    )
                    lifecycle.stream = stream
                    if retry_kind is not None:
                        final_error = retry_kind
                responses_sse = (
                    responses_request and 200 <= upstream_response.status_code < 300
                    and _is_event_stream(upstream_response)
                )
                native_responses_sse = (
                    responses_sse and attempt_protocol_adapter is None
                    and isinstance(decoded_request, dict) and decoded_request.get("stream") is True
                )
                if responses_sse and retry_kind is None and (first_chunk is not None or native_responses_sse):
                    assert stream is not None
                    preflighting = retry_policy.enabled

                    def note_reasoning() -> bool:
                        router.update_request_phase(
                            snapshot, "preflighting_sse" if preflighting else "receiving",
                            stream_activity="reasoning",
                        )
                        return not preflighting

                    # Count/debug the wire bytes before filtering, and protect both the
                    # preflight prefix and later runs following a visible commentary.
                    stream = defer_reasoning(
                        first_chunk or b"", stream, memory_limit=SSE_RETRY_PREFLIGHT_BYTES,
                        on_reasoning=note_reasoning if attempt_protocol_adapter is None else None,
                        wait_for_io=_await_cancellation_safe,
                    )
                    lifecycle.stream = stream
                    first_chunk = b""
                if (
                    retry_kind is None
                    and first_chunk is not None
                    and _is_event_stream(upstream_response)
                    and retry_policy.enabled
                ):
                    assert stream is not None
                    # Keep the retry boundary independent of progress shown in the console.
                    decision = _sse_preflight_decision
                    activity = None
                    if attempt_protocol_adapter is not None:
                        decision = attempt_protocol_adapter.sse_preflight_decision
                    elif responses_request:
                        activity = "pending"

                        def observe_activity(value: str) -> None:
                            nonlocal activity
                            if activity != value:
                                activity = value
                                router.update_request_phase(
                                    snapshot, "preflighting_sse", stream_activity=value,
                                )

                        decision = partial(
                            _sse_preflight_decision, on_activity=observe_activity,
                            require_completed=native_responses_sse, classify_permanent=codex_retry,
                        )
                    if snapshot.failover_enabled and not codex_retry:
                        decision = partial(_failover_sse_decision, decision=decision, retry_all_errors=True)
                    router.update_request_phase(snapshot, "preflighting_sse", stream_activity=activity)
                    await _update_inflight_request_async(
                        usage_store,
                        snapshot.request_id,
                        phase="preflighting_sse",
                    )
                    first_chunk, retry_kind, retry_summary = (
                        await disconnect_monitor.run(
                            _inspect_sse_before_output(first_chunk, stream, decision=decision)
                        )
                    )
                    preflighting = False
                    lifecycle.stream = stream
                    if retry_kind is not None:
                        final_error = retry_kind
                if (
                    retry_kind is None
                    and first_chunk is not None
                    and upstream_response.status_code == 404
                    and retry_policy.enabled
                ):
                    assert stream is not None
                    first_chunk, retry_kind, retry_summary = (
                        await disconnect_monitor.run(
                            _inspect_html_404_before_output(
                                upstream_response,
                                first_chunk,
                                stream,
                            )
                        )
                    )
                    lifecycle.stream = stream
                    if retry_kind is not None:
                        final_error = retry_kind
                if retry_kind is None:
                    break
            else:
                final_error = retry_kind
                if upstream_response.status_code == 429 or (codex_retry and upstream_response.status_code == 503):
                    parsed_delay = _retry_after_seconds(upstream_response)
                    if parsed_delay is not None:
                        server_delay = min(parsed_delay, retry_policy.max_delay_seconds)
                        retry_delay = max(retry_delay, server_delay) if codex_retry else server_delay
        except UpstreamResponseHeadersTimeout as exc:
            retry_kind = "connection_timeout"
            final_error = "upstream_unavailable"
            retry_summary = _sanitize_retry_summary(str(exc)) or _retry_kind_summary(retry_kind)
        except UpstreamStreamIdleTimeout as exc:
            retry_kind = "stream_idle_timeout"
            final_error = retry_kind
            retry_summary = _stream_idle_retry_summary(exc)
        except httpx.HTTPError as exc:
            retry_kind = "connection"
            final_error = "upstream_unavailable"
            retry_summary = _exception_retry_summary(retry_kind, exc)
        except PreResponseClientDisconnected:
            raise
        except Exception as exc:
            if upstream_response is None:
                raise
            response_status = upstream_response.status_code
            retry_kind = "http_400" if response_status == 400 else "upstream_error"
            final_error = retry_kind
            retry_summary = _unexpected_request_summary(
                lifecycle.failure_stage,
                exc,
                status_code=response_status,
            )

        request_disconnected = (
            await request.is_disconnected() if retry_kind is not None else False
        )
        if lifecycle.stop_requested:
            raise asyncio.CancelledError
        if codex_retry and retry_kind in ("provider_quota_exhausted", "permanent_request_error"):
            # An error envelope can arrive inside an HTTP 200 JSON/SSE response.
            denial_status = upstream_response.status_code if upstream_response.status_code >= 400 else 400
        repairing = retry_kind in ("request_item_id_repair", "request_history_repair")
        can_retry = (
            denial_status is None
            and retry_kind is not None
            and (repairing or retry_policy.allows_attempt(attempt + 1))
            and not request_disconnected
        )
        if retry_kind is not None and retry_summary is None and upstream_response is not None:
            retry_summary = await _response_retry_summary(
                upstream_response,
                on_bytes=note_response_bytes,
            )
            lifecycle.attempt_response_complete = bool(
                upstream_response.is_stream_consumed
            )
        response_status = upstream_response.status_code if upstream_response is not None else None
        if retry_summary is not None:
            final_summary = retry_summary
        if upstream_response is not None:
            try:
                if hasattr(lifecycle.stream, "aclose"):
                    await lifecycle.stream.aclose()
            finally:
                await upstream_response.aclose()
            upstream_response = None
            lifecycle.upstream_response = None
            lifecycle.stream = None
        await _debug_attempt_finish_async(
            debug_attempt,
            state="retrying" if can_retry else "failed",
            error_kind=retry_kind,
            error_summary=retry_summary,
        )
        await _debug_update_async(
            lifecycle.request_debug,
            phase="retrying" if can_retry else "failed",
            error_kind=retry_kind,
            error_summary=retry_summary,
        )
        if not can_retry:
            if retry_kind is not None:
                if (
                    denial_status is None
                    and not repairing
                    and not request_disconnected
                ):
                    router.record_outcome(
                        snapshot, transient_failure=True, policy=retry_policy,
                    )
                await _record_recovery_event_async(
                    recovery_history_store,
                    snapshot=snapshot,
                    provider_id=snapshot.provider.provider_id,
                    attempt=attempt,
                    max_attempts=retry_policy.max_attempts,
                    delay_seconds=None,
                    kind=retry_kind,
                    summary=retry_summary,
                    stage="before_output",
                    response_status=response_status,
                    request_body_bytes=lifecycle.attempt_request_bytes,
                    response_body_bytes=(
                        lifecycle.attempt_response_bytes
                        if lifecycle.attempt_request_bytes is not None else None
                    ),
                    response_complete=lifecycle.attempt_response_complete,
                    outcome=(
                        "client_disconnected"
                        if request_disconnected
                        else "failed" if denial_status else "exhausted"
                    ),
                )
            break
        failed_provider_id = snapshot.provider.provider_id
        rerouted = False
        wait_for_pool_cooldown = False
        if not repairing:
            router.record_retry_failure(snapshot, policy=retry_policy)
            previous_cursor = snapshot.failover_cursor
            if snapshot.failover_enabled:
                snapshot, rerouted = router.route_retry_to_backup(
                    snapshot,
                    attempts_on_provider=attempts_on_provider,
                    max_attempts_per_provider=(
                        retry_policy.failover_attempts_per_provider
                    ),
                )
                if rerouted:
                    attempts_on_provider = 0
            else:
                snapshot, rerouted = router.route_retry_to_current(snapshot)
            if rerouted:
                if not snapshot.failover_enabled or snapshot.failover_cursor > previous_cursor:
                    retry_delay = 0.0
            retry_delay = max(retry_delay, snapshot.cooldown_wait_seconds)
            wait_for_pool_cooldown = snapshot.cooldown_wait_seconds > 0
            snapshot = replace(snapshot, cooldown_wait_seconds=0.0)
            # A cancellation during backoff has no new in-flight attempt.
            lifecycle.snapshot = replace(snapshot, attempt_started_at=None)
            router.record_retry(
                snapshot,
                attempt=attempt + 1,
                max_attempts=retry_policy.max_attempts,
                delay_seconds=retry_delay,
                kind=retry_kind,
                error_summary=retry_summary,
                error_provider_id=failed_provider_id,
            )
            await _update_inflight_request_async(
                usage_store,
                snapshot.request_id,
                provider_id=snapshot.provider.provider_id,
                phase="retrying",
                retry_count=attempt,
            )
        await _record_recovery_event_async(
            recovery_history_store,
            snapshot=snapshot,
            provider_id=failed_provider_id,
            attempt=attempt,
            max_attempts=(
                MAX_INPUT_ITEM_ID_REPAIRS_PER_REQUEST + 1
                if retry_kind == "request_item_id_repair"
                else 2 if retry_kind == "request_history_repair" else retry_policy.max_attempts
            ),
            delay_seconds=retry_delay,
            kind=retry_kind,
            summary=retry_summary,
            stage="before_output",
            response_status=response_status,
            outcome="retrying",
            request_body_bytes=lifecycle.attempt_request_bytes,
            response_body_bytes=(
                lifecycle.attempt_response_bytes
                if lifecycle.attempt_request_bytes is not None else None
            ),
            response_complete=lifecycle.attempt_response_complete,
        )
        if repairing:
            reroute_before_attempt = False
        else:
            await disconnect_monitor.run(retry_sleep(retry_delay))
            if wait_for_pool_cooldown:
                if snapshot.failover_enabled and snapshot.failover_provider_ids:
                    snapshot, _ = router.route_retry_to_backup(
                        snapshot,
                        attempts_on_provider=retry_policy.failover_attempts_per_provider,
                        max_attempts_per_provider=retry_policy.failover_attempts_per_provider,
                        allow_current_after_cooldown=True,
                    )
                else:
                    snapshot, _ = router.route_retry_to_current(snapshot)
                lifecycle.snapshot = snapshot
            attempt += 1

    if upstream_response is None or stream is None:
        status = denial_status or 502
        if codex_retry and response_status is not None and response_status >= 400:
            status = response_status  # retain the true upstream HTTP error in the request log
        outcome = "failed" if denial_status else "exhausted"
        message = final_summary if denial_status else "当前供应商临时不可用，自动重试后仍未恢复"
        router.finish_request(snapshot, status_code=status, error=final_error)
        await _debug_finish_async(
            lifecycle.request_debug,
            finished_at=time.time(),
            state="failed",
            outcome=outcome,
            status_code=status,
            provider_id=snapshot.provider.provider_id,
            model=model,
            upstream_model=upstream_model,
            upstream_response_model=lifecycle.upstream_response_model,
            upstream_model_mismatch=lifecycle.upstream_model_mismatch,
            reasoning_effort=reasoning_effort,
            phase="failed",
            error_kind=final_error,
            error_summary=final_summary or _retry_kind_summary(final_error),
        )
        await _record_request_event_async(
            usage_store,
            snapshot=snapshot,
            thread_id=thread_id,
            session_name_resolver=session_name_resolver,
            model=model,
            upstream_model=upstream_model,
            upstream_response_model=lifecycle.upstream_response_model,
            upstream_model_mismatch=lifecycle.upstream_model_mismatch,
            reasoning=reasoning,
            status_code=status,
            successful=False,
            outcome=outcome,
            retry_count=max(0, attempt - 1),
            error_kind=final_error,
            error_summary=final_summary or _retry_kind_summary(final_error),
            request_body_bytes=lifecycle.request_body_bytes,
            request_parts=lifecycle.request_parts,
            attempt_request_bytes=lifecycle.attempt_request_bytes,
            attempt_response_bytes=(
                lifecycle.attempt_response_bytes
                if lifecycle.attempt_request_bytes is not None else None
            ),
            attempt_response_complete=lifecycle.attempt_response_complete,
        )
        if codex_retry and final_error not in ("proxy_loop", "credential_missing"):
            # Codex retries gateway statuses at both the HTTP and stream layers.
            # Signal a terminal *proxy* error, not a fictitious bad parameter or
            # context overflow. Keep the actual upstream status in diagnostics.
            label = "上游拒绝请求" if denial_status else "代理重试次数已用完"
            source = f"HTTP {response_status}" if response_status else "连接上游失败"
            detail = final_summary or _retry_kind_summary(final_error)
            if detail.startswith(source):
                detail = detail[len(source):].lstrip(" ：:")
            return JSONResponse(status_code=400, content={"error": {
                "type": "proxy_error",
                "code": "upstream_rejected" if denial_status else "retry_budget_exhausted",
                "message": f"{label}（{source}，共 {attempt} 次）：{detail}",
                "upstream_status": response_status, "attempts": attempt,
            }})
        return JSONResponse(
            status_code=status,
            content={"error": {"message": message}},
        )

    router.record_outcome(snapshot, transient_failure=False, policy=retry_policy)

    # Pair both directions for this attempt even if settings change in flight.
    selected_protocol_adapter = attempt_protocol_adapter

    response_headers = {
        key: value
        for key, value in upstream_response.headers.items()
        if key.casefold() not in RESPONSE_HEADERS_TO_DROP
        and not (
            response_body_decoded and key.casefold() == "content-encoding"
        )
    }

    usage_capture = None
    if usage_store is not None:
        usage_capture = await asyncio.to_thread(
            selected_protocol_adapter.usage_capture
            if selected_protocol_adapter is not None
            else UsageCapture,
            request_body,
            upstream_path,
        )
    # Without failover a 404 streams straight through; retain a bounded prefix for diagnostics.
    missing_prefix = bytearray() if upstream_response.status_code == 404 else None
    failure_capture = None
    if _is_event_stream(upstream_response) and (
        recovery_history_store is not None
        or usage_store is not None
        or lifecycle.request_debug is not None
    ):
        failure_capture = (
            selected_protocol_adapter.failure_capture()
            if selected_protocol_adapter is not None
            and hasattr(selected_protocol_adapter, "failure_capture")
            else SSEFailureCapture()
        )
    terminal_capture = (
        SSETerminalCapture(track_activity=responses_request and selected_protocol_adapter is None)
        if _is_event_stream(upstream_response) else None
    )
    transformed_stream: AsyncIterator[bytes] | None = None
    if selected_protocol_adapter is not None and first_chunk is not None:
        if _is_event_stream(upstream_response) and hasattr(
            selected_protocol_adapter,
            "transform_stream",
        ):
            transformed_stream = selected_protocol_adapter.transform_stream(
                first_chunk,
                stream,
                request_body=request_body_for_attempt,
                model=attempt_model,
            )
        elif not _is_event_stream(upstream_response) and hasattr(
            selected_protocol_adapter,
            "transform_body",
        ):
            transformed_stream = selected_protocol_adapter.transform_body(
                first_chunk,
                stream,
                request_body=request_body_for_attempt,
                model=attempt_model,
            )
    output_stream = (
        transformed_stream
        if transformed_stream is not None
        else _resume_async_iterator(stream, prefix=first_chunk or b"")
    )
    signal = None
    media_type = upstream_response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if (threshold and upstream_response.status_code == 200
            and media_type in {"text/event-stream", "application/json"}):
        signal = CompactionSignal(
            threshold, sse=media_type == "text/event-stream", max_bytes=USAGE_RESPONSE_BUFFER_BYTES,
        )
        for header in ("etag", "content-md5", "digest", "content-digest"):
            response_headers.pop(header, None)

    async def update_response_model_state() -> None:
        response_model = (
            getattr(usage_capture, "upstream_response_model", None)
            if usage_capture is not None
            else None
        )
        mismatch = upstream_model_mismatch(
            upstream_model or model,
            response_model,
        )
        if (
            response_model == lifecycle.upstream_response_model
            and mismatch == lifecycle.upstream_model_mismatch
        ):
            return
        lifecycle.upstream_response_model = response_model
        lifecycle.upstream_model_mismatch = mismatch
        router.update_request_upstream_response_model(
            snapshot,
            response_model,
            mismatch,
        )
        await _update_inflight_request_async(
            usage_store,
            snapshot.request_id,
            upstream_response_model=response_model,
            upstream_model_mismatch=mismatch,
        )

    async def response_body() -> AsyncIterator[bytes]:
        stream_failure: tuple[str, str] | None = None
        stream_completed = False
        debug_receiving_marked = False
        try:
            async for chunk in output_stream:
                if not debug_receiving_marked:
                    await _debug_update_async(
                        lifecycle.request_debug,
                        phase="receiving",
                    )
                    debug_receiving_marked = True
                # Small SSE events are cheaper to parse directly than scheduling
                # thousands of worker round trips; large blocks stay off-loop.
                if missing_prefix is not None and len(missing_prefix) < RETRY_ERROR_BODY_BYTES:
                    missing_prefix.extend(chunk[:RETRY_ERROR_BODY_BYTES - len(missing_prefix)])
                capture_args = (usage_capture, failure_capture, terminal_capture, chunk, signal)
                if len(chunk) + (len(signal.pending) if signal else 0) < 8192:
                    terminal_event, chunk = _feed_stream_captures(*capture_args)
                else:
                    # The worker must stop mutating captures before they are finalized.
                    terminal_event, chunk = await _await_cancellation_safe(
                        asyncio.to_thread(_feed_stream_captures, *capture_args)
                    )
                await update_response_model_state()
                if debug_attempt is not None and chunk:
                    debug_attempt.forwarded(chunk)
                    if debug_attempt.should_flush():
                        with suppress(Exception):
                            await _debug_io(debug_attempt.flush)
                router.update_request_phase(
                    snapshot, "receiving",
                    stream_activity=terminal_capture.stream_activity if terminal_capture else None,
                )
                if terminal_event is not None:
                    stream_completed = True
                    lifecycle.attempt_response_complete = True
                    router.update_request_traffic(
                        snapshot,
                        attempt_response_bytes=lifecycle.attempt_response_bytes,
                        attempt_response_complete=True,
                    )
                    lifecycle.settling = True
                if chunk:
                    yield chunk
                if terminal_event is not None:
                    return
            if signal is not None and signal.pending:
                tail = await asyncio.to_thread(signal.feed, b"", final=True)
                if debug_attempt is not None:
                    debug_attempt.forwarded(tail)
                yield tail
            stream_completed = True
            lifecycle.attempt_response_complete = True
            router.update_request_traffic(
                snapshot,
                attempt_response_bytes=lifecycle.attempt_response_bytes,
                attempt_response_complete=True,
            )
        except UpstreamStreamIdleTimeout as exc:
            stream_failure = (
                "stream_idle_timeout",
                _stream_idle_retry_summary(exc),
            )
            raise
        except httpx.HTTPError as exc:
            stream_failure = (
                "stream_interrupted",
                _exception_retry_summary("stream_interrupted", exc),
            )
            raise
        finally:
            lifecycle.settling = True
            router.update_request_traffic(
                snapshot,
                request_body_bytes=lifecycle.request_body_bytes,
                request_parts_json=_safe_json_mapping(lifecycle.request_parts),
                attempt_request_bytes=lifecycle.attempt_request_bytes,
                attempt_response_bytes=lifecycle.attempt_response_bytes,
                attempt_response_complete=lifecycle.attempt_response_complete,
            )
            try:
                async with AsyncExitStack() as cleanup:
                    cleanup.push_async_callback(upstream_response.aclose)
                    if stream is not output_stream and hasattr(stream, "aclose"):
                        cleanup.push_async_callback(stream.aclose)
                    if hasattr(output_stream, "aclose"):
                        cleanup.push_async_callback(output_stream.aclose)
            finally:
                # A new request can interrupt a stalled close. Once a terminal
                # event arrived, its outcome must still reach all stores.
                await _await_cancellation_safe(finish_stream(stream_completed, stream_failure))

    async def finish_stream(
        stream_completed: bool,
        stream_failure: tuple[str, str] | None,
    ) -> None:
        usage: TokenUsage | None = None
        terminal_event = terminal_capture.terminal_event if terminal_capture else None
        stream_completed = stream_completed or terminal_event is not None
        try:
            skip_estimation = (lifecycle.restarting or lifecycle.stop_requested) and not stream_completed
            if not skip_estimation and (usage_capture is not None or failure_capture is not None):
                usage, embedded_failure = await asyncio.to_thread(
                    _finalize_stream_captures,
                    usage_capture,
                    failure_capture,
                    upstream_response.status_code,
                )
                if embedded_failure is not None:
                    stream_failure = embedded_failure
                await update_response_model_state()
        finally:
            if stream_failure is None and terminal_event in {"error", "response.failed", "response.incomplete"}:
                stream_failure = (
                    "malformed_response",
                    terminal_capture.error_summary or f"上游以 {terminal_event} 结束响应",
                )
            if (native_responses_sse and stream_completed and stream_failure is None
                    and terminal_event in (None, "[DONE]")):
                stream_failure = _MISSING_RESPONSES_TERMINAL
            status_code = upstream_response.status_code
            history_kind = history_summary = None
            if lifecycle.stop_requested and not stream_completed:
                history_kind, history_summary = "manual_stop", "用户主动结束"
                stream_failure = None
            elif lifecycle.restarting and not stream_completed:
                history_kind = "process_restarted"
                history_summary = "用户手动重启本地中转，请求已中断"
                stream_failure = None
            elif stream_failure is not None:
                history_kind, history_summary = stream_failure
            elif not stream_completed and not getattr(usage_capture, "saw_successful_terminal_event", False):
                if lease.superseded:
                    history_kind = "session_superseded"
                    history_summary = "已由同会话新请求接管"
                else:
                    history_kind = "client_disconnected"
                    history_summary = "客户端取消"
            elif not 200 <= status_code < 300:
                history_kind = f"http_{status_code}"
                history_summary = f"HTTP {status_code}"
                if missing_prefix:
                    detail = await asyncio.to_thread(
                        _denial_from_excerpt, 404, _decode_error_body_bytes(bytes(missing_prefix))
                    )
                    if detail:
                        history_kind = "upstream_denied"
                        history_summary = _sanitize_retry_summary(f"HTTP 404：{detail}")

            successful = history_kind is None
            if (successful and terminal_event == "response.completed" and history_repair is not None
                    and thread_id and rejected_provider == snapshot.provider.provider_id):
                router.remember_history_repair(thread_id, rejected_provider, history_repair)
            if history_kind == "process_restarted":
                state = "interrupted"
            elif history_kind in {"client_disconnected", "session_superseded", "manual_stop"}:
                state = "cancelled"
            else:
                state = "succeeded" if successful else "failed"
            router.finish_request(snapshot, status_code=status_code, error=history_kind)
            lifecycle.cleaned = True
            await _record_stream_completion_async(
                usage_store,
                recovery_history_store,
                snapshot=snapshot,
                thread_id=thread_id,
                session_name_resolver=session_name_resolver,
                model=(
                    usage_capture.model
                    if usage_capture is not None
                    else model
                ),
                upstream_model=upstream_model,
                upstream_response_model=lifecycle.upstream_response_model,
                upstream_model_mismatch=lifecycle.upstream_model_mismatch,
                reasoning=reasoning,
                usage=usage,
                adjustment=signal.adjustment if signal is not None else None,
                status_code=status_code,
                outcome=state,
                retry_count=max(0, attempt - 1),
                error_kind=history_kind,
                error_summary=history_summary,
                stream_failure=stream_failure,
                attempt=attempt,
                max_attempts=retry_policy.max_attempts,
                request_body_bytes=lifecycle.request_body_bytes,
                request_parts=lifecycle.request_parts,
                attempt_request_bytes=lifecycle.attempt_request_bytes,
                attempt_response_bytes=(
                    lifecycle.attempt_response_bytes
                    if lifecycle.attempt_request_bytes is not None else None
                ),
                attempt_response_complete=lifecycle.attempt_response_complete,
            )
            await _debug_attempt_finish_async(
                debug_attempt,
                state=state,
                error_kind=history_kind,
                error_summary=history_summary,
            )
            await _debug_finish_async(
                lifecycle.request_debug,
                finished_at=time.time(),
                state=state,
                outcome=state,
                status_code=status_code,
                provider_id=snapshot.provider.provider_id,
                model=model,
                upstream_model=upstream_model,
                reasoning_effort=reasoning_effort,
                phase="completed" if successful else "failed",
                error_kind=history_kind,
                error_summary=history_summary,
            )

    return DisconnectAwareStreamingResponse(
        response_body(),
        status_code=upstream_response.status_code,
        headers=response_headers,
        session_request_lease=lease,
        lifecycle=lifecycle,
    )


def _retry_kind(
    response: httpx.Response,
    *,
    retry_all_http_errors: bool = False,
) -> str | None:
    if _is_html_404_response(response):
        return "http_404"
    if response.status_code == 429:
        return "rate_limited"
    if retry_all_http_errors and response.status_code >= 400 and response.status_code != 400:
        return f"http_{response.status_code}"
    if response.status_code in RETRYABLE_STATUS_CODES:
        return f"http_{response.status_code}"
    return None


def _is_html_404_response(response: httpx.Response) -> bool:
    if response.status_code != 404:
        return False
    content_type = response.headers.get("content-type", "")
    media_type = content_type.partition(";")[0].strip().casefold()
    return media_type in HTML_ERROR_CONTENT_TYPES


async def _inspect_json_error_before_output(
    first_chunk: bytes,
    stream: AsyncIterator[bytes],
    *,
    classify_permanent: bool = False,
) -> tuple[bytes | None, AsyncIterator[bytes], str | None, str | None]:
    """Inspect a bounded JSON prefix without consuming or changing success bytes."""
    buffered = bytearray(first_chunk[:RETRY_ERROR_BODY_BYTES])
    remainder = first_chunk[RETRY_ERROR_BODY_BYTES:]
    deadline = asyncio.get_running_loop().time() + RETRY_ERROR_READ_TIMEOUT_SECONDS
    while True:
        root = _decode_json(bytes(buffered))
        if isinstance(root, dict):
            response = root.get("response")
            response = response if isinstance(response, dict) else {}
            failed = (
                root.get("type") in ("error", "response.failed", "response.incomplete")
                or root.get("status") in ("failed", "incomplete")
                or response.get("status") in ("failed", "incomplete")
                or any(node.get("error") is not None for node in (root, response))
            )
            if failed:
                kind, summary = _embedded_retry_failure(root, "", classify_permanent=classify_permanent)
                error = root.get("error") or response.get("error")
                message = error.get("message") if isinstance(error, dict) else error
                return None, stream, kind or "upstream_error", summary or _sanitize_retry_summary(
                    str(message) if message is not None else "上游 JSON 返回错误"
                )
        if root is not None or len(buffered) >= RETRY_ERROR_BODY_BYTES:
            return bytes(buffered), _resume_async_iterator(stream, prefix=remainder), None, None
        remaining_time = deadline - asyncio.get_running_loop().time()
        if remaining_time <= 0:
            return bytes(buffered), stream, None, None
        pending = asyncio.create_task(anext(stream))
        try:
            done, _ = await asyncio.wait({pending}, timeout=remaining_time)
            if not done:
                return bytes(buffered), _resume_async_iterator(stream, pending=pending), None, None
            chunk = pending.result()
        except StopAsyncIteration:
            if not bytes(buffered).strip():
                return None, stream, "empty_response", "上游返回成功状态，但 JSON 响应内容为空"
            return bytes(buffered), stream, None, None
        except httpx.HTTPError as exc:
            return None, stream, "stream_start", _exception_retry_summary("stream_start", exc)
        except BaseException:
            pending.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await pending
            raise
        remaining = RETRY_ERROR_BODY_BYTES - len(buffered)
        buffered.extend(chunk[:remaining])
        remainder = chunk[remaining:]


async def _inspect_http_400_before_output(
    response: httpx.Response,
    first_chunk: bytes,
    stream: AsyncIterator[bytes],
    *,
    detect_retryable: bool = True,
) -> tuple[
    bytes | None,
    AsyncIterator[bytes],
    str | None,
    str | None,
    int | None,
]:
    buffered = bytearray(first_chunk[:RETRY_ERROR_BODY_BYTES])
    first_remainder = first_chunk[RETRY_ERROR_BODY_BYTES:]
    if first_remainder:
        repair_index = _input_item_id_error_index_from_body(bytes(buffered))
        if repair_index is not None:
            return (
                bytes(buffered),
                _resume_async_iterator(stream, prefix=first_remainder),
                "request_item_id_repair",
                f"请求体兼容修复：上游拒绝 input[{repair_index}].id",
                repair_index,
            )
        return (
            bytes(buffered),
            _resume_async_iterator(stream, prefix=first_remainder),
            None,
            None,
            None,
        )
    while len(buffered) < RETRY_ERROR_BODY_BYTES:
        next_chunk = asyncio.create_task(anext(stream))
        try:
            done, _ = await asyncio.wait(
                {next_chunk},
                timeout=RETRY_ERROR_READ_TIMEOUT_SECONDS,
            )
            if not done:
                return (
                    bytes(buffered),
                    _resume_async_iterator(stream, pending=next_chunk),
                    None,
                    None,
                    None,
                )
            chunk = next_chunk.result()
        except StopAsyncIteration:
            repair_index = _input_item_id_error_index_from_body(bytes(buffered))
            if repair_index is not None:
                return (
                    bytes(buffered),
                    stream,
                    "request_item_id_repair",
                    f"请求体兼容修复：上游拒绝 input[{repair_index}].id",
                    repair_index,
                )
            if detect_retryable:
                retry_kind, retry_summary = _http_400_retry_failure(
                    response,
                    bytes(buffered),
                )
                if retry_kind is not None:
                    return None, stream, retry_kind, retry_summary, None
            return bytes(buffered), stream, None, None, None
        except httpx.HTTPError as exc:
            return (
                None,
                stream,
                "stream_start",
                _exception_retry_summary("stream_start", exc),
                None,
            )
        remaining = RETRY_ERROR_BODY_BYTES - len(buffered)
        buffered.extend(chunk[:remaining])
        chunk_remainder = chunk[remaining:]
        if chunk_remainder:
            stream = _resume_async_iterator(stream, prefix=chunk_remainder)
    repair_index = _input_item_id_error_index_from_body(bytes(buffered))
    if repair_index is not None:
        return (
            bytes(buffered),
            stream,
            "request_item_id_repair",
            f"请求体兼容修复：上游拒绝 input[{repair_index}].id",
            repair_index,
        )
    return bytes(buffered), stream, None, None, None


async def _resume_async_iterator(
    stream: AsyncIterator[bytes],
    *,
    prefix: bytes = b"",
    pending: asyncio.Task[bytes] | None = None,
) -> AsyncIterator[bytes]:
    try:
        if prefix:
            yield prefix
        if pending is not None:
            try:
                chunk = await pending
            except StopAsyncIteration:
                return
            if chunk:
                yield chunk
        async for chunk in stream:
            yield chunk
    finally:
        if pending is not None:
            if not pending.done():
                pending.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await pending


def _http_400_retry_failure(
    response: httpx.Response,
    body_prefix: bytes,
) -> tuple[str | None, str | None]:
    if response.status_code != 400 or not body_prefix:
        return None, None
    root = _decode_json(body_prefix)
    if root is None:
        try:
            root = json.loads(_decode_response_prefix(response, body_prefix))
        except (TypeError, ValueError):
            root = None
    if isinstance(root, dict):
        response_node = root.get("response")
        has_explicit_failure = (
            root.get("error") is not None
            or root.get("status") == "failed"
            or root.get("type") in {"error", "response.failed"}
            or (
                isinstance(response_node, dict)
                and (
                    response_node.get("error") is not None
                    or response_node.get("status") == "failed"
                )
            )
        )
        if not has_explicit_failure:
            root = {"error": root}
    else:
        content_type = response.headers.get("content-type", "")
        media_type = content_type.partition(";")[0].strip().casefold()
        if media_type == "application/json" or media_type.endswith("+json"):
            return None, None
        root = {
            "error": {
                "message": _decode_response_prefix(response, body_prefix),
            }
        }
    return _embedded_retry_failure(root, "")


def _http_400_retry_summary(response: httpx.Response, body_prefix: bytes) -> str:
    detail = _extract_retry_error_message(
        _decode_response_prefix(response, body_prefix)
    )
    return _sanitize_retry_summary(
        f"HTTP 400：{detail}" if detail else "HTTP 400 上游错误"
    )


async def _inspect_html_404_before_output(
    response: httpx.Response,
    first_chunk: bytes,
    stream: AsyncIterator[bytes],
) -> tuple[bytes | None, str | None, str | None]:
    buffered = bytearray(first_chunk)
    while True:
        retry_kind, retry_summary = _sniff_html_404_retry(
            response,
            bytes(buffered),
        )
        if retry_kind is not None:
            return None, retry_kind, retry_summary
        if (
            len(buffered) >= RETRY_ERROR_BODY_BYTES
            or not _could_be_nginx_html_prefix(response, bytes(buffered))
        ):
            return bytes(buffered), None, None
        try:
            chunk = await asyncio.wait_for(
                anext(stream),
                timeout=RETRY_ERROR_READ_TIMEOUT_SECONDS,
            )
        except StopAsyncIteration:
            return bytes(buffered), None, None
        except TimeoutError:
            return (
                None,
                "stream_start",
                "HTTP 404 response body stalled before output",
            )
        except httpx.HTTPError as exc:
            return (
                None,
                "stream_start",
                _exception_retry_summary("stream_start", exc),
            )
        buffered.extend(chunk)


def _sniff_html_404_retry(
    response: httpx.Response,
    body_prefix: bytes,
) -> tuple[str | None, str | None]:
    if response.status_code != 404 or not body_prefix:
        return None, None
    text = _decode_response_prefix(response, body_prefix)
    normalized = text.casefold()
    looks_like_nginx_404 = (
        ("<html" in normalized or "<!doctype html" in normalized)
        and ("404 not found" in normalized or "<h1>404" in normalized)
        and "nginx" in normalized
    )
    if not looks_like_nginx_404:
        return None, None
    detail = _extract_retry_error_message(text)
    summary = _sanitize_retry_summary(
        f"HTTP 404: {detail or 'Nginx upstream route not found'}"
    )
    return "http_404", summary


def _could_be_nginx_html_prefix(
    response: httpx.Response,
    body_prefix: bytes,
) -> bool:
    stripped = _decode_response_prefix(response, body_prefix).lstrip(
        "\ufeff \t\r\n"
    ).casefold()
    markers = ("<html", "<!doctype html")
    return not stripped or any(
        stripped.startswith(marker) or marker.startswith(stripped)
        for marker in markers
    )


def _decode_response_prefix(
    response: httpx.Response,
    body_prefix: bytes,
) -> str:
    return _decode_error_body_bytes(
        body_prefix[:RETRY_ERROR_BODY_BYTES],
        _response_declared_encoding(response),
    )


def _response_declared_encoding(response: httpx.Response) -> str | None:
    try:
        return response.encoding
    except LookupError:
        return None


def _decode_error_body_bytes(body: bytes, declared_encoding: str | None = None) -> str:
    """Decode a short upstream error excerpt despite broken charset headers."""
    candidates: list[tuple[int, str]] = []
    encodings = ["utf-8"]
    if isinstance(declared_encoding, str) and declared_encoding.strip():
        encodings.append(declared_encoding.strip())
    encodings.extend(("gb18030", "gbk"))
    seen: set[str] = set()
    for index, encoding in enumerate(encodings):
        key = encoding.casefold()
        if key in seen:
            continue
        seen.add(key)
        try:
            decoded = body.decode(encoding, errors="strict")
        except (LookupError, UnicodeDecodeError):
            continue
        # UTF-8 is the common case and must win whenever it decodes strictly.
        if index == 0:
            return decoded
        cjk_count = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]", decoded))
        candidates.append((cjk_count, decoded))
    if candidates:
        # Prefer a readable Chinese decode when a proxy sent GBK bytes with a
        # missing or inaccurate charset; otherwise retain the declared charset.
        return max(candidates, key=lambda item: item[0])[1]
    fallback_encodings = [declared_encoding, "gb18030", "gbk", "utf-8"]
    fallbacks: list[tuple[int, int, str]] = []
    for index, encoding in enumerate(fallback_encodings):
        if not isinstance(encoding, str) or not encoding.strip():
            continue
        try:
            decoded = body.decode(encoding.strip(), errors="replace")
        except LookupError:
            continue
        replacements = decoded.count("\ufffd")
        cjk_count = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]", decoded))
        fallbacks.append((-replacements, cjk_count, decoded))
    if not fallbacks:
        return body.decode("utf-8", errors="replace")
    return max(fallbacks, key=lambda item: (item[0], item[1]))[2]


def _is_event_stream(response: httpx.Response) -> bool:
    return response.headers.get("content-type", "").casefold().startswith(
        "text/event-stream"
    )


async def _inspect_sse_before_output(
    first_chunk: bytes,
    stream: AsyncIterator[bytes],
    *,
    decision: Callable[..., tuple[str, str | None, str | None]] = None,
) -> tuple[bytes | None, str | None, str | None]:
    decide = decision or _sse_preflight_decision
    buffered = bytearray(first_chunk)
    event_parser = SSEPreflightEventParser()
    marker_capture = SSECapacityFailureCapture()
    raw_failure = marker_capture.feed(first_chunk)
    pending_events = event_parser.feed(first_chunk)
    while True:
        for event in pending_events:
            action, retry_kind, retry_summary = decide(event + b"\n\n")
            if action == "retry":
                return None, retry_kind, retry_summary
            if action == "commit":
                return bytes(buffered), None, None
        if raw_failure is not None:
            return None, raw_failure[0], raw_failure[1]
        if len(buffered) >= SSE_RETRY_PREFLIGHT_BYTES:
            return bytes(buffered), None, None
        try:
            chunk = await anext(stream)
            raw_failure = marker_capture.feed(chunk)
            pending_events = event_parser.feed(chunk)
            buffered.extend(chunk)
        except StopAsyncIteration:
            finalized_events, remaining = event_parser.finalize()
            for event in finalized_events:
                action, retry_kind, retry_summary = decide(event + b"\n\n")
                if action == "retry":
                    return None, retry_kind, retry_summary
                if action == "commit":
                    return bytes(buffered), None, None
            action, retry_kind, retry_summary = decide(
                remaining,
                end_of_stream=True,
            )
            if action == "retry":
                return None, retry_kind, retry_summary
            return bytes(buffered) or None, None, None


class SSEPreflightEventParser:
    """Split SSE events incrementally while preserving an unfinished event."""

    def __init__(self) -> None:
        self._line = bytearray()
        self._event_lines: list[bytes] = []
        self._pending_cr = False

    def feed(self, chunk: bytes) -> tuple[bytes, ...]:
        completed: list[bytes] = []
        for value in chunk:
            if self._pending_cr:
                self._finish_line(completed)
                self._pending_cr = False
                if value == 0x0A:
                    continue
            if value == 0x0D:
                self._pending_cr = True
            elif value == 0x0A:
                self._finish_line(completed)
            else:
                self._line.append(value)
        return tuple(completed)

    def finalize(self) -> tuple[tuple[bytes, ...], bytes]:
        completed: list[bytes] = []
        if self._pending_cr:
            self._finish_line(completed)
            self._pending_cr = False
        if self._line:
            self._event_lines.append(bytes(self._line))
            self._line.clear()
        remaining = b"\n".join(self._event_lines)
        self._event_lines.clear()
        return tuple(completed), remaining

    def _finish_line(self, completed: list[bytes]) -> None:
        line = bytes(self._line)
        self._line.clear()
        if line:
            self._event_lines.append(line)
            return
        completed.append(b"\n".join(self._event_lines))
        self._event_lines.clear()


def _responses_stream_activity(root: dict[str, Any], event_type: str) -> str | None:
    """Classify decoded Responses events without retaining any event payload."""
    if event_type in {"response.output_item.added", "response.output_item.done"}:
        item = root.get("item")
        if isinstance(item, dict) and item.get("type") == "reasoning":
            return "reasoning"
    elif event_type in {
        "response.reasoning_summary_part.added", "response.reasoning_summary_part.done",
        "response.reasoning_summary_text.delta", "response.reasoning_summary_text.done",
        "response.reasoning_text.delta", "response.reasoning_text.done",
    }:
        return "reasoning"
    elif event_type in {"response.output_text.delta", "response.refusal.delta"}:
        if isinstance(root.get("delta"), str) and _sse_event_commits_response(root, event_type):
            return "output"
    elif event_type in {"response.function_call_arguments.delta", "response.custom_tool_call_input.delta"}:
        return "tool" if root.get("delta") else None
    return None


class SSETerminalCapture:
    """Recognize complete protocol terminal events across arbitrary chunks."""

    _TERMINAL_EVENTS = frozenset(
        {
            "error",
            "response.completed",
            "response.failed",
            "response.incomplete",
        }
    )

    def __init__(self, *, track_activity: bool = False) -> None:
        self._parser = SSEPreflightEventParser()
        self.stream_activity = "pending" if track_activity else None
        self._terminal_event: str | None = None
        self.error_summary: str | None = None

    @property
    def terminal_event(self) -> str | None:
        return self._terminal_event

    def feed(self, chunk: bytes) -> str | None:
        if self._terminal_event is not None or not chunk:
            return self._terminal_event
        for event in self._parser.feed(chunk):
            event_name, payload = _sse_event_payload(event)
            if payload == b"[DONE]":
                self._terminal_event = "[DONE]"
                break
            root = _decode_json(payload) if payload is not None else None
            if not isinstance(root, dict):
                continue
            event_type = (
                root.get("type")
                if isinstance(root.get("type"), str)
                else event_name
            )
            if self.stream_activity is not None:
                self.stream_activity = _responses_stream_activity(root, event_type) or self.stream_activity
            if event_type in self._TERMINAL_EVENTS:
                self._terminal_event = event_type
                response = root.get("response")
                error = response.get("error") if isinstance(response, dict) else root.get("error")
                if isinstance(error, dict) and isinstance(error.get("message"), str):
                    origin = "本地 DeepSeek 兼容转换失败" if error.get("type") == "deepseek_protocol_error" else "上游响应失败"
                    self.error_summary = _sanitize_retry_summary(origin + "：" + error["message"])
                break
        return self._terminal_event


_MISSING_RESPONSES_TERMINAL = ("malformed_response", "上游流在 response.completed 前结束")


def _sse_preflight_decision(
    buffered: bytes,
    *,
    end_of_stream: bool = False,
    on_activity: Callable[[str], None] | None = None,
    require_completed: bool = False,
    classify_permanent: bool = False,
) -> tuple[str, str | None, str | None]:
    normalized = buffered.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    events = normalized.split(b"\n\n")
    complete_events = events if end_of_stream else events[:-1]
    for event in complete_events:
        raw_failure = _raw_model_capacity_failure(event)
        if raw_failure is not None:
            return "retry", raw_failure[0], raw_failure[1]
        event_name, payload = _sse_event_payload(event)
        if payload is None:
            continue
        if payload == b"[DONE]":
            if require_completed:
                return "retry", *_MISSING_RESPONSES_TERMINAL
            return "commit", None, None
        root = _decode_json(payload)
        if not isinstance(root, dict):
            return "commit", None, None
        retry_kind, retry_summary = _embedded_retry_failure(root, event_name, classify_permanent=classify_permanent)
        if retry_kind is not None:
            return "retry", retry_kind, retry_summary
        if _sse_event_commits_response(root, event_name):
            return "commit", None, None
        if on_activity is not None:
            event_type = root.get("type") if isinstance(root.get("type"), str) else event_name
            activity = _responses_stream_activity(root, event_type)
            if activity is not None:
                on_activity(activity)
    if require_completed and end_of_stream:
        return "retry", *_MISSING_RESPONSES_TERMINAL
    return "wait", None, None


def _failover_sse_decision(
    buffered: bytes,
    *,
    decision: Callable[..., tuple[str, str | None, str | None]],
    retry_all_errors: bool,
    end_of_stream: bool = False,
) -> tuple[str, str | None, str | None]:
    if retry_all_errors:
        normalized = buffered.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        events = normalized.split(b"\n\n")
        for event in (events if end_of_stream else events[:-1]):
            name, payload = _sse_event_payload(event)
            root = _decode_json(payload) if payload is not None else None
            if not isinstance(root, dict):
                continue
            event_type = root.get("type") or name
            if event_type in {"error", "response.failed", "response.incomplete"}:
                kind, summary = _embedded_retry_failure(root, name)
                response = root.get("response")
                error = response.get("error") if isinstance(response, dict) else root.get("error")
                message = error.get("message") if isinstance(error, dict) else None
                return "retry", kind or "upstream_error", summary or _sanitize_retry_summary(
                    message or "上游流返回失败事件"
                )
            # Respect the protocol's commit boundary so a later failure cannot
            # discard text/tool output from an earlier event in the same chunk.
            if decision(event + b"\n\n", end_of_stream=True)[0] == "commit":
                break
    return decision(buffered, end_of_stream=end_of_stream)


class SSECapacityFailureCapture:
    """Recognize model-capacity failures without buffering a complete SSE event."""

    def __init__(self) -> None:
        self._tail = b""
        self._line_has_content = False
        self._skip_lf = False
        self._failed_event = False
        self._capacity_code = False
        self._capacity_message = False
        self._failure: tuple[str, str] | None = None

    def feed(self, chunk: bytes) -> tuple[str, str] | None:
        if self._failure is not None or not chunk:
            return self._failure
        offset = 0
        while offset < len(chunk):
            if self._skip_lf:
                self._skip_lf = False
                if chunk[offset] == 0x0A:
                    offset += 1
                    continue
            carriage_return = chunk.find(b"\r", offset)
            line_feed = chunk.find(b"\n", offset)
            line_end = min(
                value
                for value in (carriage_return, line_feed, len(chunk))
                if value >= 0
            )
            segment = chunk[offset:line_end]
            self._scan_segment(segment)
            if segment:
                self._line_has_content = True
            if self._failed_event and (
                self._capacity_code or self._capacity_message
            ):
                summary = (
                    "模型容量已满：Selected model is at capacity. "
                    "Please try a different model."
                    if self._capacity_message
                    else _retry_kind_summary("model_capacity")
                )
                self._failure = (
                    "model_capacity",
                    _sanitize_retry_summary(summary),
                )
                return self._failure
            if line_end == len(chunk):
                break
            self._finish_line()
            self._skip_lf = chunk[line_end] == 0x0D
            offset = line_end + 1
        return self._failure

    def _finish_line(self) -> None:
        if not self._line_has_content:
            self._reset_event()
        self._line_has_content = False
        self._tail = b""

    def _scan_segment(self, segment: bytes) -> None:
        if not segment:
            return
        window = self._tail + segment
        if SSE_FAILURE_MARKER_RE.search(window):
            self._failed_event = True
        if SSE_MODEL_CAPACITY_CODE_RE.search(window):
            self._capacity_code = True
        if SSE_MODEL_CAPACITY_MESSAGE_RE.search(window):
            self._capacity_message = True
        self._tail = window[-SSE_RETRY_MARKER_TAIL_BYTES:]

    def _reset_event(self) -> None:
        self._tail = b""
        self._failed_event = False
        self._capacity_code = False
        self._capacity_message = False


def _raw_model_capacity_failure(event: bytes) -> tuple[str, str] | None:
    return SSECapacityFailureCapture().feed(event)


class SSEFailureCapture:
    """Capture one retryable failure after a streamed response is committed."""

    def __init__(self) -> None:
        self._line_buffer = bytearray()
        self._event_lines: list[bytes] = []
        self._event_size = 0
        self._discard_event = False
        self._failure: tuple[str, str] | None = None
        self._capacity_capture = SSECapacityFailureCapture()

    def feed(self, chunk: bytes) -> None:
        if self._failure is not None or not chunk:
            return
        raw_failure = self._capacity_capture.feed(chunk)
        if raw_failure is not None:
            self._failure = raw_failure
            return
        self._line_buffer.extend(chunk)
        while True:
            newline = self._line_buffer.find(b"\n")
            if newline < 0:
                break
            line = bytes(self._line_buffer[:newline]).removesuffix(b"\r")
            del self._line_buffer[: newline + 1]
            self._feed_line(line)
            if self._failure is not None:
                return
        if len(self._line_buffer) > SSE_RETRY_EVENT_PARSE_BYTES:
            self._line_buffer.clear()
            self._event_lines.clear()
            self._event_size = 0
            self._discard_event = True

    def finalize(self) -> tuple[str, str] | None:
        if self._failure is not None:
            return self._failure
        if self._line_buffer:
            self._feed_line(bytes(self._line_buffer).removesuffix(b"\r"))
            self._line_buffer.clear()
        if self._event_lines and not self._discard_event:
            self._inspect_event(b"\n".join(self._event_lines))
        self._reset_event()
        return self._failure

    def _feed_line(self, line: bytes) -> None:
        if not line:
            if self._event_lines and not self._discard_event:
                self._inspect_event(b"\n".join(self._event_lines))
            self._reset_event()
            return
        if self._discard_event:
            return
        self._event_size += len(line) + 1
        if self._event_size > SSE_RETRY_EVENT_PARSE_BYTES:
            self._event_lines.clear()
            self._discard_event = True
            return
        self._event_lines.append(line)

    def _inspect_event(self, event: bytes) -> None:
        event_name, payload = _sse_event_payload(event)
        if payload is None or payload == b"[DONE]":
            return
        root = _decode_json(payload)
        if not isinstance(root, dict):
            return
        kind, summary = _embedded_retry_failure(root, event_name)
        if kind is not None:
            self._failure = (kind, summary or _retry_kind_summary(kind))

    def _reset_event(self) -> None:
        self._event_lines.clear()
        self._event_size = 0
        self._discard_event = False


def _is_explicit_provider_quota_failure(
    error_codes: Iterable[str],
    combined: str,
) -> bool:
    normalized_codes = {
        re.sub(r"[^a-z0-9]+", "_", code.casefold()).strip("_")
        for code in error_codes
    }
    explicit_codes = {
        "sold_daily_limit",
        "daily_limit_exceeded",
        "daily_quota_exceeded",
        "quota_exceeded",
        "insufficient_quota",
        "insufficient_balance",
        "balance_not_enough",
        "account_daily_limit",
        "billing_hard_limit_reached",
        "usage_limit_reached",
    }
    if normalized_codes & explicit_codes:
        return True
    return re.search(
        r"(?i)(?:"
        r"\b(?:sold_daily_limit|daily_limit_exceeded|daily_quota_exceeded|quota_exceeded)\b|"
        r"\b(?:daily|monthly|account)[ _-]?(?:quota|limit)\b.{0,48}"
        r"\b(?:exhaust(?:ed)?|exceed(?:ed)?|reach(?:ed)?|sold|used up|depleted)\b|"
        r"\b(?:quota|balance)\b.{0,40}\b(?:exhaust(?:ed)?|exceed(?:ed)?|reach(?:ed)?|used up|depleted)\b|"
        r"\b(?:exhaust(?:ed)?|exceed(?:ed)?|reach(?:ed)?)\b.{0,32}\bquota\b|"
        r"\binsufficient[_ -]?(?:quota|balance)\b|"
        r"\bbalance[_ -]?(?:not[_ -]?enough|insufficient)\b|"
        r"(?:每日|每月|账户).{0,12}(?:额度|配额|余额).{0,16}(?:耗尽|已用完|不足|超限|达到上限)|"
        r"(?:余额不足|额度不足|配额不足|额度已用完|配额已耗尽)"
        r")",
        combined,
    ) is not None


def _embedded_retry_failure(
    root: dict[str, Any],
    event_name: str,
    *,
    classify_permanent: bool = False,
) -> tuple[str | None, str | None]:
    event_type = root.get("type") if isinstance(root.get("type"), str) else event_name
    response = root.get("response") if isinstance(root.get("response"), dict) else {}
    error_nodes = [root.get("error"), response.get("error")]
    failed = (
        event_type in {"error", "response.failed"}
        or any(node is not None for node in error_nodes)
        or root.get("status") == "failed"
        or response.get("status") == "failed"
    )
    if not failed:
        return None, None

    details: list[str] = []
    for node in (root, response, *error_nodes):
        if isinstance(node, dict):
            for key in ("message", "detail", "code", "type", "status_code"):
                value = node.get(key)
                if isinstance(value, (str, int, float)):
                    details.append(str(value))
        elif isinstance(node, (str, int, float)):
            details.append(str(node))
    error_codes = {
        str(node.get(key)).strip().casefold()
        for node in (root, response, *error_nodes)
        if isinstance(node, dict)
        for key in ("code", "type")
        if isinstance(node.get(key), (str, int, float))
    }
    combined = " ".join(details)
    message = next(
        (
            str(node.get(key))
            for node in (*error_nodes, root, response)
            if isinstance(node, dict)
            for key in ("message", "detail")
            if isinstance(node.get(key), (str, int, float)) and str(node.get(key)).strip()
        ),
        "上游临时错误",
    )

    if _is_explicit_provider_quota_failure(error_codes, combined):
        return "provider_quota_exhausted", _sanitize_retry_summary(
            f"供应商额度已耗尽：{message}"
        )

    permanent_codes = {
        "authentication_error",
        "billing_error",
        "content_policy_violation",
        "context_length_exceeded",
        "context_window_exceeded",
        "insufficient_quota",
        "invalid_argument",
        "invalid_parameter",
        "invalid_request_error",
        "malformed_request",
        "model_not_found",
        "not_found_error",
        "permission_denied",
        "request_too_large",
        "unsupported_parameter",
        "unsupported_value",
        "validation_error",
    }
    permanent_message = re.search(
        r"(?i)(?:"
        r"\b(?:invalid|unsupported|malformed)\s+"
        r"(?:request|parameter|argument|payload|field|value|json)\b|"
        r"\bcontext(?: length| window)?\b.{0,80}"
        r"(?:exceed(?:ed|s)?|too long|maximum)|"
        r"\bmaximum context length\b|"
        r"\bmodel\b.{0,80}(?:not found|does not exist|unsupported)|"
        r"(?:请求参数|请求格式|参数).{0,20}(?:错误|无效|非法|不支持)|"
        r"上下文.{0,30}(?:过长|超长|超限|超过.{0,12}(?:限制|最大))|"
        r"模型.{0,30}(?:不存在|未找到|不支持)|"
        r"不支持.{0,12}(?:参数|字段|取值)|"
        r"(?:请求体|json).{0,12}(?:格式错误|无效|非法)"
        r")",
        combined,
    )
    if (error_codes & permanent_codes) or permanent_message is not None:
        if classify_permanent:
            return "permanent_request_error", _sanitize_retry_summary(message)
        return None, None

    if re.search(r"(?i)(?:\b429\b|too many requests|rate[_ -]?limit)", combined):
        rate_message = message if message != "上游临时错误" else "请求频率受限"
        return "rate_limited", _sanitize_retry_summary(f"HTTP 429：{rate_message}")

    capacity_codes = {
        "model_busy",
        "model_at_capacity",
        "model_capacity",
        "model_capacity_error",
        "model_overloaded",
    }
    capacity_message = re.search(
        r"(?i)(?:"
        r"\b(?:selected|requested|this) model is (?:currently )?at capacity\b|"
        r"\bmodel\b.{0,120}\b(?:at capacity|busy|overloaded)\b|"
        r"模型.{0,120}(?:负载.{0,20}(?:达到|已达|已经达到)?上限|"
        r"容量.{0,20}(?:已满|达到上限)|繁忙|过载)"
        r")",
        combined,
    )
    if (error_codes & capacity_codes) or capacity_message is not None:
        return "model_capacity", _sanitize_retry_summary(
            f"模型容量已满：{message}"
        )

    transient_codes = {
        "internal_server_error",
        "no_available_channel",
        "no_channel_available",
        "server_error",
        "upstream_error",
    }
    transient_message = re.search(
        r"(?i)(?:\b(?:500|502|503|504)\b|bad gateway|gateway timeout|"
        r"service unavailable|temporar(?:y|ily) unavailable|"
        r"upstream (?:request )?(?:failed|unavailable)|"
        r"no available channels?|no channels? available|"
        r"\bexperiencing high demand\b|"
        r"\bhigh demand\b.{0,120}\btemporary errors?\b|"
        r"(?:无|没有).{0,12}可用渠道|渠道.{0,12}(?:不足|不可用|繁忙)|"
        r"上游.{0,12}(?:暂时)?(?:不可用|失败|繁忙)|"
        r"please try again later|请稍后重试)",
        combined,
    )
    if (error_codes & transient_codes) or transient_message is not None:
        return "upstream_error", _sanitize_retry_summary(
            f"上游请求失败：{message}"
        )
    return None, None


def _retry_kind_summary(kind: str) -> str:
    if kind.startswith("http_"):
        return f"HTTP {kind.removeprefix('http_')} 上游临时错误"
    return {
        "rate_limited": "HTTP 429 请求频率受限",
        "model_capacity": "模型容量已满",
        "connection": "连接上游失败",
        "connection_timeout": "等待上游响应超时",
        "stream_start": "响应开始前连接中断",
        "stream_idle_timeout": "上游响应长时间没有新数据",
        "stream_interrupted": "输出后响应流中断",
        "upstream_error": "上游请求失败",
        "malformed_response": "HTTP 200 上游响应为空或格式错误",
    }.get(kind, "上游临时错误")


def _unexpected_request_summary(
    stage: str,
    exc: BaseException,
    *,
    status_code: int | None = None,
) -> str:
    """Keep abort diagnostics useful without persisting arbitrary exception text."""
    exception_type = type(exc).__name__[:80] or "UnknownException"
    context = stage or "处理请求"
    if status_code is not None:
        context = f"{context}（HTTP {status_code}）"
    return _sanitize_retry_summary(f"{context}发生异常（{exception_type}）")


def _exception_retry_summary(kind: str, exc: httpx.HTTPError) -> str:
    detail = _sanitize_retry_summary(str(exc))
    label = _retry_kind_summary(kind)
    return f"{label}：{detail}" if detail and detail != label else label


async def _response_retry_summary(
    response: httpx.Response,
    *,
    on_bytes: Callable[[int], None] | None = None,
) -> str:
    _, summary = await _response_retry_details(response, on_bytes=on_bytes)
    return summary


def _explicit_denial(status: int, root: Any, excerpt: str) -> str | None:
    """Only classify explicit refusals, not generic 403s or temporary pool quotas."""
    if status not in (401, 402, 403, 404):
        return None
    error = root.get("error", root) if isinstance(root, dict) else None
    code = str(error.get("code") or "").lower() if isinstance(error, dict) else ""
    reason = {
        (401, "invalid_api_key"): "API Key 无效",
        (402, "insufficient_balance"): "账户余额不足",
        (403, "model_access_denied"): "无模型访问权限",
        (403, "unsupported_client"): "客户端不符合供应商要求",
    }.get((status, code))
    detail = _extract_structured_retry_error_detail(excerpt)
    if root is None and not excerpt.lstrip().startswith(("{", "[", "<")):
        detail = _sanitize_retry_summary(excerpt)
    if status == 404 and (code in {"model_not_found", "unsupported_model"} or re.search(
        r"\bmodel\s+.{1,240}?\s+is not supported by any configured account in this group\b", detail, re.I
    )):
        return "模型不可用，检查供应商模型映射" + (f"：{detail}" if detail else "")
    if status == 403 and code == "unsupported_client" and detail:
        return f"{reason}：{detail}"
    if reason or (status == 403 and re.search(r"仅支持(?:最新)?官方交互式编程客户端", detail)):
        return detail or reason
    return None


def _denial_from_excerpt(status: int, excerpt: str) -> str | None:
    try:
        root = json.loads(excerpt)
    except ValueError:
        root = None
    return _explicit_denial(status, root, excerpt)


async def _response_retry_details(
    response: httpx.Response,
    *,
    on_bytes: Callable[[int], None] | None = None,
) -> tuple[str | None, str]:
    label = f"HTTP {response.status_code}"
    reason = _sanitize_retry_summary(response.reason_phrase)
    try:
        body_prefix = await asyncio.wait_for(
            _retry_response_excerpt_bytes(response, on_bytes=on_bytes),
            timeout=RETRY_ERROR_READ_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        body_prefix = b""
    excerpt = (
        _decode_error_body_bytes(body_prefix, _response_declared_encoding(response))
        if body_prefix else ""
    )
    try:
        root = json.loads(excerpt) if excerpt else None
    except (TypeError, ValueError):
        root = None
    denial = _explicit_denial(response.status_code, root, excerpt)
    if denial:
        return "upstream_denied", _sanitize_retry_summary(f"{label}：{denial}")
    if isinstance(root, dict):
        failure_root = root
        if not any(key in root for key in ("error", "status", "response")):
            failure_root = {"error": root}
        quota_kind, _ = _embedded_retry_failure(failure_root, "")
        if quota_kind == "provider_quota_exhausted":
            detail = _extract_structured_retry_error_detail(excerpt)
            return quota_kind, _sanitize_retry_summary(
                f"{label}：{detail or '供应商额度已耗尽'}"
            )
    elif _is_explicit_provider_quota_failure((), excerpt):
        detail = _extract_structured_retry_error_detail(excerpt)
        return "provider_quota_exhausted", _sanitize_retry_summary(
            f"{label}：{detail or '供应商额度已耗尽'}"
        )
    detail = _extract_retry_error_message(excerpt)
    if detail:
        return None, _sanitize_retry_summary(f"{label}：{detail}")
    if reason:
        return None, _sanitize_retry_summary(f"{label} {reason}")
    return None, label


async def _retry_response_excerpt_bytes(
    response: httpx.Response,
    *,
    on_bytes: Callable[[int], None] | None = None,
) -> bytes:
    content = bytearray()
    try:
        if response.is_stream_consumed:
            if on_bytes is not None and response.content:
                on_bytes(len(response.content))
            content.extend(response.content[:RETRY_ERROR_BODY_BYTES])
        else:
            async for chunk in response.aiter_bytes():
                if on_bytes is not None and chunk:
                    on_bytes(len(chunk))
                remaining = RETRY_ERROR_BODY_BYTES - len(content)
                if remaining <= 0:
                    break
                content.extend(chunk[:remaining])
                if len(content) >= RETRY_ERROR_BODY_BYTES:
                    break
    except httpx.HTTPError:
        return b""
    return bytes(content)


async def _retry_response_excerpt(response: httpx.Response) -> str:
    content = await _retry_response_excerpt_bytes(response)
    if not content:
        return ""
    return _decode_error_body_bytes(content, _response_declared_encoding(response))


def _extract_retry_error_message(raw_body: str) -> str:
    raw = raw_body.strip()
    if not raw:
        return ""
    return _extract_structured_retry_error_detail(raw) or _sanitize_retry_summary(raw)


def _extract_structured_retry_error_detail(raw_body: str) -> str:
    """Return only a known message field from a JSON error object, if present."""
    raw = raw_body.strip()
    if not raw:
        return ""
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        payload = None

    payloads: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        payloads.append(payload)
    else:
        decoder = json.JSONDecoder()
        for index, character in enumerate(raw):
            if character != "{":
                continue
            try:
                embedded, _ = decoder.raw_decode(raw, index)
            except (TypeError, ValueError):
                continue
            if isinstance(embedded, dict):
                payloads.append(embedded)

    preferred_candidates: list[Any] = []
    fallback_candidates: list[Any] = []
    for item in payloads:
        error = item.get("error")
        if isinstance(error, dict):
            preferred_candidates.extend((error.get("message"), error.get("detail")))
        else:
            preferred_candidates.append(error)
        fallback_candidates.extend((item.get("message"), item.get("detail")))
    for candidate in (*preferred_candidates, *fallback_candidates):
        if isinstance(candidate, (str, int, float)) and str(candidate).strip():
            return _sanitize_retry_summary(str(candidate))
    return ""


def _sanitize_retry_summary(value: str) -> str:
    text = re.sub(r"<[^>]{1,120}>", " ", str(value))
    text = SECRET_QUERY_RE.sub(r"\1[已隐藏]", text)
    text = SENSITIVE_ASSIGNMENT_RE.sub(
        lambda match: f"{match.group(1)}{match.group(2)}[已隐藏]",
        text,
    )
    text = BEARER_TOKEN_RE.sub("Bearer [已隐藏]", text)
    text = OPENAI_STYLE_KEY_RE.sub("[已隐藏]", text)
    text = " ".join(text.split())
    if len(text) > RETRY_ERROR_MESSAGE_CHARS:
        return text[: RETRY_ERROR_MESSAGE_CHARS - 1].rstrip() + "…"
    return text


async def _empty_async_iterator() -> AsyncIterator[bytes]:
    if False:
        yield b""


def _retry_after_seconds(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            parsed = email.utils.parsedate_to_datetime(value)
            return max(0.0, parsed.timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            return None


def _upstream_url(provider: ProxyProvider, upstream_path: str) -> str:
    return f"{provider.base_url}/{upstream_path.lstrip('/')}"


def _would_proxy_to_itself(provider: ProxyProvider, request: Request) -> bool:
    upstream = urlsplit(provider.base_url)
    incoming_host = request.url.hostname
    incoming_port = request.url.port or (443 if request.url.scheme == "https" else 80)
    upstream_port = upstream.port or (443 if upstream.scheme == "https" else 80)
    loopback_names = {"127.0.0.1", "::1", "localhost"}
    return (
        upstream.hostname in loopback_names
        and incoming_host in loopback_names
        and upstream_port == incoming_port
    )


async def _read_request_body(
    request: Request,
    limit: int = MAX_REQUEST_BODY_BYTES,
    *,
    on_chunk: Callable[[bytes, int], Awaitable[None]] | None = None,
) -> bytes:
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            raise TypeError(
                "请求体流返回了非字节分块，实际类型为 "
                f"{type(chunk).__name__}"
            )
        chunk = bytes(chunk)
        total += len(chunk)
        if on_chunk is not None:
            await on_chunk(chunk, total)
        if total > limit:
            raise RequestBodyTooLargeError()
        chunks.append(chunk)
    return b"".join(chunks)


def _request_diagnostic_exception_message(exc: BaseException) -> str:
    # Arbitrary exception text can contain request bytes or credentials. Keep
    # the type and phase in structured fields and omit the raw message.
    return (
        f"请求处理发生 {type(exc).__name__}。原始异常文本未写入诊断日志，"
        "以避免其中包含请求内容或凭据。"
    )[:300]


def _declared_content_length(request: Request) -> int | None:
    value = request.headers.get("content-length")
    if value is None or not value.isascii() or not value.isdecimal():
        return None
    try:
        parsed = int(value)
    except (ValueError, OverflowError):
        return None
    return parsed if parsed >= 0 else None


def _write_request_exception_diagnostic(
    diagnostic_log: DiagnosticLog,
    request: Request,
    lifecycle: ForwardRequestLifecycle,
    exc: BaseException,
) -> None:
    snapshot = lifecycle.snapshot
    source_context = getattr(request.state, "client_source", {})
    source_id = source_context.get("source_id") if isinstance(source_context, Mapping) else None
    stack = [
        {
            "file": frame.filename[:500],
            "line": frame.lineno,
            "function": frame.name[:200],
        }
        for frame in traceback.extract_tb(exc.__traceback__)[-20:]
    ]
    diagnostic_log.write_event(
        "request_processing_exception",
        request_id=None if snapshot is None else snapshot.request_id,
        stage=str(lifecycle.failure_stage)[:100],
        method=str(request.method)[:20],
        path=str(request.url.path)[:500],
        source_id=None if source_id is None else str(source_id)[:120],
        provider_id=(
            None if snapshot is None else str(snapshot.provider.provider_id)[:120]
        ),
        declared_content_length=_declared_content_length(request),
        request_body_received_bytes=max(0, int(lifecycle.request_body_received_bytes)),
        exception_type=type(exc).__name__[:120],
        exception_message=_request_diagnostic_exception_message(exc),
        traceback=stack,
    )


def _upstream_request_headers(
    incoming: Mapping[str, str],
    provider: ProxyProvider,
) -> dict[str, str]:
    headers = {
        key: value
        for key, value in incoming.items()
        if key.casefold() not in REQUEST_HEADERS_TO_REPLACE
    }
    if provider.api_key:
        headers["Authorization"] = f"Bearer {provider.api_key}"
    for key, value in provider.configured_headers.items():
        for existing in tuple(headers):
            if existing.casefold() == key.casefold():
                headers.pop(existing)
        headers[key] = value
    return headers


class LocalProxyServer:
    def __init__(
        self,
        router: ProviderRouter | None = None,
        *,
        host: str = DEFAULT_HOST,
        allow_lan_access: bool = False,
        port: int = DEFAULT_PORT,
        reload_providers: Callable[[], tuple[ProxyProvider, ...]] | None = None,
        on_provider_selected: Callable[[str], None] | None = None,
        hidden_provider_ids: Iterable[str] = (),
        provider_order: Iterable[str] = (),
        on_hidden_provider_ids_changed: Callable[[tuple[str, ...]], None] | None = None,
        on_provider_order_changed: Callable[[tuple[str, ...]], None] | None = None,
        config_fragment: Callable[[], str] | None = None,
        retry_policy_store: RetryPolicyStore | None = None,
        on_retry_policy_changed: Callable[[RetryPolicy], None] | None = None,
        on_shutdown_requested: Callable[[], None] | None = None,
        usage_store: UsageStore | None = None,
        recovery_history_store: RecoveryHistoryStore | None = None,
        health_status_url: str | None = None,
        health_status_url_store: HealthStatusUrlStore | None = None,
        runtime_settings_snapshot: Callable[[], dict[str, Any]] | None = None,
        on_runtime_settings_changed: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        validate_runtime_database: Callable[[str], dict[str, Any]] | None = None,
        ui_config: Callable[[], Mapping[str, Any]] | None = None,
        application: FastAPI | None = None,
        app_factory: Callable[..., FastAPI] = create_proxy_app,
    ) -> None:
        if host not in {"127.0.0.1", "::1", "localhost"} and not (host == "0.0.0.0" and allow_lan_access is True):
            raise ValueError("非回环地址监听必须显式开启局域网访问")
        self.host = host
        self.port = port
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        def request_shutdown() -> None:
            self.request_stop()
            if on_shutdown_requested is not None:
                on_shutdown_requested()

        if application is None and router is None:
            raise ValueError("必须提供供应商路由器或完整应用")
        self.app = application if application is not None else app_factory(
            router,
            reload_providers=reload_providers,
            on_provider_selected=on_provider_selected,
            hidden_provider_ids=hidden_provider_ids,
            provider_order=provider_order,
            on_hidden_provider_ids_changed=on_hidden_provider_ids_changed,
            on_provider_order_changed=on_provider_order_changed,
            on_shutdown_requested=request_shutdown,
            config_fragment=config_fragment,
            retry_policy_store=retry_policy_store,
            on_retry_policy_changed=on_retry_policy_changed,
            usage_store=usage_store,
            recovery_history_store=recovery_history_store,
            health_status_url=health_status_url,
            health_status_url_store=health_status_url_store,
            runtime_settings_snapshot=runtime_settings_snapshot,
            on_runtime_settings_changed=on_runtime_settings_changed,
            validate_runtime_database=validate_runtime_database,
            ui_config=ui_config,
            allow_lan_access=allow_lan_access,
        )

        from local_proxy.shutdown import RestartShutdown
        self._shutdown = RestartShutdown(self.app)
        if hasattr(self.app, "state"):
            self.app.state.proxy_shutdown = self._shutdown

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and self._server)

    def start(self, timeout: float = 5.0) -> None:
        if self.running:
            return
        config = uvicorn.Config(
            self._shutdown,
            host=self.host,
            port=self.port,
            log_level="warning",
            access_log=False,
            proxy_headers=False,
        )
        from local_proxy.shutdown import ManagedUvicornServer
        self._server = ManagedUvicornServer(config, self._shutdown)
        self._thread = threading.Thread(
            target=self._server.run,
            name="codex-provider-hub",
            daemon=True,
        )
        self._thread.start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._server.started:
                return
            if not self._thread.is_alive():
                break
            time.sleep(0.03)
        self.stop()
        raise RuntimeError(f"无法在 {self.host}:{self.port} 启动本地中转")

    def stop(self, timeout: float = 5.0) -> bool:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
            if self._thread.is_alive():
                return False
        self._server = None
        self._thread = None
        return True

    def request_stop(self, *, fast: bool = False) -> None:
        if fast:
            self._shutdown.begin()
        if self._server is not None:
            if fast:
                self._server.config.timeout_graceful_shutdown = 0.1
            self._server.should_exit = True
