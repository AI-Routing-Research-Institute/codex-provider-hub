"""History transformations applied only to Responses sending copies."""

from __future__ import annotations

import json
import re
from typing import Any, Mapping


REASONING_HISTORY_LIMIT = 260
TOOL_HISTORY_LIMIT = 85
HISTORY_LIMIT_MAX = 100000


def validate_history_limit(value: Any, label: str = "历史保留数量") -> int:
    if type(value) is not int or not 1 <= value <= HISTORY_LIMIT_MAX:
        raise ValueError(f"{label}必须是 1 到 {HISTORY_LIMIT_MAX} 之间的整数")
    return value


_TOOL_OUTPUT_TYPES = {
    "function_call": "function_call_output",
    "custom_tool_call": "custom_tool_call_output",
}
_TOOL_CALL_TYPES = {output: call for call, output in _TOOL_OUTPUT_TYPES.items()}


def _history_root(payload: bytes, headers: Mapping[str, str]) -> dict[str, Any] | None:
    """Both history limits leave compaction requests unchanged."""
    try:
        root = json.loads(payload)
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(root, dict) or not isinstance(root.get("input"), list):
        return None
    client_metadata = root.get("client_metadata")
    metadata_sources = [headers]
    if isinstance(client_metadata, dict):
        metadata_sources.append(client_metadata)
    for source in metadata_sources:
        if source.get("request_kind") == "compaction":
            return None
        raw = next((v for k, v in source.items() if k.lower() == "x-codex-turn-metadata"), None)
        if isinstance(raw, str):
            try:
                metadata = json.loads(raw)
            except ValueError:
                continue
            if isinstance(metadata, dict) and metadata.get("request_kind") == "compaction":
                return None
    return root


def _remove_history_items(root: dict[str, Any], removed_indexes: set[int]) -> bytes:
    items = root["input"]
    removed_ids = {
        items[index]["id"] for index in removed_indexes
        if isinstance(items[index].get("id"), str)
    }
    retained_ids = {
        item["id"] for index, item in enumerate(items)
        if index not in removed_indexes and isinstance(item, dict)
        and item.get("type") != "item_reference" and isinstance(item.get("id"), str)
    }
    removed_ids -= retained_ids
    root["input"] = [
        item for index, item in enumerate(items)
        if index not in removed_indexes
        and not (isinstance(item, dict) and item.get("type") == "item_reference"
                 and isinstance(item.get("id"), str) and item["id"] in removed_ids)
    ]
    return json.dumps(root, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def limit_reasoning_history(payload: bytes, headers: Mapping[str, str], *, limit: int = REASONING_HISTORY_LIMIT) -> bytes | None:
    """Trim only the sending copy; compaction must see the complete history."""
    limit = validate_history_limit(limit)
    root = _history_root(payload, headers)
    if root is None:
        return None
    reasoning_indexes = [
        index for index, item in enumerate(root["input"])
        if isinstance(item, dict) and item.get("type") == "reasoning"
    ]
    if len(reasoning_indexes) <= limit:
        return None
    return _remove_history_items(root, set(reasoning_indexes[:-limit]))


def limit_tool_history(payload: bytes, headers: Mapping[str, str], *, limit: int = TOOL_HISTORY_LIMIT) -> bytes | None:
    """Keep the configured number of complete tool pairs, preserving pending items."""
    limit = validate_history_limit(limit)
    root = _history_root(payload, headers)
    if root is None:
        return None
    calls: dict[tuple[str, str], list[int]] = {}
    outputs: dict[tuple[str, str], list[int]] = {}
    for index, item in enumerate(root["input"]):
        if not isinstance(item, dict):
            continue
        kind, call_id = item.get("type"), item.get("call_id")
        if not isinstance(kind, str) or not isinstance(call_id, str) or not call_id.strip():
            continue
        if kind in _TOOL_OUTPUT_TYPES:
            calls.setdefault((kind, call_id), []).append(index)
        elif kind in _TOOL_CALL_TYPES:
            outputs.setdefault((_TOOL_CALL_TYPES[kind], call_id), []).append(index)
    complete = sorted((key for key in calls if key in outputs), key=lambda key: calls[key][-1])
    if len(complete) <= limit:
        return None
    removed = {index for key in complete[:-limit] for index in calls[key] + outputs[key]}
    return _remove_history_items(root, removed)


# The DeepSeek Responses bridge uses a UUID plus an output index as its
# reasoning token. It is not a GPT encrypted reasoning item. Removing just
# encrypted_content or just content still produces HTTP 400 on replay.
_BRIDGE_REASONING_TOKEN = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}-[0-9]+",
    re.IGNORECASE,
)


def _is_bridge_reasoning(item: Any) -> bool:
    if not isinstance(item, dict) or item.get("type") != "reasoning":
        return False
    token = item.get("encrypted_content")
    content = item.get("content")
    return (
        isinstance(token, str)
        and _BRIDGE_REASONING_TOKEN.fullmatch(token) is not None
        and isinstance(content, list)
        and any(isinstance(part, dict) and part.get("type") == "reasoning_text" for part in content)
    )


def normalize_deepseek_history(payload: bytes, *, model: str) -> bytes | None:
    """Return a sending copy without known bridge reasoning, or None unchanged.

    Use the model for the current attempt, after explicit mapping. DeepSeek
    continuations keep their own reasoning state. Never touch persisted history
    or infer validity from ciphertext length alone.
    """
    if not model.casefold().startswith("gpt-"):
        return None
    # Most requests do not contain this third-party plaintext reasoning format.
    if b"reasoning_text" not in payload:
        return None
    try:
        root = json.loads(payload)
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(root, dict) or not isinstance(root.get("input"), list):
        return None
    items = root["input"]
    removed_ids = {
        item["id"] for item in items if _is_bridge_reasoning(item)
        and isinstance(item.get("id"), str)
    }
    root["input"] = [
        item for item in items
        if not _is_bridge_reasoning(item)
        and not (isinstance(item, dict) and item.get("type") == "item_reference"
                 and isinstance(item.get("id"), str) and item["id"] in removed_ids)
    ]
    if len(root["input"]) == len(items):
        return None
    return json.dumps(root, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
