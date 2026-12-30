"""Isolate an explicitly routed subagent's upstream identity on request copies."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping

from local_proxy.session_attribution import MAX_METADATA_CHARS, METADATA_HEADER, safe_text


def _identity(value: Any) -> str | None:
    text = safe_text(value)
    return text if text is not None and text == value and text.isascii() else None


def _metadata(raw: Any, *, bounded: bool = False) -> dict[str, Any] | None:
    if raw is None:
        return {}
    if not isinstance(raw, str) or (bounded and len(raw) > MAX_METADATA_CHARS):
        return None
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _replace_metadata_session(raw: str, thread_id: str) -> str:
    metadata = _metadata(raw)
    if metadata is None or "session_id" not in metadata or metadata["session_id"] == thread_id:
        return raw
    metadata["session_id"] = thread_id
    # Compatibility headers must stay ASCII, including arbitrary metadata text.
    return json.dumps(metadata, ensure_ascii=True, separators=(",", ":"))


@dataclass(frozen=True)
class SubagentSession:
    thread_id: str
    original_session_ids: frozenset[str]

    @classmethod
    def from_request(cls, headers: Mapping[str, str], body: Any) -> SubagentSession | None:
        if not isinstance(body, dict):
            return None
        incoming = {key.casefold(): value for key, value in headers.items()}
        client_metadata = body.get("client_metadata", {})
        if not isinstance(client_metadata, dict):
            return None
        turn = _metadata(incoming.get(METADATA_HEADER), bounded=True)
        # Codex keeps the larger tool inventory in body metadata, so the HTTP
        # header's 32 KiB cap does not apply to the already bounded request body.
        nested = _metadata(client_metadata.get(METADATA_HEADER))
        if turn is None or nested is None:
            return None

        thread_ids = set()
        session_ids = set()
        for source, thread_key, session_key in (
            (incoming, "thread-id", "session-id"),
            (turn, "thread_id", "session_id"),
            (client_metadata, "thread_id", "session_id"),
            (nested, "thread_id", "session_id"),
        ):
            for key, values in ((thread_key, thread_ids), (session_key, session_ids)):
                if key in source:
                    value = _identity(source[key])
                    if value is None:
                        return None
                    values.add(value)
        # Never use a parent/session ID as a fallback for a missing child ID,
        # or choose between conflicting wire and body thread identities.
        if len(thread_ids) != 1:
            return None
        return cls(thread_ids.pop(), frozenset(session_ids))

    def apply(self, headers: Mapping[str, str], payload: bytes) -> tuple[dict[str, str], bytes]:
        outgoing = {}
        for key, value in headers.items():
            if key.casefold() == "session-id":
                continue
            if key.casefold() == METADATA_HEADER:
                value = _replace_metadata_session(value, self.thread_id)
            outgoing[key] = value
        outgoing["session-id"] = self.thread_id
        return outgoing, self._apply_body(payload)

    def _apply_body(self, payload: bytes) -> bytes:
        try:
            body = json.loads(payload)
        except (ValueError, RecursionError):
            return payload
        if not isinstance(body, dict):
            return payload
        changed = False
        cache_key = body.get("prompt_cache_key")
        if isinstance(cache_key, str) and cache_key in self.original_session_ids and cache_key != self.thread_id:
            body["prompt_cache_key"] = self.thread_id
            changed = True
        metadata = body.get("client_metadata")
        if isinstance(metadata, dict):
            if "session_id" in metadata and metadata["session_id"] != self.thread_id:
                metadata["session_id"] = self.thread_id
                changed = True
            raw = metadata.get(METADATA_HEADER)
            if isinstance(raw, str):
                updated = _replace_metadata_session(raw, self.thread_id)
                if updated != raw:
                    metadata[METADATA_HEADER] = updated
                    changed = True
        if not changed:
            return payload
        return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8", errors="backslashreplace")
