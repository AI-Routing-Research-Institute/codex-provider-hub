"""Keep uncommitted Responses reasoning out of the client's replayable history."""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from typing import Any


# Two line endings (CRLF, bare CR, or LF). A single CRLF is not a blank line.
_EVENT_END = re.compile(rb"\r\n(?:\r\n?|\n)|\r\r\n?|\n(?:\r\n?|\n)")
_VISIBLE = re.compile(r"[^\s\u200b-\u200d\u2060\ufeff]")


def _sse_event_payload(event: bytes) -> tuple[str, bytes | None]:
    event_name = ""
    data_lines: list[bytes] = []
    for line in event.split(b"\n"):
        if line.startswith(b"event:"):
            event_name = line[6:].strip().decode("utf-8", errors="replace")
        elif line.startswith(b"data:"):
            data_lines.append(line[5:].lstrip())
    return event_name, b"\n".join(data_lines) if data_lines else None


def _sse_event_commits_response(root: dict[str, Any], event_name: str) -> bool:
    event_type = root.get("type") if isinstance(root.get("type"), str) else event_name
    if event_type in {"response.output_text.delta", "response.refusal.delta"}:
        # Inspect the delta only. Forward the original bytes, including indentation.
        delta = root.get("delta")
        return not isinstance(delta, str) or bool(_VISIBLE.search(delta))
    if event_type in {"response.output_text.done", "response.refusal.done"}:
        text = root.get("text" if event_type == "response.output_text.done" else "refusal")
        return isinstance(text, str) and bool(_VISIBLE.search(text))
    if event_type == "response.output_item.done":
        item = root.get("item")
        if not isinstance(item, dict):
            return False
        kind = item.get("type")
        if kind == "message":
            content = item.get("content")
            return isinstance(content, list) and any(
                isinstance(part, dict) and isinstance(part.get("text"), str) and _VISIBLE.search(part["text"])
                for part in content
            )
        # A completed tool is actionable. Argument deltas alone are not.
        return isinstance(kind, str) and (kind.endswith("_call") or kind == "mcp_approval_request")
    return event_type in {
        "error",
        "response.completed",
        "response.failed",
        "response.incomplete",
    }


def _without_failed_tail(frame: bytes, root: dict[str, Any], response: dict[str, Any]) -> bytes:
    # Some providers repeat the output items inside the terminal snapshot.
    output = response.get("output")
    if not isinstance(output, list):
        return frame
    length = len(output)
    while output and isinstance(output[-1], dict) and output[-1].get("type") == "reasoning":
        output.pop()
    if len(output) == length:
        return frame
    lines = frame.splitlines(keepends=True)
    data = [i for i, line in enumerate(lines) if line.startswith(b"data:")]
    first = lines[data[0]]
    payload = json.dumps(root, separators=(",", ":")).encode()
    lines[data[0]] = b"data: " + payload + first[len(first.rstrip(b"\r\n")):]
    for i in data[1:]:
        lines[i] = b""
    return b"".join(lines)


def _classify(frame: bytes) -> tuple[str, bytes]:
    name, payload = _sse_event_payload(frame.replace(b"\r\n", b"\n").replace(b"\r", b"\n").rstrip(b"\n"))
    if payload == b"[DONE]":
        return "commit", frame
    if payload is None:
        return "wait", frame
    try:
        root = json.loads(payload)
    except (UnicodeDecodeError, ValueError):
        return "wait", frame
    if not isinstance(root, dict):
        return "wait", frame
    kind = root.get("type") if isinstance(root.get("type"), str) else name
    response = root.get("response") if isinstance(root.get("response"), dict) else {}
    if (
        kind in {"error", "response.failed", "response.incomplete"}
        or root.get("status") == "failed" or root.get("error")
        or response.get("error") or response.get("status") in ("failed", "incomplete")
    ):
        return "discard", _without_failed_tail(frame, root, response)
    item = root.get("item")
    if kind in {"response.output_item.added", "response.output_item.done"} and isinstance(item, dict):
        if item.get("type") == "reasoning":
            return "hold", frame
    if kind.startswith("response.reasoning_"):
        return "hold", frame
    return ("commit" if _sse_event_commits_response(root, name) else "wait"), frame


def _frames(pending: bytearray, chunk: bytes | None) -> Iterator[bytes]:
    """Retain the original wire bytes. Only rescan a possible split separator."""
    if chunk is None:
        if pending:
            yield bytes(pending)
        return
    offset = max(0, len(pending) - 3)
    pending.extend(chunk)
    start = 0
    for match in _EVENT_END.finditer(pending, offset):
        end = match.end()
        if end == len(pending) and pending.endswith(b"\r"):
            # The final CR may still acquire an LF in the following block.
            break
        yield bytes(pending[start:end])
        start = end
    del pending[:start]


class _ReasoningRun:
    """Keep short runs in memory and roll larger runs onto an auto-deleted file."""

    def __init__(self, memory_limit: int, wait_for_io: Callable[[Awaitable[Any]], Awaitable[Any]]) -> None:
        self.file = tempfile.SpooledTemporaryFile(max_size=memory_limit)
        self.remaining = memory_limit
        self.wait_for_io = wait_for_io

    async def append(self, frame: bytes) -> None:
        self.remaining -= len(frame)
        if self.remaining >= 0:
            self.file.write(frame)
        else:
            await self.wait_for_io(asyncio.to_thread(self.file.write, frame))

    async def replay(self) -> AsyncIterator[bytes]:
        if self.remaining >= 0:
            self.file.seek(0)
            yield self.file.read()
            return
        await self.wait_for_io(asyncio.to_thread(self.file.seek, 0))
        while part := await self.wait_for_io(asyncio.to_thread(self.file.read, 128 * 1024)):
            yield part


async def defer_reasoning(
    chunk: bytes,
    stream: AsyncIterator[bytes],
    *,
    memory_limit: int,
    on_reasoning: Callable[[], None] | None,
    wait_for_io: Callable[[Awaitable[Any]], Awaitable[Any]],
) -> AsyncIterator[bytes]:
    """Delay each uncommitted reasoning run, not the entire response.

    Clients persist output_item.done even on failure. Neither a chunk boundary
    nor the preflight byte limit is evidence of a usable result. The spool is
    private to this attempt; close it even on cancellation during disk I/O.
    """
    held = None
    pending = bytearray()
    try:
        while True:
            if (
                chunk and held is None and not pending and chunk.endswith((b"\n\n", b"\r\n\r\n"))
                and b"reasoning" not in chunk and b"\\u" not in chunk
            ):
                # Most text chunks need neither parsing nor re-chunking.
                yield chunk
            else:
                for frame in _frames(pending, chunk):
                    action, frame = _classify(frame)
                    if held is None and action == "hold":
                        held = _ReasoningRun(memory_limit, wait_for_io)
                        if on_reasoning is not None:
                            on_reasoning()
                    if held is not None:
                        if action in ("hold", "wait"):
                            await held.append(frame)
                            continue
                        if action == "commit":
                            async for part in held.replay():
                                yield part
                        held.file.close()
                        held = None
                    yield frame
            if chunk is None:
                break
            chunk = await anext(stream, None)
    finally:
        if held is not None:
            held.file.close()
        close = getattr(stream, "aclose", None)
        if close is not None:
            await close()
