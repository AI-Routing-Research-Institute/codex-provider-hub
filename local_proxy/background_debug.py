"""Bounded, single-writer debug logging outside the response forwarding path."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections import deque

from local_proxy import debug_storage
from local_proxy.request_debug import RequestDebugStore


class BackgroundRequestDebugStore:
    background = True

    def __init__(self, path, *, max_queue_bytes=64 * 1024 * 1024, max_queue_events=4096, **kwargs):
        self._store = RequestDebugStore(path, initialize=False, **kwargs)
        # Only the writer and control threads take this lock. Producers never
        # wait for filesystem checks, a slow transaction or a user clear.
        self._io_lock = threading.RLock()
        for field in ("path", "run_id", "page_limit", "max_body_bytes"):
            setattr(self, field, getattr(self._store, field))
        self._condition = threading.Condition()
        self._queue = deque()
        self._bytes = 0
        self._events = 0
        self._max_bytes = max_queue_bytes
        self._max_events = max_queue_events
        self._notices: dict[str, str] = {}
        self._thread = None
        self._closed = False
        self._writing = False
        self._dropped = 0
        self._write_failures = 0
        self._last_error = None
        self._generation = 0
        self._pending_starts = set()
        self._paused_at = None
        self._pause_reason = None
        self._skipped = 0
        self._interrupted = 0
        self._retry_space_at = 0.0
        self._needs_interruption = False
        self._cleared = None

    def _discard_pending(self):
        """Invalidate the old captures while holding the producer lock."""
        self._generation += 1
        self._pending_starts.clear()
        self._events -= len(self._queue)
        self._bytes -= sum(size for _, _, size in self._queue)
        self._queue.clear()
        self._notices.clear()
        self._condition.notify_all()

    def _pause(self, reason):
        with self._condition:
            if self._paused_at is None:
                self._paused_at = round(time.time() * 1000)
                # Includes starts in a transaction that failed to commit.
                self._skipped = len(self._pending_starts)
                self._interrupted = 0
                self._discard_pending()
                self._needs_interruption = True
                if not self._closed and self._thread is None:
                    self._start_writer()
            self._pause_reason = reason

    def _mark_interrupted(self):
        if not self._needs_interruption:
            return
        try:
            count = self._store.interrupt_captures("完整日志因磁盘空间保护暂停，记录不完整")
        except (OSError, sqlite3.Error):
            # A genuinely full disk may not even accept the status change.
            # Retry once there is room, before accepting new logs.
            return
        with self._condition:
            self._interrupted += count
            self._needs_interruption = False

    def _check_space(self):
        free = debug_storage.free_space(self.path)
        if free is None:
            self._pause("unavailable")
        elif free < debug_storage.PAUSE_BELOW:
            self._pause("low_space")
        if (self._paused_at is not None and free is not None and free >= debug_storage.GIB
                and time.monotonic() >= self._retry_space_at):
            self._mark_interrupted()
            with self._condition:
                if self._needs_interruption:
                    self._pause_reason = "write_error"
                elif free >= debug_storage.RESUME_AT:
                    self._paused_at = self._pause_reason = None
                else:
                    self._pause_reason = "low_space"
        return free

    def storage_status(self):
        with self._io_lock:
            free = self._check_space()
            summary = debug_storage.storage_summary(self.path, free)
            # Clearing leaves a small, valid SQLite schema on disk. Check it
            # once after restart. Never open a large log just to show its size.
            if self._cleared is None and summary["size_bytes"]:
                self._cleared = (4096 <= summary["size_bytes"] <= 256 * 1024
                                 and self._store.is_empty_schema())
            if self._cleared:
                summary["last_write_at"] = None
            return {**self.status(), **summary, "max_body_bytes": self.max_body_bytes, "max_queue_bytes": self._max_bytes,
                    "can_clear": bool(summary["size_bytes"]) and not self._cleared}

    def clear(self):
        with self._io_lock:
            before = debug_storage.file_status(self.path)["size_bytes"]
            self._store.clear()
            with self._condition:
                # Invalidate queued events AND any late retries of an old
                # capture. Failed clears never advance this generation.
                self._discard_pending()
                self._last_error = None
                self._cleared = True
                self._needs_interruption = False
                self._retry_space_at = 0.0
                if self._paused_at is None:
                    self._skipped = self._interrupted = 0
            result = self.storage_status()
            result["released_bytes"] = max(0, before - result["size_bytes"])
            return result

    def _start_writer(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="proxy-debug-writer", daemon=True)
            self._thread.start()
        self._condition.notify_all()

    def _submit(self, session, operation, size=0):
        with self._condition:
            if session.generation != self._generation:
                return False
            if self._closed or self._bytes + size > self._max_bytes or self._events >= self._max_events:
                self._dropped += 1
                self._last_error = "完整日志队列已满或关闭，部分调试记录不完整"
                # Bound error metadata independently of payload pressure.
                if not self._closed:
                    if len(self._notices) < self._max_events:
                        self._notices[session.key] = self._last_error
                    self._start_writer()
                logging.getLogger(__name__).warning(self._last_error)
                return False
            self._queue.append((session, operation, size))
            self._bytes += size
            self._events += 1
            self._start_writer()
            return True

    def _run(self):
        while True:
            with self._condition:
                while not self._queue and not self._notices and not self._closed:
                    # Re-probe the correct volume even if the settings page is
                    # closed and paused producers are no longer enqueuing data.
                    if self._paused_at is not None:
                        if not self._condition.wait(timeout=debug_storage.SPACE_CHECK_SECONDS):
                            break
                    else:
                        self._condition.wait()
                if not self._queue and not self._notices and self._closed:
                    return
                # Coalesce metadata and body blocks into one transaction.
                if self._queue and not self._closed and self._bytes < 1024 * 1024:
                    self._condition.wait(timeout=0.1)
                batch = []
                batch_bytes = 0
                while self._queue and len(batch) < 128 and batch_bytes < 4 * 1024 * 1024:
                    batch.append(self._queue.popleft())
                    batch_bytes += batch[-1][2]
                notices = self._notices
                self._notices = {}
                generation = self._generation
                self._writing = True
            try:
                with self._io_lock:
                    self._process_batch(batch, notices, generation)
            except Exception:
                logging.getLogger(__name__).exception("无法检查完整日志存储状态")
                with self._condition:
                    self._last_error = "无法检查完整日志存储状态"
                    self._write_failures += 1
                    for session, _, _ in batch:
                        session._failed = session._write_failed = True
            finally:
                with self._condition:
                    self._pending_starts.difference_update(s for s, _, _ in batch)
                    self._bytes -= batch_bytes
                    self._events -= len(batch)
                    self._writing = False
                    self._condition.notify_all()

                batch.clear()

    def _process_batch(self, batch, notices, generation):
        self._check_space()
        if self._paused_at is not None or generation != self._generation:
            return
        active = [(s, op) for s, op, _ in batch
                  if not s._write_failed and s.generation == self._generation]
        if not active and not notices:
            return
        try:
            with self._store.write_batch():
                for session, operation in active:
                    operation()
                self._write_notices(notices)
            self._cleared = False
            with self._condition:
                self._pending_starts.difference_update(s for s, _ in active)
                if not notices and not self._notices:
                    self._last_error = None
        except Exception as error:
            full = debug_storage.disk_full(error)
            with self._condition:
                self._write_failures += 1
                for session, _ in active:
                    # A rollback invalidates row IDs and buffered state.
                    session._failed = session._write_failed = True
                    notices[session.key] = "完整请求日志后台写入失败，部分记录不完整"
            if full:
                self._retry_space_at = time.monotonic() + debug_storage.SPACE_CHECK_SECONDS
                self._pause("disk_full")
                return
            logging.getLogger(__name__).exception("完整请求日志后台写入失败")
            with self._condition:
                self._last_error = "完整请求日志后台写入失败，部分记录不完整"
            try:
                with self._store.write_batch():
                    self._write_notices(notices)
            except Exception:
                logging.getLogger(__name__).exception("无法保存完整日志不完整标记")

    def _write_notices(self, notices):
        for key, error in notices.items():
            self._store.update_request(key, capture_error=error, state="incomplete",
                                       phase="logging_incomplete", finished_at=time.time())

    def status(self):
        with self._condition:
            return {"pending_events": self._events, "pending_bytes": self._bytes,
                    "dropped_events": self._dropped, "write_failures": self._write_failures,
                    "last_error": self._last_error, "paused": self._paused_at is not None,
                    "pause_reason": self._pause_reason, "paused_at": self._paused_at,
                    "skipped_requests": self._skipped, "interrupted_requests": self._interrupted}

    def drain(self, timeout=30):
        deadline = time.monotonic() + timeout
        with self._condition:
            while self._events or self._notices or self._writing:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("等待完整请求日志后台写入超时")
                self._condition.wait(remaining)

    def close(self, timeout=30):
        with self._condition:
            self._closed = True
            self._condition.notify_all()
            thread = self._thread
        if thread is not None:
            thread.join(timeout=max(0.0, float(timeout)))
            if thread.is_alive():
                raise TimeoutError("完整请求日志后台关闭超时，仍有记录等待写入")

    def start_request(self, **kwargs):
        with self._condition:
            if self._paused_at is not None:
                self._skipped += 1
                return None
            session = BackgroundDebugSession(self, RequestDebugStore._key(kwargs["run_id"], kwargs["request_id"]))
            kwargs = dict(kwargs, headers=dict(kwargs.get("headers") or {}))
            session._enqueue(lambda: setattr(session, "_target", self._store.start_request(**kwargs)))
            if not session._failed:
                self._pending_starts.add(session)
            return session

    def list(self, **kwargs):
        return self.page(**kwargs)["items"]

    def page(self, **kwargs):
        with self._io_lock:
            if not self.path.is_file():
                return {"items": [], "next_offset": None}
            return self._store.page(**kwargs)

    def get(self, debug_id, **kwargs):
        with self._io_lock:
            if not self.path.is_file():
                return None
            return self._store.get(debug_id, **kwargs)

    def session_context_at(self, *args):
        return self._store.session_context_at(*args)


class BackgroundDebugSession:
    background = True

    def __init__(self, store, key):
        self.store = store
        self.generation = store._generation
        self.key = key
        self._target = None
        self._failed = False
        self._write_failed = False

    def _enqueue(self, operation, size=0):
        if not self._failed:
            if not self.store._submit(self, operation, size):
                self._failed = True

    def update(self, **fields):
        self._enqueue(lambda: self._target.update(**fields))

    def body(self, data, *, truncated=False):
        data = bytes(data[:self.store.max_body_bytes + 1])
        self._enqueue(lambda: self._target.body(data, truncated=truncated), len(data))

    def body_capture_state(self, state):
        self._enqueue(lambda: self._target.body_capture_state(state))

    def attempt(self, **kwargs):
        attempt = BackgroundDebugAttempt(self)
        kwargs = dict(kwargs, headers=dict(kwargs.get("headers") or {}),
                      body=bytes(kwargs["body"][:self.store.max_body_bytes + 1]), started_at=time.time())
        self._enqueue(lambda: setattr(attempt, "_target", self._target.attempt(**kwargs)), len(kwargs["body"]))
        return attempt

    def finish(self, **fields):
        self.update(**fields)


class BackgroundDebugAttempt:
    background = True

    def __init__(self, session):
        self.session = session
        self._target = None
        self._pending = {"response": bytearray(), "forwarded": bytearray()}
        self._captured = {"response": 0, "forwarded": 0}
        self._finished = False
        self._last_flush_at = time.monotonic()

    def _capture(self, direction, data):
        if self._finished or self.session._failed or self.session.generation != self.session.store._generation:
            return
        # One extra byte preserves the existing per-body truncation signal.
        remaining = max(0, self.session.store.max_body_bytes + 1 - self._captured[direction])
        piece = data[:remaining]
        self._pending[direction].extend(piece)
        self._captured[direction] += len(piece)

    def response(self, data):
        self._capture("response", data)

    def forwarded(self, data):
        self._capture("forwarded", data)

    def should_flush(self):
        return any(self._pending.values()) and (max(map(len, self._pending.values())) >= 64 * 1024
                                                or time.monotonic() - self._last_flush_at >= 0.25)

    def flush(self):
        for direction, buffer in self._pending.items():
            if not buffer:
                continue
            data = bytes(buffer)
            buffer.clear()
            self.session._enqueue(lambda direction=direction, data=data: getattr(self._target, direction)(data), len(data))
        # The writer batches flushes; enqueued chunks must actually reach the store.
        if self._target is not None or not self.session._failed:
            self.session._enqueue(lambda: self._target.flush())
        self._last_flush_at = time.monotonic()

    def set_response(self, **fields):
        fields = dict(fields, headers=dict(fields.get("headers") or {}))
        self.session._enqueue(lambda: self._target.set_response(**fields))

    def finish(self, **fields):
        if self._finished:
            return
        self.flush()
        self._finished = True
        fields = dict(fields, finished_at=time.time())
        self.session._enqueue(lambda: self._target.finish(**fields))
