"""Read reasoning metadata for the request list without changing the payload."""

from dataclasses import dataclass
from typing import Any, Mapping

from local_proxy.session_attribution import request_context, safe_text


@dataclass(frozen=True)
class RequestReasoning:
    effort: str | None = None
    update: str | None = None
    mode: str | None = None
    override: str | None = None


def normalize_effort(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return safe_text(value.strip()[:40])


def explicit_codex_client(root: dict, headers: Mapping[str, str]) -> bool:
    """A thread ID alone is not evidence of the Codex reconnect protocol."""
    originator = headers.get("originator", "").strip().casefold()
    metadata = root.get("client_metadata")
    if not originator and isinstance(metadata, dict) and isinstance(metadata.get("originator"), str):
        originator = metadata["originator"].strip().casefold()
    if originator:
        return originator.startswith("codex ") or originator in {
            "codex_cli_rs", "codex-tui", "codex_vscode", "codex_atlas", "codex_chatgpt_desktop",
            "codex_exec", "codex-exec",
        }
    agent = headers.get("user-agent", "").casefold()
    return agent.startswith(("codex desktop/", "codex_cli_rs/", "codex-tui/", "codex_vscode/"))


def _codex_client(root: dict, headers: Mapping[str, str]) -> bool:
    explicit = explicit_codex_client(root, headers)
    if explicit or headers.get("originator", "").strip():
        return explicit
    if request_context(headers).get("thread_id"):
        return True
    metadata = root.get("client_metadata")
    return isinstance(metadata, dict) and bool(request_context(metadata).get("thread_id"))


def _persistent_deadline(reasoning: dict) -> bool:
    experimental = reasoning.get("experimental")
    if not isinstance(experimental, dict):
        return False
    persistent = experimental.get("persistent")
    return isinstance(persistent, dict) and persistent.get("deadline") == "24h"


def request_reasoning(root: dict, responses_headers: Mapping[str, str] | None) -> RequestReasoning:
    reasoning = root.get("reasoning")
    if not isinstance(reasoning, dict):
        reasoning = {}
    nested = normalize_effort(reasoning.get("effort"))
    original = nested or normalize_effort(root.get("reasoning_effort"))
    if responses_headers is None:
        return RequestReasoning(original)

    # Codex can leave the original effort at the root throughout a conversation.
    # Later updates for other settings do not supersede a reasoning update.
    update = None
    items = root.get("input")
    if isinstance(items, list):
        for item in reversed(items):
            if not isinstance(item, dict) or item.get("type") != "configuration_update":
                continue
            config = item.get("reasoning")
            if isinstance(config, dict):
                update = normalize_effort(config.get("effort"))
                if update:
                    break

    effective = (update or nested or "").casefold()
    mode = None
    if not update and _persistent_deadline(reasoning):
        mode = "persistent"
    elif effective == "persistent" or (effective == "disabled" and _codex_client(root, responses_headers)):
        mode = "persistent"
    return RequestReasoning(original, update, mode)


def reasoning_tooltip(item: dict) -> str:
    original = item.get("reasoning_effort")
    update = item.get("reasoning_effort_update")
    override = item.get("reasoning_effort_override")
    if override:
        original_item = dict(item, reasoning_effort_override=None)
        return reasoning_tooltip(original_item) + f"\n角色指定：{override}"
    if update:
        return f"初始值：{original or '未指定'}\nconfiguration_update：{update}"
    if original:
        return f"请求原值：{original}"
    if item.get("reasoning_mode") == "persistent":
        return "reasoning.experimental.persistent.deadline = 24h"
    return "未指定推理强度"
