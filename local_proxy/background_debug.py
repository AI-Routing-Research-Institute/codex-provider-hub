"""Bounded, single-writer debug logging outside the response forwarding path."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any

from local_proxy.request_debug import RequestDebugStore


class BackgroundRequestDebugStore:
    background = True

    def __init__(self, path, *, max_queue_bytes=64 * 1024 * 1024, max_queue_events=4096, **kwargs):
        self._store = RequestDebugStore(path, initialize=False, **kwargs)
        self._initialized = False
        self._initialization_lock = threading.Lock()
        for field in ("path", "run_id", "retention", "max_body_bytes", "max_total_bytes"):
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

    def _ensure_initialized(self):
        with self._initialization_lock:
            if not self._initialized:
                self._store._initialize()
                self._initialized = True

    def _start_writer(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="proxy-debug-writer", daemon=True)
            self._thread.start()
        self._condition.notify_all()

    def _submit(self, session, operation, size=0):
        with self._condition:
            if self._closed or self._bytes + size > self._max_bytes or self._events >= self._max_events:
                self._dropped += 1
                self._last_error = "完整日志队列已满或关闭，部分调试记录不完整"
                # Bound error metadata independently of payload pressure.
                if not self._closed:
                    if len(self._notices) < self.retention:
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
                    self._condition.wait()
                if not self._queue and not self._notices and self._closed:
                    return
                # Coalesce metadata and body blocks into one transaction.
                if not self._closed and self._bytes < 1024 * 1024:
                    self._condition.wait(timeout=0.1)
                batch = []
                batch_bytes = 0
                while self._queue and len(batch) < 128 and batch_bytes < 4 * 1024 * 1024:
                    item = self._queue.popleft()
                    batch.append(item)
                    batch_bytes += item[2]
                notices = self._notices
                self._notices = {}
                self._writing = True
            try:
                self._ensure_initialized()
                with self._store.write_batch():
                    for session, operation, _ in batch:
                        if not session._write_failed:
                            operation()
                    self._write_notices(notices)
            except Exception:
                logging.getLogger(__name__).exception("完整请求日志后台写入失败")
                with self._condition:
                    self._write_failures += 1
                    self._last_error = "完整请求日志后台写入失败，部分记录不完整"
                    for session, _, _ in batch:
                        # A rollback invalidates target row IDs and buffered
                        # state. Never let later operations use those targets.
                        session._failed = session._write_failed = True
                        notices[session.key] = self._last_error
                try:
                    with self._store.write_batch():
                        self._write_notices(notices)
                except Exception:
                    # The global status still reports the failure if the
                    # database also cannot persist the per-request warning.
                    logging.getLogger(__name__).exception("无法保存完整日志不完整标记")
            finally:
                with self._condition:
                    self._bytes -= batch_bytes
                    self._events -= len(batch)
                    self._writing = False
                    self._condition.notify_all()

    def _write_notices(self, notices):
        for key, error in notices.items():
            self._store.update_request(key, capture_error=error, state="incomplete",
                                       phase="logging_incomplete", finished_at=time.time())

    def status(self):
        with self._condition:
            return {"pending_events": self._events, "pending_bytes": self._bytes,
                    "dropped_events": self._dropped, "write_failures": self._write_failures,
                    "last_error": self._last_error}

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
        session = BackgroundDebugSession(self, RequestDebugStore._key(kwargs["run_id"], kwargs["request_id"]))
        kwargs = dict(kwargs, headers=dict(kwargs.get("headers") or {}))
        session._enqueue(lambda: setattr(session, "_target", self._store.start_request(**kwargs)))
        return session

    def list(self, **kwargs):
        if not self.path.is_file() and not self._initialized:
            return []
        self._ensure_initialized()
        return self._store.list(**kwargs)

    def get(self, debug_id):
        if not self.path.is_file() and not self._initialized:
            return None
        self._ensure_initialized()
        return self._store.get(debug_id)

    def session_context_at(self, *args):
        if not self.path.is_file():
            return {}
        return self._store.session_context_at(*args)


class BackgroundDebugSession:
    background = True

    def __init__(self, store, key):
        self.store = store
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
        if self._finished or self.session._failed:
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
