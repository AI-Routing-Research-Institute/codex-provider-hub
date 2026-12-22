"""Claude settings, UI configuration, and protocol profile construction."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Mapping

from local_proxy.claude import load_claude_proxy_providers
from local_proxy.core import (
    DEFAULT_PORT,
    HealthStatusUrlStore,
    ProviderRouter,
    RecoveryHistoryStore,
    RetryPolicyStore,
    UsageStore,
    filter_self_referencing_providers,
    order_proxy_providers,
)
from local_proxy.paths import display_path
from local_proxy.background_debug import BackgroundRequestDebugStore
from local_proxy.protocols.claude_messages import ClaudeMessagesProtocol
from local_proxy.server import ProxyProfile
from local_proxy.status_upload import (
    StatusUploadManager,
    build_provider_upload_payload,
    provider_upload_preview,
)
from local_proxy.shared_settings import (
    PROTOCOL_SETTINGS_VERSION,
    data_directory,
    default_protocol_settings,
    load_protocol_settings,
    protocol_settings_path,
    protocol_usage_database_path,
    save_protocol_settings,
)
from local_proxy.transports.claude import ClaudeCurlClient


SETTINGS_VERSION = PROTOCOL_SETTINGS_VERSION


def settings_path() -> Path:
    return protocol_settings_path("claude")


def usage_database_path() -> Path:
    return protocol_usage_database_path("claude")


def default_settings() -> dict[str, Any]:
    return default_protocol_settings()


def load_settings(path: Path | None = None) -> dict[str, Any]:
    return load_protocol_settings(path or settings_path())


def save_settings(settings: dict[str, Any], path: Path | None = None) -> None:
    save_protocol_settings(settings, path or settings_path())


def claude_config_snippets(port: int = DEFAULT_PORT) -> dict[str, str]:
    base_url = f"http://127.0.0.1:{port}"
    return {
        "powershell": (
            f'$env:ANTHROPIC_BASE_URL = "{base_url}"\n'
            '$env:ANTHROPIC_API_KEY = "local-claude-proxy"\n'
        ),
        "bash": (
            f'export ANTHROPIC_BASE_URL="{base_url}"\n'
            'export ANTHROPIC_API_KEY="local-claude-proxy"\n'
        ),
    }


def claude_ui_config(port: int, root: Path | None = None) -> dict[str, Any]:
    data_root = (root or data_directory()).expanduser().resolve()
    return {
        "service_id": "claude",
        "display_name": "Claude Code 本地中转",
        "brand_mark": "CC",
        "client_name": "Claude Code",
        "protocol_label": "Messages · SSE",
        "proxy_url": f"http://127.0.0.1:{port}",
        "peer_console_label": "Codex 控制台",
        "peer_console_url": f"http://127.0.0.1:{port}/control/codex/",
        "config_endpoint": "/control/claude/api/claude-config",
        "control_base_path": "/control/claude",
        "config_button_label": "导入到 CCS",
        "config_location_label": "Claude Code 配置位置",
        "config_location_hint": "“导入到 CCS”会将本地中转注册为 Claude Code 供应商",
        "data_directory": display_path(data_root),
        "config_location": "~/.claude/settings.json",
        "restart_config_text": "端口和局域网设置重启后生效；端口变更时需重新导入到 CCS。",
        "copy_config_success_title": "Claude Code 配置已复制",
        "copy_config_success_detail": "在当前终端运行配置后启动 Claude Code。",
        "shutdown_client_name": "Claude Code",
        "provider_label": "Claude Code",
        "theme_storage_key": "local-proxy-theme",
        "features": {
            "usage_history": True,
            "session_routing": False,
            "status_upload": True,
            "full_request_logging": True,
        },
    }


def build_claude_profile(
    *,
    database: Path,
    port: int,
    data_root: Path | None = None,
    settings_data: dict[str, Any] | None = None,
    retry_policy_store: RetryPolicyStore | None = None,
    health_status_url_store: HealthStatusUrlStore | None = None,
    status_upload_manager: StatusUploadManager | None = None,
) -> ProxyProfile:
    root = (data_root or data_directory()).expanduser().resolve()
    active_settings_path = protocol_settings_path("claude", root)
    active_usage_path = protocol_usage_database_path("claude", root)
    request_debug_store = BackgroundRequestDebugStore(
        root / "claude-request-debug.sqlite3",
        service_id="claude",
    )
    settings = (
        dict(settings_data)
        if settings_data is not None
        else load_settings(active_settings_path)
    )
    settings_lock = threading.RLock()
    active_database_path = database.expanduser().resolve()

    def load_prepared_providers(source: Path) -> tuple:
        loaded = filter_self_referencing_providers(
            load_claude_proxy_providers(source),
            port,
        )
        with settings_lock:
            provider_order = tuple(settings.get("provider_order", ()))
        return order_proxy_providers(loaded, provider_order)

    def prepared_providers() -> tuple:
        with settings_lock:
            source = active_database_path
        return load_prepared_providers(source)

    providers = prepared_providers()
    selectable = tuple(
        provider for provider in providers if provider.compatible and provider.has_credentials
    )
    preferred_id = settings.get("selected_provider_id")
    if preferred_id not in {provider.provider_id for provider in selectable}:
        preferred_id = next(
            (provider.provider_id for provider in selectable if provider.is_cc_switch_current),
            selectable[0].provider_id if selectable else None,
        )
    eligible_backup_ids = tuple(
        provider_id
        for provider_id in settings.get("backup_provider_ids", ())
        if provider_id in {provider.provider_id for provider in selectable}
    )
    router = ProviderRouter(
        providers,
        current_provider_id=preferred_id,
        source_provider_overrides=settings.get("source_provider_overrides", {}),
        backup_provider_ids=eligible_backup_ids,
    )

    def persist(**changes: Any) -> None:
        with settings_lock:
            settings.update(changes, schema_version=SETTINGS_VERSION)
            save_settings(settings, active_settings_path)

    def persist_source_provider_override(source_id: str, provider_id: str | None) -> None:
        with settings_lock:
            overrides = dict(settings.get("source_provider_overrides", {}))
            if provider_id is None:
                overrides.pop(source_id, None)
            else:
                overrides.pop(source_id, None)
                overrides[source_id] = provider_id
                if len(overrides) > 1000:
                    overrides = dict(list(overrides.items())[-1000:])
            settings.update(source_provider_overrides=overrides, schema_version=SETTINGS_VERSION)
            save_settings(settings, active_settings_path)

    def apply_database(source: Path, loaded: tuple) -> None:
        nonlocal active_database_path
        with settings_lock:
            active_database_path = source
        current = router.current_provider()
        selected = router.replace_providers(
            loaded,
            preferred_id=current.provider_id if current else None,
        )
        if selected is not None and not (selected.compatible and selected.has_credentials):
            compatible = next(
                (
                    provider
                    for provider in loaded
                    if provider.compatible and provider.has_credentials
                ),
                None,
            )
            selected = router.select(compatible.provider_id) if compatible is not None else None
        selected_id = selected.provider_id if selected is not None else None
        if selected_id != settings.get("selected_provider_id"):
            persist(selected_provider_id=selected_id)

    def runtime_metadata() -> dict[str, Any]:
        with settings_lock:
            show_status_upload = settings.get("show_status_upload", True)
            show_monitor_management = settings.get("show_monitor_management", True)
            full_logging = settings.get("full_request_logging_enabled", False)
        return {
            "data_directory": display_path(root),
            "settings_file": display_path(active_settings_path),
            "usage_database": display_path(active_usage_path),
            "request_debug_database": display_path(request_debug_store.path),
            "claude_config_file": "~/.claude/settings.json",
            "show_status_upload": bool(show_status_upload),
            "show_monitor_management": bool(show_monitor_management),
            "full_request_logging_enabled": bool(full_logging),
            "request_debug_status": request_debug_store.status(),
        }

    def apply_runtime_preferences(payload: Mapping[str, Any]) -> None:
        changes = {}
        for field, label in (
            ("show_status_upload", "上传检测显示"),
            ("show_monitor_management", "监控管理菜单显示"),
            ("full_request_logging_enabled", "完整请求日志"),
        ):
            if field in payload:
                if not isinstance(payload[field], bool):
                    raise ValueError(label + "设置必须是布尔值")
                changes[field] = payload[field]
        if changes:
            persist(**changes)

    return ProxyProfile(
        service_id="claude",
        service_name="claude-local-proxy",
        router=router,
        upstream_client=ClaudeCurlClient(),
        protocol_adapter=ClaudeMessagesProtocol(),
        allowed_proxy_paths=frozenset({"messages", "messages/count_tokens"}),
        reload_providers=prepared_providers,
        on_source_provider_override_changed=persist_source_provider_override,
        on_provider_selected=lambda provider_id: persist(selected_provider_id=provider_id),
        hidden_provider_ids=settings.get("hidden_provider_ids", ()),
        backup_provider_ids=eligible_backup_ids,
        provider_order=settings.get("provider_order", ()),
        on_hidden_provider_ids_changed=lambda ids: persist(hidden_provider_ids=list(ids)),
        on_backup_provider_ids_changed=lambda ids: persist(backup_provider_ids=list(ids)),
        on_provider_order_changed=lambda ids: persist(provider_order=list(ids)),
        config_fragment=lambda: json.dumps(claude_config_snippets(port), ensure_ascii=False),
        retry_policy_store=retry_policy_store or RetryPolicyStore(),
        usage_store=UsageStore(active_usage_path),
        request_debug_store=request_debug_store,
        recovery_history_store=RecoveryHistoryStore(active_usage_path),
        health_status_url_store=health_status_url_store or HealthStatusUrlStore(),
        status_upload_manager=status_upload_manager,
        status_upload_preview=(
            lambda provider, models: provider_upload_preview(provider, "claude", models)
            if status_upload_manager is not None else None
        ),
        status_upload_payload=(
            lambda provider, models: build_provider_upload_payload(provider, "claude", models)
            if status_upload_manager is not None else None
        ),
        load_runtime_database=load_prepared_providers,
        apply_runtime_database=apply_database,
        database_validation_summary=lambda loaded: {
            "provider_count": len(loaded),
            "compatible_provider_count": sum(
                provider.compatible and provider.has_credentials for provider in loaded
            ),
        },
        runtime_metadata=runtime_metadata,
        apply_runtime_preferences=apply_runtime_preferences,
        ui_config=lambda: claude_ui_config(port, root),
        provider_selectable=lambda provider: bool(
            getattr(provider, "compatible", False) and provider.has_credentials
        ),
        provider_public_fields=lambda provider: {
            "compatible": bool(getattr(provider, "compatible", False)),
            "api_format": str(getattr(provider, "api_format", "anthropic")),
            "default_models": dict(getattr(provider, "default_models", {})),
            "status_upload_supported": bool(
                getattr(provider, "compatible", False) and provider.api_key
            ),
            "status_upload_reason": (
                "该供应商不是 Anthropic Messages 协议"
                if not getattr(provider, "compatible", False)
                else "没有可上传的标准 API Key 或 Auth Token" if not provider.api_key else ""
            ),
            "credential_kind": str(getattr(provider, "credential_kind", "api_key")),
        },
        config_endpoint_name="claude-config",
    )
