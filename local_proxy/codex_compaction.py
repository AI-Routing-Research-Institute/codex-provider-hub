"""Resolve Codex's native compaction threshold offline, only near the history limit."""

from __future__ import annotations

import json
import re
import tomllib
from functools import cache
from pathlib import Path
from typing import Any, Mapping

from local_proxy.codex_sessions import codex_home
from local_proxy.session_attribution import request_context


def is_compaction_request(context: Mapping[str, Any], body: Mapping[str, Any]) -> bool:
    # Codex can also compact via /responses with turn metadata in the body.
    metadata = body.get("client_metadata")
    return (
        context.get("request_kind") == "compaction"
        or body.get("request_kind") == "compaction"
        or isinstance(metadata, dict) and (
            metadata.get("request_kind") == "compaction"
            or request_context(metadata).get("request_kind") == "compaction"
        )
    )


@cache
def _catalog() -> dict[str, Any]:
    return json.loads(Path(__file__).with_name("codex_model_limits.json").read_text(encoding="utf-8"))


def _model_limits(model: str, catalog: dict[str, Any]) -> dict[str, int]:
    # models-manager/src/manager.rs matches the longest prefix first, then
    # allows a single provider namespace. model_info.rs supplies the fallback.
    models = catalog["models"]
    slug = max((key for key in models if model.startswith(key)), key=len, default=None)
    if slug is None and re.fullmatch(r"[a-zA-Z0-9_-]+/[^/]+", model):
        return _model_limits(model.split("/", 1)[1], catalog)
    return models.get(slug, catalog["fallback"])


def _positive(value: Any, default: int) -> int:
    return value if type(value) is int and 0 < value < 2**63 else default


def _budget_buffer(config: dict[str, Any], limits: dict[str, int]) -> int:
    features = config.get("features")
    budget = features.get("token_budget") if isinstance(features, dict) else None
    if budget is True:
        return limits.get("auto_compact_fallback_buffer_tokens", 0)
    if not isinstance(budget, dict) or budget.get("enabled") is not True:
        return 0
    if budget.keys() <= {"enabled", "use_history_notes_extension", "context_window_as_tool_output"}:
        return limits.get("auto_compact_fallback_buffer_tokens", 0)
    prompt = budget.get("auto_compact_fallback_prompt")
    if isinstance(prompt, str) and prompt.strip():
        return _positive(budget.get("auto_compact_fallback_buffer_tokens"), 0)
    return 0


def compaction_threshold(model: str) -> int | None:
    """Apply Codex's ModelInfo and session/context_window.rs checks without a version gate."""
    try:
        config = tomllib.loads((codex_home() / "config.toml").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError, RuntimeError):
        config = {}
    try:
        catalog = _catalog()
        limits = _model_limits(model, catalog)
        window = _positive(config.get("model_context_window"), limits["context_window"])
        window = min(window, limits.get("max_context_window", window))
        usable = window * catalog["effective_context_window_percent"] // 100
    except (OSError, ValueError, KeyError, TypeError):
        # A missing bundle must not interrupt forwarding.
        return None
    if config.get("model_auto_compact_token_limit_scope") == "body_after_prefix":
        # The proxy cannot see the prefix baseline. The full-window check is independent.
        return usable
    limit = _positive(config.get("model_auto_compact_token_limit"), window * 9 // 10)
    return min(usable, min(limit, window * 9 // 10) + _budget_buffer(config, limits))
