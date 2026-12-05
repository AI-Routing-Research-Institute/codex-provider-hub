"""History transformations applied only to Responses sending copies."""

from __future__ import annotations

import json
import re
from typing import Any, Mapping


REASONING_HISTORY_LIMIT = 300


def limit_reasoning_history(payload: bytes, headers: Mapping[str, str]) -> bytes | None:
    """Trim only the sending copy; compaction must see the complete history."""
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
    items = root["input"]
    reasoning_indexes = [
        index for index, item in enumerate(items)
        if isinstance(item, dict) and item.get("type") == "reasoning"
    ]
    if len(reasoning_indexes) <= REASONING_HISTORY_LIMIT:
        return None
    removed_indexes = set(reasoning_indexes[:-REASONING_HISTORY_LIMIT])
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
