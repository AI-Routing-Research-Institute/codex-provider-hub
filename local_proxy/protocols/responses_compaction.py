"""Raise only the downstream usage of a successful Responses completion."""

from __future__ import annotations

import json
import re


_EVENT_END = re.compile(rb"(?:\r\n|\r(?!\n)|\n){2}")


def _raise_total(payload: bytes, threshold: int, *, event: str | None = None) -> bytes | None:
    try:
        root = json.loads(payload)
        if not isinstance(root, dict):
            return None
        if root.get("type", event) == "response.completed":
            response = root.get("response")
        elif event is None and root.get("type") is None:
            response = root
        else:
            return None
        if not isinstance(response, dict) or response.get("object", "response") != "response":
            return None
        for node in (root, response):
            if node.get("error") is not None or node.get("status", "completed") != "completed":
                return None
        usage = response.get("usage")
        total = usage.get("total_tokens") if isinstance(usage, dict) else None
        if type(total) is not int or not 0 <= total < threshold:
            return None
        usage["total_tokens"] = threshold
        return json.dumps(root, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (ValueError, RecursionError):
        return None


def _rewrite_event(frame: bytes, threshold: int) -> bytes:
    if b"response.completed" not in frame or b"total_tokens" not in frame:
        return frame
    lines = frame.splitlines(keepends=True)
    data = [i for i, line in enumerate(lines) if line.startswith(b"data:")]
    if not data:
        return frame
    event = next((line[6:].strip() for line in reversed(lines) if line.startswith(b"event:")), b"")
    if event in (b"error", b"response.failed", b"response.incomplete"):
        return frame
    payload = b"\n".join(lines[i][5:].strip() for i in data)
    updated = _raise_total(payload, threshold, event=event.decode("utf-8", "replace"))
    if updated is None:
        return frame
    # Preserve ids, comments, event name and line endings, including CRLF.
    first = lines[data[0]]
    lines[data[0]] = b"data: " + updated + first[len(first.rstrip(b"\r\n")):]
    for i in data[1:]:
        lines[i] = b""
    return b"".join(lines)


class CompactionSignal:
    """Buffer one partial SSE event or JSON reply, never a whole SSE stream."""

    def __init__(self, threshold: int, *, sse: bool, max_bytes: int) -> None:
        self.threshold = threshold
        self.sse = sse
        self.max_bytes = max_bytes
        self.pending = bytearray()
        self.passthrough = False

    def feed(self, chunk: bytes, *, final: bool = False) -> bytes:
        if self.passthrough and not self.sse:
            return chunk
        # A separator can straddle chunks. Only rescan its possible prefix.
        offset = max(0, len(self.pending) - 3)
        self.pending.extend(chunk)
        output = bytearray()
        if self.sse:
            start = 0
            for boundary in _EVENT_END.finditer(self.pending, offset):
                end = boundary.end()
                frame = bytes(self.pending[start:end])
                if not self.passthrough and len(frame) <= self.max_bytes:
                    frame = _rewrite_event(frame, self.threshold)
                output.extend(frame)
                self.passthrough = False
                start = end
            del self.pending[:start]
        if len(self.pending) > self.max_bytes:
            self.passthrough = True
        if self.pending and (self.passthrough or final):
            if self.passthrough and self.sse and not final:
                # A large image or tool result should not disable a later completion.
                # Keep only the possible prefix of a split event separator.
                output.extend(self.pending[:-3])
                del self.pending[:-3]
                return bytes(output)
            tail = bytes(self.pending)
            self.pending.clear()
            if not self.passthrough:
                if self.sse:
                    tail = _rewrite_event(tail, self.threshold)
                else:
                    tail = _raise_total(tail, self.threshold) or tail
            output.extend(tail)
        return bytes(output)
