from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Mapping

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from starlette.background import BackgroundTask

from local_proxy.control_ui import CONTROL_ASSET_DIR, CONTROL_INDEX, resolve_control_asset
from local_proxy.diagnostics import DiagnosticLog, EventLoopWatchdog
from local_proxy.client_sources import ClientSourceStore, register_source_routes
from local_proxy.network_access import ProxyNetworkMiddleware
from local_proxy.codex_token_repair import repair_worker
from local_proxy.protocols.responses_history import ConversationTurnLimit
from local_proxy.masking import MaskingService, safe_label
from local_proxy.core import (
    RECOVERY_HISTORY_API_LIMIT,
    REQUEST_HISTORY_HOURS,
    REQUEST_HISTORY_WINDOWS,
    TIMELINE_MAX_CUSTOM_SECONDS,
    USAGE_WINDOWS,
    HealthStatusUrlStore,
    InputItemIdCompatibilityStore,
    ProviderConfigurationError,
    ProviderRouter,
    ProxyProvider,
    RecoveryHistoryStore,
    RuntimeDiagnostics,
    RetryPolicy,
    RetryPolicyStore,
    SessionRequestCoordinator,
    UPSTREAM_RESPONSE_HEADERS_TIMEOUT_SECONDS,
    UPSTREAM_STREAM_IDLE_TIMEOUT_SECONDS,
    UsageStore,
    RequestDebugStore,
    _empty_usage_summary,
    _diagnostic_active_requests,
    _event_loop_heartbeat,
    _forward_request,
    _public_control_status,
    _public_requests,
    request_attempts_response,
    stop_request_response,
    _public_sessions,
    _query_time_range,
    _resolve_upstream_timeouts,
    _active_request_debug_store,
    _valid_control_request,
    order_proxy_providers,
    retry_policy_from_mapping,
)
from local_proxy.updater import RELEASES_PAGE, UpdateError


UI_CONFIG_FIELDS = frozenset(
    {
        "service_id",
        "display_name",
        "brand_mark",
        "client_name",
        "protocol_label",
        "proxy_url",
        "peer_console_label",
        "peer_console_url",
        "config_endpoint",
        "control_base_path",
        "config_button_label",
        "config_location_label",
        "config_location_hint",
        "data_directory",
        "config_location",
        "restart_config_text",
        "copy_config_success_title",
        "copy_config_success_detail",
        "shutdown_client_name",
        "provider_label",
        "theme_storage_key",
        "features",
    }
)
UI_FEATURE_FIELDS = frozenset(
    {
        "usage_history",
        "session_routing",
        "provider_launch_command",
        "status_upload",
        "provider_catalog",
        "deepseek_compatibility",
        "conversation_turn_limit",
        "full_request_logging",
    }
)


@dataclass
class ProxyProfile:
    service_id: str
    service_name: str
    router: ProviderRouter
    upstream_client: Any
    masking_service: MaskingService | None = None
    client_selector: Callable[[ProxyProvider], Any] | None = None
    additional_owned_clients: tuple[Any, ...] = ()
    protocol_adapter: Any | None = None
    protocol_adapter_resolver: Callable[[ProxyProvider], Any | None] | None = None
    allowed_proxy_paths: frozenset[str] | None = None
    reload_providers: Callable[[], tuple[ProxyProvider, ...]] | None = None
    on_provider_selected: Callable[[str], None] | None = None
    on_session_provider_override_changed: Callable[[str, str | None], None] | None = None
    on_source_provider_override_changed: Callable[[str, str | None], None] | None = None
    hidden_provider_ids: Iterable[str] = ()
    backup_provider_ids: Iterable[str] | None = None
    provider_order: Iterable[str] = ()
    on_hidden_provider_ids_changed: Callable[[tuple[str, ...]], None] | None = None
    on_backup_provider_ids_changed: Callable[[tuple[str, ...]], None] | None = None
    on_provider_order_changed: Callable[[tuple[str, ...]], None] | None = None
    config_fragment: Callable[[], str] | None = None
    retry_policy_store: RetryPolicyStore | None = None
    retry_policy: RetryPolicy | None = None
    on_retry_policy_changed: Callable[[RetryPolicy], None] | None = None
    usage_store: UsageStore | None = None
    request_debug_store: RequestDebugStore | None = None
    recovery_history_store: RecoveryHistoryStore | None = None
    health_status_url_store: HealthStatusUrlStore | None = None
    runtime_settings_snapshot: Callable[[], dict[str, Any]] | None = None
    on_runtime_settings_changed: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    validate_runtime_database: Callable[[str], dict[str, Any]] | None = None
    load_runtime_database: Callable[[Path], tuple[ProxyProvider, ...]] | None = None
    apply_runtime_database: Callable[[Path, tuple[ProxyProvider, ...]], None] | None = None
    database_validation_summary: Callable[[tuple[ProxyProvider, ...]], Mapping[str, Any]] | None = None
    runtime_metadata: Callable[[], Mapping[str, Any]] | None = None
    apply_runtime_preferences: Callable[[Mapping[str, Any]], None] | None = None
    ui_config: Callable[[], Mapping[str, Any]] | None = None
    provider_selectable: Callable[[ProxyProvider], bool] | None = None
    provider_public_fields: Callable[[ProxyProvider], Mapping[str, Any]] | None = None
    provider_launch_command: Callable[[ProxyProvider], Mapping[str, str]] | None = None
    provider_catalog: Any | None = None
    provider_catalog_import: Callable[[bool], Mapping[str, Any]] | None = None
    status_upload_manager: Any | None = None
    status_upload_preview: Callable[[ProxyProvider, tuple[str, ...]], Mapping[str, Any]] | None = None
    status_upload_payload: Callable[[ProxyProvider, tuple[str, ...]], Mapping[str, Any]] | None = None
    session_name_resolver: Callable[[Iterable[str]], Mapping[str, str]] | None = None
    session_catalog: Callable[[float], Iterable[Mapping[str, Any]]] | None = None
    session_key_resolver: Callable[[str], str | None] | None = None
    input_item_id_compatibility_store: InputItemIdCompatibilityStore | None = None
    config_endpoint_name: str = "config"
    owns_client: bool = True
    retry_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    preferences_lock: threading.RLock = field(default_factory=threading.RLock, init=False)

    def __post_init__(self) -> None:
        self.retry_policy_store = self.retry_policy_store or RetryPolicyStore(self.retry_policy)
        self.health_status_url_store = self.health_status_url_store or HealthStatusUrlStore()
        if self.service_id == "codex" and self.input_item_id_compatibility_store is None:
            self.input_item_id_compatibility_store = InputItemIdCompatibilityStore()
        self.active_hidden_provider_ids = {
            provider_id
            for provider_id in self.hidden_provider_ids
            if isinstance(provider_id, str)
        }
        self.active_backup_provider_ids = list(
            dict.fromkeys(
                provider_id
                for provider_id in (
                    self.backup_provider_ids
                    if self.backup_provider_ids is not None
                    else self.router.backup_provider_ids()
                )
                if isinstance(provider_id, str)
            )
        )
        self.router.set_backup_provider_ids(self.active_backup_provider_ids)
        self.active_provider_order = [
            provider_id for provider_id in self.provider_order if isinstance(provider_id, str)
        ]


def create_unified_proxy_app(
    codex: ProxyProfile,
    claude: ProxyProfile,
    *,
    control_asset_dir: Path = CONTROL_ASSET_DIR,
    on_shutdown_requested: Callable[[], None] | None = None,
    update_controller: Any | None = None,
    stream_idle_timeout_seconds: float | None = UPSTREAM_STREAM_IDLE_TIMEOUT_SECONDS,
    upstream_response_headers_timeout_seconds: float | None = UPSTREAM_RESPONSE_HEADERS_TIMEOUT_SECONDS,
    diagnostic_log: DiagnosticLog | None = None,
    allow_lan_access: bool = False,
    client_source_store: ClientSourceStore | None = None,
) -> FastAPI:
    profiles = {"codex": codex, "claude": claude}
    session_request_coordinators = {
        service_id: SessionRequestCoordinator() for service_id in profiles
    }
    runtime_diagnostics = RuntimeDiagnostics(
        diagnostic_log_path=(diagnostic_log.path if diagnostic_log is not None else None)
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        runtime_diagnostics.arm()
        heartbeat_task = asyncio.create_task(_event_loop_heartbeat(runtime_diagnostics))
        watchdog = (
            EventLoopWatchdog(
                runtime_diagnostics,
                diagnostic_log,
                active_requests=lambda: _diagnostic_active_requests(
                    tuple(
                        (service_id, profile.router)
                        for service_id, profile in profiles.items()
                    )
                ),
            )
            if diagnostic_log is not None
            else None
        )
        if diagnostic_log is not None:
            diagnostic_log.write_event(
                "service_started",
                service="codex-provider-hub",
            )
        if watchdog is not None:
            watchdog.start()
        try:
            repair_path = codex.usage_store.path if codex.usage_store else None
            async with repair_worker(repair_path, REQUEST_HISTORY_HOURS * 3600):
                yield
        finally:
            if watchdog is not None:
                watchdog.stop()
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)
            from local_proxy.shutdown import close_resource, close_debug_resource
            closed: set[int] = set()
            for profile in profiles.values():
                if getattr(profile.request_debug_store, "background", False):
                    await close_debug_resource(_, profile.request_debug_store)
                owned_clients = profile.additional_owned_clients
                if profile.owns_client:
                    owned_clients = (profile.upstream_client, *owned_clients)
                for owned_client in owned_clients:
                    if id(owned_client) in closed:
                        continue
                    closed.add(id(owned_client))
                    await close_resource(_, owned_client.aclose)
            if diagnostic_log is not None:
                diagnostic_log.write_event(
                    "service_stopped",
                    service="codex-provider-hub",
                )
                diagnostic_log.close()

    app = FastAPI(
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    source_store = client_source_store or ClientSourceStore()
    app.add_middleware(ProxyNetworkMiddleware, allow_lan_access=allow_lan_access, client_source_store=source_store)
    usage_stores = (codex.usage_store, claude.usage_store)

    def clear_deleted_source_routes(source_id: str) -> None:
        for profile in profiles.values():
            if profile.router.source_provider_override(source_id) is None:
                continue
            profile.router.set_source_provider_override(source_id, None)
            if profile.on_source_provider_override_changed is not None:
                profile.on_source_provider_override_changed(source_id, None)

    register_source_routes(app, "/control/codex", source_store, usage_stores, clear_deleted_source_routes)
    register_source_routes(app, "/control/claude", source_store, usage_stores, clear_deleted_source_routes)

    @app.get("/healthz")
    async def health() -> dict[str, Any]:
        services: dict[str, Any] = {}
        active_requests = 0
        configured = False
        for service_id, profile in profiles.items():
            current = profile.router.current_provider()
            status = profile.router.status()
            active = sum(status.active_by_provider.values())
            active_requests += active
            configured = configured or current is not None
            services[service_id] = {
                "status": "ok" if current is not None else "not_configured",
                "current_provider": current.name if current else None,
                "active_requests": active,
            }
        return {
            "service": "codex-provider-hub",
            "status": "ok" if configured else "not_configured",
            "active_requests": active_requests,
            "diagnostics": runtime_diagnostics.snapshot(),
            "services": services,
        }

    @app.get("/control", include_in_schema=False)
    async def control_redirect() -> RedirectResponse:
        return RedirectResponse("/control/codex/", status_code=307)

    @app.get("/control/", include_in_schema=False)
    async def control_root_redirect() -> RedirectResponse:
        return RedirectResponse("/control/codex/", status_code=307)

    for service_id, profile in profiles.items():
        _register_control_routes(
            app,
            profile,
            prefix=f"/control/{service_id}",
            control_asset_dir=control_asset_dir,
            on_shutdown_requested=on_shutdown_requested,
            update_controller=update_controller,
            runtime_diagnostics=runtime_diagnostics,
            client_source_store=source_store,
        )

    @app.api_route(
        "/v1/{upstream_path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    )
    async def proxy_v1(upstream_path: str, request: Request):
        normalized_path = upstream_path.strip("/")
        first_segment = normalized_path.split("/", 1)[0]
        if normalized_path in (claude.allowed_proxy_paths or frozenset()):
            profile = claude
        elif first_segment == "messages":
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        else:
            profile = codex
        current_provider = profile.router.current_provider()
        retry_policy = profile.retry_policy_store.get()
        if (
            current_provider is not None
            and profile.provider_selectable is not None
            and not profile.provider_selectable(current_provider)
        ):
            backup_ids = set(profile.router.backup_provider_ids())
            backup_can_route = (
                retry_policy.enabled
                and retry_policy.failover_enabled
                and any(
                    provider.provider_id in backup_ids
                    and provider.has_credentials
                    and profile.provider_selectable(provider)
                    for provider in profile.router.providers()
                )
            )
            if not backup_can_route:
                return JSONResponse(
                    status_code=503,
                    content={"error": {"message": "当前供应商与请求协议不兼容"}},
                )
        runtime_timeouts = (
            profile.runtime_settings_snapshot()
            if profile.runtime_settings_snapshot is not None
            else None
        )
        active_stream_idle_timeout, active_response_headers_timeout = (
            _resolve_upstream_timeouts(
                runtime_timeouts,
                stream_default=stream_idle_timeout_seconds,
                response_headers_default=upstream_response_headers_timeout_seconds,
            )
        )
        return await _forward_request(
            profile.router,
            profile.upstream_client,
            request,
            normalized_path,
            client_selector=profile.client_selector,
            retry_policy=retry_policy,
            retry_sleep=profile.retry_sleep,
            usage_store=profile.usage_store,
            request_debug_store=_active_request_debug_store(profile.request_debug_store, runtime_timeouts),
            recovery_history_store=profile.recovery_history_store,
            protocol_adapter=profile.protocol_adapter,
            protocol_adapter_resolver=profile.protocol_adapter_resolver,
            session_name_resolver=profile.session_name_resolver,
            input_item_id_compatibility_store=profile.input_item_id_compatibility_store,
            session_request_coordinator=session_request_coordinators[profile.service_id],
            conversation_turn_limit=(
                ConversationTurnLimit.from_settings(runtime_timeouts)
                if profile.service_id == "codex" else None
            ),
            stream_idle_timeout_seconds=active_stream_idle_timeout,
            upstream_response_headers_timeout_seconds=active_response_headers_timeout,
            masking_service=profile.masking_service,
            masking_service_id=profile.service_id,
            eligible_provider_ids=(
                tuple(
                    provider.provider_id
                    for provider in profile.router.providers()
                    if profile.provider_selectable(provider)
                )
                if profile.provider_selectable is not None
                else None
            ),
            diagnostic_log=diagnostic_log,
        )

    return app


def _register_control_routes(
    app: FastAPI,
    profile: ProxyProfile,
    *,
    prefix: str,
    control_asset_dir: Path,
    on_shutdown_requested: Callable[[], None] | None,
    update_controller: Any | None = None,
    runtime_diagnostics: RuntimeDiagnostics | None = None,
    client_source_store: ClientSourceStore | None = None,
) -> None:
    def public_status(
        window: str = "today",
        start_at: float | None = None,
        end_at: float | None = None,
    ) -> dict[str, Any]:
        with profile.preferences_lock:
            hidden = set(profile.active_hidden_provider_ids)
        usage = (
            profile.usage_store.summary(window, start_at=start_at, end_at=end_at)
            if profile.usage_store is not None
            else _empty_usage_summary(window)
        )
        recovery_history = None
        if profile.recovery_history_store is not None:
            try:
                recovery_history = profile.recovery_history_store.history(limit=1)
            except (OSError, sqlite3.Error):
                recovery_history = None
        return _public_control_status(
            profile.router,
            profile.retry_policy_store.get(),
            hidden_provider_ids=hidden,
            usage_summary=usage,
            recovery_history=recovery_history,
            health_status_url=profile.health_status_url_store.get(),
            service_name=profile.service_name,
            provider_public_fields=profile.provider_public_fields,
            session_name_resolver=profile.session_name_resolver,
            runtime_diagnostics=runtime_diagnostics,
        )

    def public_status_for_request(request: Request) -> dict[str, Any]:
        try:
            window, start_at, end_at = _query_time_range(
                request,
                window_param="usage_window",
                default_window="today",
                allowed_windows=USAGE_WINDOWS,
            )
        except ValueError:
            return public_status("today")
        return public_status(window, start_at, end_at)

    async def reload_catalog_providers() -> None:
        if profile.reload_providers is None:
            raise RuntimeError("provider catalog reload is unavailable")
        current = profile.router.current_provider()
        previous_id = current.provider_id if current is not None else None
        providers = await asyncio.to_thread(profile.reload_providers)
        with profile.preferences_lock:
            providers = order_proxy_providers(providers, profile.active_provider_order)
        selected = profile.router.replace_providers(
            providers,
            preferred_id=current.provider_id if current else None,
        )
        if selected is not None and selected.provider_id != previous_id:
            if profile.on_provider_selected is not None:
                profile.on_provider_selected(selected.provider_id)

    def catalog_result_status(request: Request, result: Mapping[str, Any]) -> JSONResponse:
        payload = public_status_for_request(request)
        payload["catalog"] = dict(result)
        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    async def control_page() -> FileResponse:
        return FileResponse(control_asset_dir / CONTROL_INDEX, headers={"Cache-Control": "no-store"})

    async def control_ui_config():
        configured = dict(profile.ui_config() if profile.ui_config is not None else {})
        payload = {key: value for key, value in configured.items() if key in UI_CONFIG_FIELDS}
        features = payload.get("features")
        if isinstance(features, Mapping):
            payload["features"] = {
                key: bool(features[key])
                for key in UI_FEATURE_FIELDS
                if key in features
            }
        else:
            payload.pop("features", None)
        payload["service_id"] = profile.service_id
        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    async def control_asset(asset_name: str):
        asset_path = resolve_control_asset(control_asset_dir, asset_name)
        if asset_path is None:
            return JSONResponse(status_code=404, content={"detail": "Not Found"})

        response = FileResponse(asset_path)
        response.headers["Cache-Control"] = "no-store"
        return response

    async def control_status(request: Request):
        try:
            window, start_at, end_at = _query_time_range(
                request,
                window_param="usage_window",
                default_window="today",
                allowed_windows=USAGE_WINDOWS,
            )
            return await asyncio.to_thread(public_status, window, start_at, end_at)
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})

    async def control_recovery_history(request: Request):
        if profile.recovery_history_store is None:
            status = await asyncio.to_thread(public_status)
            history = status["retry"]["history"]
        else:
            try:
                limit = int(request.query_params.get("limit", str(RECOVERY_HISTORY_API_LIMIT)))
                history = await asyncio.to_thread(
                    profile.recovery_history_store.history,
                    limit=limit,
                    cursor=request.query_params.get("cursor"),
                )
            except ValueError as exc:
                return JSONResponse(status_code=422, content={"detail": str(exc)})
            except (OSError, sqlite3.Error):
                return JSONResponse(status_code=503, content={"detail": "无法读取本地恢复记录"})
        return JSONResponse(content=history, headers={"Cache-Control": "no-store"})

    async def control_usage_history(request: Request):
        provider_id = request.query_params.get("provider_id", "").strip()
        cursor = request.query_params.get("cursor")
        try:
            window, start_at, end_at = _query_time_range(
                request,
                window_param="usage_window",
                default_window="today",
                allowed_windows=USAGE_WINDOWS,
            )
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        if not provider_id or not any(
            provider.provider_id == provider_id for provider in profile.router.providers()
        ):
            return JSONResponse(status_code=404, content={"detail": "供应商不存在"})
        if profile.usage_store is None:
            return JSONResponse(status_code=503, content={"detail": "Token 记录功能不可用"})
        try:
            history = await asyncio.to_thread(
                profile.usage_store.history,
                provider_id=provider_id,
                window=window,
                start_at=start_at,
                end_at=end_at,
                cursor=cursor,
            )
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except (OSError, sqlite3.Error):
            return JSONResponse(status_code=503, content={"detail": "无法读取请求记录"})
        return JSONResponse(content=history, headers={"Cache-Control": "no-store"})

    async def control_usage_timeline(request: Request):
        provider_id = request.query_params.get("provider_id", "").strip() or None
        try:
            window, start_at, end_at = _query_time_range(
                request,
                window_param="usage_window",
                default_window="24h",
                allowed_windows=USAGE_WINDOWS,
                max_custom_seconds=TIMELINE_MAX_CUSTOM_SECONDS,
            )
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        if provider_id and not any(
            provider.provider_id == provider_id for provider in profile.router.providers()
        ):
            return JSONResponse(status_code=404, content={"detail": "供应商不存在"})
        if profile.usage_store is None:
            return JSONResponse(status_code=503, content={"detail": "Token 记录功能不可用"})
        try:
            payload = await asyncio.to_thread(
                profile.usage_store.timeline,
                window,
                start_at=start_at,
                end_at=end_at,
                provider_id=provider_id,
            )
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except (OSError, sqlite3.Error):
            return JSONResponse(status_code=503, content={"detail": "无法读取用量趋势"})
        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    async def control_usage_weekday_hour(request: Request):
        provider_id = request.query_params.get("provider_id", "").strip() or None
        try:
            window, start_at, end_at = _query_time_range(
                request,
                window_param="usage_window",
                default_window="30d",
                allowed_windows=USAGE_WINDOWS,
                max_custom_seconds=TIMELINE_MAX_CUSTOM_SECONDS,
            )
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        if provider_id and not any(
            provider.provider_id == provider_id for provider in profile.router.providers()
        ):
            return JSONResponse(status_code=404, content={"detail": "供应商不存在"})
        if profile.usage_store is None:
            return JSONResponse(status_code=503, content={"detail": "Token 记录功能不可用"})
        try:
            payload = await asyncio.to_thread(
                profile.usage_store.weekday_hour,
                window,
                start_at=start_at,
                end_at=end_at,
                provider_id=provider_id,
            )
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except (OSError, sqlite3.Error):
            return JSONResponse(status_code=503, content={"detail": "无法读取时段节律"})
        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    async def control_stop_request(key: str, request: Request):
        return stop_request_response(request, profile.router, key)

    async def control_masking_settings():
        if profile.masking_service is None:
            return JSONResponse(status_code=503, content={"detail": "脱敏服务不可用"})
        return JSONResponse(content=profile.masking_service.settings(), headers={"Cache-Control": "no-store"})

    async def control_masking_update(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.masking_service is None:
            return JSONResponse(status_code=503, content={"detail": "脱敏服务不可用"})
        try:
            payload = await request.json()
            fields = {"enabled", "retain_originals"}
            if not isinstance(payload, dict) or not payload or not payload.keys() <= fields or any(type(value) is not bool for value in payload.values()):
                raise ValueError("脱敏开关必须为布尔值")
            result = await asyncio.to_thread(profile.masking_service.configure, **payload)
        except (ValueError, UnicodeDecodeError):
            return JSONResponse(status_code=422, content={"detail": "脱敏开关必须为布尔值"})
        except OSError:
            return JSONResponse(status_code=503, content={"detail": "无法保存脱敏设置"})
        return JSONResponse(content=result, headers={"Cache-Control": "no-store"})

    async def control_masking_original(record_id: str, token: str, request: Request):
        headers = {"Cache-Control": "no-store"}
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"}, headers=headers)
        service = profile.masking_service
        value = service.original(profile.service_id, record_id, token) if service else None
        if value is None:
            return JSONResponse(status_code=404, content={"detail": "原值未保留或已过期"}, headers=headers)
        return JSONResponse(content={"value": value}, headers=headers)

    async def control_masking_report(request: Request):
        if profile.masking_service is None:
            return JSONResponse(status_code=503, content={"detail": "脱敏服务不可用"})
        try:
            before = request.query_params.get("before")
            before = float(before) if before else None
            if before is not None and (not 0 < before < 1e12):
                raise ValueError("cursor")
            before_id = request.query_params.get("before_id")
            if before_id is not None and (before is None or not re.fullmatch(r"[0-9a-f]{32}", before_id)):
                raise ValueError("cursor id")
            result = await asyncio.to_thread(
                profile.masking_service.report, profile.service_id,
                window=request.query_params.get("window", "24h"),
                state=request.query_params.get("state", "all"),
                kind=request.query_params.get("kind", "all"), before=before, before_id=before_id,
            )
        except (TypeError, ValueError):
            return JSONResponse(status_code=422, content={"detail": "脱敏报告筛选条件无效"})
        except (OSError, sqlite3.Error):
            return JSONResponse(status_code=503, content={"detail": "无法读取脱敏报告，请检查本地磁盘"})
        if profile.usage_store is not None:
            try:
                titles = await asyncio.to_thread(profile.usage_store.historical_report_titles, result["items"])
            except (OSError, sqlite3.Error):
                titles = {}
            for item in result["items"]:
                if item["id"] in titles:
                    item["session_name"] = safe_label(titles[item["id"]])
        return JSONResponse(content=result, headers={"Cache-Control": "no-store"})

    async def control_request_attempts(key: str, before: int | None = None):
        return await request_attempts_response(
            profile.usage_store, profile.router, key, before, codex=profile.service_id == "codex",
        )

    async def control_requests(request: Request):
        if profile.usage_store is None:
            return JSONResponse(status_code=503, content={"detail": "请求记录功能不可用"})
        provider_id = request.query_params.get("provider_id", "").strip() or None
        if provider_id and not any(
            provider.provider_id == provider_id for provider in profile.router.providers()
        ):
            return JSONResponse(status_code=404, content={"detail": "供应商不存在"})
        try:
            window, start_at, end_at = _query_time_range(
                request,
                window_param="window",
                default_window="24h",
                allowed_windows=REQUEST_HISTORY_WINDOWS,
                max_custom_seconds=REQUEST_HISTORY_HOURS * 3600,
            )
            payload = await asyncio.to_thread(
                _public_requests,
                profile.router,
                profile.usage_store,
                window=window,
                start_at=start_at,
                end_at=end_at,
                status_filter=request.query_params.get("status", "all"),
                provider_id=provider_id,
                source_id=request.query_params.get("source_id", "").strip() or None,
                query=request.query_params.get("query", ""),
                cursor=request.query_params.get("cursor"),
                session_name_resolver=profile.session_name_resolver,
            )
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except (OSError, sqlite3.Error):
            return JSONResponse(status_code=503, content={"detail": "无法读取本地请求记录"})
        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    async def control_request_debug(request: Request):
        if profile.request_debug_store is None:
            return JSONResponse(status_code=503, content={"detail": "请求调试记录功能不可用"})
        try:
            limit = int(request.query_params.get("limit", "50"))
            payload = await asyncio.to_thread(profile.request_debug_store.list, limit=limit)
        except (TypeError, ValueError):
            return JSONResponse(status_code=422, content={"detail": "调试记录数量无效"})
        except (OSError, sqlite3.Error):
            return JSONResponse(status_code=503, content={"detail": "无法读取请求调试记录"})
        return JSONResponse(
            content={
                "retention": profile.request_debug_store.retention,
                "items": payload,
            },
            headers={"Cache-Control": "no-store"},
        )

    async def control_request_debug_detail(debug_id: str):
        if profile.request_debug_store is None:
            return JSONResponse(status_code=503, content={"detail": "请求调试记录功能不可用"})
        try:
            payload = await asyncio.to_thread(profile.request_debug_store.get, debug_id)
        except (OSError, sqlite3.Error, ValueError):
            return JSONResponse(status_code=503, content={"detail": "无法读取请求调试记录"})
        if payload is None:
            return JSONResponse(status_code=404, content={"detail": "未找到请求调试记录"})
        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    async def control_sessions():
        if profile.session_catalog is None:
            return JSONResponse(status_code=503, content={"detail": "会话路由功能不可用"})
        try:
            sessions = await asyncio.to_thread(
                profile.session_catalog,
                time.time() - 7 * 24 * 3600,
            )
            payload = await asyncio.to_thread(
                _public_sessions,
                profile.router,
                sessions,
                session_name_resolver=profile.session_name_resolver,
            )
        except (OSError, TypeError, ValueError):
            return JSONResponse(status_code=503, content={"detail": "无法读取 Codex 会话列表"})
        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    async def control_session_route(session_key: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.usage_store is None or not re.fullmatch(r"[0-9a-f]{24}", session_key):
            return JSONResponse(status_code=404, content={"detail": "未找到该会话"})
        try:
            payload = await request.json()
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JSONResponse(status_code=422, content={"detail": "会话路由格式无效"})
        if not isinstance(payload, dict) or "provider_id" not in payload:
            return JSONResponse(status_code=422, content={"detail": "会话路由格式无效"})
        provider_id = payload["provider_id"]
        if provider_id is not None and not isinstance(provider_id, str):
            return JSONResponse(status_code=422, content={"detail": "provider_id 必须是字符串或 null"})
        thread_id = profile.router.thread_id_for_session_key(session_key)
        if thread_id is None:
            thread_id = await asyncio.to_thread(
                profile.usage_store.thread_id_for_session_key,
                session_key,
            )
        if thread_id is None and profile.session_key_resolver is not None:
            thread_id = await asyncio.to_thread(
                profile.session_key_resolver,
                session_key,
            )
        if thread_id is None:
            return JSONResponse(status_code=404, content={"detail": "未找到该会话"})
        if provider_id is not None:
            candidate = next(
                (
                    provider
                    for provider in profile.router.providers()
                    if provider.provider_id == provider_id
                ),
                None,
            )
            if candidate is None:
                return JSONResponse(status_code=404, content={"detail": "供应商不存在"})
            if profile.provider_selectable is not None and not profile.provider_selectable(candidate):
                return JSONResponse(status_code=409, content={"detail": "该供应商与当前协议不兼容"})
        previous = profile.router.session_provider_override(thread_id)
        try:
            profile.router.set_session_provider_override(thread_id, provider_id)
            if profile.on_session_provider_override_changed is not None:
                profile.on_session_provider_override_changed(thread_id, provider_id)
        except (OSError, ValueError, sqlite3.Error):
            profile.router.set_session_provider_override(thread_id, previous)
            return JSONResponse(status_code=503, content={"detail": "无法保存会话路由"})
        return JSONResponse(
            content={"session_key": session_key, "provider_id": provider_id},
            headers={"Cache-Control": "no-store"},
        )

    async def control_source_routes():
        if client_source_store is None:
            return JSONResponse(status_code=503, content={"detail": "调用来源不可用"})
        overrides = profile.router.source_provider_overrides()
        return JSONResponse(
            content={
                "items": [
                    {**item, "provider_id": overrides.get(item["id"])}
                    for item in client_source_store.list()
                ]
            },
            headers={"Cache-Control": "no-store"},
        )

    async def control_source_route(source_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if client_source_store is None or not re.fullmatch(r"[0-9a-f]{32}", source_id):
            return JSONResponse(status_code=404, content={"detail": "未找到该调用来源"})
        source = next((item for item in client_source_store.list() if item["id"] == source_id), None)
        if source is None:
            return JSONResponse(status_code=404, content={"detail": "未找到该调用来源"})
        try:
            payload = await request.json()
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JSONResponse(status_code=422, content={"detail": "调用来源路由格式无效"})
        provider_id = payload.get("provider_id") if isinstance(payload, dict) else ...
        if provider_id is ... or (provider_id is not None and not isinstance(provider_id, str)):
            return JSONResponse(status_code=422, content={"detail": "provider_id 必须是字符串或 null"})
        if provider_id is not None:
            candidate = next(
                (provider for provider in profile.router.providers() if provider.provider_id == provider_id),
                None,
            )
            if candidate is None:
                return JSONResponse(status_code=404, content={"detail": "供应商不存在"})
            if profile.provider_selectable is not None and not profile.provider_selectable(candidate):
                return JSONResponse(status_code=409, content={"detail": "该供应商与当前协议不兼容"})
        previous = profile.router.source_provider_override(source_id)
        try:
            profile.router.set_source_provider_override(source_id, provider_id)
            if profile.on_source_provider_override_changed is not None:
                profile.on_source_provider_override_changed(source_id, provider_id)
        except (OSError, ValueError, sqlite3.Error):
            profile.router.set_source_provider_override(source_id, previous)
            return JSONResponse(status_code=503, content={"detail": "无法保存调用来源路由"})
        return JSONResponse(
            content={"source_id": source_id, "provider_id": provider_id},
            headers={"Cache-Control": "no-store"},
        )

    async def control_retry_policy(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        try:
            policy = retry_policy_from_mapping(await request.json())
        except (ValueError, TypeError):
            return JSONResponse(status_code=422, content={"detail": "重试设置格式无效"})
        profile.retry_policy_store.replace(policy)
        if profile.on_retry_policy_changed is not None:
            profile.on_retry_policy_changed(policy)
        return public_status_for_request(request)

    async def control_runtime_settings():
        if profile.runtime_settings_snapshot is None:
            return JSONResponse(status_code=503, content={"detail": "运行设置功能不可用"})
        return JSONResponse(
            content=profile.runtime_settings_snapshot(),
            headers={"Cache-Control": "no-store"},
        )

    async def control_update_runtime_settings(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.on_runtime_settings_changed is None:
            return JSONResponse(status_code=503, content={"detail": "运行设置功能不可用"})
        try:
            payload = await request.json()
            if not isinstance(payload, dict):
                raise ValueError("运行设置必须是对象")
            updated = profile.on_runtime_settings_changed(payload)
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc) or "运行设置格式无效"})
        except (OSError, sqlite3.Error):
            return JSONResponse(status_code=503, content={"detail": "无法保存运行设置"})
        return JSONResponse(content=updated, headers={"Cache-Control": "no-store"})

    async def control_validate_runtime_database(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.validate_runtime_database is None:
            return JSONResponse(status_code=503, content={"detail": "数据源验证功能不可用"})
        try:
            payload = await request.json()
            database_path = payload.get("database_path") if isinstance(payload, dict) else None
            if not isinstance(database_path, str) or not database_path.strip():
                raise ValueError("数据来源不能为空")
            result = profile.validate_runtime_database(database_path)
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc) or "数据来源无效"})
        except (OSError, sqlite3.Error):
            return JSONResponse(status_code=422, content={"detail": "无法读取供应商数据库"})
        return JSONResponse(content=result, headers={"Cache-Control": "no-store"})

    async def control_select(provider_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        candidate = next(
            (provider for provider in profile.router.providers() if provider.provider_id == provider_id),
            None,
        )
        if candidate is None:
            return JSONResponse(status_code=404, content={"detail": "未找到该供应商"})
        if profile.provider_selectable is not None and not profile.provider_selectable(candidate):
            return JSONResponse(status_code=409, content={"detail": "该供应商与当前协议不兼容"})
        try:
            selected = profile.router.select(provider_id)
        except KeyError:
            return JSONResponse(status_code=404, content={"detail": "未找到该供应商"})
        if profile.on_provider_selected is not None:
            profile.on_provider_selected(selected.provider_id)
        return public_status_for_request(request)

    async def control_visibility(provider_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        provider_ids = {provider.provider_id for provider in profile.router.providers()}
        if provider_id not in provider_ids:
            return JSONResponse(status_code=404, content={"detail": "未找到该供应商"})
        try:
            payload = await request.json()
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JSONResponse(status_code=422, content={"detail": "显示设置格式无效"})
        hidden = payload.get("hidden") if isinstance(payload, dict) else None
        if not isinstance(hidden, bool):
            return JSONResponse(status_code=422, content={"detail": "hidden 必须是布尔值"})
        current = profile.router.current_provider()
        if hidden and current is not None and current.provider_id == provider_id:
            return JSONResponse(status_code=409, content={"detail": "当前供应商不能隐藏，请先切换"})
        with profile.preferences_lock:
            if hidden:
                profile.active_hidden_provider_ids.add(provider_id)
            else:
                profile.active_hidden_provider_ids.discard(provider_id)
            saved_hidden = tuple(
                item.provider_id
                for item in profile.router.providers()
                if item.provider_id in profile.active_hidden_provider_ids
            )
        if profile.on_hidden_provider_ids_changed is not None:
            profile.on_hidden_provider_ids_changed(saved_hidden)
        return public_status_for_request(request)

    async def control_provider_order(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        try:
            payload = await request.json()
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JSONResponse(status_code=422, content={"detail": "排序设置格式无效"})
        requested = payload.get("provider_ids") if isinstance(payload, dict) else None
        current_ids = [provider.provider_id for provider in profile.router.providers()]
        if (
            not isinstance(requested, list)
            or any(not isinstance(item, str) for item in requested)
            or len(set(requested)) != len(requested)
            or set(requested) != set(current_ids)
        ):
            return JSONResponse(status_code=422, content={"detail": "供应商排序必须完整且不能重复"})
        current = profile.router.current_provider()
        by_id = {provider.provider_id: provider for provider in profile.router.providers()}
        profile.router.replace_providers(
            tuple(by_id[provider_id] for provider_id in requested),
            preferred_id=current.provider_id if current else None,
        )
        with profile.preferences_lock:
            profile.active_provider_order[:] = requested
            saved_order = tuple(profile.active_provider_order)
            backup_set = set(profile.active_backup_provider_ids)
            profile.active_backup_provider_ids[:] = [
                provider_id for provider_id in requested if provider_id in backup_set
            ]
            saved_backups = tuple(profile.active_backup_provider_ids)
            profile.router.set_backup_provider_ids(saved_backups)
        if profile.on_provider_order_changed is not None:
            profile.on_provider_order_changed(saved_order)
        if profile.on_backup_provider_ids_changed is not None:
            profile.on_backup_provider_ids_changed(saved_backups)
        return public_status_for_request(request)

    async def control_provider_backups(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        try:
            payload = await request.json()
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JSONResponse(status_code=422, content={"detail": "备用供应商设置格式无效"})
        requested = payload.get("provider_ids") if isinstance(payload, dict) else None
        providers = profile.router.providers()
        by_id = {provider.provider_id: provider for provider in providers}
        if (
            not isinstance(requested, list)
            or any(not isinstance(item, str) for item in requested)
            or len(set(requested)) != len(requested)
            or any(item not in by_id for item in requested)
            or any(
                profile.provider_selectable is not None
                and not profile.provider_selectable(by_id[item])
                for item in requested
            )
        ):
            return JSONResponse(
                status_code=422,
                content={"detail": "备用列表只能包含当前协议可用且不重复的供应商"},
            )
        with profile.preferences_lock:
            backup_set = set(requested)
            profile.active_backup_provider_ids[:] = [
                item.provider_id for item in providers if item.provider_id in backup_set
            ]
            saved_backups = tuple(profile.active_backup_provider_ids)
            profile.router.set_backup_provider_ids(saved_backups)
        if profile.on_backup_provider_ids_changed is not None:
            profile.on_backup_provider_ids_changed(saved_backups)
        return public_status_for_request(request)

    async def control_provider_detail(provider_id: str):
        if profile.provider_catalog is None:
            return JSONResponse(status_code=404, content={"detail": "Provider catalog unavailable"})
        provider = await asyncio.to_thread(profile.provider_catalog.get_record, provider_id)
        if provider is None:
            return JSONResponse(status_code=404, content={"detail": "Provider not found"})
        return JSONResponse(
            content=await asyncio.to_thread(profile.provider_catalog.editable_fields, provider),
            headers={"Cache-Control": "no-store"},
        )

    async def control_provider_keys(provider_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.provider_catalog is None:
            return JSONResponse(status_code=404, content={"detail": "Provider catalog unavailable"})
        try:
            keys = await asyncio.to_thread(profile.provider_catalog.list_api_keys, provider_id)
        except KeyError:
            return JSONResponse(status_code=404, content={"detail": "Provider or key not found"})
        return JSONResponse(content={"provider_id": provider_id, "keys": keys}, headers={"Cache-Control": "no-store"})

    async def control_provider_keys_add(provider_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.provider_catalog is None:
            return JSONResponse(status_code=503, content={"detail": "Provider catalog unavailable"})
        try:
            payload = await request.json()
            raw_keys = payload.get("keys", payload.get("api_keys")) if isinstance(payload, dict) else None
            if isinstance(raw_keys, str):
                raw_keys = [raw_keys]
            if not isinstance(raw_keys, list) or not raw_keys:
                raise ValueError("keys must be a non-empty array")
            keys = await asyncio.to_thread(profile.provider_catalog.add_api_keys, provider_id, raw_keys)
            await reload_catalog_providers()
        except KeyError:
            return JSONResponse(status_code=404, content={"detail": "Provider not found"})
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except (OSError, sqlite3.Error, ProviderConfigurationError) as exc:
            return JSONResponse(status_code=503, content={"detail": str(exc)})
        return JSONResponse(content={"provider_id": provider_id, "keys": keys}, headers={"Cache-Control": "no-store"})

    async def control_provider_key_reveal(provider_id: str, key_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.provider_catalog is None:
            return JSONResponse(status_code=503, content={"detail": "Provider catalog unavailable"})
        try:
            value = await asyncio.to_thread(profile.provider_catalog.reveal_api_key, provider_id, key_id)
        except KeyError:
            return JSONResponse(status_code=404, content={"detail": "Provider or key not found"})
        return JSONResponse(content={"provider_id": provider_id, "key_id": key_id, "value": value}, headers={"Cache-Control": "no-store"})

    async def control_provider_key_delete(provider_id: str, key_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.provider_catalog is None:
            return JSONResponse(status_code=503, content={"detail": "Provider catalog unavailable"})
        try:
            keys = await asyncio.to_thread(profile.provider_catalog.remove_api_key, provider_id, key_id)
            await reload_catalog_providers()
        except KeyError:
            return JSONResponse(status_code=404, content={"detail": "Provider or key not found"})
        except (OSError, sqlite3.Error, ProviderConfigurationError) as exc:
            return JSONResponse(status_code=503, content={"detail": str(exc)})
        return JSONResponse(content={"provider_id": provider_id, "keys": keys}, headers={"Cache-Control": "no-store"})

    async def control_provider_keys_order(provider_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.provider_catalog is None:
            return JSONResponse(status_code=503, content={"detail": "Provider catalog unavailable"})
        try:
            payload = await request.json()
            key_ids = payload.get("key_ids") if isinstance(payload, dict) else None
            if not isinstance(key_ids, list) or any(not isinstance(item, str) for item in key_ids):
                raise ValueError("key_ids must be an array of strings")
            keys = await asyncio.to_thread(profile.provider_catalog.reorder_api_keys, provider_id, key_ids)
            await reload_catalog_providers()
        except KeyError:
            return JSONResponse(status_code=404, content={"detail": "Provider not found"})
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except (OSError, sqlite3.Error, ProviderConfigurationError) as exc:
            return JSONResponse(status_code=503, content={"detail": str(exc)})
        return JSONResponse(content={"provider_id": provider_id, "keys": keys}, headers={"Cache-Control": "no-store"})

    async def control_provider_key_primary(provider_id: str, key_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.provider_catalog is None:
            return JSONResponse(status_code=503, content={"detail": "Provider catalog unavailable"})
        try:
            keys = await asyncio.to_thread(profile.provider_catalog.set_primary_api_key, provider_id, key_id)
            await reload_catalog_providers()
        except KeyError:
            return JSONResponse(status_code=404, content={"detail": "Provider or key not found"})
        except (OSError, sqlite3.Error, ProviderConfigurationError) as exc:
            return JSONResponse(status_code=503, content={"detail": str(exc)})
        return JSONResponse(content={"provider_id": provider_id, "keys": keys}, headers={"Cache-Control": "no-store"})

    async def control_provider_model_mappings(provider_id: str):
        if profile.provider_catalog is None:
            return JSONResponse(status_code=404, content={"detail": "Provider catalog unavailable"})
        try:
            mappings = await asyncio.to_thread(
                profile.provider_catalog.model_mappings,
                provider_id,
            )
        except KeyError:
            return JSONResponse(status_code=404, content={"detail": "Provider not found"})
        except (OSError, sqlite3.Error, ProviderConfigurationError) as exc:
            return JSONResponse(status_code=503, content={"detail": str(exc)})
        return JSONResponse(
            content={
                "provider_id": provider_id,
                "mappings": [
                    {"local_model": local_model, "upstream_model": upstream_model}
                    for local_model, upstream_model in mappings.items()
                ],
            },
            headers={"Cache-Control": "no-store"},
        )

    async def control_provider_model_mappings_update(
        provider_id: str,
        request: Request,
    ):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.provider_catalog is None:
            return JSONResponse(status_code=503, content={"detail": "Provider catalog unavailable"})
        try:
            payload = await request.json()
            rows = payload.get("mappings") if isinstance(payload, dict) else None
            if not isinstance(rows, list):
                raise ValueError("mappings must be an array")
            mappings: dict[str, str] = {}
            for index, row in enumerate(rows):
                if not isinstance(row, dict):
                    raise ValueError(f"mappings[{index}] must be an object")
                local_model = row.get("local_model")
                upstream_model = row.get("upstream_model")
                if not isinstance(local_model, str) or not local_model.strip():
                    raise ValueError(f"mappings[{index}].local_model must not be empty")
                if not isinstance(upstream_model, str) or not upstream_model.strip():
                    raise ValueError(f"mappings[{index}].upstream_model must not be empty")
                normalized_local_model = local_model.strip()
                if normalized_local_model in mappings:
                    raise ValueError(f"duplicate local model: {normalized_local_model}")
                mappings[normalized_local_model] = upstream_model.strip()
            saved = await asyncio.to_thread(
                profile.provider_catalog.replace_model_mappings,
                provider_id,
                mappings,
            )
            await reload_catalog_providers()
        except KeyError:
            return JSONResponse(status_code=404, content={"detail": "Provider not found"})
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except (OSError, sqlite3.Error, ProviderConfigurationError) as exc:
            return JSONResponse(status_code=503, content={"detail": str(exc)})
        return JSONResponse(
            content={
                "provider_id": provider_id,
                "mappings": [
                    {"local_model": local_model, "upstream_model": upstream_model}
                    for local_model, upstream_model in saved.items()
                ],
            },
            headers={"Cache-Control": "no-store"},
        )

    async def control_provider_create(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.provider_catalog is None:
            return JSONResponse(status_code=503, content={"detail": "Provider catalog unavailable"})
        try:
            payload = await request.json()
            if not isinstance(payload, dict):
                raise ValueError("Provider payload must be an object")
            created = await asyncio.to_thread(profile.provider_catalog.create_from_payload, payload)
            await reload_catalog_providers()
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except (OSError, sqlite3.Error, ProviderConfigurationError) as exc:
            return JSONResponse(status_code=503, content={"detail": str(exc)})
        return catalog_result_status(request, {"action": "created", "provider_id": created.provider_id})

    async def control_provider_update(provider_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.provider_catalog is None:
            return JSONResponse(status_code=503, content={"detail": "Provider catalog unavailable"})
        try:
            payload = await request.json()
            if not isinstance(payload, dict):
                raise ValueError("Provider payload must be an object")
            updated = await asyncio.to_thread(
                profile.provider_catalog.update_from_payload,
                provider_id,
                payload,
            )
            await reload_catalog_providers()
        except KeyError:
            return JSONResponse(status_code=404, content={"detail": "Provider not found"})
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except (OSError, sqlite3.Error, ProviderConfigurationError) as exc:
            return JSONResponse(status_code=503, content={"detail": str(exc)})
        return catalog_result_status(request, {"action": "updated", "provider_id": updated.provider_id})

    async def control_provider_delete(provider_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.provider_catalog is None:
            return JSONResponse(status_code=503, content={"detail": "Provider catalog unavailable"})
        current = profile.router.current_provider()
        if current is not None and current.provider_id == provider_id:
            return JSONResponse(status_code=409, content={"detail": "当前供应商不能删除，请先切换"})
        try:
            deleted = await asyncio.to_thread(profile.provider_catalog.delete_record, provider_id)
            await reload_catalog_providers()
        except KeyError:
            return JSONResponse(status_code=404, content={"detail": "Provider not found"})
        except (OSError, sqlite3.Error, ProviderConfigurationError) as exc:
            return JSONResponse(status_code=503, content={"detail": str(exc)})
        with profile.preferences_lock:
            profile.active_hidden_provider_ids.discard(provider_id)
            profile.active_backup_provider_ids[:] = [
                item for item in profile.active_backup_provider_ids if item != provider_id
            ]
            saved_backups = tuple(profile.active_backup_provider_ids)
            profile.router.set_backup_provider_ids(saved_backups)
            profile.active_provider_order[:] = [
                item for item in profile.active_provider_order if item != provider_id
            ]
            saved_hidden = tuple(
                item.provider_id
                for item in profile.router.providers()
                if item.provider_id in profile.active_hidden_provider_ids
            )
            saved_order = tuple(profile.active_provider_order)
        if profile.on_hidden_provider_ids_changed is not None:
            profile.on_hidden_provider_ids_changed(saved_hidden)
        if profile.on_backup_provider_ids_changed is not None:
            profile.on_backup_provider_ids_changed(saved_backups)
        if profile.on_provider_order_changed is not None:
            profile.on_provider_order_changed(saved_order)
        return catalog_result_status(
            request,
            {"action": "deleted", "provider_id": deleted.provider_id},
        )

    async def control_provider_import(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.provider_catalog_import is None:
            return JSONResponse(status_code=503, content={"detail": "CC Switch import unavailable"})
        try:
            payload = await request.json()
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JSONResponse(status_code=422, content={"detail": "Import payload must be valid JSON"})
        if payload is None:
            payload = {}
        if not isinstance(payload, dict) or not isinstance(payload.get("overwrite", False), bool):
            return JSONResponse(status_code=422, content={"detail": "overwrite must be boolean"})
        try:
            result = await asyncio.to_thread(
                profile.provider_catalog_import,
                bool(payload.get("overwrite", False)),
            )
            await reload_catalog_providers()
        except (OSError, sqlite3.Error, ValueError, ProviderConfigurationError) as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        return catalog_result_status(request, result)

    async def control_refresh(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.reload_providers is None:
            return JSONResponse(status_code=503, content={"detail": "刷新功能不可用"})
        current = profile.router.current_provider()
        try:
            providers = profile.reload_providers()
            with profile.preferences_lock:
                providers = order_proxy_providers(providers, profile.active_provider_order)
            profile.router.replace_providers(
                providers,
                preferred_id=current.provider_id if current else None,
            )
        except (OSError, ValueError, sqlite3.Error):
            return JSONResponse(status_code=503, content={"detail": "无法读取 CC Switch 数据库"})
        return public_status_for_request(request)

    async def control_config():
        if profile.config_fragment is None:
            return JSONResponse(status_code=503, content={"detail": "配置生成功能不可用"})
        return PlainTextResponse(profile.config_fragment(), headers={"Cache-Control": "no-store"})

    async def control_provider_launch_command(provider_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.provider_launch_command is None:
            return JSONResponse(status_code=404, content={"detail": "复制临时启动命令功能不可用"})
        provider = next(
            (item for item in profile.router.providers() if item.provider_id == provider_id),
            None,
        )
        if provider is None:
            return JSONResponse(status_code=404, content={"detail": "未找到该供应商"})
        try:
            command = dict(profile.provider_launch_command(provider))
        except (ProviderConfigurationError, TypeError, ValueError) as exc:
            return JSONResponse(status_code=409, content={"detail": str(exc)})
        if not isinstance(command.get("command"), str) or not command["command"].strip():
            return JSONResponse(status_code=503, content={"detail": "复制临时启动命令功能不可用"})
        return JSONResponse(
            content={
                "provider_id": provider.provider_id,
                "command": command["command"],
                "shell": str(command.get("shell") or "shell"),
            },
            headers={"Cache-Control": "no-store"},
        )

    async def control_status_upload_settings():
        if profile.status_upload_manager is None:
            return JSONResponse(status_code=503, content={"detail": "状态服务上传功能不可用"})
        return JSONResponse(profile.status_upload_manager.public_settings(), headers={"Cache-Control": "no-store"})

    async def control_status_upload_bootstrap(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.status_upload_manager is None:
            return JSONResponse(status_code=503, content={"detail": "状态服务上传功能不可用"})
        try:
            payload = await request.json()
            if not isinstance(payload, dict):
                raise ValueError("初始化参数必须是对象")
            host = payload.get("host")
            port = payload.get("port", 22)
            username = payload.get("username")
            password = payload.get("password")
            if not isinstance(host, str) or not host.strip():
                raise ValueError("服务器地址不能为空")
            if not isinstance(port, int) or not 1 <= port <= 65535:
                raise ValueError("SSH 端口无效")
            if not isinstance(username, str) or not username.strip():
                raise ValueError("SSH 用户名不能为空")
            if not isinstance(password, str) or not password:
                raise ValueError("首次初始化需要服务器密码")
            result = await run_in_threadpool(
                profile.status_upload_manager.bootstrap,
                host.strip(),
                port,
                username.strip(),
                password,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except Exception as exc:
            return JSONResponse(status_code=502, content={"detail": str(exc) or "SSH 初始化失败"})
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    async def control_status_upload_preview(provider_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.status_upload_preview is None:
            return JSONResponse(status_code=503, content={"detail": "状态服务上传功能不可用"})
        provider = next((item for item in profile.router.providers() if item.provider_id == provider_id), None)
        if provider is None:
            return JSONResponse(status_code=404, content={"detail": "未找到该供应商"})
        try:
            payload = await request.json()
            models = payload.get("models", []) if isinstance(payload, dict) else []
            if not isinstance(models, list) or any(not isinstance(model, str) for model in models):
                raise ValueError("models 必须是字符串数组")
            result = profile.status_upload_preview(provider, tuple(models))
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        return JSONResponse(dict(result), headers={"Cache-Control": "no-store"})

    async def control_status_upload(provider_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if profile.status_upload_manager is None or profile.status_upload_payload is None:
            return JSONResponse(status_code=503, content={"detail": "状态服务上传功能不可用"})
        provider = next((item for item in profile.router.providers() if item.provider_id == provider_id), None)
        if provider is None:
            return JSONResponse(status_code=404, content={"detail": "未找到该供应商"})
        try:
            payload = await request.json()
            models = payload.get("models") if isinstance(payload, dict) else None
            if not isinstance(models, list) or any(not isinstance(model, str) for model in models):
                raise ValueError("models 必须是字符串数组")
            export = profile.status_upload_payload(provider, tuple(models))
            result = await run_in_threadpool(profile.status_upload_manager.upload, dict(export))
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except Exception as exc:
            message = str(exc) or "上传失败"
            status = 409 if "重复" in message or "存在相同" in message else 502
            return JSONResponse(status_code=status, content={"detail": message})
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    async def control_status_management(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        manager = profile.status_upload_manager
        if manager is None:
            return JSONResponse(status_code=503, content={"detail": "状态服务管理功能不可用"})
        try:
            payload = await request.json()
            if not isinstance(payload, dict):
                raise ValueError("管理参数必须是对象")
            result = await run_in_threadpool(manager.manage, dict(payload))
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except Exception as exc:
            return JSONResponse(status_code=502, content={"detail": str(exc) or "状态服务管理失败"})
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    async def control_status_manual_probe(provider_id: str, request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        manager = profile.status_upload_manager
        if manager is None:
            return JSONResponse(status_code=503, content={"detail": "状态服务管理功能不可用"})
        try:
            payload = await request.json()
            models = payload.get("models") if isinstance(payload, dict) else None
            if (
                not isinstance(models, list)
                or not models
                or any(not isinstance(model, str) or not model for model in models)
                or len(models) != len(set(models))
            ):
                raise ValueError("models 必须是非空且不重复的字符串数组")
            result = await run_in_threadpool(manager.manual_probe, provider_id, tuple(models))
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
        except Exception as exc:
            return JSONResponse(status_code=502, content={"detail": str(exc) or "立即检测提交失败"})
        return JSONResponse(result, status_code=202, headers={"Cache-Control": "no-store"})

    async def control_update_status():
        if update_controller is None:
            return JSONResponse(
                content={
                    "supported": False,
                    "current_version": None,
                    "has_update": False,
                    "update_available": False,
                    "newer_available": False,
                    "latest_version": None,
                    "release_url": RELEASES_PAGE,
                    "notes": "",
                },
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(
            content=update_controller.status(),
            headers={"Cache-Control": "no-store"},
        )

    async def control_update_check(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if update_controller is None:
            return JSONResponse(status_code=503, content={"detail": "更新功能不可用"})
        try:
            status = await run_in_threadpool(update_controller.check)
        except UpdateError as exc:
            return JSONResponse(
                status_code=502,
                content={"detail": str(exc), "release_url": RELEASES_PAGE},
            )
        return JSONResponse(content=status, headers={"Cache-Control": "no-store"})

    async def control_update_apply(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if update_controller is None:
            return JSONResponse(status_code=503, content={"detail": "更新功能不可用"})
        if not update_controller.supported:
            return JSONResponse(
                status_code=409,
                content={"detail": "当前平台请手动下载安装最新版本", "release_url": RELEASES_PAGE},
            )
        try:
            await run_in_threadpool(update_controller.download)
        except UpdateError as exc:
            return JSONResponse(
                status_code=409,
                content={"detail": str(exc), "release_url": RELEASES_PAGE},
            )
        return JSONResponse(
            content={"status": "restarting"},
            background=BackgroundTask(update_controller.finalize),
        )

    async def control_shutdown(request: Request):
        if not _valid_control_request(request):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if on_shutdown_requested is None:
            return JSONResponse(status_code=503, content={"detail": "退出功能不可用"})
        return JSONResponse(
            content={"status": "stopping"},
            background=BackgroundTask(on_shutdown_requested),
        )

    app.add_api_route(f"{prefix}/", control_page, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/ui-config", control_ui_config, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/static/{{asset_name:path}}", control_asset, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/status", control_status, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/recovery-history", control_recovery_history, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/usage-history", control_usage_history, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/usage-timeline", control_usage_timeline, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/usage-weekday-hour", control_usage_weekday_hour, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/requests/{{key}}/stop", control_stop_request, methods=["POST"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/requests/{{key}}/attempts", control_request_attempts, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/requests", control_requests, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/request-debug", control_request_debug, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/request-debug/{{debug_id:path}}", control_request_debug_detail, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/sessions", control_sessions, methods=["GET"], include_in_schema=False)
    app.add_api_route(
        f"{prefix}/api/session-routes/{{session_key}}",
        control_session_route,
        methods=["POST"],
        include_in_schema=False,
    )
    app.add_api_route(f"{prefix}/api/source-routes", control_source_routes, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/source-routes/{{source_id}}", control_source_route, methods=["POST"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/retry-policy", control_retry_policy, methods=["POST"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/masking/settings", control_masking_settings, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/masking/settings", control_masking_update, methods=["PUT"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/masking/original/{{record_id}}/{{token}}", control_masking_original, methods=["POST"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/masking/report", control_masking_report, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/runtime-settings", control_runtime_settings, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/runtime-settings", control_update_runtime_settings, methods=["POST"], include_in_schema=False)
    app.add_api_route(
        f"{prefix}/api/runtime-settings/validate-database",
        control_validate_runtime_database,
        methods=["POST"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers/{{provider_id}}/select",
        control_select,
        methods=["POST"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers/{{provider_id}}/visibility",
        control_visibility,
        methods=["POST"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers/import/cc-switch",
        control_provider_import,
        methods=["POST"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers",
        control_provider_create,
        methods=["POST"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers/{{provider_id}}",
        control_provider_detail,
        methods=["GET"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers/{{provider_id}}/keys",
        control_provider_keys,
        methods=["GET"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers/{{provider_id}}/keys",
        control_provider_keys_add,
        methods=["POST"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers/{{provider_id}}/keys/order",
        control_provider_keys_order,
        methods=["POST"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers/{{provider_id}}/keys/{{key_id}}/reveal",
        control_provider_key_reveal,
        methods=["POST"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers/{{provider_id}}/keys/{{key_id}}/primary",
        control_provider_key_primary,
        methods=["POST"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers/{{provider_id}}/keys/{{key_id}}",
        control_provider_key_delete,
        methods=["DELETE"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers/{{provider_id}}/model-mappings",
        control_provider_model_mappings,
        methods=["GET"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers/{{provider_id}}/model-mappings",
        control_provider_model_mappings_update,
        methods=["PUT"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers/{{provider_id}}",
        control_provider_update,
        methods=["PUT"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers/{{provider_id}}",
        control_provider_delete,
        methods=["DELETE"],
        include_in_schema=False,
    )
    app.add_api_route(f"{prefix}/api/providers/order", control_provider_order, methods=["POST"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/providers/backups", control_provider_backups, methods=["POST"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/refresh", control_refresh, methods=["POST"], include_in_schema=False)
    app.add_api_route(
        f"{prefix}/api/{profile.config_endpoint_name}",
        control_config,
        methods=["GET"],
        include_in_schema=False,
    )
    app.add_api_route(
        f"{prefix}/api/providers/{{provider_id}}/launch-command",
        control_provider_launch_command,
        methods=["POST"],
        include_in_schema=False,
    )
    app.add_api_route(f"{prefix}/api/status-upload/settings", control_status_upload_settings, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/status-upload/bootstrap", control_status_upload_bootstrap, methods=["POST"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/providers/{{provider_id}}/status-upload/preview", control_status_upload_preview, methods=["POST"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/providers/{{provider_id}}/status-upload", control_status_upload, methods=["POST"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/status-management", control_status_management, methods=["POST"], include_in_schema=False)
    app.add_api_route(
        f"{prefix}/api/status-management/providers/{{provider_id}}/probe",
        control_status_manual_probe,
        methods=["POST"],
        include_in_schema=False,
    )
    app.add_api_route(f"{prefix}/api/shutdown", control_shutdown, methods=["POST"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/update", control_update_status, methods=["GET"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/update/check", control_update_check, methods=["POST"], include_in_schema=False)
    app.add_api_route(f"{prefix}/api/update/apply", control_update_apply, methods=["POST"], include_in_schema=False)
