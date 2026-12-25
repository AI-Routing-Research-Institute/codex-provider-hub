"""Optional, fail-open masking of readable request content.

Original previews are opt-in, bounded and held in process memory only. Reports
contain rule names, counts, lengths and placeholders, never matched values.
"""
from __future__ import annotations

import asyncio
import json
import re
import secrets
import sqlite3
import sys
import threading
import time
import uuid
from collections import Counter, OrderedDict
from contextlib import closing, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


MAX_BODY = 16 * 1024 * 1024
MAX_EVENT = 1024 * 1024
MAX_MATCHES = 512
MAX_RECORDS = 5000
PREVIEW_SECONDS = 24 * 3600
PREVIEW_BYTES = 8 * 1024 * 1024
RETENTION_SECONDS = 7 * 86400
RULE_LABELS = {"key": "API Key", "token": "访问 Token", "private_key": "私钥",
               "password": "密码", "email": "邮箱", "phone": "手机号"}
RULES = (
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----[\s\S]{0,16384}?-----END (?:[A-Z ]+ )?PRIVATE KEY-----")),
    ("key", re.compile(r"(?<![\w-])(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16})(?![\w-])")),
    ("token", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("token", re.compile(r"(?i)\bbearer\s+(?P<secret>[A-Za-z0-9._~+/-]{12,}={0,2})")),
    ("password", re.compile(r'''(?i)\b(?:password|passwd|pwd)\s*["']?\s*[:=]\s*["']?(?P<secret>[^\s"',;}{]{4,})''')),
    ("key", re.compile(r'''(?i)\b(?:api[_-]?key|client[_-]?secret)\s*["']?\s*[:=]\s*["']?(?P<secret>[^\s"',;}{]{8,})''')),
    ("token", re.compile(r'''(?i)\b(?:access[_-]?token|refresh[_-]?token)\s*["']?\s*[:=]\s*["']?(?P<secret>[^\s"',;}{]{8,})''')),
    ("email", re.compile(r"(?<![\w.%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,24}\b")),
    ("phone", re.compile(r"(?<![\w])(?:\+?86[- ]?)?1[3-9]\d{9}(?![\w])")),
)
TEXT_FIELDS = frozenset({"text", "content", "instructions", "system", "output", "arguments", "partial_json", "thinking", "refusal"})
OPAQUE_FIELDS = frozenset({"encrypted_content", "image_url", "image", "source", "audio", "input_audio", "data", "metadata", "client_metadata", "tools", "tool_choice", "response_format", "text_format"})
SUPPORTED_PATHS = frozenset({"responses", "responses/compact", "chat/completions", "messages"})


class MaskingLimit(ValueError):
    pass


def _dump(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def safe_label(value: Any) -> str:
    text = str(value or "未识别")[:200]
    for _, rule in RULES:
        text = rule.sub("[已遮盖]", text)
    return "".join(c for c in text if c.isprintable())[:80]


@dataclass
class MaskingContext:
    record: dict[str, Any]
    originals: dict[str, str] = field(default_factory=dict, repr=False)
    by_value: dict[str, str] = field(default_factory=dict, repr=False)
    nonce: str = field(default_factory=lambda: secrets.token_hex(5))
    counts: Counter = field(default_factory=Counter)
    findings: list[dict[str, Any]] = field(default_factory=list)

    def replace_value(self, value: str, kind: str) -> str:
        if sum(self.counts.values()) >= MAX_MATCHES:
            raise MaskingLimit("match_limit")
        token = self.by_value.get(value)
        if token is None:
            token = f"__MASK_{self.nonce}_{len(self.originals) + 1}__"
            self.by_value[value] = token
            self.originals[token] = value
        self.counts[kind] += 1
        if len(self.findings) < 20:
            self.findings.append({"kind": kind, "label": RULE_LABELS[kind], "length": len(value), "placeholder": token})
        return token

    def mask_text(self, text: str) -> str:
        lower = text.lower()
        spans: list[tuple[int, int, str]] = []
        for index, (kind, rule) in enumerate(RULES):
            if index == 0 and "private key" not in lower:
                continue
            if index == 1 and not any(marker in text for marker in ("sk-", "gh", "AKIA")):
                continue
            if index == 2 and "eyj" not in lower:
                continue
            if index == 3 and "bearer" not in lower:
                continue
            if index == 4 and not any(marker in lower for marker in ("password", "passwd", "pwd")):
                continue
            if index == 5 and not ("api" in lower or "client" in lower):
                continue
            if index == 6 and not ("token" in lower and ("access" in lower or "refresh" in lower)):
                continue
            if index == 7 and "@" not in text:
                continue
            if index == 8 and "1" not in text:
                continue
            for match in rule.finditer(text):
                start, end = match.span("secret") if "secret" in rule.groupindex else match.span()
                if "secret" in rule.groupindex and start and text[start - 1] not in {"'", '"'}:
                    if re.match(r"(?:[A-Za-z_$][\w$]*\.)+[A-Za-z_$][\w$]*\(", text[start:end]):
                        continue
                if any(start < stop and end > begin for begin, stop, _ in spans):
                    continue
                spans.append((start, end, kind))
                if sum(self.counts.values()) + len(spans) > MAX_MATCHES:
                    raise MaskingLimit("match_limit")
        if not spans:
            return text
        parts = []
        cursor = 0
        for start, end, kind in sorted(spans):
            parts.extend((text[cursor:start], self.replace_value(text[start:end], kind)))
            cursor = end
        parts.append(text[cursor:])
        return "".join(parts)

    def restore_text(self, text: str, *, json_fragment: bool = False) -> str:
        if "__MASK_" not in text:
            return text
        # One pass: a secret containing a token-looking string is never rescanned.
        return re.sub(r"__MASK_" + self.nonce + r"_\d+__", lambda m: (
            json.dumps(self.originals[m[0]], ensure_ascii=False)[1:-1]
            if json_fragment else self.originals[m[0]]
        ) if m[0] in self.originals else m[0], text)

    def restore_tree(self, value: Any, key: str = "") -> Any:
        if isinstance(value, str):
            return self.restore_text(value, json_fragment=key in {"arguments", "partial_json"})
        if isinstance(value, list):
            return [self.restore_tree(item, key) for item in value]
        if isinstance(value, dict):
            return {k: self.restore_tree(v, k) for k, v in value.items()}
        return value


def _mask_tree(value: Any, context: MaskingContext, key: str = "", active: bool = False, depth: int = 0) -> Any:
    if depth > 80:
        raise MaskingLimit("depth_limit")
    if isinstance(value, str):
        if active and len(value) >= 4:
            for pattern, kind in ((r"(?i)password|passwd|pwd", "password"),
                                  (r"(?i)api[_-]?key|client[_-]?secret", "key"),
                                  (r"(?i)access[_-]?token|refresh[_-]?token", "token")):
                if re.fullmatch(pattern, key):
                    return context.replace_value(value, kind)
        # Tool arguments are JSON encoded inside JSON; parse them so escaped
        # secrets match and their replacement remains valid JSON.
        if key == "arguments":
            try:
                nested = json.loads(value)
            except ValueError:
                pass
            else:
                return _dump(_mask_tree(nested, context, active=True, depth=depth + 1)).decode()
        return context.mask_text(value) if active or key in TEXT_FIELDS or key == "input" else value
    if isinstance(value, list):
        return [_mask_tree(item, context, key, active, depth + 1) for item in value]
    if isinstance(value, dict):
        # Claude tool input and tool output objects have arbitrary user keys.
        arbitrary = active or key == "output" or (key == "input" and "type" not in value and "role" not in value)
        return {k: v if not arbitrary and k in OPAQUE_FIELDS else _mask_tree(
            v, context, k, arbitrary or (key in {"input", "output"} and active), depth + 1,
        ) for k, v in value.items()}
    return value


class MaskingService:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.settings_path = directory / "masking-settings.json"
        self.database_path = directory / "masking-reports.sqlite3"
        self._lock = threading.RLock()
        self._ready = False
        self.storage_warning = False
        self.enabled = False
        self.retain_originals = False
        self._preview_generation = 0
        self._previews = OrderedDict()
        self._preview_bytes = 0
        self._expiry_timer = None
        try:
            saved = json.loads(self.settings_path.read_text(encoding="utf8"))
            self.enabled = saved.get("enabled") is True
            self.retain_originals = saved.get("retain_originals") is True
        except (OSError, ValueError, AttributeError):
            pass

    def settings(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "retain_originals": self.retain_originals, "retention_days": 7, "max_records": MAX_RECORDS,
                "max_body_mb": MAX_BODY // 1024 // 1024, "rules": RULE_LABELS,
                "storage_warning": self.storage_warning}

    def configure(self, enabled: bool | None = None, retain_originals: bool | None = None) -> dict[str, Any]:
        if any(v is not None and type(v) is not bool for v in (enabled, retain_originals)):
            raise ValueError("脱敏开关必须为布尔值")
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            temporary = self.settings_path.with_suffix(".tmp")
            enabled = self.enabled if enabled is None else enabled
            retain = self.retain_originals if retain_originals is None else retain_originals
            temporary.write_bytes(_dump({"enabled": enabled, "retain_originals": retain}))
            temporary.replace(self.settings_path)
            if (enabled, retain) != (self.enabled, self.retain_originals):
                self._preview_generation += 1
            if not (retain and enabled):
                self._previews.clear()
                self._preview_bytes = 0
                if self._expiry_timer:
                    self._expiry_timer.cancel()
                    self._expiry_timer = None
            self.enabled = enabled
            self.retain_originals = retain
        return self.settings()

    def _drop_oldest_preview(self):
        _, (_, _, size) = self._previews.popitem(last=False)
        self._preview_bytes -= size

    def _expire_previews(self):
        now = time.monotonic()
        while self._previews and next(iter(self._previews.values()))[0] <= now:
            self._drop_oldest_preview()

    def _schedule_expiry(self):
        if self._previews and self._expiry_timer is None:
            delay = next(iter(self._previews.values()))[0] - time.monotonic()
            self._expiry_timer = threading.Timer(max(0, delay), self._on_expiry)
            self._expiry_timer.daemon = True
            self._expiry_timer.start()

    def _on_expiry(self):
        with self._lock:
            if threading.current_thread() is self._expiry_timer:
                self._expiry_timer = None
                self._expire_previews()
                self._schedule_expiry()

    def _remember_originals(self, context, generation):
        with self._lock:
            if not self.retain_originals or not self.enabled or generation != self._preview_generation:
                return
            values = {f["placeholder"]: context.originals[f["placeholder"]] for f in context.findings}
            size = sys.getsizeof(values) + sum(sys.getsizeof(k) + sys.getsizeof(v) for k, v in values.items())
            if not values or size > PREVIEW_BYTES:
                return
            self._expire_previews()
            while self._previews and (self._preview_bytes + size > PREVIEW_BYTES or len(self._previews) >= MAX_RECORDS):
                self._drop_oldest_preview()
            key = (context.record["service"], context.record["id"])
            self._previews[key] = (time.monotonic() + PREVIEW_SECONDS, values, size)
            self._preview_bytes += size
            context.record["preview_until"] = time.time() + PREVIEW_SECONDS
            self._schedule_expiry()

    def original(self, service: str, record_id: str, token: str) -> str | None:
        with self._lock:
            self._expire_previews()
            entry = self._previews.get((service, record_id))
            return entry[1].get(token) if entry else None

    def _connect(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        initialize = not self._ready or not self.database_path.is_file()
        db = sqlite3.connect(self.database_path, timeout=2)
        db.row_factory = sqlite3.Row
        try:
            if initialize:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY, at REAL NOT NULL, service TEXT NOT NULL, state TEXT NOT NULL, data TEXT NOT NULL)")
                db.execute("CREATE INDEX IF NOT EXISTS report_time ON reports(service, at DESC)")
                db.commit()
                self._ready = True
        except Exception:
            db.close()
            raise
        return db

    def save(self, context: MaskingContext) -> None:
        # Only the explicitly constructed safe record reaches persistent storage.
        try:
            with self._lock, closing(self._connect()) as db, db:
                data = _dump(context.record).decode()
                db.execute("INSERT OR REPLACE INTO reports VALUES (?, ?, ?, ?, ?)",
                           (context.record["id"], context.record["at"], context.record["service"], context.record["state"], data))
                db.execute("DELETE FROM reports WHERE at < ?", (time.time() - RETENTION_SECONDS,))
                db.execute("DELETE FROM reports WHERE rowid IN (SELECT rowid FROM reports ORDER BY at DESC LIMIT -1 OFFSET ?)", (MAX_RECORDS,))
            self.storage_warning = False
        except (OSError, sqlite3.Error):
            self.storage_warning = True

    def failure(self, *, service: str, request_id: Any, provider: str, session_name: str = "") -> MaskingContext:
        context = MaskingContext({"id": uuid.uuid4().hex, "at": time.time(), "service": service,
                                  "session_name": safe_label(session_name) if session_name and session_name != "未知会话" else "",
                                  "request_id": str(request_id), "client": "未识别客户端",
                                  "provider": safe_label(provider), "state": "failed", "warning": "脱敏组件异常，本次请求已按原文继续发送",
                                  "body_bytes": 0, "duration_ms": 0, "counts": {}, "findings": []})
        self.save(context)
        return context

    def prepare(self, body: bytes, *, path: str, service: str, request_id: Any,
                client: str, provider: str, session_name: str = "") -> tuple[bytes, MaskingContext | None]:
        if not self.enabled or not body:
            return body, None
        generation = self._preview_generation
        started = time.perf_counter()
        context = MaskingContext({"id": uuid.uuid4().hex, "at": time.time(), "service": service,
                                  "session_name": safe_label(session_name) if session_name and session_name != "未知会话" else "",
                                  "request_id": str(request_id), "client": safe_label(client),
                                  "provider": safe_label(provider), "state": "clean", "warning": "",
                                  "body_bytes": len(body), "counts": {}, "findings": []})
        result = body
        try:
            if path.strip("/") not in SUPPORTED_PATHS:
                warning = ("Token 计数接口需要按原文计算，本次已按原文发送"
                           if path.strip("/") == "messages/count_tokens"
                           else "此接口未启用正文脱敏，本次已按原文发送")
                context.record.update(state="warning", warning=warning)
            elif len(body) > MAX_BODY:
                context.record.update(state="warning", warning="正文超过 16 MiB 处理上限，已按原文发送")
            else:
                root = json.loads(body)
                if not isinstance(root, dict):
                    raise ValueError("not_object")
                transformed = _mask_tree(root, context)
                if context.counts:
                    result = _dump(transformed)
                    context.record["state"] = "masked"
                context.record["counts"] = dict(context.counts)
                context.record["findings"] = context.findings
        except Exception:
            # Never log exception text: parsers and plugins can embed raw values.
            result = body
            context.originals.clear()
            context.by_value.clear()
            context.record.update(state="failed", warning="脱敏处理未完成，本次请求已按原文继续发送", counts={}, findings=[])
        context.record["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
        if context.record["state"] == "masked" and self.retain_originals:
            self._remember_originals(context, generation)
        self.save(context)
        return result, context

    def warning(self, context: MaskingContext, message: str) -> None:
        context.record.update(state="warning", warning=message)
        self.save(context)

    def report(
        self,
        service: str,
        *,
        window: str = "24h",
        state: str = "all",
        kind: str = "all",
        before: float | None = None,
        before_id: str | None = None,
    ) -> dict[str, Any]:
        valid_kinds = {"all", *RULE_LABELS}
        if (
            window not in {"24h", "7d"}
            or state not in {"all", "masked", "warning", "failed", "clean"}
            or kind not in valid_kinds
        ):
            raise ValueError("脱敏报告筛选条件无效")
        cutoff = time.time() - (86400 if window == "24h" else RETENTION_SECONDS)
        with self._lock, closing(self._connect()) as db:
            with db:
                db.execute("DELETE FROM reports WHERE at < ?", (time.time() - RETENTION_SECONDS,))
            summary = {"checked": 0, "masked": 0, "warning": 0, "failed": 0, "clean": 0}
            counts = Counter()
            request_counts = Counter()
            recent_by_state = {}
            filtered_count = 0
            for row in db.execute("SELECT state, data FROM reports WHERE service=? AND at>=?", (service, cutoff)):
                summary["checked"] += 1
                summary[row["state"]] += 1
                entry = json.loads(row["data"])
                status = row["state"]
                if status in {"warning", "failed"}:
                    previous = recent_by_state.get(status)
                    if previous is None or entry["at"] > previous["at"]:
                        recent_by_state[status] = {
                            key: entry.get(key)
                            for key in ("id", "state", "at", "warning", "session_name", "request_id")
                        }
                matched = entry.get("counts", {})
                if (state == "all" or state == status) and (kind == "all" or matched.get(kind, 0) > 0):
                    filtered_count += 1
                counts.update(matched)
                request_counts.update(kind for kind, count in matched.items() if count)
            query = "SELECT data FROM reports WHERE service=? AND at>=?"
            args: list[Any] = [service, cutoff]
            if state != "all":
                query += " AND state=?"
                args.append(state)
            if kind != "all":
                # kind is validated against RULE_LABELS above. Bind the JSON
                # path too, so request input never becomes SQL syntax.
                query += " AND COALESCE(CAST(json_extract(data, ?) AS INTEGER), 0) > 0"
                args.append(f"$.counts.{kind}")
            if before is not None:
                # Concurrent requests can share the boundary timestamp.
                if before_id:
                    query += " AND (at, id) < (?, ?)"
                    args.extend((before, before_id))
                else:
                    query += " AND at<?"
                    args.append(before)
            items = [json.loads(row[0]) for row in db.execute(query + " ORDER BY at DESC, id DESC LIMIT 51", args)]
            self._expire_previews()
            for item in items:
                item["originals_available"] = (service, item["id"]) in self._previews
        recent = sorted(recent_by_state.values(), key=lambda item: item["at"], reverse=True)
        latest_issue = {key: recent[0][key] for key in ("state", "at", "warning")} if recent else None
        return {"settings": self.settings(), "summary": summary, "types": dict(counts),
                "latest_issues": recent, "filtered_count": filtered_count,
                "type_requests": dict(request_counts), "latest_issue": latest_issue, "items": items[:50],
                "next_cursor": items[49]["at"] if len(items) > 50 else None,
                "next_cursor_id": items[49]["id"] if len(items) > 50 else None}


class SSERestorer:
    """Restore placeholders split across transport chunks and delta events."""
    def __init__(self, context: MaskingContext):
        self.context = context
        self.buffer = b""
        self.pending: dict[tuple, tuple[str, dict, list]] = {}
        self.prefixes = {token[:i] for token in context.originals for i in range(1, len(token))}
        self.max_token = max(map(len, context.originals), default=0)
        self.warned = False

    def _deltas(self, data):
        if not isinstance(data, dict):
            return []
        kind = data.get("type", "")
        if isinstance(data.get("delta"), str) and kind.endswith(".delta"):
            return [(('responses', kind, data.get('item_id', data.get('output_index')), data.get('content_index', data.get('summary_index'))), ["delta"], "arguments" in kind)]
        if kind == "content_block_delta" and isinstance(data.get("delta"), dict):
            return [(('claude', data.get('index'), key), ["delta", key], key == "partial_json")
                    for key in ("text", "thinking", "partial_json") if isinstance(data['delta'].get(key), str)]
        result = []
        for i, choice in enumerate(data.get("choices", [])):
            delta = choice.get("delta", {})
            if isinstance(delta.get("content"), str):
                result.append((("chat", choice.get("index", i), "text"), ["choices", i, "delta", "content"], False))
            for j, tool in enumerate(delta.get("tool_calls", [])):
                if isinstance(tool.get("function", {}).get("arguments"), str):
                    result.append((("chat", choice.get("index", i), "tool", tool.get("index", j)), ["choices", i, "delta", "tool_calls", j, "function", "arguments"], True))
        return result

    def _flush(self, predicate=lambda channel: True) -> bytes:
        output = bytearray()
        for channel in list(self.pending):
            if not predicate(channel):
                continue
            text, template, path = self.pending.pop(channel)
            parent = template
            for key in path[:-1]:
                parent = parent[key]
            parent[path[-1]] = text
            output.extend(b"data: " + _dump(template) + b"\n\n")
            self.warned = True
        return bytes(output)

    def _event(self, frame: bytes) -> bytes:
        if len(frame) > MAX_EVENT:
            self.warned = True
            return frame + b"\n\n"
        lines = frame.decode("utf8").splitlines()
        payload = "\n".join(line[5:].lstrip(" ") for line in lines if line.startswith("data:"))
        if payload == "[DONE]":
            return self._flush() + frame + b"\n\n"
        if not payload:
            return frame + b"\n\n"
        try:
            data = json.loads(payload)
        except ValueError:
            self.warned = True
            return frame + b"\n\n"
        prefix = b""
        if isinstance(data, dict):
            kind = data.get("type", "")
            if kind in {"response.completed", "response.failed", "response.incomplete", "message_stop", "error"}:
                prefix = self._flush()
            elif kind == "content_block_stop":
                prefix = self._flush(lambda c: c[0] == "claude" and c[1] == data.get("index"))
            elif kind.endswith(".done"):
                prefix = self._flush(lambda c: c[0] == "responses" and c[1] == kind[:-5] + ".delta" and c[2] == data.get("item_id", data.get("output_index")))
            for choice in data.get("choices", []):
                if choice.get("finish_reason"):
                    prefix += self._flush(lambda c: c[0] == "chat" and c[1] == choice.get("index", 0))
        for channel, path, fragment in self._deltas(data):
            parent = data
            for key in path[:-1]:
                parent = parent[key]
            text = self.pending.pop(channel, ("", {}, []))[0] + parent[path[-1]]
            hold = 0
            complete_end = max((match.end() for match in re.finditer(r"__MASK_" + self.context.nonce + r"_\d+__", text)
                                if match[0] in self.context.originals), default=0)
            for size in range(min(self.max_token - 1, len(text)), 0, -1):
                if len(text) - size >= complete_end and text[-size:] in self.prefixes:
                    hold = size
                    break
            if hold:
                # Store a template only for a short unfinished placeholder.
                self.pending[channel] = (text[-hold:], json.loads(json.dumps(data)), path)
            parent[path[-1]] = self.context.restore_text(text[:-hold] if hold else text, json_fragment=fragment)
        # Restoring a delta twice can corrupt secrets that contain token syntax.
        # Deltas are already handled; other fields carry complete values.
        delta_paths = [path for _, path, _ in self._deltas(data)]
        restored = self.context.restore_tree(data)
        for path in delta_paths:
            source, target = data, restored
            for key in path[:-1]:
                source, target = source[key], target[key]
            target[path[-1]] = source[path[-1]]
        other = [line for line in lines if not line.startswith("data:")]
        return prefix + ("\n".join(other + ["data: " + _dump(restored).decode()]) + "\n\n").encode()

    def feed(self, chunk: bytes, *, final: bool = False) -> bytes:
        self.buffer += chunk
        output = bytearray()
        while match := re.search(rb"\r?\n\r?\n", self.buffer):
            frame, self.buffer = self.buffer[:match.start()], self.buffer[match.end():]
            try:
                output.extend(self._event(frame))
            except Exception:
                self.warned = True
                output.extend(frame + b"\n\n")
        if len(self.buffer) > MAX_EVENT:
            self.warned = True
            output.extend(self.buffer)
            self.buffer = b""
        if final:
            if self.buffer:
                try:
                    output.extend(self._event(self.buffer))
                except Exception:
                    self.warned = True
                    output.extend(self.buffer)
                self.buffer = b""
            # An upstream that ends in half a placeholder has no recoverable
            # original. Report it; never invent a tool argument or secret.
            output.extend(self._flush())
        return bytes(output)


def restore_response(response, context: MaskingContext, service: MaskingService):
    if not context.originals:
        return response
    content_type = response.headers.get("content-type", "").lower()
    if "content-length" in response.headers:
        del response.headers["content-length"]
    if not hasattr(response, "body_iterator"):
        try:
            response.body = _dump(context.restore_tree(json.loads(response.body)))
        except Exception:
            service.warning(context, "回复无法完整还原，请检查返回内容")
        context.originals.clear()
        context.by_value.clear()
        return response
    original = response.body_iterator

    async def restored_stream():
        restorer = SSERestorer(context) if "text/event-stream" in content_type else None
        buffered = bytearray()
        passthrough = False
        try:
            async for chunk in original:
                if isinstance(chunk, str):
                    chunk = chunk.encode()
                if restorer is not None:
                    output = restorer.feed(chunk)
                    if output:
                        yield output
                elif passthrough:
                    yield chunk
                else:
                    buffered.extend(chunk)
                    if len(buffered) > MAX_BODY:
                        await asyncio.to_thread(service.warning, context, "回复超过还原处理上限，已继续转发")
                        yield bytes(buffered)
                        buffered.clear()
                        passthrough = True
            if restorer is not None:
                tail = restorer.feed(b"", final=True)
                if tail:
                    yield tail
                if restorer.warned:
                    await asyncio.to_thread(service.warning, context, "回复含无法完整还原的事件或占位符，请检查返回内容")
            elif buffered:
                try:
                    output = _dump(context.restore_tree(json.loads(buffered)))
                except Exception:
                    await asyncio.to_thread(service.warning, context, "回复不是可还原的 JSON，已继续转发")
                    output = bytes(buffered)
                yield output
        finally:
            if hasattr(original, "aclose"):
                with suppress(Exception):
                    await original.aclose()
            context.originals.clear()
            context.by_value.clear()
    response.body_iterator = restored_stream()
    return response
