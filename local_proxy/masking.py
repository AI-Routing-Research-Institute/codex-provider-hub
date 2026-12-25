"""Optional, fail-open masking of readable request content.

Original previews are opt-in, bounded and held in process memory only. Reports
contain rule names, counts, lengths and placeholders, never matched values.
"""
from __future__ import annotations

import asyncio
import json
import re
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

from local_proxy.masking_memory import MaskingMemory, Span, TextMemory
from local_proxy.session_attribution import safe_text


MAX_BODY = 16 * 1024 * 1024
MAX_EVENT = 1024 * 1024
MAX_MATCHES = 512
MAX_RECORDS = 5000
PREVIEW_SECONDS = 24 * 3600
PREVIEW_BYTES = 8 * 1024 * 1024
KNOWN_PREVIEWS = 32
KNOWN_VALUES = 128
RETENTION_SECONDS = 7 * 86400
RULE_LABELS = {"key": "API Key", "token": "访问 Token", "private_key": "私钥",
               "password": "密码", "email": "邮箱", "phone": "手机号"}
RULES = (
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----[\s\S]{0,16384}?-----END (?:[A-Z ]+ )?PRIVATE KEY-----")),
    ("key", re.compile(r"(?<![\w-])(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16})(?![\w-])")),
    ("token", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("token", re.compile(r"(?i)\bbearer\s+(?P<secret>[A-Za-z0-9._~+/-]{12,}={0,2})")),
    ("password", re.compile(r'''(?i)\b(?:[a-z0-9]+_)*(?:password|passwd|pwd)\s*["']?\s*[:=]\s*["']?(?P<secret>[^\s"',;}{]{4,})''')),
    ("key", re.compile(r'''(?i)\b(?:api[_-]?key|client[_-]?secret)\s*["']?\s*[:=]\s*["']?(?P<secret>[^\s"',;}{]{8,})''')),
    ("token", re.compile(r'''(?i)\b(?:access[_-]?token|refresh[_-]?token)\s*["']?\s*[:=]\s*["']?(?P<secret>[^\s"',;}{]{8,})''')),
    ("email", re.compile(r"(?<![\w.%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,24}\b")),
    ("phone", re.compile(r"(?<![\w])(?:\+?86[- ]?)?1[3-9]\d{9}(?![\w])")),
)
MASKING_RULE_SIGNATURE = b"\0".join(
    kind.encode("ascii") + b":" + rule.pattern.encode("utf-8") + b":" + str(rule.flags).encode("ascii")
    for kind, rule in RULES
)
TEXT_FIELDS = frozenset({"text", "content", "instructions", "system", "output", "arguments", "partial_json", "thinking", "refusal"})
OPAQUE_FIELDS = frozenset({
    "signature", "thoughtSignature", "thought_signature", "encrypted_content", "reasoning_opaque",
    "continuation_token", "continuationToken", "prompt_cache_key", "prompt_cache_retention",
    "previous_response_id", "id", "call_id", "item_id", "tool_use_id", "tool_call_id", "model", "type", "role",
    "image_url", "image", "source", "audio", "input_audio", "data", "metadata", "client_metadata",
    "tools", "tool_choice", "response_format", "text_format", "file_id", "file_data",
})
PLACEHOLDER = re.compile(r"__MASK_[a-f0-9]{32}__")
SUPPORTED_PATHS = frozenset({"responses", "responses/compact", "chat/completions", "messages"})


class MaskingLimit(ValueError):
    pass


def _dump(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "backslashreplace")


def _string_pairs(before, after):
    if isinstance(before, str):
        yield before, after
    elif isinstance(before, dict):
        for name, value in before.items():
            yield name, name
            yield from _string_pairs(value, after[name])
    elif isinstance(before, list):
        for a, b in zip(before, after):
            yield from _string_pairs(a, b)


def _rewrite_strings(raw: str, before: Any, after: Any) -> str:
    """Edit only changed JSON strings. Preserve earlier whitespace and escaping."""
    if before == after:
        return raw
    pieces = []
    offset = copied = 0
    for a, b in _string_pairs(before, after):
        pos = raw.find('"', offset)
        if pos == -1:
            return _dump(after).decode()
        try:
            value, offset = json.decoder.scanstring(raw, pos + 1)
        except ValueError:
            return _dump(after).decode()
        if value != a:
            # Duplicate object keys, for example, cannot be paired safely.
            return _dump(after).decode()
        if a != b:
            pieces.extend((raw[copied:pos], json.dumps(b, ensure_ascii=False)))
            copied = offset
    if '"' in raw[offset:]:
        return _dump(after).decode()
    pieces.append(raw[copied:])
    return "".join(pieces)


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
    memory: TextMemory = field(default_factory=TextMemory, repr=False)
    known: dict[str, str] = field(default_factory=dict, repr=False)
    counts: Counter = field(default_factory=Counter)
    findings: list[dict[str, Any]] = field(default_factory=list)

    def replace_value(self, value: str, kind: str) -> str:
        if PLACEHOLDER.fullmatch(value):
            return value
        if sum(self.counts.values()) >= MAX_MATCHES:
            raise MaskingLimit("match_limit")
        token = self.by_value.get(value)
        if token is None:
            token = self.memory.token(value)
            self.by_value[value] = token
            self.originals[token] = value
            if len(value) >= 8:
                self.known[value] = kind
        self.counts[kind] += 1
        if len(self.findings) < 20:
            self.findings.append({"kind": kind, "label": RULE_LABELS[kind], "length": len(value), "placeholder": token})
        return token

    def _find(self, text: str, *, signed: bool = False) -> list[Span]:
        lower = "" if signed else text.lower()
        spans: list[Span] = []
        for index, (kind, rule) in enumerate(() if signed else RULES):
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
        # Mask bare echoes within the same field and following fields. Do not
        # retroactively rewrite earlier turns when a new tool result is added.
        for start, end, kind in spans:
            if end - start >= 8:
                self.known.setdefault(text[start:end], kind)
        for value, kind in sorted(self.known.items(), key=lambda pair: -len(pair[0])):
            if len(value) > len(text):
                continue
            start = text.find(value)
            while start >= 0:
                end = start + len(value)
                if not any(start < stop and end > begin for begin, stop, _ in spans):
                    spans.append((start, end, kind))
                    if len(spans) + sum(self.counts.values()) > MAX_MATCHES:
                        raise MaskingLimit("match_limit")
                start = text.find(value, end)
        return sorted(spans)

    def mask_text(self, text: str, *, field_name: str = "", signed: bool = False,
                  direct_kind: str = "") -> str:
        if not text or PLACEHOLDER.fullmatch(text):
            return text
        mode = direct_kind or ("signed" if signed else "text")
        spans = self.memory.spans(
            text, mode + ":" + field_name,
            lambda: [(0, len(text), direct_kind)] if direct_kind else self._find(text, signed=signed),
        )
        if not spans:
            return text
        parts = []
        cursor = 0
        for start, end, kind in spans:
            parts.extend((text[cursor:start], self.replace_value(text[start:end], kind)))
            cursor = end
        parts.append(text[cursor:])
        return "".join(parts)

    def restore_text(self, text: str, *, json_fragment: bool = False) -> str:
        if "__MASK_" not in text:
            return text
        # One pass: a secret containing a token-looking string is never rescanned.
        return PLACEHOLDER.sub(lambda m: (
            json.dumps(self.originals[m[0]], ensure_ascii=False)[1:-1]
            if json_fragment else self.originals[m[0]]
        ) if m[0] in self.originals else m[0], text)

    def restore_tree(self, value: Any, key: str = "", *, arbitrary: bool = False) -> Any:
        if isinstance(value, str):
            return self.restore_text(value, json_fragment=not arbitrary and key in {"arguments", "partial_json"})
        if isinstance(value, list):
            return [self.restore_tree(item, key, arbitrary=arbitrary) for item in value]
        if isinstance(value, dict):
            result = {}
            for k, v in value.items():
                if not arbitrary and k in OPAQUE_FIELDS:
                    result[k] = v
                elif not arbitrary and _is_tool_output(value, k, v):
                    result[k] = [self.restore_tree(item, k, arbitrary=_is_output_data(item)) for item in v]
                else:
                    result[k] = self.restore_tree(v, k, arbitrary=arbitrary or _is_tool_payload(value, k, v))
            return result
        return value

    def clear_values(self) -> None:
        self.originals.clear()
        self.by_value.clear()
        self.known.clear()

    def metrics(self) -> dict[str, Any]:
        return {
            "state": self.record["state"],
            "hits": sum(self.record["counts"].values()),
            **{k: self.record[k] for k in ("texts", "reused", "leading", "delta_bytes", "stable", "memory_warning")
               if k in self.record},
        }


def _is_tool_output(parent: dict, key: str, value: Any) -> bool:
    return (key == "output" and isinstance(value, list)
            and parent.get("type") in ("function_call_output", "custom_tool_call_output", "computer_call_output"))


def _is_output_data(item: Any) -> bool:
    # The API accepts text / image / file parts as well as arbitrary tool
    # results. Keep media and protocol identifiers out of the text scanner.
    return (isinstance(item, dict)
            and item.get("type") not in ("input_text", "input_image", "input_file", "output_text", "computer_screenshot"))


def _is_tool_payload(parent: dict, key: str, value: Any) -> bool:
    # Tool-owned JSON can have business fields named "id", "data", etc.
    # A Responses output array, on the other hand, contains protocol items.
    if key == "input":
        return parent.get("type") in ("tool_use", "server_tool_use", "mcp_tool_use") or (
            isinstance(value, dict) and "role" not in value and "type" not in value
        )
    return (key == "output" and isinstance(value, dict)
            and value.get("type") not in ("input_image", "input_file", "computer_screenshot"))


def _mask_tree(value: Any, context: MaskingContext, key: str = "", active: bool = False,
               depth: int = 0, signed: bool = False) -> Any:
    if depth > 80:
        raise MaskingLimit("depth_limit")
    if isinstance(value, str):
        if active and len(value) >= 4:
            for pattern, kind in ((r"(?i)(?:[a-z0-9]+_)*(?:password|passwd|pwd)", "password"),
                                  (r"(?i)api[_-]?key|client[_-]?secret", "key"),
                                  (r"(?i)access[_-]?token|refresh[_-]?token", "token")):
                if re.fullmatch(pattern, key):
                    return context.mask_text(value, direct_kind=kind)
        # Tool arguments are JSON encoded inside JSON; parse them so escaped
        # secrets match and their replacement remains valid JSON.
        if not active and key == "arguments":
            try:
                nested = json.loads(value)
            except ValueError:
                pass
            else:
                updated = _mask_tree(nested, context, active=True, depth=depth + 1, signed=signed)
                return _rewrite_strings(value, nested, updated)
        if active or key in TEXT_FIELDS or key == "input":
            return context.mask_text(value, field_name=key, signed=signed)
        return value
    if isinstance(value, list):
        return [_mask_tree(item, context, key, active, depth + 1, signed) for item in value]
    if isinstance(value, dict):
        # A Responses reasoning item is sealed individually. Its siblings
        # (notably user messages) are still ordinary, scannable content.
        # TODO: handle Claude's signed assistant turns as a unit separately.
        if (not active and depth == 2 and key == "input" and value.get("type") == "reasoning"
                and isinstance(value.get("encrypted_content"), str) and value["encrypted_content"]):
            signed = True
        result = {}
        for k, v in value.items():
            if not active and k in OPAQUE_FIELDS:
                result[k] = v
            elif not active and _is_tool_output(value, k, v):
                result[k] = [_mask_tree(item, context, k, _is_output_data(item), depth + 2, signed) for item in v]
            else:
                result[k] = _mask_tree(v, context, k, active or _is_tool_payload(value, k, v), depth + 1, signed)
        return result
    return value


class MaskingService:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.memory = MaskingMemory(directory, frozenset(RULE_LABELS), MASKING_RULE_SIGNATURE)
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
        _, (_, _, size, _) = self._previews.popitem(last=False)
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
            values = {f["placeholder"]: (context.originals[f["placeholder"]], f["kind"]) for f in context.findings}
            size = sys.getsizeof(values) + sum(sys.getsizeof(k) + sys.getsizeof(v) + sys.getsizeof(v[0])
                                               for k, v in values.items())
            if not values or size > PREVIEW_BYTES:
                return
            self._expire_previews()
            while self._previews and (self._preview_bytes + size > PREVIEW_BYTES or len(self._previews) >= MAX_RECORDS):
                self._drop_oldest_preview()
            key = (context.record["service"], context.record["id"])
            self._previews[key] = (time.monotonic() + PREVIEW_SECONDS, values, size, context.memory.session_scope)
            self._preview_bytes += size
            context.record["preview_until"] = time.time() + PREVIEW_SECONDS
            self._schedule_expiry()

    def original(self, service: str, record_id: str, token: str) -> str | None:
        with self._lock:
            self._expire_previews()
            entry = self._previews.get((service, record_id))
            return entry[1][token][0] if entry and token in entry[1] else None

    def _seed_known(self, context: MaskingContext) -> None:
        """Only reuse existing opt-in previews. Never create another plaintext store."""
        scope = context.memory.session_scope
        if not scope or not self.retain_originals:
            return
        self._expire_previews()
        records = 0
        for _, values, _, owner in reversed(self._previews.values()):
            if owner != scope:
                continue
            records += 1
            for value, kind in values.values():
                if 8 <= len(value) <= 4096:
                    context.known.setdefault(value, kind)
                    if len(context.known) >= KNOWN_VALUES:
                        return
            if records >= KNOWN_PREVIEWS:
                return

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
                # The recognition cache is optional. Its schema must never
                # prevent the independent reports table from being used.
                with suppress(sqlite3.Error):
                    self.memory.initialize(db)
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
                if context.memory.pending:
                    try:
                        self.memory.save(db, context.memory)
                    except Exception:
                        context.memory.warning = True
                        context.record["memory_warning"] = True
                data = _dump(context.record).decode()
                db.execute("INSERT OR REPLACE INTO reports VALUES (?, ?, ?, ?, ?)",
                           (context.record["id"], context.record["at"], context.record["service"], context.record["state"], data))
                db.execute("DELETE FROM reports WHERE at < ?", (time.time() - RETENTION_SECONDS,))
                db.execute("DELETE FROM reports WHERE rowid IN (SELECT rowid FROM reports ORDER BY at DESC LIMIT -1 OFFSET ?)", (MAX_RECORDS,))
            self.storage_warning = False
        except (OSError, sqlite3.Error):
            self.storage_warning = True
            context.record["memory_warning"] = True
        finally:
            context.memory.pending.clear()
            context.memory.previous.clear()

    def failure(self, *, service: str, request_id: Any, provider: str, session_name: str = "") -> MaskingContext:
        context = MaskingContext({"id": uuid.uuid4().hex, "at": time.time(), "service": service,
                                  "session_name": safe_label(session_name) if session_name and session_name != "未知会话" else "",
                                  "request_id": str(request_id), "client": "未识别客户端",
                                  "provider": safe_label(provider), "state": "failed", "warning": "脱敏组件异常，本次请求已按原文继续发送",
                                  "body_bytes": 0, "duration_ms": 0, "counts": {}, "findings": []})
        self.save(context)
        return context

    def prepare(self, body: bytes, *, path: str, service: str, request_id: Any,
                client: str, provider: str, session_name: str = "", thread_id: str | None = None,
                source_id: str | None = None, route: tuple[str, ...] = (),
                previous: MaskingContext | None = None) -> tuple[bytes, MaskingContext | None]:
        if not body or (not self.enabled and previous is None):
            return body, None
        generation = self._preview_generation
        started = time.perf_counter()
        context = MaskingContext({"id": uuid.uuid4().hex, "at": time.time(), "service": service,
                                  "session_name": safe_label(session_name) if session_name and session_name != "未知会话" else "",
                                  "request_id": str(request_id), "client": safe_label(client),
                                  "provider": safe_label(provider), "state": "clean", "warning": "",
                                  "body_bytes": len(body), "counts": {}, "findings": []})
        if previous is not None:
            # An in-flight manual switch must also protect bare values the
            # original route had learned later in this very same request.
            context.known.update(previous.known)
            previous.clear_values()
            context.record.update(id=previous.record["id"], at=previous.record["at"])
            with self._lock:
                old = self._previews.pop((service, previous.record["id"]), None)
                if old:
                    self._preview_bytes -= old[2]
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
                thread = safe_text(thread_id)
                fallback = safe_text(root.get("prompt_cache_key"))
                session = "thread:" + thread if thread else ("cache:" + fallback if fallback else "")
                try:
                    with self._lock:
                        context.memory = self.memory.begin(
                            service=service, source=safe_text(source_id) or "", session=session,
                            route=route or (provider,), connect=self._connect,
                        )
                        self._seed_known(context)
                except Exception:
                    # A storage failure must never send an unmasked body.
                    context.memory.warning = True
                transformed = _mask_tree(root, context)
                if context.counts:
                    encoding = json.detect_encoding(body)
                    try:
                        result = _rewrite_strings(body.decode(encoding), root, transformed).encode(encoding, "backslashreplace")
                    except ValueError:
                        # Prefer a normalized masked document to sending the
                        # original when the byte-preserving path cannot run.
                        result = _dump(transformed)
                    context.record["state"] = "masked"
                context.record["counts"] = dict(context.counts)
                context.record["findings"] = context.findings
                context.record.update(
                    stable=context.memory.scope is not None, memory_warning=context.memory.warning,
                    texts=context.memory.checked, reused=context.memory.reused,
                    leading=context.memory.leading, delta_bytes=len(result) - len(body),
                )
        except Exception:
            # Never log exception text: parsers and plugins can embed raw values.
            result = body
            context.clear_values()
            context.memory.pending.clear()
            context.record.update(state="failed", warning="脱敏处理未完成，本次请求已按原文继续发送", counts={}, findings=[])
        context.record["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
        if context.record["state"] == "masked" and self.retain_originals:
            self._remember_originals(context, generation)
        # Values borrowed from other previews must not outlive scanning or
        # become available for response restoration on the current request.
        context.known = {v: kind for v, kind in context.known.items() if v in context.by_value}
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
            complete_end = max((match.end() for match in PLACEHOLDER.finditer(text)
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
        context.clear_values()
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
            context.clear_values()
    response.body_iterator = restored_stream()
    return response
