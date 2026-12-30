"""Optional Codex role overrides and the bundled official fixed-effort choices."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping


PROVIDER_ROLES = ("subagent", "compaction")
FIXED_EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")
# Fixed efforts from the official Responses model docs; Ultra and Persistent
# also require client behavior and cannot be enabled by rewriting an effort.
# https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/models-manager/models.json
# https://developers.openai.com/api/docs/models/gpt-6.1-terra
# https://developers.openai.com/api/docs/models/gpt-6-luna
_STANDARD_EFFORTS = FIXED_EFFORTS[1:]
MODEL_EFFORTS = {
    "gpt-6.3-astra": _STANDARD_EFFORTS,
    "gpt-6.2-sol": _STANDARD_EFFORTS,
    "gpt-6.1-terra": FIXED_EFFORTS,
    "gpt-6-luna": FIXED_EFFORTS,
    "gpt-6.2-astra": _STANDARD_EFFORTS,
    "gpt-6-astra": _STANDARD_EFFORTS,
    "gpt-6.1-sol": _STANDARD_EFFORTS,
    "gpt-6-sol": _STANDARD_EFFORTS,
}


def role_model_options() -> dict[str, Any]:
    return {
        "models": [
            {"model": model, "reasoning_efforts": list(efforts)}
            for model, efforts in MODEL_EFFORTS.items()
        ],
        "reasoning_efforts": list(FIXED_EFFORTS),
    }


@dataclass(frozen=True)
class RoleModelSettings:
    model: str | None = None
    reasoning_effort: str | None = None

    def as_dict(self) -> dict[str, str]:
        return {key: value for key, value in (
            ("model", self.model), ("reasoning_effort", self.reasoning_effort),
        ) if value is not None}

    def validate(self) -> None:
        if self.model is not None and self.model not in MODEL_EFFORTS:
            raise ValueError("请选择列表中的官方模型，或不指定模型")
        efforts = MODEL_EFFORTS.get(self.model, FIXED_EFFORTS)
        if self.reasoning_effort is not None and self.reasoning_effort not in efforts:
            raise ValueError("推理强度不受所选模型支持，请重新选择或不指定")


def normalize_role_model_settings(value: Any) -> dict[str, dict[str, str]]:
    if not isinstance(value, Mapping):
        return {}
    result = {}
    for role in PROVIDER_ROLES:
        entry = value.get(role)
        if not isinstance(entry, Mapping):
            continue
        model = entry.get("model")
        model = model.strip() if isinstance(model, str) else None
        if model not in MODEL_EFFORTS:
            model = None
        effort = entry.get("reasoning_effort")
        effort = effort.strip() if isinstance(effort, str) else None
        if effort not in MODEL_EFFORTS.get(model, FIXED_EFFORTS):
            effort = None
        settings = RoleModelSettings(model, effort).as_dict()
        if settings:
            result[role] = settings
    return result


def apply_role_model_settings(payload: bytes, settings: RoleModelSettings) -> bytes:
    """Modify only an upstream copy; leave inherited fields and other settings alone."""
    if not settings.model and not settings.reasoning_effort:
        return payload
    try:
        root = json.loads(payload)
    except (ValueError, RecursionError):
        return payload
    if not isinstance(root, dict):
        return payload
    if settings.model:
        root["model"] = settings.model
    if settings.reasoning_effort:
        effort = settings.reasoning_effort

        def override_reasoning(node: dict[str, Any]) -> None:
            reasoning = node.get("reasoning")
            reasoning = dict(reasoning) if isinstance(reasoning, dict) else {}
            reasoning["effort"] = effort
            experimental = reasoning.get("experimental")
            if isinstance(experimental, dict) and "persistent" in experimental:
                experimental = dict(experimental)
                experimental.pop("persistent")
                if experimental:
                    reasoning["experimental"] = experimental
                else:
                    reasoning.pop("experimental")
            node["reasoning"] = reasoning

        override_reasoning(root)
        # Responses uses reasoning.effort. Remove the legacy duplicate only when
        # an explicit role effort replaces it.
        root.pop("reasoning_effort", None)
        items = root.get("input")
        if isinstance(items, list):
            for item in items:
                if (isinstance(item, dict) and item.get("type") == "configuration_update"
                        and isinstance(item.get("reasoning"), dict)):
                    override_reasoning(item)
    # Only lone surrogates cannot encode as UTF-8. Escape them as JSON \uXXXX
    # sequences, leaving ordinary Unicode and already escaped backslashes intact.
    return json.dumps(root, ensure_ascii=False, separators=(",", ":")).encode("utf-8", errors="backslashreplace")
