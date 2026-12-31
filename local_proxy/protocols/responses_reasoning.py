"""Keep uncommitted Responses reasoning out of the client's replayable history."""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from time import monotonic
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


def _truncated_function(item: dict[str, Any]) -> bool:
    """Only an explicitly unfinished client function with unusable arguments is safe to discard."""
    if item.get("type") != "function_call" or item.get("status") not in (
        "incomplete", "failed", "cancelled", "in_progress",
    ):
        return False
    arguments = item.get("arguments")
    if arguments is None:
        return True
    if isinstance(arguments, str):
        try:
            json.loads(arguments)
        except ValueError:
            return True
    return False


def _actionable_item(item: dict[str, Any]) -> bool:
    kind = item.get("type")
    if kind == "message":
        content = item.get("content")
        return isinstance(content, list) and any(
            isinstance(part, dict) and any(
                isinstance(part.get(key), str) and _VISIBLE.search(part[key]) for key in ("text", "refusal")
            )
            for part in content
        )
    return isinstance(kind, str) and (kind.endswith("_call") or kind == "mcp_approval_request")


def _confirmed_item(item: Any) -> bool:
    return isinstance(item, dict) and item.get("status") in (None, "completed") and _actionable_item(item)


def _sse_event_commits_response(root: dict[str, Any], event_name: str) -> bool:
    """Stop transparent replay. This does NOT authorize saving reasoning."""
    event_type = root.get("type") if isinstance(root.get("type"), str) else event_name
    if event_type in {"response.output_text.delta", "response.refusal.delta"}:
        # Inspect the delta only. Forward the original bytes, including indentation.
        delta = root.get("delta")
        return not isinstance(delta, str) or bool(_VISIBLE.search(delta))
    if event_type in {"response.output_text.done", "response.refusal.done"}:
        text = root.get("text" if event_type == "response.output_text.done" else "refusal")
        return isinstance(text, str) and bool(_VISIBLE.search(text))
    if event_type == "response.output_item.added":
        # Hosted tools can already be executing. Client functions, in contrast,
        # are still collecting arguments and cannot run until delivered.
        item = root.get("item")
        kind = item.get("type") if isinstance(item, dict) else None
        return isinstance(kind, str) and kind.endswith("_call") and kind not in ("function_call", "custom_tool_call")
    if event_type == "response.output_item.done":
        item = root.get("item")
        return isinstance(item, dict) and _actionable_item(item) and not _truncated_function(item)
    return event_type in {
        "error",
        "response.completed",
        "response.failed",
        "response.incomplete",
    }


def _without_failed_tail(frame: bytes, root: dict[str, Any], pending_messages: int) -> bytes:
    # A provider can repeat the pending items in the failure snapshot, followed
    # by an empty message or truncated tool. Don't touch earlier valid history.
    response = root.get("response")
    output = response.get("output") if isinstance(response, dict) else None
    if not isinstance(output, list):
        return frame
    start = len(output)
    while start:
        item = output[start - 1]
        if _confirmed_item(item):
            if item.get("type") != "message" or not pending_messages:
                break
            pending_messages -= 1
        start -= 1
    tail = [item for item in output[start:] if not (isinstance(item, dict) and item.get("type") == "reasoning")]
    if len(tail) == len(output) - start:
        return frame
    output[start:] = tail
    return _replace_data(frame, root)


def _replace_data(frame: bytes, root: dict[str, Any]) -> bytes:
    lines = frame.splitlines(keepends=True)
    data = [i for i, line in enumerate(lines) if line.startswith(b"data:")]
    first = lines[data[0]]
    payload = json.dumps(root, separators=(",", ":")).encode()
    lines[data[0]] = b"data: " + payload + first[len(first.rstrip(b"\r\n")):]
    for i in data[1:]:
        lines[i] = b""
    return b"".join(lines)


def _decode_frame(frame: bytes) -> tuple[str, dict[str, Any]]:
    name, payload = _sse_event_payload(frame.replace(b"\r\n", b"\n").replace(b"\r", b"\n").rstrip(b"\n"))
    if payload == b"[DONE]":
        return "[DONE]", {}
    if payload is None:
        return "", {}
    try:
        root = json.loads(payload)
    except (UnicodeDecodeError, ValueError):
        return "", {}
    if not isinstance(root, dict):
        return "", {}
    return root.get("type") if isinstance(root.get("type"), str) else name, root


def _classify(kind: str, root: dict[str, Any]) -> str:
    response = root.get("response") if isinstance(root.get("response"), dict) else {}
    if (
        kind in {"[DONE]", "error", "response.failed", "response.incomplete"}
        or root.get("status") == "failed" or root.get("error")
        or response.get("error") or response.get("status") in ("failed", "incomplete")
    ):
        return "discard"
    if kind == "response.completed":
        return "commit"
    item = root.get("item")
    if isinstance(item, dict):
        if item.get("type") == "reasoning" and (
            kind == "response.output_item.done"
            or (kind == "response.output_item.added" and item.get("encrypted_content"))
        ):
            return "hold"
        if kind == "response.output_item.done":
            if _truncated_function(item):
                return "skip"
            if item.get("type") == "message" and _actionable_item(item):
                return "message"
            if _confirmed_item(item):
                # Deliver actionable tool calls exactly once, with their context.
                return "commit"
    # Summary deltas, live text and tool arguments are not replayable history.
    # Forward them without flushing any preceding output_item.done(reasoning).
    return "live"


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
        self.next_sequence: int | None = None
        self.reordered = False
        self.messages = 0

    def ordered(self, frame: bytes, root: dict[str, Any]) -> bytes:
        # Live text can overtake a deferred done item. Reuse sequence slots only
        # within this run; do not rewrite unnumbered events or unrelated fields.
        if self.next_sequence is None or not isinstance(root.get("sequence_number"), int):
            return frame
        self.reordered = True
        root["sequence_number"] = self.next_sequence
        self.next_sequence += 1
        return _replace_data(frame, root)

    async def append(self, frame: bytes) -> None:
        self.remaining -= len(frame)
        if self.remaining >= 0:
            self.file.write(frame)
        else:
            await self.wait_for_io(asyncio.to_thread(self.file.write, frame))

    async def replay(self) -> AsyncIterator[bytes]:
        if not self.reordered:
            async for part in self._read():
                yield part
            return
        pending = bytearray()
        async for part in self._read():
            for frame in _frames(pending, part):
                yield self.ordered(frame, _decode_frame(frame)[1])
        for frame in _frames(pending, None):
            yield self.ordered(frame, _decode_frame(frame)[1])

    async def _read(self) -> AsyncIterator[bytes]:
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
    on_reasoning: Callable[[], bool] | None,
    wait_for_io: Callable[[Awaitable[Any]], Awaitable[Any]],
) -> AsyncIterator[bytes]:
    """Delay each uncommitted reasoning run, not the entire response.

    Clients persist output_item.done even on failure. Neither a chunk boundary
    nor the preflight byte limit is evidence of a usable result. The spool is
    private to this attempt; close it even on cancellation during disk I/O.
    """
    held = None
    last_forwarded = monotonic()
    pending = bytearray()
    try:
        while True:
            if (
                chunk and held is None and not pending and chunk.endswith((b"\n\n", b"\r\n\r\n"))
                and b"reasoning" not in chunk and b"function_call" not in chunk and b"\\u" not in chunk
            ):
                # Most text chunks need neither parsing nor re-chunking.
                last_forwarded = monotonic()
                yield chunk
            else:
                for frame in _frames(pending, chunk):
                    kind, root = _decode_frame(frame)
                    action = _classify(kind, root)
                    if action == "skip":
                        continue
                    # EOF can leave a valid-looking JSON object without an SSE
                    # blank line. The client cannot dispatch it as a completed item.
                    if chunk is None and held is not None and action != "discard" and not _EVENT_END.search(frame[-4:]):
                        continue
                    # Codex saves both done frames before it knows whether the
                    # response succeeded. Stream text live, but keep the paired
                    # completion records in output order until a real commit.
                    if held is not None and action == "message":
                        held.messages += int(_confirmed_item(root.get("item")))
                        action = "hold"
                    if action == "hold":
                        new_run = held is None
                        if held is None:
                            held = _ReasoningRun(memory_limit, wait_for_io)
                            if isinstance(root.get("sequence_number"), int):
                                held.next_sequence = root["sequence_number"]
                        await held.append(frame)
                        # Reflect actual encrypted-item arrivals, never a timer.
                        # Preflight may have ended mid-run on a live text delta.
                        now = monotonic()
                        quiet = now - last_forwarded >= 0.5
                        if on_reasoning is not None and (new_run or quiet):
                            streaming = on_reasoning()
                            if quiet:
                                last_forwarded = now
                                if streaming:
                                    yield b'data: {"type":"response.in_progress"}\n\n'
                        continue
                    if action == "discard":
                        frame = _without_failed_tail(frame, root, held.messages if held else 0)
                    if held is not None:
                        if action == "live":
                            frame = held.ordered(frame, root)
                        else:
                            if action == "commit":
                                async for part in held.replay():
                                    yield part
                            held.file.close()
                            held = None
                    last_forwarded = monotonic()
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
