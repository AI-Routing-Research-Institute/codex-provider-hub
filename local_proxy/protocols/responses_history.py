"""History transformations applied only to Responses sending copies."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Mapping


CONVERSATION_TURN_LIMIT = 99
TURN_LIMIT_DEFAULTS = {
    "conversation_turn_limit_enabled": False,
    "conversation_turn_limit_count": CONVERSATION_TURN_LIMIT,
    "conversation_turn_limit_mode": "delete",
}


def turn_limit_preferences(values: Mapping[str, Any], *, strict: bool = False) -> dict[str, Any]:
    """Keep partial updates partial. Ignore corrupt saved values, reject invalid API writes."""
    result = {}
    for key in TURN_LIMIT_DEFAULTS:
        if key not in values:
            continue
        value = values[key]
        if key == "conversation_turn_limit_enabled":
            valid = isinstance(value, bool)
            message = "历史对话轮次限制设置必须是布尔值"
        elif key == "conversation_turn_limit_count":
            valid = type(value) is int and 1 <= value <= 2**53 - 1
            message = "历史轮次上限必须是正整数"
        else:
            valid = value in ("compact", "delete")
            message = "历史处理方式必须是自动压缩或自动删除"
        if valid:
            result[key] = value
        elif strict:
            raise ValueError(message)
    return result


@dataclass(frozen=True)
class ConversationTurnLimit:
    count: int
    mode: str

    @classmethod
    def from_settings(cls, settings: Mapping[str, Any] | None) -> ConversationTurnLimit | None:
        if not settings or settings.get("conversation_turn_limit_enabled") is not True:
            return None
        values = {**TURN_LIMIT_DEFAULTS, **turn_limit_preferences(settings)}
        return cls(values["conversation_turn_limit_count"], values["conversation_turn_limit_mode"])


# Client-executed tools have separate call/result items. Hosted tools are
# self-contained assistant items and do not need a synthetic result.
_TOOL_OUTPUT_TYPES = {
    "function_call": "function_call_output",
    "custom_tool_call": "custom_tool_call_output",
    "computer_call": "computer_call_output",
    "local_shell_call": "local_shell_call_output",
    "shell_call": "shell_call_output",
    "apply_patch_call": "apply_patch_call_output",
    "mcp_approval_request": "mcp_approval_response",
}
_TOOL_CALL_TYPES = {output: call for call, output in _TOOL_OUTPUT_TYPES.items()}
_ASSISTANT_TYPES = frozenset(_TOOL_OUTPUT_TYPES) | {
    "reasoning", "web_search_call", "file_search_call", "code_interpreter_call",
    "image_generation_call", "mcp_call", "mcp_list_tools",
}


def _history_root(payload: bytes) -> dict[str, Any] | None:
    """Parse the explicit history for normal and compaction sending copies."""
    try:
        root = json.loads(payload)
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(root, dict) or not isinstance(root.get("input"), list):
        return None
    return root


def _remove_history_items(root: dict[str, Any], removed_indexes: set[int]) -> bytes:
    items = root["input"]
    removed_ids = {
        items[index]["id"] for index in removed_indexes
        if isinstance(items[index], dict) and isinstance(items[index].get("id"), str)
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


def recover_oversized_history(payload: bytes, *, expected: bytes | None = None) -> tuple[bytes, bytes] | None:
    """Build a smaller sending copy after HTTP 413, never edit a rollout.

    Old Codex reconnects can leave a run of opaque items, sometimes interleaved
    with completed progress messages. No individual item proves a failure.
    Only consider repeated large items in a *previous*, tool-free user turn.
    Reuse a confirmed repair only for the identical affected history.
    """
    if len(payload) < 512 * 1024:
        return None
    root = _history_root(payload)
    if not root or root.get("previous_response_id"):
        return None
    items = root["input"]
    if any(not isinstance(item, dict) or item.get("type") == "item_reference" for item in items):
        return None
    questions = [i for i, item in enumerate(items) if _item_role(item) == "user"]
    removed = set()
    digest = hashlib.sha256()
    for start, end in zip(questions, questions[1:]):
        candidates = []
        for index in range(start + 1, end):
            item = items[index]
            if item.get("type", "message") == "message" and _item_role(item) in ("assistant", "developer", "system"):
                continue
            encrypted = item.get("encrypted_content")
            if (item.get("type") != "reasoning" or item.get("summary") or item.get("content")
                    or not isinstance(encrypted, str) or len(encrypted) < 256 * 1024):
                # Tools, unknown items or mixed visible reasoning: skip this turn.
                break
            if candidates:
                # Two failure shapes: adjacent items, or one assistant message
                # completed between them. Never bridge instructions or answers.
                gap = index - candidates[-1]
                if gap > 2 or (gap == 2 and (
                    _item_role(items[index - 1]) != "assistant"
                    or items[index - 1].get("phase") not in ("commentary", "final_answer")
                )):
                    break
            candidates.append(index)
        else:
            if len(candidates) >= 2:
                removed.update(candidates)
                for item in items[start:end]:
                    digest.update(json.dumps(item, separators=(",", ":"), sort_keys=True).encode())
    signature = digest.digest()
    if not removed or (expected is not None and expected != signature):
        return None
    try:
        smaller = _remove_history_items(root, removed)
    except (UnicodeError, ValueError, RecursionError):
        return None
    return (smaller, signature) if len(smaller) < len(payload) else None


def _item_role(item: Any) -> str:
    if not isinstance(item, dict):
        return "unknown"
    kind = item.get("type", "message")
    if kind == "message":
        role = item.get("role")
        return role if role in ("assistant", "user", "system", "developer", "tool") else "unknown"
    if not isinstance(kind, str):
        return "unknown"
    if kind in _ASSISTANT_TYPES:
        return "assistant"
    if kind in _TOOL_CALL_TYPES:
        return "tool"
    return "unknown"


def _history_roles(items: list[Any]) -> list[str]:
    # References to locally supplied items take the same role. Unresolvable or
    # ambiguous references remain opaque boundaries; never guess their content.
    roles = [_item_role(item) for item in items]
    by_id: dict[str, set[str]] = {}
    for item, role in zip(items, roles):
        if isinstance(item, dict) and item.get("type") != "item_reference" and isinstance(item.get("id"), str):
            by_id.setdefault(item["id"], set()).add(role)
    for index, item in enumerate(items):
        if isinstance(item, dict) and item.get("type") == "item_reference" and isinstance(item.get("id"), str):
            resolved = by_id.get(item["id"], set())
            if len(resolved) == 1:
                roles[index] = next(iter(resolved))
    return roles


def count_conversation_turns(items: list[Any]) -> int:
    """Estimate model replies by contiguous assistant runs, including tool cycles."""
    roles = _history_roles(items)
    return sum(role == "assistant" and (index == 0 or roles[index - 1] != "assistant")
               for index, role in enumerate(roles))


def limit_conversation_history(
    payload: bytes, headers: Mapping[str, str], limit: int = CONVERSATION_TURN_LIMIT,
) -> bytes | None:
    """Drop old history from the sending copy, keeping the newest assistant runs.

    Keep system/developer instructions and the question preceding the retained
    replies. Unknown items are preserved as opaque boundaries. Compaction uses
    the same limit; histories already below it retain their original bytes.
    """
    root = _history_root(payload)
    if root is None:
        return None
    result = None
    while True:
        trimmed = _trim_conversation_root(root, limit)
        if trimmed is None:
            return result
        # Removing a duplicate id can resolve a previously ambiguous reference
        # into an assistant item. Recount the mutated root before returning.
        result = trimmed


def _trim_conversation_root(root: dict[str, Any], limit: int) -> bytes | None:
    items = root["input"]
    roles = _history_roles(items)
    starts = [index for index, role in enumerate(roles)
              if role == "assistant" and (index == 0 or roles[index - 1] != "assistant")]
    if len(starts) <= limit:
        return None
    cutoff = starts[-limit]
    # Keep the concrete question, so removing its old reference cannot also
    # discard the only copy of the question from the outgoing request.
    question = next((index for index in range(cutoff - 1, -1, -1)
                     if roles[index] == "user" and items[index].get("type") != "item_reference"), None)
    removed = {index for index in range(cutoff)
               if roles[index] in ("assistant", "tool", "user") and index != question}

    # Match occurrences rather than treating a reused call_id as one giant pair.
    # A pair crossing the cutoff is deleted together, even for parallel tools.
    calls: dict[tuple[str, str], list[int]] = {}
    outputs: dict[tuple[str, str], list[int]] = {}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        call_id = item.get("call_id")
        # MCP approval responses refer to the request's item id.
        if kind == "mcp_approval_request":
            call_id = item.get("id")
        elif kind == "mcp_approval_response":
            call_id = item.get("approval_request_id")
        if not isinstance(kind, str) or not isinstance(call_id, str) or not call_id:
            continue
        if kind in _TOOL_OUTPUT_TYPES:
            calls.setdefault((kind, call_id), []).append(index)
        elif kind in _TOOL_CALL_TYPES:
            outputs.setdefault((_TOOL_CALL_TYPES[kind], call_id), []).append(index)
    for key, call_indexes in calls.items():
        for call, output in zip(call_indexes, outputs.get(key, [])):
            if call in removed or output in removed:
                removed.update((call, output))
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
