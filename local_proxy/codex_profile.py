"""Codex settings, UI configuration, and protocol profile construction."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Iterable, Mapping

import httpx

from local_proxy.codex import (
    codex_cli_launch_command,
    load_local_proxy_providers,
    load_proxy_providers,
)
from local_proxy.codex_sessions import CodexSessionNameIndex
from local_proxy.background_debug import BackgroundRequestDebugStore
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
from local_proxy.server import ProxyProfile
from local_proxy.transports.curl import CurlClient
from local_proxy.provider_catalog import ProviderCatalog
from local_proxy.protocols.responses_history import TURN_LIMIT_DEFAULTS, turn_limit_preferences
from local_proxy.protocols.deepseek_dsml import (
    DeepSeekDSMLProtocol,
    is_deepseek_provider,
)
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
    protocol_provider_catalog_path,
    protocol_usage_database_path,
    save_protocol_settings,
)


SETTINGS_VERSION = PROTOCOL_SETTINGS_VERSION


def _resolve_codex_protocol_adapter(provider: Any, protocol: Any) -> Any | None:
    """Apply response-level DSML detection to every Codex Responses provider."""
    if is_deepseek_provider(provider):
        return protocol
    if str(getattr(provider, "wire_api", "")).casefold() == "responses":
        return protocol
    return None


def _merge_session_catalogs(
    *catalogs: Iterable[Mapping[str, Any]],
) -> tuple[dict[str, Any], ...]:
    merged: dict[str, dict[str, Any]] = {}
    for catalog in catalogs:
        for item in catalog:
            thread_id = item.get("thread_id")
            if not isinstance(thread_id, str) or not thread_id:
                continue
            try:
                updated_at = float(item.get("updated_at"))
            except (TypeError, ValueError):
                continue
            current = merged.get(thread_id)
            if current is None:
                current = {
                    "thread_id": thread_id,
                    "name": "未知会话",
                    "updated_at": updated_at,
                }
                merged[thread_id] = current
            current_name = item.get("name")
            if isinstance(current_name, str) and current_name.strip():
                current["name"] = current_name.strip()
            current["updated_at"] = max(float(current["updated_at"]), updated_at)
    return tuple(merged.values())


def settings_path() -> Path:
    return protocol_settings_path("codex")


def usage_database_path() -> Path:
    return protocol_usage_database_path("codex")


def default_settings() -> dict[str, Any]:
    return default_protocol_settings()


def load_settings(path: Path | None = None) -> dict[str, Any]:
    return load_protocol_settings(path or settings_path())


def save_settings(settings: dict[str, Any], path: Path | None = None) -> None:
    save_protocol_settings(settings, path or settings_path())


def codex_config_fragment(port: int = DEFAULT_PORT) -> str:
    return (
        'model_provider = "local_cc_switch"\n'
        "\n"
        "[model_providers.local_cc_switch]\n"
        'name = "CC Switch Local Proxy"\n'
        f'base_url = "http://127.0.0.1:{port}/v1"\n'
        'wire_api = "responses"\n'
        "requires_openai_auth = true\n"
    )


def codex_ui_config(port: int, root: Path | None = None) -> dict[str, Any]:
    data_root = (root or data_directory()).expanduser().resolve()
    return {
        "service_id": "codex",
        "display_name": "Codex 本地中转",
        "brand_mark": "CX",
        "client_name": "Codex",
        "protocol_label": "Responses · SSE",
        "proxy_url": f"http://127.0.0.1:{port}/v1",
        "peer_console_label": "Claude Code 控制台",
        "peer_console_url": f"http://127.0.0.1:{port}/control/claude/",
        "config_endpoint": "/control/codex/api/codex-config",
        "control_base_path": "/control/codex",
        "config_button_label": "导入到 CCS",
        "config_location_label": "Codex 配置文件",
        "config_location_hint": "“导入到 CCS”会将本地中转注册为 Codex 供应商",
        "data_directory": display_path(data_root),
        "config_location": "~/.codex/config.toml",
        "restart_config_text": "端口和局域网设置重启后生效；端口变更时需重新导入到 CCS。",
        "copy_config_success_title": "Codex 配置已复制",
        "copy_config_success_detail": "首次配置后重启一次 Codex，后续切换不再需要重启。",
        "shutdown_client_name": "Codex",
        "provider_label": "Codex API",
        "theme_storage_key": "local-proxy-theme",
        "features": {
            "usage_history": True,
            "session_routing": True,
            "provider_launch_command": True,
            "status_upload": True,
            "provider_catalog": True,
            "deepseek_compatibility": True,
            "conversation_turn_limit": True,
            "full_request_logging": True,
        },
    }


def build_codex_profile(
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
    active_settings_path = protocol_settings_path("codex", root)
    active_usage_path = protocol_usage_database_path("codex", root)
    settings = (
        dict(settings_data)
        if settings_data is not None
        else load_settings(active_settings_path)
    )
    settings_lock = threading.RLock()
    provider_catalog = ProviderCatalog(protocol_provider_catalog_path("codex", root))
    provider_catalog.initialize(database)
    active_database_path = database.expanduser().resolve()

    def load_prepared_providers(source: Path) -> tuple:
        loaded = filter_self_referencing_providers(load_proxy_providers(source), port)
        with settings_lock:
            provider_order = tuple(settings.get("provider_order", ()))
        return order_proxy_providers(loaded, provider_order)

    def prepared_providers() -> tuple:
        loaded = filter_self_referencing_providers(
            load_local_proxy_providers(provider_catalog),
            port,
        )
        with settings_lock:
            provider_order = tuple(settings.get("provider_order", ()))
        return order_proxy_providers(loaded, provider_order)

    def persist(**changes: Any) -> None:
        with settings_lock:
            updated = dict(settings, **changes, schema_version=SETTINGS_VERSION)
            save_settings(updated, active_settings_path)
            settings.update(updated)

    providers = prepared_providers()
    router = ProviderRouter(
        providers,
        current_provider_id=settings.get("selected_provider_id"),
        session_provider_overrides=settings.get("session_provider_overrides", {}),
        source_provider_overrides=settings.get("source_provider_overrides", {}),
        backup_provider_ids=settings.get("backup_provider_ids", ()),
        provider_roles=settings.get("provider_roles"),
        role_model_settings=settings.get("role_model_settings"),
        on_role_settings_changed=lambda roles, models: persist(provider_roles=roles, role_model_settings=models),
    )
    session_name_index = CodexSessionNameIndex()
    usage_store = UsageStore(
        active_usage_path,
        session_attribution_resolver=session_name_index.attribute,
        session_search_resolver=session_name_index.matching_thread_ids,
    )
    request_debug_store = BackgroundRequestDebugStore(
        root / "codex-request-debug.sqlite3",
        service_id="codex",
    )
    usage_store.historical_context_resolver = request_debug_store.session_context_at
    deepseek_protocol = DeepSeekDSMLProtocol()

    def session_catalog(since: float) -> tuple[dict[str, Any], ...]:
        return _merge_session_catalogs(
            usage_store.recent_sessions(since),
            session_name_index.recent(since),
        )

    def persist_session_provider_override(
        thread_id: str,
        provider_id: str | None,
    ) -> None:
        with settings_lock:
            overrides = dict(settings.get("session_provider_overrides", {}))
            if provider_id is None:
                overrides.pop(thread_id, None)
            else:
                overrides.pop(thread_id, None)
                overrides[thread_id] = provider_id
                if len(overrides) > 1000:
                    overrides = dict(list(overrides.items())[-1000:])
            settings.update(
                session_provider_overrides=overrides,
                schema_version=SETTINGS_VERSION,
            )
            save_settings(settings, active_settings_path)

    def persist_source_provider_override(
        source_id: str,
        provider_id: str | None,
    ) -> None:
        with settings_lock:
            overrides = dict(settings.get("source_provider_overrides", {}))
            if provider_id is None:
                overrides.pop(source_id, None)
            else:
                overrides.pop(source_id, None)
                overrides[source_id] = provider_id
                if len(overrides) > 1000:
                    overrides = dict(list(overrides.items())[-1000:])
            settings.update(
                source_provider_overrides=overrides,
                schema_version=SETTINGS_VERSION,
            )
            save_settings(settings, active_settings_path)

    def apply_database(source: Path, loaded: tuple) -> None:
        nonlocal active_database_path
        del loaded
        provider_catalog.import_from_cc_switch(source)
        local_loaded = prepared_providers()
        with settings_lock:
            active_database_path = source
        current = router.current_provider()
        selected = router.replace_providers(
            local_loaded,
            preferred_id=current.provider_id if current else None,
        )
        selected_id = selected.provider_id if selected is not None else None
        if selected_id != settings.get("selected_provider_id"):
            persist(selected_provider_id=selected_id)

    def runtime_metadata() -> dict[str, Any]:
        with settings_lock:
            show_launch_command = settings.get("show_provider_launch_command", True)
            show_status_upload = settings.get("show_status_upload", True)
            show_monitor_management = settings.get("show_monitor_management", True)
            compatibility = settings.get("deepseek_compatibility_enabled", False)
            turn_limit = {**TURN_LIMIT_DEFAULTS, **turn_limit_preferences(settings)}
            full_logging = settings.get("full_request_logging_enabled", False)
        return {
            "data_directory": display_path(root),
            "settings_file": display_path(active_settings_path),
            "usage_database": display_path(active_usage_path),
            "request_debug_database": display_path(request_debug_store.path),
            "provider_catalog": display_path(provider_catalog.path),
            "provider_catalog_source": display_path(active_database_path),
            "codex_config_file": "~/.codex/config.toml",
            "show_provider_launch_command": bool(show_launch_command),
            "show_status_upload": bool(show_status_upload),
            "show_monitor_management": bool(show_monitor_management),
            "deepseek_compatibility_enabled": bool(compatibility),
            **turn_limit,
            "full_request_logging_enabled": bool(full_logging),
            "request_debug_status": request_debug_store.status(),
        }

    def apply_runtime_preferences(payload: Mapping[str, Any]) -> None:
        changes = turn_limit_preferences(payload, strict=True)
        if "full_request_logging_enabled" in payload:
            full_logging = payload["full_request_logging_enabled"]
            if not isinstance(full_logging, bool):
                raise ValueError("完整请求日志设置必须是布尔值")
            changes["full_request_logging_enabled"] = full_logging
        if "deepseek_compatibility_enabled" in payload:
            compatibility = payload["deepseek_compatibility_enabled"]
            if not isinstance(compatibility, bool):
                raise ValueError("DeepSeek 兼容转换设置必须是布尔值")
            changes["deepseek_compatibility_enabled"] = compatibility
        if "show_provider_launch_command" in payload:
            show_launch_command = payload["show_provider_launch_command"]
            if not isinstance(show_launch_command, bool):
                raise ValueError("临时启动命令显示设置必须是布尔值")
            changes["show_provider_launch_command"] = show_launch_command
        if "show_status_upload" in payload:
            show_status_upload = payload["show_status_upload"]
            if not isinstance(show_status_upload, bool):
                raise ValueError("上传检测显示设置必须是布尔值")
            changes["show_status_upload"] = show_status_upload
        if "show_monitor_management" in payload:
            show_monitor_management = payload["show_monitor_management"]
            if not isinstance(show_monitor_management, bool):
                raise ValueError("监控管理菜单显示设置必须是布尔值")
            changes["show_monitor_management"] = show_monitor_management
        if changes:
            persist(**changes)

    def resolve_protocol_adapter(provider: Any) -> Any | None:
        with settings_lock:
            enabled = settings.get("deepseek_compatibility_enabled", False)
        return _resolve_codex_protocol_adapter(provider, deepseek_protocol) if enabled else None

    standard_client = httpx.AsyncClient(
        timeout=httpx.Timeout(
            connect=30.0,
            read=None,
            write=120.0,
            pool=30.0,
        ),
        follow_redirects=False,
    )
    compatible_client = CurlClient(
        connect_timeout_seconds=30.0,
        idle_timeout_seconds=300.0,
    )

    return ProxyProfile(
        service_id="codex",
        service_name="codex-local-proxy",
        router=router,
        upstream_client=standard_client,
        client_selector=lambda provider: (
            compatible_client
            if provider.transport == "curl_cffi"
            else standard_client
        ),
        additional_owned_clients=(compatible_client,),
        protocol_adapter_resolver=resolve_protocol_adapter,
        reload_providers=prepared_providers,
        on_provider_selected=lambda provider_id: persist(selected_provider_id=provider_id),
        on_session_provider_override_changed=persist_session_provider_override,
        on_source_provider_override_changed=persist_source_provider_override,
        hidden_provider_ids=settings.get("hidden_provider_ids", ()),
        backup_provider_ids=settings.get("backup_provider_ids", ()),
        provider_order=settings.get("provider_order", ()),
        on_hidden_provider_ids_changed=lambda ids: persist(hidden_provider_ids=list(ids)),
        on_backup_provider_ids_changed=lambda ids: persist(backup_provider_ids=list(ids)),
        on_provider_order_changed=lambda ids: persist(provider_order=list(ids)),
        config_fragment=lambda: codex_config_fragment(port),
        provider_launch_command=codex_cli_launch_command,
        retry_policy_store=retry_policy_store or RetryPolicyStore(),
        usage_store=usage_store,
        request_debug_store=request_debug_store,
        recovery_history_store=RecoveryHistoryStore(active_usage_path),
        health_status_url_store=health_status_url_store or HealthStatusUrlStore(),
        status_upload_manager=status_upload_manager,
        status_upload_preview=(
            lambda provider, models: provider_upload_preview(provider, "codex", models)
            if status_upload_manager is not None else None
        ),
        status_upload_payload=(
            lambda provider, models: build_provider_upload_payload(provider, "codex", models)
            if status_upload_manager is not None else None
        ),
        load_runtime_database=load_prepared_providers,
        apply_runtime_database=apply_database,
        database_validation_summary=lambda loaded: {
            "provider_count": len(loaded),
            "current_provider_configured": any(
                provider.is_cc_switch_current for provider in loaded
            ),
        },
        runtime_metadata=runtime_metadata,
        apply_runtime_preferences=apply_runtime_preferences,
        ui_config=lambda: codex_ui_config(port, root),
        provider_public_fields=lambda provider: {
            "status_upload_supported": bool(provider.api_key and not provider.configured_headers),
            "status_upload_reason": (
                "该供应商使用自定义请求头，暂不支持上传"
                if provider.configured_headers else
                "没有可上传的标准 API Key" if not provider.api_key else ""
            ),
            "credential_kind": str(getattr(provider, "credential_kind", "api_key")),
            "api_key_count": len(provider.credentials),
            "endpoint_scheme": provider.base_url.partition(":")[0],
            "default_model": provider.model_mappings.get("*"),
            "model_mapping_count": len(provider.model_mappings),
        },
        session_name_resolver=session_name_index.resolve,
        session_catalog=session_catalog,
        session_key_resolver=session_name_index.thread_id_for_session_key,
        config_endpoint_name="codex-config",
        provider_catalog=provider_catalog,
        provider_catalog_import=lambda overwrite: provider_catalog.import_from_cc_switch(
            active_database_path,
            overwrite=overwrite,
        ),
    )
