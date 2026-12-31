"use strict";

const CONTROL_HEADER = { "X-Local-Proxy-Control": "1" };
const SESSION_ROUTE_CACHE_MS = 60_000;
const CONTROL_REQUEST_TIMEOUT_MS = 8_000;
const DEFAULT_CC_SWITCH_CODEX_MODEL = "gpt-5.6-sol";
const LOCAL_PROXY_PLACEHOLDER_KEYS = {
  codex: "local-codex-proxy",
  claude: "local-claude-proxy",
};
const CONTROL_BASE = (() => {
  const pathname = window.location?.pathname || "/control/codex/";
  if (/^\/control\/?$/.test(pathname)) return '/control';
  const match = pathname.match(/^\/control\/(codex|claude)(?:\/|$)/);
  return match ? `/control/${match[1]}` : "/control/codex";
})();

function controlUrl(path) {
  return `${CONTROL_BASE}${path.startsWith("/") ? path : `/${path}`}`;
}

function buildCcSwitchImportDeeplink({ serviceId, endpoint, homepage, providerName, defaultModel }) {
  const app = serviceId === "claude" ? "claude" : "codex";
  const normalizedEndpoint = String(endpoint || "").replace(/\/+$/, "");
  if (!normalizedEndpoint) throw new Error("本地中转地址不可用");
  const params = new URLSearchParams([
    ["resource", "provider"],
    ["app", app],
    ["name", providerName || "Codex Provider Hub"],
    ["homepage", homepage || normalizedEndpoint],
    ["endpoint", normalizedEndpoint],
    ["apiKey", LOCAL_PROXY_PLACEHOLDER_KEYS[app]],
    ["configFormat", "json"],
  ]);
  if (app === "codex") params.set("model", defaultModel || DEFAULT_CC_SWITCH_CODEX_MODEL);
  return `ccswitch://v1/import?${params.toString()}`;
}

async function fetchControl(path, options = {}) {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), CONTROL_REQUEST_TIMEOUT_MS);
  try {
    return await fetch(path, { ...options, signal: controller.signal });
  } catch (error) {
    if (error?.name === "AbortError") {
      throw new Error("本地中转响应超时，请检查服务是否卡住");
    }
    throw error;
  } finally {
    window.clearTimeout(timer);
  }
}

let latestStatus = null;
let latestHealthStatus = null;
let healthStatusError = null;
let pollTimer = null;
let healthPollTimer = null;
let toastTimer = null;
let renderedListSignature = null;
let statusRequestSequence = 0;
let statusRequestActive = false;
let healthRequestSequence = 0;
let controlRequestActive = false;
let healthRequestActive = false;
let monitorManagementLoading = false;
let monitorProviders = [];
let retryFormLoaded = false;
let latestRuntimeSettings = null;
let latestRecoveryHistory = null;
let recoveryHistoryRequestActive = false;
let recoveryHistoryLoadFailed = false;
let recoveryHistoryRetryAfter = 0;
let recoveryDetailsPinned = false;
let recoveryHideTimer = null;
let manageProvidersMode = false;
let draggedProviderId = null;
let healthDetailButton = null;
let historyDetailPinned = false;
let usageHistoryButton = null;
let usageHistoryProvider = null;
let usageHistoryItems = [];
let usageHistoryTotals = null;
let usageHistoryNextCursor = null;
let usageHistoryTotalCount = 0;
let usageHistoryLoading = false;
let usageHistoryRequestSequence = 0;
let usageHistoryWindow = "today";
let usageHistoryError = null;
let activeSessionsButton = null;
let activeSessionsProviderId = null;
let activeSessionsHideTimer = null;
let requestActiveItems = [];
let requestHistoryItems = [];
let requestNextCursor = null;
let requestTotalCount = 0;
let requestCacheSummary = null;
let requestPage = 0;
let requestLoading = false;
let requestRefreshing = false;
let requestLoadedMore = false;
let requestError = null;
let requestSequence = 0;
let requestSearchTimer = null;
let sessionRouteItems = [];
let sessionRouteSelectedKey = "";
let sessionRouteLoading = false;
let sessionRouteSequence = 0;
let sessionRouteError = null;
let sessionRouteLastReadAt = 0;
let sourceRouteItems = [];
let sourceRouteSelectedId = "";
let sourceRouteLoading = false;
let sourceRouteError = null;
let sourceRouteLastReadAt = 0;
let routeSettingsTab = "session";
let timeRangeTarget = null;
let timeRangeAnchor = null;
let trendRangeApply = null;
let timeRangesRestored = false;
const customTimeRanges = { usage: null, requests: null };
const appliedTimeWindows = { usage: "today", requests: "24h" };
let uiConfig = {
  display_name: "本地中转",
  brand_mark: "LP",
  client_name: "客户端",
  protocol_label: "—",
  proxy_url: "",
  peer_console_label: "切换控制台",
  peer_console_url: "#",
  config_endpoint: controlUrl("/api/config"),
  config_button_label: "复制客户端配置",
  config_location_label: "客户端配置文件",
  config_location_hint: "配置片段的默认位置",
  data_directory: "—",
  config_location: "—",
  restart_config_text: "端口和局域网设置重启后生效；端口变更时需更新客户端配置。",
  copy_config_success_title: "配置已复制",
  copy_config_success_detail: "配置片段已复制到剪贴板。",
  shutdown_client_name: "客户端",
  provider_label: "客户端",
  theme_storage_key: "local-proxy-theme",
  features: {
    usage_history: true,
    session_routing: false,
    provider_launch_command: false,
    status_upload: false,
    deepseek_compatibility: false,
    conversation_turn_limit: false,
    full_request_logging: false,
    provider_catalog: false,
  },
};

const providerList = document.querySelector("#provider-list");
const emptyState = document.querySelector("#empty-state");
const searchInput = document.querySelector("#search");
const usageWindow = document.querySelector("#usage-window");
const manageProvidersButton = document.querySelector("#manage-providers");
const providerCatalogActions = document.querySelector("#provider-catalog-actions");
const addProviderButton = document.querySelector("#add-provider");
const importProvidersButton = document.querySelector("#import-providers");
const providerImportMode = document.querySelector("#provider-import-mode");
let providerFilter = "all";
const providerActionsMenu = document.querySelector("#provider-actions-menu");
const providerFailoverToggle = document.querySelector("#provider-failover-toggle");
let providerActionsAnchor = null;
let providerActionsId = null;
let providerListRenderPending = false;
let flushingProviderListRender = false;
let providerEditorKeys = [];
let providerEditorRevealedKeyId = "";
let providerEditorRevealedKeyValue = "";
let editorGeneration = 0;
let revealGeneration = 0;
let originalKeyIds = [];
let keyMenuAnchor = null;
let providerEditorSaving = false;
let nextKeyId = 0;
let providerEditorInitialSnapshot = "";
let failoverSaving = false;
const footerMessage = document.querySelector("#footer-message");
const retryForm = document.querySelector("#retry-form");
const runtimeForm = document.querySelector("#runtime-form");
const runtimeMenuPosition = runtimeForm.elements.namedItem("menu-position");
const pageMenu = document.querySelector("#page-menu");
const openPageMenu = document.querySelector("#open-page-menu");
const sidebarToggle = document.querySelector("#toggle-sidebar");
const runtimeLanAccessInput = document.querySelector("#runtime-lan-access");
const runtimePortInput = document.querySelector("#runtime-port");
const runtimeDatabaseInput = document.querySelector("#runtime-database-path");
const runtimeHealthUrlInput = document.querySelector("#runtime-health-url");
const runtimeResponseHeadersTimeoutInput = document.querySelector("#runtime-response-headers-timeout");
const runtimeResponseHeadersTimeoutMinutesInput = document.querySelector("#runtime-response-headers-timeout-minutes");
const runtimeStreamIdleTimeoutInput = document.querySelector("#runtime-stream-idle-timeout");
const runtimeStreamIdleTimeoutMinutesInput = document.querySelector("#runtime-stream-idle-timeout-minutes");
const runtimeShowLaunchCommandInput = document.querySelector("#runtime-show-launch-command");
const runtimeShowStatusUploadInput = document.querySelector("#runtime-show-status-upload");
const runtimeShowMonitorManagementInput = document.querySelector("#runtime-show-monitor-management");
const runtimeDeepseekCompatibilityInput = document.querySelector("#runtime-deepseek-compatibility");
const runtimeConversationTurnLimitInput = document.querySelector("#runtime-conversation-turn-limit");
const runtimeTurnCount = document.querySelector("#runtime-turn-count");
const runtimeTurnMode = document.querySelector("#runtime-turn-mode");
const runtimeFullRequestLoggingInput = document.querySelector("#runtime-full-request-logging");
const themeButton = document.querySelector("#theme-button");
const themeMenu = document.querySelector("#theme-menu");
const recovery = document.querySelector("#recovery");
const recoveryDetailsButton = document.querySelector("#recovery-details-button");
const recoveryPopover = document.querySelector("#recovery-popover");
const recoveryErrorList = document.querySelector("#recovery-error-list");
const recoveryHistoryMeta = document.querySelector("#recovery-history-meta");
const providerHealthPopover = document.querySelector("#provider-health-popover");
const activeSessionsPopover = document.querySelector("#active-sessions-popover");
const usageHistoryPopover = document.querySelector("#usage-history-popover");
const usageHistoryTitle = document.querySelector("#usage-history-title");
const usageHistoryMeta = document.querySelector("#usage-history-meta");
const usageHistorySummary = document.querySelector("#usage-history-summary");
const usageHistoryList = document.querySelector("#usage-history-list");
const usageHistoryMore = document.querySelector("#usage-history-more");
const usageHistoryClose = document.querySelector("#usage-history-close");
const historyDetailPopover = document.querySelector("#history-detail-popover");
const providerEditor = document.querySelector("#provider-editor");
const providerEditorForm = document.querySelector("#provider-editor-form");
const providerEditorTitle = document.querySelector("#provider-editor-title");
const providerEditorId = document.querySelector("#provider-editor-id");
const providerEditorName = document.querySelector("#provider-editor-name");
const providerEditorBaseUrl = document.querySelector("#provider-editor-base-url");
const providerEditorWireApi = document.querySelector("#provider-editor-wire-api");
const providerEditorTransport = document.querySelector("#provider-editor-transport");
const providerEditorModel = document.querySelector("#provider-editor-model");
const providerEditorKeyCount = document.querySelector("#provider-editor-key-count");
const providerEditorKeyList = document.querySelector("#provider-editor-key-list");
const providerEditorAddKeys = document.querySelector("#provider-editor-add-keys");
const providerEditorHeaders = document.querySelector("#provider-editor-headers");
const providerEditorQuery = document.querySelector("#provider-editor-query");
const providerEditorError = document.querySelector("#provider-editor-error");
const providerEditorBackup = document.querySelector("#provider-editor-backup");
const providerKeyMenu = document.querySelector("#provider-key-menu");
const providerEditorSave = document.querySelector("#provider-editor-save");
const providerEditorClose = document.querySelector("#provider-editor-close");
const providerEditorCancel = document.querySelector("#provider-editor-cancel");
const modelMappingEditor = document.querySelector("#model-mapping-editor");
const providerRoleEditor = document.querySelector("#provider-role-editor");
const providerRoleForm = document.querySelector("#provider-role-form");
const providerRoleProvider = document.querySelector("#provider-role-provider");
const providerRoleModel = document.querySelector("#provider-role-model");
const providerRoleEffort = document.querySelector("#provider-role-effort");
const providerRoleError = document.querySelector("#provider-role-error");
const providerRoleSave = document.querySelector("#provider-role-save");
const modelMappingForm = document.querySelector("#model-mapping-form");
const modelMappingProvider = document.querySelector("#model-mapping-provider");
const modelMappingList = document.querySelector("#model-mapping-list");
const modelMappingEmpty = document.querySelector("#model-mapping-empty");
const modelMappingAdd = document.querySelector("#model-mapping-add");
const modelMappingError = document.querySelector("#model-mapping-error");
const modelMappingSave = document.querySelector("#model-mapping-save");
const modelMappingClose = document.querySelector("#model-mapping-close");
const modelMappingCancel = document.querySelector("#model-mapping-cancel");
const requestList = document.querySelector("#request-list");
const requestsEmpty = document.querySelector("#requests-empty");
const requestWindow = document.querySelector("#request-window");
const requestStatus = document.querySelector("#request-status");
const requestProvider = document.querySelector("#request-provider");
const requestSource = document.querySelector("#request-source");
let requestSourcesReadAt = 0;
let requestSourcesLoading = false;
const requestQuery = document.querySelector("#request-query");
const requestSize = document.querySelector("#requests-size");
const requestTarget = document.querySelector("#requests-target");
let requestPageSize = Number(requestSize.value);
const sessionRouteSettingsButton = document.querySelector("#session-route-settings");
const sessionRoutePopover = document.querySelector("#session-route-popover");
const sessionRouteSessionSelect = document.querySelector("#session-route-session");
const sessionRouteProviderSelect = document.querySelector("#session-route-provider");
const sessionRouteMeta = document.querySelector("#session-route-meta");
const routeTabSession = document.querySelector("#route-tab-session");
const routeTabSource = document.querySelector("#route-tab-source");
const routePanelSession = document.querySelector("#route-panel-session");
const routePanelSource = document.querySelector("#route-panel-source");
const sourceRouteSourceSelect = document.querySelector("#source-route-source");
const sourceRouteProviderSelect = document.querySelector("#source-route-provider");
const sourceRouteMeta = document.querySelector("#source-route-meta");
const routeSave = document.querySelector("#route-save");
const timeRangePopover = document.querySelector("#time-range-popover");
const timeRangeTitle = document.querySelector("#time-range-title");
const timeRangeHint = document.querySelector("#time-range-hint");
const timeRangeStartDate = document.querySelector("#time-range-start-date");
const timeRangeStartTime = document.querySelector("#time-range-start-time");
const timeRangeEndDate = document.querySelector("#time-range-end-date");
const timeRangeEndTime = document.querySelector("#time-range-end-time");
const timeRangeError = document.querySelector("#time-range-error");
const timeRangeClose = document.querySelector("#time-range-close");
const timeRangeCancel = document.querySelector("#time-range-cancel");
const timeRangeApply = document.querySelector("#time-range-apply");
const statusUploadModal = document.querySelector("#status-upload-modal");
const statusUploadProviderLabel = document.querySelector("#status-upload-provider");
const statusUploadModels = document.querySelector("#status-upload-models");
const statusUploadSsh = document.querySelector("#status-upload-ssh");
const statusUploadError = document.querySelector("#status-upload-error");
const statusUploadSubmit = document.querySelector("#status-upload-submit");
const statusUploadChangeTarget = document.querySelector("#status-upload-change-target");
let statusUploadProvider = null;
let statusUploadPreview = null;
const themeMedia = window.matchMedia("(prefers-color-scheme: dark)");
let themeStorageKey = "local-proxy-theme";
const RECOVERY_HISTORY_PAGE_SIZE = 50;
const RECOVERY_HISTORY_RETRY_DELAY_MS = 2000;

function text(selector, value) {
  const element = document.querySelector(selector);
  if (element && value != null) element.textContent = String(value);
}

function closeStatusUploadModal() {
  if (!statusUploadModal) return;
  statusUploadModal.hidden = true;
  statusUploadProvider = null;
  statusUploadPreview = null;
}

function setStatusUploadError(message) {
  if (!statusUploadError) return;
  statusUploadError.hidden = !message;
  statusUploadError.textContent = message || "";
}

function renderUploadModelFields(models) {
  statusUploadModels.replaceChildren();
  for (const model of models) {
    const row = document.createElement("div");
    row.className = "status-upload-model-row";
    const input = document.createElement("input");
    input.type = "text";
    input.value = model;
    input.placeholder = "模型名称";
    input.className = "status-upload-model-input";
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "icon-button status-upload-remove";
    remove.textContent = "×";
    remove.title = "删除模型";
    remove.addEventListener("click", () => row.remove());
    row.append(input, remove);
    statusUploadModels.append(row);
  }
}

async function openStatusUpload(provider) {
  statusUploadProvider = provider;
  setStatusUploadError("");
  statusUploadProviderLabel.textContent = provider.name;
  statusUploadSsh.hidden = true;
  statusUploadSubmit.disabled = true;
  statusUploadModal.hidden = false;
  try {
    const settingsResponse = await fetch(controlUrl("/api/status-upload/settings"), { cache: "no-store" });
    const settings = settingsResponse.ok ? await settingsResponse.json() : {};
    const previewResponse = await fetch(controlUrl(`/api/providers/${encodeURIComponent(provider.provider_id)}/status-upload/preview`), {
      method: "POST", headers: { ...CONTROL_HEADER, "Content-Type": "application/json" }, body: JSON.stringify({ models: [] }), cache: "no-store",
    });
    const preview = await previewResponse.json().catch(() => ({}));
    if (!previewResponse.ok || preview.supported !== true) throw new Error(preview.detail || preview.reason || "该供应商不支持上传");
    statusUploadPreview = preview;
    renderUploadModelFields(preview.suggested_models || []);
    statusUploadSsh.hidden = settings.initialized === true;
    statusUploadChangeTarget.hidden = settings.initialized !== true;
    document.querySelector("#status-upload-host").value = settings.host || "118.195.178.173";
    document.querySelector("#status-upload-port").value = settings.port || 22;
    document.querySelector("#status-upload-user").value = settings.username || "ubuntu";
    statusUploadSubmit.disabled = false;
  } catch (error) {
    setStatusUploadError(error?.message || "无法读取上传配置");
  }
}

async function submitStatusUpload() {
  if (!statusUploadProvider) return;
  const models = [...statusUploadModels.querySelectorAll("input")].map((input) => input.value.trim()).filter(Boolean);
  if (!models.length) { setStatusUploadError("至少填写一个检测模型"); return; }
  statusUploadSubmit.disabled = true;
  setStatusUploadError("");
  try {
    if (!statusUploadSsh.hidden) {
      const bootstrapResponse = await fetch(controlUrl("/api/status-upload/bootstrap"), {
        method: "POST", headers: { ...CONTROL_HEADER, "Content-Type": "application/json" },
        body: JSON.stringify({ host: document.querySelector("#status-upload-host").value.trim(), port: Number(document.querySelector("#status-upload-port").value), username: document.querySelector("#status-upload-user").value.trim(), password: document.querySelector("#status-upload-password").value }),
        cache: "no-store",
      });
      if (!bootstrapResponse.ok) throw new Error((await bootstrapResponse.json().catch(() => ({}))).detail || "SSH 初始化失败");
      statusUploadSsh.hidden = true;
      statusUploadChangeTarget.hidden = false;
    }
    const response = await fetch(controlUrl(`/api/providers/${encodeURIComponent(statusUploadProvider.provider_id)}/status-upload`), {
      method: "POST", headers: { ...CONTROL_HEADER, "Content-Type": "application/json" }, body: JSON.stringify({ models }), cache: "no-store",
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || `HTTP ${response.status}`);
    const uploadedName = statusUploadProvider.name;
    closeStatusUploadModal();
    showToast("上传成功", `${uploadedName} 已加入服务器检测配置。状态页：${payload.status_url || "服务器 /codex-status/"}`);
  } catch (error) {
    setStatusUploadError(error?.message || "上传失败");
  } finally {
    statusUploadSubmit.disabled = false;
  }
}

function viewStorageKey(serviceId = uiConfig.service_id || "local") {
  return `local-proxy-view-${serviceId || "local"}`;
}

function normalizeViewName(viewName, requestsEnabled = true) {
  const allowed = ["providers", "sources", "requests", "masking", "usage", "settings", "runtime", "monitor"];
  if (!allowed.includes(viewName)) return "providers";
  if (["requests", "usage"].includes(viewName) && !requestsEnabled) return "providers";
  if (viewName === "monitor" && latestRuntimeSettings?.show_monitor_management === false) return "providers";
  return viewName;
}

function renderProviderManagementState() {
  if (typeof providerCatalogActions === "undefined" || !providerCatalogActions) return;
  const managing = typeof manageProvidersMode !== "undefined" && manageProvidersMode;
  providerCatalogActions.toggleAttribute(
    "hidden",
    uiConfig.features.provider_catalog !== true || !managing,
  );
  const board = document.querySelector("#provider-board");
  board.className = managing ? "manage panel" : "dashboard";
  for (const selector of ["#provider-board .stats", "#provider-board .route", "#provider-period"]) {
    document.querySelector(selector).hidden = managing;
  }
  const connection = board.querySelector(".route-connection");
  board.querySelector(managing ? "#provider-bar .tabs" : ".route .facts").after(connection);
  document.querySelector("#provider-bar").classList.toggle("dailybar", !managing);
  document.querySelector("#provider-scroll").classList.toggle("list", managing);
  board.querySelector(".labels").hidden = !managing;
  board.querySelector(".foot").hidden = !managing;
  providerList.classList.toggle("cards", !managing);
  addProviderButton.hidden = providerCatalogActions.hidden;
  manageProvidersButton.classList.toggle("primary", !managing);
  manageProvidersButton.setAttribute("aria-pressed", String(managing));
  manageProvidersButton.innerHTML = managing ? providerIcon("check") + "完成管理" : providerIcon("gear") + "管理";
  text("#providers-title", managing ? "供应商管理" : "供应商");
  if (latestStatus) renderUsageSummary();
}

function applyUiConfig(config) {
  if (!config || typeof config !== "object") return;
  uiConfig = {
    ...uiConfig,
    ...config,
    features: { ...uiConfig.features, ...(config.features || {}) },
  };
  themeStorageKey = uiConfig.theme_storage_key || "local-proxy-theme";
  document.title = uiConfig.display_name;
  document.querySelector(".app-window").setAttribute("aria-label", `${uiConfig.display_name}控制台`);
  text(".brand-mark", uiConfig.brand_mark);
  text(".brand-copy h1", uiConfig.display_name);
  text(
    ".brand-copy p",
    uiConfig.features.provider_catalog === true
      ? `使用本地供应商目录，切换后无需重启 ${uiConfig.client_name}`
      : `从 CC Switch 读取供应商，切换后无需重启 ${uiConfig.client_name}`,
  );
  const peerLink = document.querySelector(".console-link");
  peerLink.href = uiConfig.peer_console_url || "#";
  peerLink.textContent = uiConfig.peer_console_label || "切换控制台";
  text("#proxy-url", uiConfig.proxy_url || "—");
  text("#wire-api", uiConfig.protocol_label || "—");
  text(".req-head .rtok", uiConfig.service_id === "claude" ? "Token" : "Token / 缓存");
  text("#runtime-config-label", uiConfig.config_location_label);
  text("#runtime-config-hint", uiConfig.config_location_hint);
  text("#runtime-data-directory", uiConfig.data_directory);
  text("#runtime-config-location", uiConfig.config_location);
  text("#runtime-port-hint", `修改后需要重启中转，并更新 ${uiConfig.client_name} 配置`);
  text("#runtime-restart-notice", uiConfig.restart_config_text);
  text("#copy-config", uiConfig.config_button_label);
  text(
    "#footer-message",
    uiConfig.features.provider_launch_command
      ? "Key 仅在复制临时启动命令时写入剪贴板，不会显示或写入日志"
      : "Key 不会显示，也不会写入页面或日志",
  );
  document.querySelector("#usage-history-popover")?.toggleAttribute(
    "hidden",
    uiConfig.features.usage_history === false,
  );
  document.querySelector('[data-view="requests"]')?.toggleAttribute(
    "hidden",
    uiConfig.features.usage_history === false,
  );
  document.querySelector('[data-view="usage"]')?.toggleAttribute("hidden", uiConfig.features.usage_history === false);
  document.querySelector("#usage-share-button")?.toggleAttribute("hidden", uiConfig.features.usage_history === false);
  window.dispatchEvent(new CustomEvent("local-proxy:classic-view-change"));
  if (typeof sessionRouteSettingsButton !== "undefined" && sessionRouteSettingsButton) {
    sessionRouteSettingsButton.toggleAttribute(
      "hidden",
      uiConfig.features.session_routing !== true,
    );
  }
  document.querySelector("#runtime-launch-command-row")?.toggleAttribute(
    "hidden",
    uiConfig.features.provider_launch_command !== true,
  );
  document.querySelector("#runtime-status-upload-row")?.toggleAttribute(
    "hidden",
    uiConfig.features.status_upload !== true,
  );
  document.querySelector("#runtime-deepseek-compatibility-row")?.toggleAttribute(
    "hidden",
    uiConfig.features.deepseek_compatibility !== true,
  );
  document.querySelector("#runtime-conversation-turn-limit-row")?.toggleAttribute(
    "hidden",
    uiConfig.features.conversation_turn_limit !== true,
  );
  document.querySelector("#runtime-full-request-logging-row")?.toggleAttribute(
    "hidden",
    uiConfig.features.full_request_logging !== true,
  );
  document.querySelector("#runtime-debug-storage")?.toggleAttribute("hidden", uiConfig.features.full_request_logging !== true);
  text("#provider-endpoint", uiConfig.proxy_url || "—");
  renderProviderManagementState();
  const refreshButton = document.querySelector("#refresh-button");
  if (uiConfig.features.provider_catalog === true) {
    refreshButton.title = "重新读取本地供应商目录";
    refreshButton.setAttribute("aria-label", "重新读取本地供应商目录");
    text("#runtime-database-hint", "CC Switch 数据库仅作为手动导入来源");
  }
}

function requestsViewEnabled() {
  const button = document.querySelector('.view-tab[data-view="requests"]');
  return Boolean(button && !button.hidden);
}

function persistView(viewName) {
  try {
    localStorage.setItem(viewStorageKey(), viewName);
  } catch (error) {}
}

function restoreView() {
  let savedView = "providers";
  try {
    savedView = localStorage.getItem(viewStorageKey()) || "providers";
  } catch (error) {}
  const view = normalizeViewName(savedView, requestsViewEnabled());
  switchView(view, { persist: false });
  if (view !== savedView) persistView(view);
}

function padTimePart(value) {
  return String(value).padStart(2, "0");
}

function localDateValue(milliseconds) {
  const value = new Date(milliseconds);
  return `${value.getFullYear()}-${padTimePart(value.getMonth() + 1)}-${padTimePart(value.getDate())}`;
}

function localTimeValue(milliseconds) {
  const value = new Date(milliseconds);
  return `${padTimePart(value.getHours())}:${padTimePart(value.getMinutes())}:${padTimePart(value.getSeconds())}`;
}

function parseLocalDateTime(dateValue, timeValue) {
  if (!dateValue || !timeValue) return Number.NaN;
  return new Date(`${dateValue}T${timeValue}`).getTime();
}

function formatCustomRange(range, { includeYear = false } = {}) {
  if (!range) return "";
  const format = (milliseconds) => {
    const value = new Date(milliseconds);
    const date = includeYear
      ? `${value.getFullYear()}-${padTimePart(value.getMonth() + 1)}-${padTimePart(value.getDate())}`
      : `${padTimePart(value.getMonth() + 1)}/${padTimePart(value.getDate())}`;
    return `${date} ${localTimeValue(milliseconds)}`;
  };
  return `${format(range.start)} 至 ${format(range.end)}`;
}

function localDayEnd(milliseconds) {
  const value = new Date(milliseconds);
  value.setHours(23, 59, 59, 999);
  return value.getTime();
}

function defaultTimeWindow(target) {
  return target === "usage" ? "today" : "24h";
}

function validTimeWindow(target, windowName) {
  const allowed = target === "usage"
    ? ["today", "24h", "7d", "30d", "all", "custom"]
    : ["1h", "6h", "24h", "7d", "custom"];
  return allowed.includes(windowName);
}

function validStoredTimeRange(target, range, now = Date.now()) {
  if (!range || !Number.isFinite(range.start) || !Number.isFinite(range.end)) return false;
  if (range.start >= range.end || range.start > now || range.end > localDayEnd(now)) return false;
  if (target !== "requests") return true;
  return range.start >= now - 7 * 24 * 3600_000
    && range.end - range.start <= 7 * 24 * 3600_000;
}

function restoredTimeRangePreference(target, stored, now = Date.now()) {
  const legacy = stored && typeof stored === "object" && !("window" in stored);
  const candidateRange = legacy ? stored : stored?.range;
  const range = validStoredTimeRange(target, candidateRange, now) ? candidateRange : null;
  const candidateWindow = legacy ? "custom" : stored?.window;
  const windowName = validTimeWindow(target, candidateWindow)
    ? candidateWindow
    : defaultTimeWindow(target);
  return windowName === "custom" && !range
    ? { window: defaultTimeWindow(target), range: null }
    : { window: windowName, range };
}

function timeRangeStoragePayload(target) {
  return {
    window: appliedTimeWindows[target],
    range: customTimeRanges[target],
  };
}

function timeRangeSelect(target) {
  return target === "usage" ? usageWindow : requestWindow;
}

function timeRangeStorageKey(target) {
  return `local-proxy-time-range-${uiConfig.service_id || "local"}-${target}`;
}

function persistTimeRange(target) {
  try {
    localStorage.setItem(
      timeRangeStorageKey(target),
      JSON.stringify(timeRangeStoragePayload(target)),
    );
  } catch (error) {}
}

function restoreTimeRanges() {
  if (timeRangesRestored) return;
  timeRangesRestored = true;
  for (const target of ["usage", "requests"]) {
    try {
      const stored = JSON.parse(localStorage.getItem(timeRangeStorageKey(target)) || "null");
      const preference = restoredTimeRangePreference(target, stored);
      customTimeRanges[target] = preference.range;
      appliedTimeWindows[target] = preference.window;
      timeRangeSelect(target).value = preference.window;
    } catch (error) {}
  }
  updateTimeRangeDisplay();
}

function syncSelect(select) {
  select.dispatchEvent(new Event("studio:sync"));
}

function compactTimeRange(range) {
  const from = localDateValue(range.start).slice(5).replace("-", "/");
  const to = localDateValue(range.end).slice(5).replace("-", "/");
  return from === to
    ? from + " " + localTimeValue(range.start).slice(0, 5) + " – " + localTimeValue(range.end).slice(0, 5)
    : from + " – " + to;
}

function updateTimeRangeDisplay() {
  for (const target of ["usage", "requests"]) {
    const select = timeRangeSelect(target);
    const range = appliedTimeWindows[target] === "custom" && customTimeRanges[target];
    select.dataset.rangeLabel = range ? compactTimeRange(range) : "";
    select.title = range ? formatCustomRange(range, { includeYear: true }) : "";
    syncSelect(select);
  }
  const usageLabel = document.querySelector("#usage-range-label");
  const usageRange = appliedTimeWindows.usage === "custom" ? customTimeRanges.usage : null;
  usageLabel.hidden = !usageRange;
  usageLabel.textContent = usageRange ? formatCustomRange(usageRange) : "";
  usageLabel.title = usageRange ? formatCustomRange(usageRange, { includeYear: true }) : "";
}

function timeRangeParams(target) {
  const params = new URLSearchParams();
  const windowName = appliedTimeWindows[target];
  params.set(target === "usage" ? "usage_window" : "window", windowName);
  const range = customTimeRanges[target];
  if (windowName === "custom" && range) {
    params.set("start_at", String(range.start));
    params.set("end_at", String(range.end + 999));
  }
  return params;
}

function openTimeRangePopover(target, anchor, initialRange = null) {
  timeRangeTarget = target;
  timeRangeAnchor = anchor.id ? document.getElementById(anchor.id + "-trigger") || anchor : anchor;
  const now = Math.floor(Date.now() / 1000) * 1000;
  const range = initialRange || customTimeRanges[target] || { start: now - 3600_000, end: now };
  timeRangeTitle.textContent = "自定义时间";
  timeRangeHint.textContent = target === "requests" ? "请求记录仅保留最近 7 天" : "本地时间 · 精确到秒";
  timeRangeStartDate.value = localDateValue(range.start);
  timeRangeStartTime.value = localTimeValue(range.start);
  timeRangeEndDate.value = localDateValue(range.end);
  timeRangeEndTime.value = localTimeValue(range.end);
  timeRangeError.hidden = true;
  timeRangeError.textContent = "";
  timeRangePopover.hidden = false;
  timeRangePopover.classList.add("show");
  timeRangePopover.showModal();
  timeRangeStartDate.focus();
}

function closeTimeRangePopover({ restoreSelection = false } = {}) {
  if (restoreSelection && timeRangeTarget && timeRangeTarget !== "trend") {
    const select = timeRangeSelect(timeRangeTarget);
    select.value = appliedTimeWindows[timeRangeTarget];
    syncSelect(select);
  }
  const anchor = timeRangeAnchor;
  timeRangePopover.classList.remove("show");
  trendRangeApply = null;
  timeRangePopover.close();
  timeRangePopover.hidden = true;
  timeRangeTarget = null;
  timeRangeAnchor = null;
  anchor?.focus();
}

function refreshForTimeRange(target) {
  updateTimeRangeDisplay();
  if (target === "usage") {
    closeUsageHistoryPopover();
    renderedListSignature = null;
    void readStatus();
  } else {
    void readRequests({ reset: true });
  }
}

function applyCustomTimeRange() {
  if (!timeRangeTarget) return;
  const start = parseLocalDateTime(timeRangeStartDate.value, timeRangeStartTime.value);
  const end = parseLocalDateTime(timeRangeEndDate.value, timeRangeEndTime.value);
  const now = Date.now();
  let message = "";
  if (!Number.isFinite(start) || !Number.isFinite(end)) {
    message = "请完整选择开始日期、时间和结束日期、时间。";
  } else if (start >= end) {
    message = "开始时间必须早于结束时间。";
  } else if (start > now) {
    message = "开始时间不能晚于当前时间。";
  } else if (end > localDayEnd(now)) {
    message = "结束时间不能晚于今天 23:59:59。";
  } else if (
    timeRangeTarget === "requests"
    && (end - start > 7 * 24 * 3600_000 || start < now - 7 * 24 * 3600_000)
  ) {
    message = "请求记录只保留最近 7 天，请在可用范围内选择。";
  }
  if (message) {
    timeRangeError.textContent = message;
    timeRangeError.hidden = false;
    return;
  }
  const target = timeRangeTarget;
  if (target === "trend") {
    const apply = trendRangeApply;
    closeTimeRangePopover();
    apply?.({ startAt: start, endAt: end });
    return;
  }
  customTimeRanges[target] = {
    start: Math.floor(start / 1000) * 1000,
    end: Math.floor(end / 1000) * 1000,
  };
  appliedTimeWindows[target] = "custom";
  timeRangeSelect(target).value = "custom";
  persistTimeRange(target);
  closeTimeRangePopover();
  refreshForTimeRange(target);
}

async function readUiConfig() {
  try {
    const response = await fetchControl(controlUrl("/api/ui-config"), { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    applyUiConfig(await response.json());
  } catch {
    applyUiConfig(uiConfig);
  }
  restoreTimeRanges();
}

function themePreference() {
  const value = document.documentElement.dataset.themePreference;
  return ["system", "light", "dark"].includes(value) ? value : "system";
}

function applyTheme(preference, { persist = false } = {}) {
  const resolved = preference === "dark" || (preference === "system" && themeMedia.matches)
    ? "dark"
    : "light";
  document.documentElement.dataset.themePreference = preference;
  document.documentElement.dataset.theme = resolved;
  if (persist) {
    try {
    window.localStorage.setItem(themeStorageKey, preference);
    } catch (error) {}
  }
  const labels = { system: "跟随系统", light: "浅色", dark: "深色" };
  document.querySelector("#theme-icon").textContent = preference === "system"
    ? "◐"
    : resolved === "dark" ? "☾" : "☀";
  themeButton.title = `主题：${labels[preference]}`;
  for (const item of themeMenu.querySelectorAll("[data-theme-value]")) {
    item.setAttribute("aria-checked", String(item.dataset.themeValue === preference));
  }
}

function setThemeMenuOpen(open) {
  themeMenu.hidden = !open;
  themeButton.setAttribute("aria-expanded", String(open));
}

function attemptLabel(value) {
  return Number(value) === -1 ? "无限" : String(value);
}

function positionRecoveryPopover() {
  const buttonRect = recoveryDetailsButton.getBoundingClientRect();
  const routingRect = recovery.closest(".route").getBoundingClientRect();
  const popoverRect = recoveryPopover.getBoundingClientRect();
  const margin = 12;
  const gap = 12;
  const preferredLeft = routingRect.left - popoverRect.width - gap;
  const fallbackLeft = Math.min(
    document.documentElement.clientWidth - popoverRect.width - margin,
    Math.max(margin, buttonRect.right - popoverRect.width),
  );
  const left = preferredLeft >= margin ? preferredLeft : fallbackLeft;
  const centeredTop = buttonRect.top + buttonRect.height / 2 - popoverRect.height / 2;
  const top = Math.min(
    window.innerHeight - popoverRect.height - margin,
    Math.max(margin, centeredTop),
  );
  recoveryPopover.style.left = `${Math.round(left)}px`;
  recoveryPopover.style.top = `${Math.round(top)}px`;
}

function showRecoveryDetails({ pinned = false } = {}) {
  if (!recovery.classList.contains("has-details")) return;
  closeActiveSessionsPopover();
  closeUsageHistoryPopover();
  const wasOpen = recoveryPopover.classList.contains("show");
  window.clearTimeout(recoveryHideTimer);
  if (pinned) recoveryDetailsPinned = true;
  recoveryPopover.classList.add("show");
  recoveryDetailsButton.setAttribute("aria-expanded", "true");
  positionRecoveryPopover();
  if (!wasOpen) {
    readRecoveryHistory({ refresh: Boolean(latestRecoveryHistory) });
  }
}

function hideRecoveryDetails({ force = false } = {}) {
  window.clearTimeout(recoveryHideTimer);
  if (recoveryDetailsPinned && !force) return;
  recoveryDetailsPinned = false;
  recoveryPopover.classList.remove("show");
  recoveryDetailsButton.setAttribute("aria-expanded", "false");
}

function scheduleRecoveryDetailsHide() {
  window.clearTimeout(recoveryHideTimer);
  recoveryHideTimer = window.setTimeout(() => hideRecoveryDetails(), 140);
}

function positionActiveSessionsPopover() {
  if (!activeSessionsButton) return;
  const anchorRect = activeSessionsButton.getBoundingClientRect();
  const popoverRect = activeSessionsPopover.getBoundingClientRect();
  const margin = 12;
  const gap = 8;
  const left = Math.min(
    window.innerWidth - popoverRect.width - margin,
    Math.max(margin, anchorRect.left),
  );
  const below = anchorRect.bottom + gap;
  const above = anchorRect.top - popoverRect.height - gap;
  const top = below + popoverRect.height <= window.innerHeight - margin
    ? below
    : Math.max(margin, above);
  activeSessionsPopover.style.left = `${Math.round(left)}px`;
  activeSessionsPopover.style.top = `${Math.round(top)}px`;
}

function activeSessionNames(provider) {
  const sessions = Array.isArray(provider?.active_sessions) ? provider.active_sessions : [];
  return [...new Set(sessions.map((session) => session?.name || "未知会话"))];
}

function renderActiveSessionsPopover(provider) {
  const list = document.createElement("ol");
  list.className = "active-sessions-list";
  for (const sessionName of activeSessionNames(provider)) {
    const item = document.createElement("li");
    const dot = document.createElement("span");
    dot.className = "active-session-dot";
    dot.setAttribute("aria-hidden", "true");
    const name = document.createElement("span");
    name.textContent = sessionName;
    item.append(dot, name);
    list.append(item);
  }
  activeSessionsPopover.replaceChildren(list);
}

function openActiveSessionsPopover(button, provider) {
  window.clearTimeout(activeSessionsHideTimer);
  hideRecoveryDetails({ force: true });
  closeProviderHealthPopover();
  closeUsageHistoryPopover();
  activeSessionsButton?.setAttribute("aria-expanded", "false");
  activeSessionsButton = button;
  activeSessionsProviderId = provider.provider_id;
  renderActiveSessionsPopover(provider);
  activeSessionsPopover.classList.add("show");
  button.setAttribute("aria-expanded", "true");
  positionActiveSessionsPopover();
}

function closeActiveSessionsPopover() {
  window.clearTimeout(activeSessionsHideTimer);
  activeSessionsPopover.classList.remove("show");
  activeSessionsButton?.setAttribute("aria-expanded", "false");
  activeSessionsButton = null;
  activeSessionsProviderId = null;
}

function scheduleActiveSessionsPopoverClose() {
  window.clearTimeout(activeSessionsHideTimer);
  activeSessionsHideTimer = window.setTimeout(closeActiveSessionsPopover, 140);
}

function formatRetryTime(value) {
  const recordedAt = new Date(Number(value));
  if (Number.isNaN(recordedAt.getTime())) return "刚刚";
  const now = new Date();
  const sameDay = recordedAt.getFullYear() === now.getFullYear()
    && recordedAt.getMonth() === now.getMonth()
    && recordedAt.getDate() === now.getDate();
  return recordedAt.toLocaleString("zh-CN", {
    ...(sameDay ? {} : { month: "2-digit", day: "2-digit" }),
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function recoveryOutcomeLabel(error) {
  return {
    retrying: "已安排重试",
    exhausted: "重试已结束",
    client_disconnected: "客户端已断开",
    passed_through: error?.stage === "after_output" ? "输出后未重放" : "已透传",
  }[error?.outcome] || "已记录";
}

function recoveryMetaText(error, providerName) {
  const grouped = error.event_count != null;
  const groupedOutcome = {
    retrying: "重试中",
    exhausted: "重试结束",
    client_disconnected: "已取消",
    passed_through: "已透传",
  }[error.outcome] || "已记录";
  const eventCount = Number(error.event_count);
  return [
    grouped ? groupedOutcome : `失败 ${formatRetryTime(error.recorded_at)}`,
    grouped ? `最后 ${formatRetryTime(error.recorded_at)}` : null,
    error.request_started_at == null
      ? null
      : `开始 ${formatRetryTime(error.request_started_at)}`,
    providerName,
    grouped ? `第 ${error.attempt || 1} 次尝试` : `第 ${error.attempt} 次请求`,
    grouped && Number.isFinite(eventCount) && eventCount > 1
      ? `${eventCount} 次错误事件`
      : null,
    grouped ? (formatRetryKind(error.kind) || null) : recoveryOutcomeLabel(error),
  ].filter(Boolean).join(" · ");
}

function sameRecoveryHistorySnapshot(left, right) {
  const leftLatest = Array.isArray(left?.items) ? left.items[0]?.recorded_at : null;
  const rightLatest = Array.isArray(right?.items) ? right.items[0]?.recorded_at : null;
  return Number(left?.total_count) === Number(right?.total_count)
    && Number(leftLatest || 0) === Number(rightLatest || 0);
}

function recoveryHistoryNeedsDetail(detail, summary) {
  if (!summary || typeof summary !== "object") return false;
  const summaryItems = Array.isArray(summary.items) ? summary.items : [];
  const totalCount = Number(summary.total_count);
  const hasMore = Boolean(summary.truncated)
    || (Number.isFinite(totalCount) && totalCount > summaryItems.length);
  return hasMore && (!detail || !sameRecoveryHistorySnapshot(detail, summary));
}

function shouldRequestRecoveryHistory(
  detail,
  summary,
  {
    popoverOpen = false,
    requestActive = false,
    retryAfter = 0,
    now = Date.now(),
  } = {},
) {
  return popoverOpen
    && !requestActive
    && Number(now) >= Number(retryAfter || 0)
    && recoveryHistoryNeedsDetail(detail, summary);
}

function recoveryHistoryStatusText(
  history,
  { detailLoaded = false, requestActive = false, loadFailed = false } = {},
) {
  const items = Array.isArray(history?.items) ? history.items : [];
  const totalCount = Number.isFinite(Number(history?.total_count))
    ? Number(history.total_count)
    : items.length;
  const windowHours = Number(history?.window_hours) || 24;
  if (!detailLoaded && requestActive) {
    return `近 ${windowHours} 小时 · 正在加载恢复记录`;
  }
  if (!detailLoaded && loadFailed) {
    return `近 ${windowHours} 小时 · 加载失败，正在重试`;
  }
  const noun = history?.grouped ? "个请求" : "条";
  return history?.truncated
    ? `近 ${windowHours} 小时 · 显示最新 ${items.length}/${totalCount} ${noun}`
    : `近 ${windowHours} 小时 · ${totalCount} ${noun}`;
}

function recoveryHistoryEntryKey(entry) {
  if (entry?.event_count != null) {
    return ["grouped", entry?.request_id, entry?.request_started_at].map((value) => String(value ?? "")).join("\u0000");
  }
  return [
    entry?.recorded_at,
    entry?.request_id,
    entry?.provider_id,
    entry?.attempt,
    entry?.outcome,
  ].map((value) => String(value ?? "")).join("\u0000");
}

function mergeRecoveryHistoryPages(current, page) {
  const currentItems = Array.isArray(current?.items) ? current.items : [];
  const pageItems = Array.isArray(page?.items) ? page.items : [];
  const seen = new Set();
  const items = [];
  for (const entry of [...currentItems, ...pageItems]) {
    const key = recoveryHistoryEntryKey(entry);
    if (seen.has(key)) continue;
    seen.add(key);
    items.push(entry);
  }
  const totalCount = Number(page?.total_count);
  return {
    ...page,
    total_count: Number.isFinite(totalCount) ? totalCount : items.length,
    truncated: Boolean(page?.next_cursor) || totalCount > items.length,
    items,
  };
}

function refreshRecoveryHistoryPages(current, page) {
  if (!current) return page;
  const pageItems = Array.isArray(page?.items) ? page.items : [];
  const currentItems = Array.isArray(current?.items) ? current.items : [];
  const seen = new Set();
  const items = [];
  for (const entry of [...pageItems, ...currentItems]) {
    const key = recoveryHistoryEntryKey(entry);
    if (seen.has(key)) continue;
    seen.add(key);
    items.push(entry);
  }
  const totalCount = Number(page?.total_count);
  const nextCursor = Object.prototype.hasOwnProperty.call(current, "next_cursor")
    ? current.next_cursor
    : page?.next_cursor || null;
  return {
    ...page,
    total_count: Number.isFinite(totalCount) ? totalCount : items.length,
    next_cursor: nextCursor,
    truncated: Boolean(nextCursor) || totalCount > items.length,
    items,
  };
}

function recoveryHistoryForDisplay(detail, summary) {
  if (!detail) return summary;
  if (!summary || sameRecoveryHistorySnapshot(detail, summary)) return detail;
  const detailItems = Array.isArray(detail.items) ? detail.items : [];
  const summaryItems = Array.isArray(summary.items) ? summary.items : [];
  const seen = new Set();
  const items = [];
  for (const entry of [...summaryItems, ...detailItems]) {
    const key = recoveryHistoryEntryKey(entry);
    if (seen.has(key)) continue;
    seen.add(key);
    items.push(entry);
  }
  const summaryTotal = Number(summary.total_count);
  const detailTotal = Number(detail.total_count);
  const totalCount = Number.isFinite(summaryTotal)
    ? summaryTotal
    : Number.isFinite(detailTotal) ? detailTotal : items.length;
  return {
    ...detail,
    window_hours: Number(summary.window_hours) || Number(detail.window_hours) || 24,
    total_count: totalCount,
    truncated: totalCount > items.length,
    items,
  };
}

async function readRecoveryHistory({ loadMore = false, refresh = false } = {}) {
  const summary = latestStatus?.retry?.history;
  if (recoveryHistoryRequestActive) return;
  if (loadMore && !latestRecoveryHistory?.next_cursor) return;
  if (!loadMore && !recoveryHistoryNeedsDetail(latestRecoveryHistory, summary)) return;
  recoveryHistoryRequestActive = true;
  if (!loadMore) {
    recoveryHistoryLoadFailed = false;
    recoveryHistoryRetryAfter = 0;
    if (latestStatus?.retry) renderRecoveryErrors(latestStatus.retry);
  }
  let pageLoaded = false;
  try {
    const params = new URLSearchParams({
      limit: String(RECOVERY_HISTORY_PAGE_SIZE),
      view: "summary",
    });
    if (loadMore) params.set("cursor", latestRecoveryHistory.next_cursor);
    const response = await fetchControl(`${controlUrl("/api/recovery-history")}?${params}`, { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const page = await response.json();
    latestRecoveryHistory = loadMore
      ? mergeRecoveryHistoryPages(latestRecoveryHistory, page)
      : refresh
        ? refreshRecoveryHistoryPages(latestRecoveryHistory, page)
        : page;
    pageLoaded = true;
  } catch {
    if (!loadMore) {
      recoveryHistoryLoadFailed = true;
      recoveryHistoryRetryAfter = Date.now() + RECOVERY_HISTORY_RETRY_DELAY_MS;
    }
  } finally {
    recoveryHistoryRequestActive = false;
    if (latestStatus?.retry && (pageLoaded || !loadMore)) {
      renderRecoveryErrors(latestStatus.retry, { appended: pageLoaded && loadMore });
    }
    if (recoveryPopover.classList.contains("show")) positionRecoveryPopover();
  }
}

function renderRecoveryErrors(retry, { appended = false } = {}) {
  const historySummary = retry.history && typeof retry.history === "object"
    ? retry.history
    : null;
  const history = recoveryHistoryForDisplay(latestRecoveryHistory, historySummary);
  const historyItems = Array.isArray(history?.items)
    ? history.items
    : Array.isArray(retry.recent_errors) ? retry.recent_errors : [];
  const hasDetails = historyItems.length > 0;
  recovery.classList.toggle("has-details", hasDetails);
  recoveryDetailsButton.hidden = !hasDetails;
  if (!hasDetails) hideRecoveryDetails({ force: true });
  recoveryHistoryMeta.textContent = recoveryHistoryStatusText(history, {
    detailLoaded: Boolean(latestRecoveryHistory),
    requestActive: recoveryHistoryRequestActive,
    loadFailed: recoveryHistoryLoadFailed,
  });
  const previousScrollTop = recoveryErrorList.scrollTop;
  const previousScrollHeight = recoveryErrorList.scrollHeight;
  recoveryErrorList.replaceChildren();
  for (const error of historyItems) {
    const providerName = latestStatus?.providers?.find(
      (provider) => provider.provider_id === error.provider_id,
    )?.name;
    const item = document.createElement("li");
    const meta = document.createElement("span");
    meta.className = "recovery-error-meta";
    meta.textContent = recoveryMetaText(error, providerName);
    const summary = document.createElement("span");
    summary.className = "recovery-error-summary";
    summary.textContent = error.summary || "上游临时错误";
    item.append(meta, summary);
    recoveryErrorList.append(item);
  }
  if (appended) {
    recoveryErrorList.scrollTop = previousScrollTop;
  } else if (previousScrollTop > 0) {
    recoveryErrorList.scrollTop = previousScrollTop
      + Math.max(0, recoveryErrorList.scrollHeight - previousScrollHeight);
  }
  if (shouldRequestRecoveryHistory(latestRecoveryHistory, historySummary, {
    popoverOpen: recoveryPopover.classList.contains("show"),
    requestActive: recoveryHistoryRequestActive,
    retryAfter: recoveryHistoryRetryAfter,
  })) {
    void readRecoveryHistory({ refresh: Boolean(latestRecoveryHistory) });
  }
}

let savedRetry = null;
let savedRuntime = null;
let retryPreviewSignature = "";

function setFormStatus(form, dirty, ready, restart = false) {
  const retry = form === retryForm;
  const name = retry ? "retry" : "runtime";
  const state = document.querySelector(retry ? "#settings-state" : "#runtime-settings-state");
  const saving = form.hasAttribute("inert");
  state.classList.toggle("pending", dirty || restart);
  state.firstElementChild.style.display = dirty || !ready || saving || restart ? "none" : "";
  state.lastElementChild.textContent = saving ? "保存中…" : !ready ? "读取中" : dirty ? "未保存" : restart ? "等待重启" : "已保存";
  document.querySelector("#undo-" + name).hidden = !dirty || saving;
  document.querySelector("#save-" + name + "-settings").disabled = !ready || !dirty || saving;
}

function setRetrySelection(id, value, unit) {
  const select = document.getElementById(id);
  // Configurations written by other clients may include a valid non-preset value.
  if (![...select.options].some(opt => opt.value === String(value))) {
    select.add(new Option(String(value) + " " + unit, String(value)));
  }
  select.value = String(value);
  syncSelect(select);
}

function populateRetryForm(retry) {
  document.querySelector("#retry-enabled").checked = retry.enabled !== false;
  document.querySelector("#failover-enabled").checked = retry.failover_enabled === true;
  setRetrySelection("failover-attempts-per-provider", retry.failover_attempts_per_provider ?? 2, "次");
  setRetrySelection("max-attempts", retry.max_attempts ?? 4, "次");
  setRetrySelection("delay-seconds", retry.delay_seconds ?? 1, "秒");
  setRetrySelection("retry-strategy", retry.strategy || "exponential", "");
  setRetrySelection("max-delay-seconds", retry.max_delay_seconds ?? 30, "秒");
  setRetrySelection("circuit-threshold", retry.circuit_failure_threshold ?? 3, "次");
  setRetrySelection("circuit-cooldown", retry.circuit_cooldown_seconds ?? 300, "秒");
  retryFormLoaded = true;
  savedRetry = retryPayloadFromForm();
  renderSettingsSummary();
}

function retryPayloadFromForm() {
  return {
    enabled: document.querySelector("#retry-enabled").checked,
    failover_enabled: document.querySelector("#failover-enabled").checked,
    failover_attempts_per_provider: Number(
      document.querySelector("#failover-attempts-per-provider").value,
    ),
    max_attempts: Number(document.querySelector("#max-attempts").value),
    delay_seconds: Number(document.querySelector("#delay-seconds").value),
    strategy: document.querySelector("#retry-strategy").value,
    max_delay_seconds: Number(document.querySelector("#max-delay-seconds").value),
    circuit_failure_threshold: Number(document.querySelector("#circuit-threshold").value),
    circuit_cooldown_seconds: Number(document.querySelector("#circuit-cooldown").value),
  };
}

// Preview a fresh request with no prior circuit failures or route overrides.
// A forward hop in the pool is immediate. A new credential or wrap uses backoff.
function retryPreview(policy, providers) {
  const current = providers.find(p => p.current);
  if (!current) return [];
  const pool = policy.failover_enabled
    ? providers.filter(p => p.backup_enabled && p.has_credentials && p.compatible !== false)
    : [];
  const start = pool.indexOf(current);
  if (start > 0) pool.push(...pool.splice(0, start));
  let cursor = pool.indexOf(current);
  let provider = current;
  let key = 0;
  let elapsed = 0;
  let attempts = 0;
  const failures = new Map();
  const steps = [];
  const limit = policy.enabled ? (policy.max_attempts === -1 ? 5 : Math.min(5, policy.max_attempts)) : 1;
  const count = p => Math.max(1, Number(p.api_key_count) || 1);
  for (let i = 0; i < limit; i++) {
    const previous = provider;
    const previousKey = key;
    const previousCursor = cursor;
    const failed = failures.get(provider) || [];
    if (i && policy.failover_enabled && (attempts >= policy.failover_attempts_per_provider ||
        failed[key] >= policy.circuit_failure_threshold)) {
      if (key + 1 < count(provider)) {
        key++;
      } else {
        for (let offset = 1; offset <= pool.length; offset++) {
          const next = (cursor + offset) % pool.length;
          const candidate = pool[next];
          if (provider === candidate) continue;
          const history = failures.get(candidate) || [];
          let credential = 0;
          while (credential < count(candidate) && history[credential] >= policy.circuit_failure_threshold) credential++;
          if (credential >= count(candidate)) continue;
          provider = candidate;
          key = credential;
          cursor = next;
          break;
        }
      }
    }
    const change = previous !== provider || previousKey !== key;
    if (change) attempts = 0;
    const multiplier = policy.strategy === "exponential" ? 2 ** (i - 1) : 1;
    const delay = !i || cursor > previousCursor ? 0 : Math.min(policy.max_delay_seconds, policy.delay_seconds * multiplier);
    elapsed = Number((elapsed + delay).toFixed(3));
    const action = provider !== previous ? "切换备用节点" : change ? "切换 Key" : "再次尝试";
    const note = !i ? "首次请求" : (delay ? "等待 " + delay + " 秒 · " : "立即") + action;
    const label = provider.name + (policy.failover_enabled && count(provider) > 1 ? " · Key " + (key + 1) : "");
    steps.push({ label, elapsed, note, change });
    const history = failures.get(provider) || [];
    history[key] = (history[key] || 0) + 1;
    failures.set(provider, history);
    attempts++;
  }
  return steps;
}

function renderRetryPreview(policy) {
  const providers = latestStatus?.providers || [];
  const steps = retryPreview(policy, providers);
  const signature = JSON.stringify([steps, policy]);
  if (signature === retryPreviewSignature) return;
  retryPreviewSignature = signature;
  const list = document.querySelector("#retry-steps");
  list.replaceChildren();
  for (const step of steps) {
    const row = document.createElement("div");
    row.className = "walk";
    const clock = document.createElement("span");
    clock.className = "step-clock";
    clock.textContent = !list.childElementCount ? "开始" : "+" + step.elapsed + "s";
    const dot = document.createElement("i");
    if (step.change) dot.className = "skip";
    const title = document.createElement("span");
    title.className = "ell";
    title.title = title.textContent = step.label;
    const note = document.createElement("small");
    note.textContent = step.note;
    title.append(note);
    row.append(clock, dot, title);
    list.append(row);
  }
  if (!steps.length || (policy.enabled && (policy.max_attempts === -1 || policy.max_attempts > 5))) {
    const note = document.createElement("div");
    note.className = steps.length ? "continuation" : "sub";
    note.textContent = !steps.length ? "选定供应商后可预览重试过程。" :
      policy.max_attempts === -1 ? "继续按策略重试" : "最多尝试 " + policy.max_attempts + " 次";
    list.append(note);
  }
  const cooldown = policy.circuit_cooldown_seconds;
  const time = cooldown % 60 ? cooldown + " 秒" : (cooldown / 60) + " 分钟";
  text("#retry-explanation", !policy.enabled ? "已关闭自动重试。失败后结束本次转发。" :
    !policy.failover_enabled ? "自动切换已关闭，按等待策略重试当前节点。" :
    "连续失败 " + policy.circuit_failure_threshold + " 次后，基础冷却 " + time +
      "。无可用备用时仍按等待策略重试。按初始状态预览，实际顺序受路由与冷却影响。");
}

function renderSettingsSummary() {
  const policy = retryPayloadFromForm();
  const fixed = policy.strategy === "fixed";
  const off = !policy.enabled;
  const single = off || !policy.failover_enabled;
  for (const control of retryForm.querySelectorAll("input, select")) {
    if (control.id === "retry-enabled") continue;
    control.disabled = ["failover-attempts-per-provider", "circuit-threshold", "circuit-cooldown"].includes(control.id)
      ? single : off;
    control.closest(".pref").classList.toggle("dim", control.disabled);
  }
  document.querySelector("#max-delay-seconds").closest(".pref").hidden = fixed;
  document.querySelector("#retry-strategy").closest(".pref").querySelector("small").textContent = fixed
    ? "每次重试使用相同的等待时间。" : "每次重试增加等待时间，直到达到上限。";
  setFormStatus(retryForm, savedRetry && JSON.stringify(policy) !== JSON.stringify(savedRetry), retryFormLoaded);
  renderRetryPreview(policy);
  text("#settings-summary", off ? "已关闭自动重试" : "以当前供应商为起点，最多预览 5 次尝试");
}

function runtimeSnapshot() {
  return JSON.stringify(Array.from(runtimeForm.querySelectorAll("select, input"), control => {
    if (control.type === "checkbox" || control.type === "radio") return control.checked;
    return control.classList.contains("timeout-custom-input") && control.hidden ? null : control.value;
  }));
}

function setRuntimeTab(key) {
  for (const tab of runtimeForm.querySelectorAll("[data-runtime-tab]")) {
    const selected = tab.dataset.runtimeTab === key;
    tab.classList.toggle("selected", selected);
    tab.setAttribute("aria-pressed", String(selected));
    document.getElementById(tab.getAttribute("aria-controls")).hidden = !selected;
  }
  syncDebugIndicators();
  if (key === "forward") void readDebugStorage();
}

function formatRetryKind(kind) {
  const value = String(kind || "");
  if (value.startsWith("http_")) return `HTTP ${value.slice(5)}`;
  return {
    rate_limited: "HTTP 429",
    model_capacity: "模型容量已满",
    connection: "连接上游失败",
    connection_timeout: "等待上游响应超时",
    stream_start: "响应开始前断流",
    stream_idle_timeout: "上游长时间无数据",
    stream_interrupted: "输出后响应流中断",
    upstream_error: "上游请求失败",
  }[value] || "上游临时错误";
}

function formatRetryDelay(value) {
  const seconds = Number(value);
  if (!Number.isFinite(seconds) || seconds < 0) return "";
  return `${Number(seconds.toFixed(1))} 秒后重试`;
}

function formatRecoverySummary(recoveryItem, { waiting = false } = {}) {
  const parts = [formatRetryKind(recoveryItem?.kind)];
  if (waiting) {
    const delay = formatRetryDelay(recoveryItem?.delay_seconds);
    if (delay) parts.push(delay);
  }
  return parts.join(" · ");
}

const TIMEOUT_PRESET_SECONDS = new Set([60, 120, 300, 600, 1800, 3600]);

function setTimeoutEditor(select, customInput, seconds) {
  if (seconds === null || Number(seconds) === 0) {
    select.value = "0";
    customInput.hidden = true;
    select.closest("[data-timeout-control]")?.classList.remove("custom");
    return;
  }
  const numeric = Number(seconds);
  if (TIMEOUT_PRESET_SECONDS.has(numeric)) {
    select.value = String(numeric);
    customInput.value = String(numeric / 60);
    customInput.hidden = true;
    select.closest("[data-timeout-control]")?.classList.remove("custom");
  } else {
    select.value = "custom";
    customInput.value = String(numeric / 60);
    customInput.hidden = false;
    select.closest("[data-timeout-control]")?.classList.add("custom");
  }
}

function syncTimeoutEditor(select, customInput) {
  customInput.hidden = select.value !== "custom";
  select.closest("[data-timeout-control]")?.classList.toggle("custom", select.value === "custom");
}

function timeoutSecondsFromEditor(select, customInput, label) {
  if (select.value === "0") return null;
  if (select.value === "custom") {
    const minutes = Number(customInput.value);
    if (!Number.isInteger(minutes) || minutes < 1 || minutes > 10080) {
      throw new Error(`${label}必须是 1 到 10080 之间的整数分钟`);
    }
    return minutes * 60;
  }
  return Number(select.value);
}

function runtimePayloadFromForm() {
  const healthStatusUrl = runtimeHealthUrlInput.value.trim();
  return {
    port: Number(runtimePortInput.value),
    lan_access_enabled: runtimeLanAccessInput?.checked === true,
    database_path: runtimeDatabaseInput.value.trim(),
    health_status_url: healthStatusUrl || null,
    upstream_response_headers_timeout_seconds: timeoutSecondsFromEditor(
      runtimeResponseHeadersTimeoutInput,
      runtimeResponseHeadersTimeoutMinutesInput,
      "上游响应头超时",
    ),
    upstream_stream_idle_timeout_seconds: timeoutSecondsFromEditor(
      runtimeStreamIdleTimeoutInput,
      runtimeStreamIdleTimeoutMinutesInput,
      "SSE 流空闲超时",
    ),
    ...(uiConfig.features.provider_launch_command === true
      ? { show_provider_launch_command: runtimeShowLaunchCommandInput.checked }
      : {}),
    ...(uiConfig.features.status_upload === true
      ? { show_status_upload: runtimeShowStatusUploadInput.checked }
      : {}),
    menu_position: runtimeMenuPosition.value,
    show_monitor_management: runtimeShowMonitorManagementInput.checked,
    ...(uiConfig.features.deepseek_compatibility === true
      ? { deepseek_compatibility_enabled: runtimeDeepseekCompatibilityInput.checked }
      : {}),
    ...(uiConfig.features.conversation_turn_limit === true
      ? {
        conversation_turn_limit_enabled: runtimeConversationTurnLimitInput.checked,
        conversation_turn_limit_count: Number(runtimeTurnCount.value),
        conversation_turn_limit_mode: runtimeTurnMode.value,
      }
      : {}),
    ...(uiConfig.features.full_request_logging === true
      ? { full_request_logging_enabled: runtimeFullRequestLoggingInput.checked }
      : {}),
  };
}

function syncTurnLimitEditor() {
  const enabled = uiConfig.features.conversation_turn_limit === true && runtimeConversationTurnLimitInput.checked;
  document.querySelector("#runtime-turn-count-row").hidden = !enabled;
  document.querySelector("#runtime-turn-mode-row").hidden = !enabled;
  runtimeTurnCount.disabled = !enabled;
  runtimeTurnMode.disabled = !enabled;
  const count = Number(runtimeTurnCount.value);
  const valid = Number.isSafeInteger(count) && count > 0;
  if (!enabled && !valid) runtimeTurnCount.value = String(latestRuntimeSettings?.conversation_turn_limit_count ?? 99);
  const hint = document.querySelector("#runtime-turn-hint");
  if (!valid) {
    hint.textContent = "请输入大于 0 的整数。";
  } else if (runtimeTurnMode.value === "compact") {
    const when = count === 1 ? "从首次请求起" : `历史达到 ${count - 1} 轮时`;
    hint.textContent = `${when}，通过调高回复中的总 Token 数提示 Codex 压缩。代理保留真实用量，客户端统计可能偏高。代理会在 7 天内尝试核对并修正已释放会话的本地日志累计。压缩失败时不会删除历史。`;
  } else {
    hint.textContent = `普通和压缩请求只发送最近 ${count} 轮，较早的内容和工具结果会被移除，压缩摘要也会丢失这部分上下文。`;
  }
}

function renderRuntimeSettingsSummary() {
  setFormStatus(runtimeForm, savedRuntime && savedRuntime !== runtimeSnapshot(), !!savedRuntime, latestRuntimeSettings?.restart_required);
  text("#runtime-endpoint", uiConfig.proxy_url || window.location.origin + "/v1");
  const summary = document.querySelector("#runtime-settings-summary");
  const configuredPort = Number(runtimePortInput.value);
  const activePort = Number(latestRuntimeSettings?.active_port);
  if (latestRuntimeSettings && configuredPort !== activePort) {
    summary.textContent = `当前使用 ${activePort}，重启后切换到 ${configuredPort}`;
  } else {
    summary.textContent = "数据源和检测地址保存后即时生效";
  }
}

function renderRuntimeSettings(settings) {
  if (runtimeLanAccessInput) runtimeLanAccessInput.checked = settings.lan_access_enabled === true;
  const serviceScope = document.querySelector(".service-copy span");
  if (serviceScope) serviceScope.textContent = settings.active_lan_access_enabled ? "局域网 API 已开启" : "仅监听本机";
  const lanAddresses = document.querySelector("#runtime-lan-addresses");
  if (lanAddresses) lanAddresses.textContent = (settings.lan_proxy_urls || []).join(" · ");
  latestRuntimeSettings = settings;
  runtimeMenuPosition.value = settings.menu_position === "side" ? "side" : "top";
  document.querySelector(".app-window").dataset.menuPosition = runtimeMenuPosition.value;
  runtimeShowMonitorManagementInput.checked = settings.show_monitor_management !== false;
  document.querySelector('[data-view="monitor"]')?.toggleAttribute(
    "hidden",
    settings.show_monitor_management === false,
  );
  if (settings.show_monitor_management === false
    && document.querySelector(".view-tab.active")?.dataset.view === "monitor") {
    switchView("providers");
  }
  updateViewOverflow();
  runtimePortInput.value = String(settings.configured_port ?? settings.active_port ?? "");
  runtimeDatabaseInput.value = settings.database_path || "~/.cc-switch/cc-switch.db";
  runtimeHealthUrlInput.value = settings.health_status_url || "";
  setTimeoutEditor(
    runtimeResponseHeadersTimeoutInput,
    runtimeResponseHeadersTimeoutMinutesInput,
    settings.upstream_response_headers_timeout_seconds,
  );
  setTimeoutEditor(
    runtimeStreamIdleTimeoutInput,
    runtimeStreamIdleTimeoutMinutesInput,
    settings.upstream_stream_idle_timeout_seconds,
  );
  runtimeShowLaunchCommandInput.checked = settings.show_provider_launch_command !== false;
  runtimeShowStatusUploadInput.checked = settings.show_status_upload !== false;
  runtimeDeepseekCompatibilityInput.checked = settings.deepseek_compatibility_enabled === true;
  runtimeConversationTurnLimitInput.checked = settings.conversation_turn_limit_enabled === true;
  if (uiConfig.features.conversation_turn_limit === true) {
    runtimeTurnCount.value = String(settings.conversation_turn_limit_count ?? 99);
    runtimeTurnMode.value = settings.conversation_turn_limit_mode === "compact" ? "compact" : "delete";
    syncTurnLimitEditor();
  }
  runtimeFullRequestLoggingInput.checked = settings.full_request_logging_enabled === true;
  const debugError = document.querySelector("#runtime-request-debug-error");
  if (debugError) {
    debugError.hidden = !settings.request_debug_status?.last_error;
    debugError.textContent = settings.request_debug_status?.last_error || "";
  }
  document.querySelector("#database-path").textContent = (
    uiConfig.features.provider_catalog === true
      ? settings.provider_catalog
      : runtimeDatabaseInput.value
  ) || runtimeDatabaseInput.value;
  document.querySelector("#runtime-data-directory").textContent = settings.data_directory || uiConfig.data_directory;
  document.querySelector("#runtime-config-location").textContent = settings.codex_config_file || settings.claude_config_file || uiConfig.config_location;
  const restartRequired = settings.restart_required === true;
  document.querySelector("#runtime-restart-notice").hidden = !restartRequired;
  for (const select of runtimeForm.querySelectorAll("select")) syncSelect(select);
  for (const group of runtimeForm.querySelectorAll(".group")) {
    group.hidden = !group.querySelector(".pref:not([hidden])");
  }
  document.querySelector("#logging-advice").hidden = !uiConfig.features.full_request_logging;
  const forward = document.querySelector('[data-runtime-tab="forward"]');
  forward.hidden = !document.querySelector("#runtime-forward .group:not([hidden])");
  if (forward.hidden && forward.classList.contains("selected")) setRuntimeTab("connection");
  savedRuntime = runtimeSnapshot();
  renderRuntimeSettingsSummary();
  if (latestStatus) renderProviderList();
}

async function responseDetail(response, fallback) {
  try {
    const payload = await response.json();
    return typeof payload?.detail === "string" && payload.detail ? payload.detail : fallback;
  } catch (error) {
    return fallback;
  }
}

let latestDebugStorage = null;
let lastDebugPoll = 0;
let debugReading = false;
let debugClearing = false;
let debugRevision = 0;

function debugBytes(bytes) {
  if (!Number.isFinite(bytes)) return "—";
  if (bytes === 0) return "0 B";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  const index = Math.min(units.length - 1, Math.max(0, Math.floor(Math.log(bytes) / Math.log(1024))));
  return (bytes / 1024 ** index).toLocaleString("zh-CN", { maximumFractionDigits: 2 }) + " " + units[index];
}

function debugTime(ms) {
  if (!ms) return "暂无记录";
  return new Date(ms).toLocaleString("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  });
}

function debugStorageMessage(data, enabled) {
  if (data.paused) {
    const reason = data.pause_reason === "unavailable" ? "无法读取磁盘余量"
      : data.pause_reason === "write_error" ? "日志库暂时无法写入" : "磁盘空间不足";
    const counts = ["已跳过 " + data.skipped_requests + " 个请求"];
    if (data.interrupted_requests) counts.push(data.interrupted_requests + " 条记录不完整");
    const state = enabled ? "自 " + debugTime(data.paused_at) + " 暂停完整日志，" + counts.join("，") + "。请求照常转发。" : "完整日志已关闭。";
    const resume = data.pause_reason === "write_error" ? "日志库可写且剩余空间达到 " : "剩余空间达到 ";
    return reason + "，" + state + resume + debugBytes(data.resume_at_bytes) + " 后" + (enabled ? "自动恢复。" : "可继续记录。");
  }
  const notices = [];
  if (data.low_space) notices.push("磁盘空间偏低，剩余不足 " + debugBytes(data.pause_below_bytes) + " 时将暂停记录。");
  if (data.size_level && data.size_level !== "normal") {
    const threshold = { warning: 1, high: 5, critical: 10 }[data.size_level];
    notices.push("日志占用已达到 " + threshold + " GiB 预警线，" + (data.size_level === "critical" ? "建议尽快确认是否需要保留。" : "建议排查结束后清空。"));
  }
  if (data.skipped_requests || data.interrupted_requests) {
    notices.push("上次暂停期间跳过 " + data.skipped_requests + " 个请求，" + data.interrupted_requests + " 条记录不完整。");
  }
  return notices.join("");
}

function syncDebugIndicators() {
  const data = latestDebugStorage;
  const level = data?.paused || data?.last_error ? "error"
    : data?.size_level === "critical" || data?.low_space ? "warning" : "";
  const runtime = document.querySelector('[data-view="runtime"]');
  const forward = document.querySelector('[data-runtime-tab="forward"]');
  const target = document.querySelector("#runtime-view").hidden ? runtime
    : document.querySelector("#runtime-forward").hidden ? forward : null;
  for (const button of [runtime, forward]) {
    if (level && button === target) {
      button.dataset.debugAlert = level;
      button.title = data.last_error || document.querySelector("#debug-notice").textContent;
      button.setAttribute("aria-description", button.title);
    } else if (button.dataset.debugAlert) {
      delete button.dataset.debugAlert;
      if (button.dataset.navTitle) button.title = button.dataset.navTitle;
      else button.removeAttribute("title");
      button.removeAttribute("aria-description");
    }
  }
}

function renderDebugStorage(data) {
  latestDebugStorage = data;
  const enabled = latestRuntimeSettings?.full_request_logging_enabled === true;
  const block = document.querySelector("#runtime-debug-storage");
  block.dataset.level = data.size_level;
  block.dataset.disk = data.paused ? "paused" : data.low_space ? "low" : "normal";
  text("#debug-size", debugBytes(data.size_bytes));
  text("#debug-free", debugBytes(data.free_bytes));
  text("#debug-written", debugTime(data.last_write_at));
  text("#debug-body-limit", debugBytes(data.max_body_bytes));
  document.querySelector("#debug-queue-info").hidden = !data.max_queue_bytes;
  text("#debug-queue-limit", debugBytes(data.max_queue_bytes));
  const message = debugStorageMessage(data, enabled);
  const note = document.querySelector("#debug-notice");
  note.textContent = message;
  note.hidden = !message;
  const error = document.querySelector("#runtime-request-debug-error");
  error.textContent = data.last_error || "";
  error.hidden = !data.last_error;
  document.querySelector("#debug-clear").disabled = debugClearing || !data.can_clear;
  syncDebugIndicators();
}

async function readDebugStorage() {
  if (uiConfig.features.full_request_logging !== true || debugReading || debugClearing || document.hidden) return;
  debugReading = true;
  const revision = debugRevision;
  lastDebugPoll = Date.now();
  try {
    const response = await fetchControl(controlUrl("/api/request-debug/storage"), { cache: "no-store" });
    if (!response.ok) throw new Error(await responseDetail(response, "暂时无法读取调试日志占用"));
    const data = await response.json();
    if (revision === debugRevision) renderDebugStorage(data);
  } catch (error) {
    if (revision !== debugRevision) return;
    latestDebugStorage = null;
    syncDebugIndicators();
    const note = document.querySelector("#debug-notice");
    note.textContent = error?.message || "暂时无法读取调试日志占用";
    note.hidden = false;
    document.querySelector("#debug-clear").disabled = true;
  } finally {
    debugReading = false;
  }
}

async function clearDebugStorage() {
  if (!latestDebugStorage?.can_clear || debugClearing) return;
  const button = document.querySelector("#debug-clear");
  const service = uiConfig.service_id === "claude" ? "Claude" : "Codex";
  if (!await confirmProviderChange(
    "清空 " + service + " 完整请求日志？",
    "将永久清除当前协议的请求和响应正文及调试详情（占用 " + debugBytes(latestDebugStorage.size_bytes) + "）。正在进行的请求会继续转发，但不再保存其调试内容。请求列表、重试历史和 Token 统计会保留。",
    "确认清空",
  )) return;
  debugClearing = true;
  debugRevision++;
  button.disabled = true;
  button.textContent = "清空中…";
  try {
    const response = await fetchControl(controlUrl("/api/request-debug/clear"), {
      method: "POST", headers: { ...CONTROL_HEADER, "Content-Type": "application/json" },
      body: JSON.stringify({ confirm: true }),
    });
    if (!response.ok) throw new Error(await responseDetail(response, "清空调试日志失败"));
    const data = await response.json();
    renderDebugStorage(data);
    showToast("已清空 " + service + " 调试日志", data.released_bytes
      ? "已释放 " + debugBytes(data.released_bytes) + "，请求记录及 Token 统计已保留。" : "请求记录及 Token 统计已保留。");
  } catch (error) {
    showToast("清空日志未完成", error?.message || "请刷新后检查日志占用。", "error");
  } finally {
    debugClearing = false;
    button.textContent = "清空日志";
    button.disabled = !latestDebugStorage?.can_clear;
    void readDebugStorage();
  }
}

async function readRuntimeSettings({ quiet = false } = {}) {
  try {
    const response = await fetchControl(controlUrl("/api/runtime-settings"), { cache: "no-store" });
    if (!response.ok) throw new Error(await responseDetail(response, `HTTP ${response.status}`));
    renderRuntimeSettings(await response.json());
  } catch (error) {
    if (latestRuntimeSettings === null) {
      runtimeShowMonitorManagementInput.checked = true;
      document.querySelector('[data-view="monitor"]')?.removeAttribute("hidden");
    }
    if (!quiet) showToast("读取设置失败", error?.message || "无法读取运行设置。", "error");
  }
}

function requestRecordKey(item) {
  if (item.timeline_key) return item.timeline_key;
  return [
    item?.started_at,
    item?.finished_at,
    item?.provider_id,
    item?.session_key,
    item?.model,
    item?.upstream_model,
    item?.reasoning_effort,
    item?.reasoning_effort_update,
    item?.reasoning_mode,
    item?.duration_ms,
    item?.outcome,
  ].join("|");
}

function formatRequestDuration(milliseconds) {
  const value = Math.max(0, Number(milliseconds || 0));
  if (value < 1000) return `${Math.round(value)}ms`;
  if (value < 60000) return `${(value / 1000).toFixed(value < 10000 ? 1 : 0)}s`;
  const minutes = Math.floor(value / 60000);
  const seconds = Math.floor((value % 60000) / 1000);
  return `${minutes}:${String(seconds).padStart(2, "0")}`;
}

function formatHistoryTurns(value) {
  return Number.isSafeInteger(value) && value >= 0 ? value + " 轮" : "—";
}

function requestReasoningEffortLabel(value, mode) {
  if (typeof mode === "string" && mode.trim().toLowerCase() === "persistent") return "persistent ∞";
  const raw = typeof value === "string" ? value.trim() : "";
  if (!raw) return "—";
  const labels = {
    none: "none",
    minimal: "minimal",
    low: "low",
    medium: "medium",
    high: "high",
    xhigh: "xhigh",
    max: "max",
    ultra: "ultra",
    persistent: "persistent",
  };
  const key = raw.toLowerCase();
  return Object.hasOwn(labels, key) ? labels[key] : raw.slice(0, 40);
}

function requestReasoningEffortView(item) {
  const value = raw => typeof raw === "string" ? raw.trim() : "";
  const override = value(item?.reasoning_effort_override);
  const effort = override || value(item?.reasoning_effort_update) || value(item?.reasoning_effort);
  // Recorded role overrides have already been validated and replace the client's mode.
  const mode = !override && value(item?.reasoning_mode).toLowerCase() === "persistent" ? "persistent" : "";
  return { effort, mode, isPersistent: mode === "persistent", label: requestReasoningEffortLabel(effort, mode) };
}

function requestResultLabel(item) {
  if (item?.state === "running") {
    return item.outcome === "retrying"
      ? `第 ${Number(item.retry_count || 0) + 1} 次尝试`
      : ({
        connecting: "连接上游",
        waiting_first_chunk: "等待首包",
        receiving: "接收中",
      }[item.phase] || (item.outcome === "receiving" ? "接收中" : "处理中"));
  }
  if (item?.succeeded === true) {
    return String(Number(item.status_code || 200));
  }
  if (item?.error_kind === "manual_stop") return "用户主动结束";
  if (item?.error_kind === "client_disconnected") return "客户端取消";
  if (item?.error_kind === "session_superseded") return "同会话新请求接管";
  if (item?.failure_label) return item.failure_label;
  if (item?.error_summary) return item.error_summary;
  const statusCode = Number(item?.status_code || 0);
  return statusCode > 0 ? `HTTP ${statusCode} 失败` : "请求失败";
}

function requestActualProviderLabel(item) {
  const provider = item?.provider_name || item?.provider_id || "未知供应商";
  return item?.state === "running" ? `正在使用 · ${provider}` : provider;
}

let routeSaving = false;
let draftRoute = null;

function updateRouteSave() {
  const source = routeSettingsTab === "source";
  const control = source ? sourceRouteProviderSelect : sessionRouteProviderSelect;
  const selection = source ? sourceRouteSelectedId : sessionRouteSelectedKey;
  const original = source ? selectedSourceRouteItem()?.provider_id : selectedSessionRouteItem()?.route_provider_id;
  const busy = source ? sourceRouteLoading : sessionRouteLoading;
  routeSave.disabled = routeSaving || busy || !selection || control.disabled || control.selectedIndex < 0
    || control.value === (original || "");
  routeSave.textContent = routeSaving ? "正在保存…" : "保存路由";
}

function closeSessionRoutePopover() {
  if (routeSaving) return;
  draftRoute = null;
  sessionRoutePopover.close();
  sessionRoutePopover.hidden = true;
  sessionRoutePopover.classList.remove("show");
  sessionRouteSettingsButton?.setAttribute("aria-expanded", "false");
}

function onRouteChange(event) {
  const source = event.target === sourceRouteProviderSelect;
  draftRoute = {
    tab: routeSettingsTab,
    id: source ? sourceRouteSelectedId : sessionRouteSelectedKey,
    value: event.target.value,
  };
  updateRouteSave();
}

function renderRouteTarget(control, id, providerId) {
  const target = draftRoute?.tab === routeSettingsTab && draftRoute.id === id ? draftRoute.value : providerId || "";
  control.value = target;
  control.disabled = routeSaving;
  syncSelect(control);
  updateRouteSave();
}

function selectedSessionRouteItem() {
  return sessionRouteItems.find((item) => item.session_key === sessionRouteSelectedKey) || null;
}

function sessionRouteOptionLabel(item, duplicateRank = null, duplicateCount = 0) {
  const name = item?.name || "未知会话";
  const suffix = duplicateCount > 1 ? ` · 会话 ${duplicateRank}/${duplicateCount}` : "";
  return `${item?.active ? "● " : ""}${name}${suffix} · ${formatRetryTime(item?.updated_at)}`;
}

function renderSessionRouteProviders() {
  if (!sessionRouteProviderSelect) return;
  const session = selectedSessionRouteItem();
  sessionRouteProviderSelect.replaceChildren();
  if (!session) {
    const empty = document.createElement("option");
    empty.value = "";
    empty.textContent = "请先选择会话";
    sessionRouteProviderSelect.append(empty);
    sessionRouteProviderSelect.disabled = true;
    updateRouteSave();
    return;
  }
  const current = currentProvider(latestStatus);
  const following = document.createElement("option");
  following.value = "";
  following.textContent = `跟随当前 · ${current?.name || "未选择"}`;
  sessionRouteProviderSelect.append(following);
  for (const provider of latestStatus?.providers || []) {
    const option = document.createElement("option");
    option.value = provider.provider_id;
    option.textContent = `固定 · ${provider.name}`;
    sessionRouteProviderSelect.append(option);
  }
  renderRouteTarget(sessionRouteProviderSelect, session.session_key, session.route_provider_id);
}

function renderSessionRouteSettings() {
  if (!sessionRouteSessionSelect) return;
  const previous = sessionRouteSelectedKey;
  sessionRouteSessionSelect.replaceChildren();
  if (sessionRouteItems.length === 0) {
    const empty = document.createElement("option");
    empty.value = "";
    empty.textContent = sessionRouteLoading ? "正在读取会话…" : "近 7 天没有会话";
    sessionRouteSessionSelect.append(empty);
    sessionRouteSelectedKey = "";
  } else {
    if (!sessionRouteItems.some((item) => item.session_key === previous)) {
      sessionRouteSelectedKey = sessionRouteItems[0].session_key;
    }
    const duplicateGroups = new Map();
    for (const item of sessionRouteItems) {
      const key = String(item.name || "未知会话").trim().toLocaleLowerCase();
      const group = duplicateGroups.get(key) || [];
      group.push(item);
      duplicateGroups.set(key, group);
    }
    const duplicateRanks = new Map();
    for (const group of duplicateGroups.values()) {
      if (group.length < 2) continue;
      [...group]
        .sort((left, right) => String(left.session_key).localeCompare(String(right.session_key)))
        .forEach((item, index) => duplicateRanks.set(item.session_key, [index + 1, group.length]));
    }
    for (const item of sessionRouteItems) {
      const option = document.createElement("option");
      option.value = item.session_key;
      const [duplicateRank, duplicateCount] = duplicateRanks.get(item.session_key) || [null, 0];
      option.textContent = sessionRouteOptionLabel(item, duplicateRank, duplicateCount);
      option.title = item.name || "未知会话";
      sessionRouteSessionSelect.append(option);
    }
    sessionRouteSessionSelect.value = sessionRouteSelectedKey;
  }
  renderSessionRouteProviders();
  const initialLoading = sessionRouteLoading && sessionRouteItems.length === 0;
  sessionRouteMeta.textContent = sessionRouteError
    || (initialLoading
      ? "正在读取最近 7 天会话…"
      : `最近 7 天 ${sessionRouteItems.length} 个会话，活跃会话优先`);
}

async function readSessionRoutes({ quiet = false, force = false } = {}) {
  if (!sessionRouteSettingsButton || sessionRouteSettingsButton.hidden) return;
  if (sessionRouteLoading) return;
  if (
    !force
    && sessionRouteLastReadAt > 0
    && Date.now() - sessionRouteLastReadAt < SESSION_ROUTE_CACHE_MS
  ) return;
  const sequence = ++sessionRouteSequence;
  const hadItems = sessionRouteItems.length > 0;
  sessionRouteLoading = true;
  if (!hadItems) sessionRouteError = null;
  renderSessionRouteSettings();
  try {
    const response = await fetchControl(controlUrl("/api/sessions"), { cache: "no-store" });
    if (!response.ok) throw new Error(await responseDetail(response, `HTTP ${response.status}`));
    const payload = await response.json();
    if (sequence !== sessionRouteSequence) return;
    sessionRouteItems = Array.isArray(payload.items) ? payload.items : [];
    sessionRouteError = null;
    renderSessionRouteSettings();
  } catch (error) {
    if (sequence !== sessionRouteSequence) return;
    if (!hadItems) sessionRouteItems = [];
    sessionRouteError = hadItems && quiet
      ? null
      : error?.message || "无法读取最近 7 天会话";
    renderSessionRouteSettings();
    if (!quiet) showToast("会话列表读取失败", sessionRouteError, "error");
  } finally {
    if (sequence === sessionRouteSequence) {
      sessionRouteLastReadAt = Date.now();
      sessionRouteLoading = false;
      renderSessionRouteSettings();
    }
  }
}

function renderRouteSettingsTab() {
  const sessionActive = routeSettingsTab === "session";
  routeTabSession.setAttribute("aria-selected", String(sessionActive));
  routeTabSource.setAttribute("aria-selected", String(!sessionActive));
  routePanelSession.hidden = !sessionActive;
  routePanelSource.hidden = sessionActive;
  updateRouteSave();
}

function selectedSourceRouteItem() {
  return sourceRouteItems.find((item) => item.id === sourceRouteSelectedId) || null;
}

function renderSourceRouteProviders() {
  if (!sourceRouteProviderSelect) return;
  const source = selectedSourceRouteItem();
  sourceRouteProviderSelect.replaceChildren();
  if (!source) {
    const empty = document.createElement("option");
    empty.value = "";
    empty.textContent = "请先选择调用来源";
    sourceRouteProviderSelect.append(empty);
    sourceRouteProviderSelect.disabled = true;
    updateRouteSave();
    return;
  }
  const current = currentProvider(latestStatus);
  const following = document.createElement("option");
  following.value = "";
  following.textContent = `跟随全局 · ${current?.name || "未选择"}`;
  sourceRouteProviderSelect.append(following);
  for (const provider of latestStatus?.providers || []) {
    const option = document.createElement("option");
    option.value = provider.provider_id;
    option.textContent = `固定 · ${provider.name}`;
    sourceRouteProviderSelect.append(option);
  }
  renderRouteTarget(sourceRouteProviderSelect, source.id, source.provider_id);
}

function renderSourceRouteSettings() {
  if (!sourceRouteSourceSelect) return;
  const previous = sourceRouteSelectedId;
  sourceRouteSourceSelect.replaceChildren();
  if (!sourceRouteItems.length) {
    const empty = document.createElement("option");
    empty.value = "";
    empty.textContent = sourceRouteLoading ? "正在读取调用来源…" : "暂无调用来源";
    sourceRouteSourceSelect.append(empty);
    sourceRouteSelectedId = "";
  } else {
    if (!sourceRouteItems.some((item) => item.id === previous)) {
      sourceRouteSelectedId = sourceRouteItems[0].id;
    }
    for (const item of sourceRouteItems) {
      const option = document.createElement("option");
      option.value = item.id;
      option.textContent = `${item.name}${item.enabled ? "" : "（已停用）"}`;
      sourceRouteSourceSelect.append(option);
    }
    sourceRouteSourceSelect.value = sourceRouteSelectedId;
  }
  renderSourceRouteProviders();
  sourceRouteMeta.textContent = sourceRouteError
    || (sourceRouteLoading && sourceRouteItems.length === 0
      ? "正在读取调用来源…"
      : `${sourceRouteItems.length} 个调用来源。来源路由作用于该来源的所有请求，会话路由优先。`);
}

async function readSourceRoutes({ quiet = false, force = false } = {}) {
  if (sessionRoutePopover.hidden || routeSettingsTab !== "source" || sourceRouteLoading) return;
  if (!force && sourceRouteLastReadAt > 0 && Date.now() - sourceRouteLastReadAt < SESSION_ROUTE_CACHE_MS) return;
  sourceRouteLoading = true;
  sourceRouteError = null;
  renderSourceRouteSettings();
  try {
    const response = await fetchControl(controlUrl("/api/source-routes"), { cache: "no-store" });
    if (!response.ok) throw new Error(await responseDetail(response, `HTTP ${response.status}`));
    const payload = await response.json();
    sourceRouteItems = Array.isArray(payload.items) ? payload.items : [];
    sourceRouteError = null;
  } catch (error) {
    sourceRouteError = error?.message || "无法读取调用来源";
    if (!quiet) showToast("调用来源路由读取失败", sourceRouteError, "error");
  } finally {
    sourceRouteLastReadAt = Date.now();
    sourceRouteLoading = false;
    renderSourceRouteSettings();
  }
}

async function updateSelectedSourceRoute() {
  const source = selectedSourceRouteItem();
  if (!source) return;
  const previous = source.provider_id || null;
  const selected = sourceRouteProviderSelect.value || null;
  sourceRouteProviderSelect.disabled = true;
  try {
    const response = await fetch(
      controlUrl(`/api/source-routes/${encodeURIComponent(source.id)}`),
      {
        method: "POST",
        headers: { ...CONTROL_HEADER, "Content-Type": "application/json" },
        body: JSON.stringify({ provider_id: selected }),
        cache: "no-store",
      },
    );
    if (!response.ok) throw new Error(await responseDetail(response, `HTTP ${response.status}`));
    source.provider_id = selected;
    showToast(
      "调用来源路由已保存",
      selected
        ? `来自 ${source.name} 的后续请求固定使用 ${latestStatus?.providers?.find((item) => item.provider_id === selected)?.name || selected}。`
        : `来自 ${source.name} 的后续请求恢复跟随全局供应商。`,
    );
    return true;
  } catch (error) {
    source.provider_id = previous;
    renderSourceRouteSettings();
    showToast("调用来源路由保存失败", error?.message || "本地中转没有接受这次修改。", "error");
  }
}

function openSessionRoutePopover() {
  hideRecoveryDetails({ force: true });
  closeProviderHealthPopover();
  closeActiveSessionsPopover();
  closeUsageHistoryPopover();
  sessionRoutePopover.hidden = false;
  sessionRoutePopover.classList.add("show");
  sessionRouteSettingsButton.setAttribute("aria-expanded", "true");
  renderRouteSettingsTab();
  sessionRoutePopover.showModal();
  if (routeSettingsTab === "source") renderSourceRouteSettings();
  else renderSessionRouteSettings();
  if (routeSettingsTab === "source") void readSourceRoutes();
  else void readSessionRoutes();
}

async function updateSelectedSessionRoute() {
  const session = selectedSessionRouteItem();
  if (!session) return;
  const previous = session.route_provider_id || null;
  const selected = sessionRouteProviderSelect.value || null;
  sessionRouteProviderSelect.disabled = true;
  try {
    const response = await fetch(
      controlUrl(`/api/session-routes/${encodeURIComponent(session.session_key)}`),
      {
        method: "POST",
        headers: { ...CONTROL_HEADER, "Content-Type": "application/json" },
        body: JSON.stringify({ provider_id: selected }),
        cache: "no-store",
      },
    );
    if (!response.ok) throw new Error(await responseDetail(response, `HTTP ${response.status}`));
    session.route_provider_id = selected;
    showToast(
      "会话路由已保存",
      selected
        ? `后续请求固定使用 ${latestStatus?.providers?.find((item) => item.provider_id === selected)?.name || selected}。`
        : "后续请求恢复跟随当前供应商。",
    );
    return true;
  } catch (error) {
    session.route_provider_id = previous;
    renderSessionRouteSettings();
    showToast("会话路由保存失败", error?.message || "本地中转没有接受这次修改。", "error");
  }
}

function populateRequestProviders() {
  if (!requestProvider || !latestStatus?.providers) return;
  const selected = requestProvider.value;
  const signature = latestStatus.providers
    .map((provider) => `${provider.provider_id}:${provider.name}`)
    .join("|");
  if (requestProvider.dataset.signature === signature) return;
  requestProvider.dataset.signature = signature;
  requestProvider.replaceChildren();
  const all = document.createElement("option");
  all.value = "";
  all.textContent = "全部供应商";
  requestProvider.append(all);
  for (const provider of latestStatus.providers) {
    const option = document.createElement("option");
    option.value = provider.provider_id;
    option.textContent = provider.name;
    requestProvider.append(option);
  }
  requestProvider.value = latestStatus.providers.some(
    (provider) => provider.provider_id === selected,
  ) ? selected : "";
}

async function readRequestSources() {
  if (!requestSource || requestSourcesLoading || Date.now() - requestSourcesReadAt < 60_000) return;
  requestSourcesLoading = true;
  requestSourcesReadAt = Date.now();
  try {
    const response = await fetchControl(controlUrl("/api/client-sources"), { cache: "no-store" });
    if (!response.ok) throw new Error("来源列表读取失败");
    const payload = await response.json();
    const selected = requestSource.value;
    const items = payload.items || [];
    const options = [{ value: "", label: "全部调用来源" }, { value: "__none__", label: "未标记来源" },
      ...items.map(item => ({ value: item.id, label: `${item.name} · ${item.fingerprint}${item.enabled ? "" : "（已停用）"}` }))];
    if (selected && !options.some(option => option.value === selected)) options.push({ value: selected, label: "已移除的来源" });
    requestSource.replaceChildren();
    for (const item of options) {
      const option = document.createElement("option");
      option.value = item.value;
      option.textContent = item.label;
      requestSource.append(option);
    }
    requestSource.value = selected;
    requestSource.title = "按调用来源 Key 筛选";
  } catch {
    requestSource.title = "来源列表读取失败，稍后自动重试；请求记录仍可正常读取";
  } finally { requestSourcesLoading = false; }
}

function createRequestProviderCell(item) {
  const cell = document.createElement("div");
  cell.className = "request-provider-cell twice rvendor";
  const actual = document.createElement("span");
  actual.className = "request-provider-actual";
  actual.textContent = item.provider_name || item.provider_id || "未知供应商";
  actual.title = requestActualProviderLabel(item);
  cell.append(actual);
  if (item.retry_count > 0) {
    const retried = document.createElement("small");
    retried.textContent = "重试 " + item.retry_count + " 次";
    cell.append(retried);
  }
  return cell;
}

function updateStopButton(button, item) {
  const stopping = window.requestTiming?.isStopping(item);
  button.disabled = item.state !== "running" || !item.timeline_key || !window.requestTiming?.confirmRequestStop || stopping;
  button.textContent = stopping ? "结束中" : "结束";
}

function createStopButton(item) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "request-stop end";
  button.setAttribute("aria-label", "结束 " + (item.session_display_name || item.session_name || "本次请求"));
  button.setAttribute("aria-haspopup", "dialog");
  if (item.state === "running" && item.timeline_key) button.dataset.stopKey = item.timeline_key;
  updateStopButton(button, item);
  if (item.state === "running") button.addEventListener("click", async () => {
    const anchor = await window.requestTiming.confirmRequestStop(button, item);
    const current = anchor?.closest(".req-line")?.requestItem;
    if (!current || current.timeline_key !== item.timeline_key) return;
    try {
      const pending = window.requestTiming.stopRequest(current);
      updateStopButton(anchor, current);
      await pending;
      await readRequests({ refresh: true, quiet: true });
    } catch (error) {
      updateStopButton(anchor, current);
      showToast("结束请求失败", error.message, "error");
    }
  });
  return button;
}

function updateStreamProgress(result, view) {
  const progress = view.progress;
  const stage = result.querySelector("b");
  const received = result.querySelector(".stream-received");
  const idle = result.querySelector(".stream-idle");
  if (stage.textContent !== view.stage) stage.textContent = view.stage;
  if (received.textContent !== progress.received) received.textContent = progress.received;
  if (idle.textContent !== progress.idle) idle.textContent = progress.idle;
  result.dataset.stream = progress.kind;
  result.classList.toggle("is-idle", !!progress.idle);
  result.title = view.stageTitle + " · 点击查看请求详情";
}

function updateRequestClock(row, now, currentView) {
  const item = row.requestItem;
  if (!item || !window.requestTiming) return;
  const view = currentView || window.requestTiming.timing(item, now);
  const duration = row.querySelector(".request-duration");
  if (view.waiting) row.querySelector(".request-stage b").textContent = view.countdown;
  if (view.progress) updateStreamProgress(row.querySelector(".rphase"), view);
  updateStopButton(row.querySelector(".request-stop"), item);
  duration.firstChild.textContent = studioElapsed(view.label);
  duration.lastChild.textContent = studioElapsed(view.secondary);
}

function studioElapsed(value) {
  return (value || "").replace(/(\d+):(\d\d)$/, (_, m, s) => m + " 分 " + Number(s) + " 秒")
    .replace(/(\d)s$/, "$1 秒").replace("累计 ", "共 ");
}

function pageSlice(items, page, size) {
  const start = page * size;
  return items.slice(start, start + size);
}

function moveRequestPage(delta) {
  return goToRequestPage(requestPage + delta);
}

async function goToRequestPage(target) {
  if (!Number.isInteger(target) || target < 0 || target * requestPageSize >= requestTotalCount) return;
  if (requestLoading && !requestRefreshing) return;
  const needed = Math.min(requestTotalCount, (target + 1) * requestPageSize);
  if (needed > requestActiveItems.length + requestHistoryItems.length && requestNextCursor) {
    // A cursor fetch takes priority over a quiet poll. Its sequence invalidates the stale response.
    const previous = requestSequence;
    const from = requestPage;
    await readRequests({ loadMore: true, through: needed });
    if (requestError || requestPage !== from || requestSequence !== previous + 1) return;
  }
  if (target * requestPageSize >= requestActiveItems.length + requestHistoryItems.length) return;
  showRequestPage(target);
}

function showRequestPage(target) {
  requestPage = target;
  requestTarget.form.reset();
  renderRequests();
  const shell = document.querySelector(".req-shell");
  if (shell.getBoundingClientRect().top < parseFloat(getComputedStyle(shell).scrollMarginTop)) {
    shell.scrollIntoView({ block: "start" });
  }
}

function changeRequestSize() {
  requestPageSize = Number(requestSize.value);
  showRequestPage(0);
  try { localStorage.setItem("local-proxy-requests-size", requestSize.value); } catch {}
}

function renderRequests() {
  if (!requestList) return;
  const showCache = uiConfig.service_id !== "claude" && !!window.requestTiming?.requestCache;
  const pages = Math.max(1, Math.ceil(requestTotalCount / requestPageSize));
  const available = requestActiveItems.length + requestHistoryItems.length;
  requestPage = Math.max(0, Math.min(requestPage, pages - 1, Math.ceil(available / requestPageSize) - 1));
  const combined = pageSlice([...requestActiveItems, ...requestHistoryItems], requestPage, requestPageSize);
  const busy = requestLoading && !requestRefreshing;
  text("#requests-page", busy ? "读取中…" : (requestPage + 1) + " / " + pages);
  document.querySelector("#requests-prev").disabled = busy || !requestPage;
  document.querySelector("#requests-next").disabled = busy || requestPage + 1 >= pages ||
    (available <= (requestPage + 1) * requestPageSize && !requestNextCursor);
  if (requestSize.disabled !== busy) requestSize.disabled = busy;
  requestTarget.max = String(pages);
  requestTarget.disabled = busy || pages === 1;
  document.querySelector("#requests-jump button").disabled = requestTarget.disabled;
  document.querySelector("#request-clear").hidden = !requestQuery.value;
  const previous = new Map(Array.from(requestList.children, row => [row.dataset.key, row]));
  let position = 0;
  for (const item of combined) {
    const key = requestRecordKey(item);
    const oldRow = previous.get(key);
    const now = Date.now();
    const liveView = item.state === "running" && window.requestTiming?.timing(item, now);
    // Keep the stop/details buttons mounted as the stream advances.
    const signatureItem = liveView?.progress
      ? { ...item, phase: "streaming", stream_activity: undefined, attempt_response_bytes: undefined, last_activity_at: undefined }
      : item;
    const signature = JSON.stringify([!!window.requestTiming, showCache, signatureItem]);
    previous.delete(key);
    if (oldRow && oldRow.requestSignature === signature) {
      oldRow.requestItem = item;
      if (liveView?.progress) updateRequestClock(oldRow, now, liveView);
      if (requestList.children[position] !== oldRow) requestList.insertBefore(oldRow, requestList.children[position] || null);
      position++;
      continue;
    }
    const state = item.state === "running"
      ? "running"
      : item.error_kind === "manual_stop" ? "stopped"
      : ["client_disconnected", "session_superseded"].includes(item.error_kind) ? "cancelled"
      : item.succeeded === true ? "succeeded" : "failed";
    const row = document.createElement("div");
    row.className = "req-line " + state;
    row.dataset.key = key;
    row.requestItem = item;
    row.requestSignature = signature;
    const view = liveView || window.requestTiming?.timing(item, now);
    if (view?.waiting) row.classList.add("waiting");
    if (item.retry_count > 0) row.classList.add("retried");

    const status = document.createElement("span");
    const tone = state === "running" ? (view?.waiting ? "gold" : "blue")
      : state === "succeeded" ? "green" : state === "failed" ? "pink" : "ash";
    status.className = "tagstate " + tone;
    status.textContent = state === "running" ? view?.status || "运行中" :
      ({ succeeded: "成功", stopped: "已结束", cancelled: "已取消", failed: "失败" })[state];

    const startedAt = document.createElement("time");
    startedAt.className = "twice rdate";
    const date = new Date(Number(item.started_at));
    startedAt.dateTime = date.toISOString();
    startedAt.textContent = localTimeValue(date);
    const day = document.createElement("small");
    day.textContent = localDateValue(date).slice(5);
    startedAt.append(day);
    startedAt.title = formatRetryTime(item.started_at) + (item.finished_at ? " → " + formatRetryTime(item.finished_at) : "");

    const session = document.createElement("span");
    session.className = "request-session-cell twice context";
    const sessionName = document.createElement("strong");
    sessionName.className = "request-session rowtitle ell";
    sessionName.textContent = item.session_display_name || item.session_name || "未知会话";
    const suffix = item.source_name && " · " + item.source_name;
    if (suffix && sessionName.textContent.endsWith(suffix)) sessionName.textContent = sessionName.textContent.slice(0, -suffix.length);
    session.append(sessionName);
    const attribution = [item.source_name !== sessionName.textContent && item.source_name, item.session_label].filter(Boolean).join(" · ");
    if (attribution) {
      const sessionLabel = document.createElement("small");
      sessionLabel.className = "request-session-label";
      sessionLabel.textContent = attribution;
      session.append(sessionLabel);
    }
    session.title = item.session_tooltip || [sessionName.textContent, item.session_label].filter(Boolean).join(" · ");

    const route = createRequestProviderCell(item);

    const model = document.createElement("span");
    model.className = "twice rmodel";
    const modelName = document.createElement("span");
    modelName.className = "ell";
    modelName.textContent = item.model || "未知模型";
    model.title = [modelName.textContent, item.upstream_model, item.upstream_response_model].filter(Boolean).join(" → ");
    model.append(modelName);

    const reasoning = document.createElement("small");
    const effort = requestReasoningEffortView(item);
    reasoning.className = "request-reasoning";
    reasoning.classList.toggle("is-persistent", effort.isPersistent);
    reasoning.textContent = effort.label;
    reasoning.title = item.reasoning_tooltip || effort.effort || "未指定推理强度";

    if (item.upstream_model_mismatch) {
      reasoning.textContent += " · 模型不一致";
      reasoning.classList.add("gold");
    } else if (item.upstream_model && item.upstream_model !== item.model) {
      reasoning.textContent += " → " + item.upstream_model;
    }
    model.append(reasoning);
    const duration = document.createElement("span");
    duration.className = "request-duration twice rtime";
    const total = document.createElement("small");
    total.textContent = studioElapsed(view?.secondary);
    const fallback = state === "running" ? Date.now() - Number(item.started_at) : item.duration_ms;
    duration.append(document.createTextNode(studioElapsed(view?.label ?? (fallback == null ? "—" : formatRequestDuration(fallback)))), total);
    if (view?.label === "—" && view.secondary) duration.title = "历史记录未保存本次耗时";

    const turns = document.createElement("span");
    turns.className = "rturn";
    turns.textContent = formatHistoryTurns(item.history_turns);

    const token = document.createElement("span");
    const hasUsage = item.usage_source != null || Number(item.total_tokens || 0) > 0;
    token.className = "rtok twice";
    token.textContent = hasUsage ? formatTokenCount(item.total_tokens) : "—";
    const cache = showCache && window.requestTiming.requestCache(item);
    if (showCache && hasUsage) {
      const rate = document.createElement("small");
      rate.className = "cache-rate";
      rate.textContent = "缓存 " + (cache?.rate || "—");
      token.append(rate);
      if (cache) {
        rate.dataset.tone = cache.tone;
        token.tabIndex = 0;
        const show = () => window.requestTiming.showTokenUsage(token, item);
        token.addEventListener("mouseenter", show);
        token.addEventListener("focus", show);
      }
    }
    if (!cache) token.title = item.usage_source === "estimated" ? "估算 Token" : "Token";

    const result = document.createElement("div");
    result.className = "twice rphase";
    const main = document.createElement("span");
    const hint = document.createElement("small");
    main.className = "ell";
    if (state === "running" && view) {
      main.classList.add("request-stage", tone);
      const phase = document.createElement("b");
      phase.textContent = view.stage;
      main.append(phase);
      hint.textContent = view.progress?.received || view.previous;
      if (!view.progress) main.title = view.stageTitle;
    } else {
      if (state === "succeeded") {
        main.textContent = item.retry_count > 0 ? "重试后成功" : "一次成功";
        if (item.retry_count > 0) main.classList.add("gold");
      } else {
        main.textContent = requestResultLabel(item);
        main.classList.add(tone);
      }
      hint.textContent = item.status_code ? "HTTP " + item.status_code : "";
    }
    result.append(main);
    if (hint.textContent) result.append(hint);
    result.title = state === "succeeded"
      ? [`HTTP ${Number(item.status_code || 200)}`, view?.hint].filter(Boolean).join(" · ")
      : state === "cancelled"
        ? item.error_kind === "session_superseded"
          ? "已由同会话新请求接管"
          : "客户端在响应完成前结束连接"
        : item.error_summary || result.textContent;
    if (item.model && state !== "running") result.title = modelTrace(item) + "\n" + result.title;
    const actions = document.createElement("div");
    actions.className = "ract";
    actions.append(createStopButton(item));
    if (item.timeline_key) {
      const inspect = () => window.dispatchEvent(new CustomEvent("local-proxy:request-details", { detail: row.requestItem }));
      result.title += " · 点击查看请求详情";
      actions.append(providerButton("查看请求详情 · " + sessionName.textContent, "right", inspect));
      row.dataset.inspect = "true";
      row.addEventListener("click", event => {
        if (!event.target.closest("button") && !window.getSelection()?.toString()) inspect();
      });
    }
    if (view?.progress) {
      hint.className = "stream-received";
      const idle = document.createElement("small");
      idle.className = "stream-idle";
      result.append(idle);
      updateStreamProgress(result, view);
    }
    row.append(status, startedAt, session, route, model, duration, turns, token, result, actions);
    if (oldRow) oldRow.replaceWith(row);
    if (row !== requestList.children[position]) requestList.insertBefore(row, requestList.children[position] || null);
    position++;
  }
  for (const row of previous.values()) row.remove();
  requestsEmpty.hidden = combined.length > 0;
  requestsEmpty.textContent = requestError
    ? requestError
    : requestLoading ? "正在读取请求记录…" : "当前筛选范围内没有请求记录";
  const count = document.querySelector("#request-tab-count");
  const activeCount = requestActiveItems.length;
  const globalActiveCount = Number(latestStatus?.active_requests || 0);
  count.hidden = globalActiveCount === 0;
  count.textContent = String(globalActiveCount);
  document.querySelector("#requests-meta").textContent = requestError
    ? requestError
    : "共 " + requestTotalCount + " 条 · 运行中 " + activeCount + " 条";
  const summary = showCache && !requestError && window.requestTiming.cacheSummary(requestCacheSummary);
  const footer = document.querySelector("#requests-cache");
  footer.hidden = !summary;
  if (summary) {
    footer.title = summary.title;
    footer.querySelector("strong").textContent = summary.rate;
    footer.querySelector("span").textContent = summary.amount;
  }
}

async function readRequests({ reset = false, loadMore = false, refresh = false, quiet = false, through = 0 } = {}) {
  if (!requestList || (requestLoading && !reset && !(loadMore && requestRefreshing))) return;
  if (loadMore && !requestNextCursor) return;
  if (reset) {
    requestPage = 0;
    requestTarget.form.reset();
    requestActiveItems = [];
    requestHistoryItems = [];
    requestNextCursor = null;
    requestTotalCount = 0;
    requestCacheSummary = null;
    requestLoadedMore = false;
    requestError = null;
  }
  requestRefreshing = refresh;
  requestLoading = true;
  if (!quiet) renderRequests();
  const sequence = ++requestSequence;
  void readRequestSources();
  const params = timeRangeParams("requests");
  params.set("status", requestStatus.value);
  if (requestProvider.value) params.set("provider_id", requestProvider.value);
  if (requestSource.value) params.set("source_id", requestSource.value);
  if (requestQuery.value.trim()) params.set("query", requestQuery.value.trim());
  async function fetchBatch(cursor) {
    if (cursor) params.set("cursor", cursor);
    const response = await fetchControl(`${controlUrl("/api/requests")}?${params}`, { cache: "no-store" });
    if (!response.ok) throw new Error(await responseDetail(response, `HTTP ${response.status}`));
    return response.json();
  }
  try {
    const first = loadMore ? null : await fetchBatch();
    if (sequence !== requestSequence) return;
    const active = loadMore ? requestActiveItems : (Array.isArray(first.active) ? first.active : []);
    const total = loadMore ? requestTotalCount : Number(first.total_count || 0);
    let history = loadMore ? requestHistoryItems : (Array.isArray(first.items) ? first.items : []);
    let cursor = loadMore ? requestNextCursor : first.next_cursor || null;
    let extended = false;
    if (refresh && requestLoadedMore && cursor && history.length) {
      // Only reuse a continuous tail. A hidden tab can miss more than one batch.
      const boundary = requestRecordKey(history.at(-1));
      const match = requestHistoryItems.findIndex(item => requestRecordKey(item) === boundary);
      if (match >= 0) {
        const remaining = Math.max(0, total - active.length - history.length);
        history = history.concat(requestHistoryItems.slice(match + 1, match + 1 + remaining));
        cursor = requestNextCursor;
        extended = true;
      }
    }
    // A poll fills the visible page off-screen. A jump keeps each successful batch for retry.
    const needed = () => refresh ? Math.min(total, (requestPage + 1) * requestPageSize) : through;
    if (cursor && (loadMore || active.length + history.length < needed())) {
      const seen = new Set(history.map(requestRecordKey));
      const cursors = new Set();
      do {
        if (cursors.has(cursor)) throw new Error("读取到重复的分页位置，请刷新记录。");
        cursors.add(cursor);
        const batch = await fetchBatch(cursor);
        if (sequence !== requestSequence) return;
        for (const item of Array.isArray(batch.items) ? batch.items : []) {
          const key = requestRecordKey(item);
          if (!seen.has(key)) history.push(item);
          seen.add(key);
        }
        cursor = batch.next_cursor || null;
        extended = true;
        if (loadMore) {
          requestNextCursor = cursor;
          requestLoadedMore = true;
        }
      } while (cursor && active.length + history.length < needed());
    }
    requestActiveItems = active;
    requestHistoryItems = history;
    requestNextCursor = cursor;
    requestLoadedMore = extended;
    requestTotalCount = loadMore && !cursor ? active.length + history.length : total;
    if (!loadMore) requestCacheSummary = first.cache_summary || null;
    requestError = null;
  } catch (error) {
    if (sequence !== requestSequence) return;
    requestError = error?.message || "无法读取请求记录";
    if (!quiet) showToast("请求记录读取失败", requestError, "error");
  } finally {
    if (sequence === requestSequence) {
      requestLoading = false;
      requestRefreshing = false;
      renderRequests();
    }
  }
}

function openAllRequests() {
  populateRequestProviders();
  requestProvider.value = "";
  requestSource.value = "";
  requestStatus.value = "all";
  requestQuery.value = "";
  switchView("requests");
  void readRequests({ reset: true });
}

function switchView(viewName, { persist = true } = {}) {
  viewName = normalizeViewName(viewName, requestsViewEnabled());
  if (document.querySelector(".view-tab.active")?.dataset.view !== viewName) window.scrollTo(0, 0);
  if (!timeRangePopover.hidden) closeTimeRangePopover({ restoreSelection: true });
  closeProviderActions();
  closeUsageHistoryPopover();
  if (viewName !== "requests") {
    closeSessionRoutePopover();
    // A jump or a refresh may still be filling the visible page across several batches.
    if (requestLoading) {
      requestSequence++;
      requestLoading = false;
      requestRefreshing = false;
      renderRequests();
    }
  }
  for (const button of document.querySelectorAll(".view-tab")) {
    const active = button.dataset.view === viewName;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
  }
  document.querySelector("#sources-view")?.toggleAttribute("hidden", viewName !== "sources");
  document.querySelector("#classic-masking-view")?.toggleAttribute("hidden", viewName !== "masking");
  document.querySelector("#providers-view").hidden = viewName !== "providers";
  document.querySelector("#requests-view").hidden = viewName !== "requests";
  document.querySelector("#classic-usage-view").hidden = viewName !== "usage";
  document.querySelector("#settings-view").hidden = viewName !== "settings";
  document.querySelector("#runtime-view").hidden = viewName !== "runtime";
  document.querySelector("#monitor-view").hidden = viewName !== "monitor";
  syncDebugIndicators();
  if (viewName === "runtime" && latestRuntimeSettings === null) {
    readRuntimeSettings();
  }
  if (viewName === "runtime") void readDebugStorage();
  if (viewName === "requests" && requestHistoryItems.length === 0 && !requestLoading) {
    readRequests({ reset: true });
  }
  if (viewName === "monitor" && !monitorManagementLoading) void loadMonitorManagement();
  updateViewOverflow();
  if (viewName === "requests") [requestProvider, requestStatus, requestSource].forEach(syncSelect);
  if (viewName === "settings" && retryFormLoaded) renderSettingsSummary();
  if (persist) persistView(viewName);
  window.dispatchEvent(new CustomEvent("local-proxy:classic-view-change"));
}

function setSidebarCollapsed(collapsed) {
  document.querySelector(".app-window").classList.toggle("sidebar-collapsed", collapsed);
  sidebarToggle.setAttribute("aria-expanded", String(!collapsed));
  sidebarToggle.title = collapsed ? "展开侧边栏" : "折叠侧边栏";
  sidebarToggle.setAttribute("aria-label", sidebarToggle.title);
}

function updateViewOverflow() {
  pageMenu.toggleAttribute("popover", openPageMenu.offsetWidth > 0);
  const iconOnly = sidebarToggle.offsetWidth > 0 && sidebarToggle.getAttribute("aria-expanded") === "false";
  for (const tab of pageMenu.querySelectorAll(".view-tab")) {
    if (iconOnly) tab.dataset.navTitle = tab.firstChild.textContent.trim();
    else delete tab.dataset.navTitle;
    if (tab.dataset.debugAlert) continue;
    if (iconOnly) tab.title = tab.dataset.navTitle;
    else tab.removeAttribute("title");
  }
  const activeTab = document.querySelector(".view-tab.active");
  const more = document.querySelector("#more-pages");
  more.classList.toggle("active", !activeTab?.offsetWidth);
  more.firstElementChild.textContent = activeTab?.offsetWidth ? "更多" : activeTab?.firstChild.textContent.trim() || "更多";
}
window.addEventListener("resize", updateViewOverflow);

function monitorStateLabel(state) {
  return ({
    healthy: "正常",
    recovering: "恢复中",
    degraded: "波动",
    down: "不可用",
    probing: "检测中",
    unknown: "等待检测",
  })[state] || "等待检测";
}

function monitorProbeStateLabel(state) {
  return ({ queued: "排队中", running: "检测中" })[state] || "";
}

function monitorProviderId(provider) {
  return String(provider?.id || provider?.provider_id || "").trim();
}

function statusUrlForWindow(statusUrl, windowName = "24h") {
  if (!statusUrl) return null;
  try {
    const url = new URL(statusUrl, window.location.origin);
    url.searchParams.set("window", windowName);
    return url.toString();
  } catch (error) {
    return null;
  }
}

function alignMonitorProviders(configuredProviders, statusProviders) {
  const configured = Array.isArray(configuredProviders) ? configuredProviders : [];
  const statuses = Array.isArray(statusProviders) ? statusProviders : [];
  const configuredById = new Map(
    configured.map((provider) => [monitorProviderId(provider), provider]).filter(([id]) => id),
  );
  const statusById = new Map(
    statuses.map((provider) => [monitorProviderId(provider), provider]).filter(([id]) => id),
  );
  const ordered = [];
  for (const status of statuses) {
    const id = monitorProviderId(status);
    const provider = configuredById.get(id);
    if (!provider) continue;
    ordered.push({
      ...provider,
      id: provider.id || id,
      state: status.state || provider.state,
      health_status: status,
    });
  }
  for (const provider of configured) {
    if (!statusById.has(monitorProviderId(provider))) ordered.push(provider);
  }
  return ordered;
}

function movableMonitorIndexes() {
  return monitorProviders
    .map((provider, index) => provider.state === "down" ? index : -1)
    .filter((index) => index >= 0);
}

function canMoveMonitorProvider(index, offset) {
  const indexes = movableMonitorIndexes();
  const position = indexes.indexOf(index);
  return position >= 0 && position + offset >= 0 && position + offset < indexes.length;
}

function renderMonitorManagement(statusPayload = null) {
  const list = document.querySelector("#monitor-list");
  const empty = document.querySelector("#monitor-empty");
  if (!list) return;
  const statusById = new Map(
    (statusPayload?.providers || []).map((item) => [monitorProviderId(item), item]),
  );
  list.replaceChildren();
  empty.hidden = monitorProviders.length !== 0;
  for (const [index, provider] of monitorProviders.entries()) {
    const status = provider.health_status || statusById.get(monitorProviderId(provider)) || {};
    const row = document.createElement("div");
    row.className = "monitor-row";
    const main = document.createElement("div");
    main.className = "monitor-main";
    const name = document.createElement("strong");
    name.className = "monitor-name";
    name.textContent = provider.name || provider.id;
    const endpoint = document.createElement("code");
    endpoint.className = "monitor-endpoint";
    endpoint.textContent = provider.endpoint || provider.base_url || "—";
    const models = document.createElement("span");
    models.className = "monitor-models";
    models.textContent = `模型：${(provider.display_models || provider.models || []).join("、") || "—"}`;
    const state = document.createElement("span");
    const probeState = monitorProbeStateLabel(status.manual_probe?.status);
    state.className = `monitor-state ${probeState ? "probing" : status.state || "unknown"}`;
    state.textContent = probeState || `${monitorStateLabel(status.state)}${status.last_checked ? ` · ${status.last_checked}` : ""}`;
    main.append(name, endpoint, models, state);
    const controls = document.createElement("div");
    controls.className = "monitor-controls";
    for (const [label, offset] of [["上移", -1], ["下移", 1]]) {
      const button = document.createElement("button"); button.type = "button"; button.textContent = label;
      button.disabled = !canMoveMonitorProvider(index, offset);
      button.addEventListener("click", () => void moveMonitorProvider(index, offset)); controls.append(button);
    }
    const probe = document.createElement("button"); probe.type = "button"; probe.textContent = "立即检测";
    probe.disabled = Boolean(probeState);
    probe.addEventListener("click", () => void requestMonitorProbe(provider, probe)); controls.append(probe);
    if (provider.probe_mode === "automatic") {
      const disable = document.createElement("button"); disable.type = "button"; disable.textContent = "停止自动监控";
      disable.addEventListener("click", () => void disableAutomaticMonitor(provider)); controls.append(disable);
    }
    const remove = document.createElement("button"); remove.type = "button"; remove.textContent = "删除";
    remove.addEventListener("click", () => void deleteMonitorProvider(provider)); controls.append(remove);
    row.append(main, controls); list.append(row);
  }
  text("#monitor-meta", `服务器监控供应商 ${monitorProviders.length} 个`);
}

async function monitorManagementRequest(payload) {
  const response = await fetchControl(controlUrl("/api/status-management"), {
    method: "POST", headers: { ...CONTROL_HEADER, "Content-Type": "application/json" },
    body: JSON.stringify(payload), cache: "no-store",
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
  return data;
}

async function loadMonitorManagement() {
  monitorManagementLoading = true;
  const error = document.querySelector("#monitor-error"); error.hidden = true;
  try {
    const result = await monitorManagementRequest({ action: "list" });
    monitorProviders = alignMonitorProviders(
      result.providers,
      latestHealthStatus?.providers,
    );
    renderMonitorManagement(latestHealthStatus);
  } catch (err) {
    error.hidden = false; error.textContent = err?.message || "无法读取服务器监控配置";
  } finally { monitorManagementLoading = false; }
}

async function moveMonitorProvider(index, offset) {
  if (!canMoveMonitorProvider(index, offset)) return;
  const next = monitorProviders.slice();
  const indexes = movableMonitorIndexes();
  const target = indexes[indexes.indexOf(index) + offset];
  [next[index], next[target]] = [next[target], next[index]];
  try {
    await monitorManagementRequest({ action: "order", provider_ids: next.map(monitorProviderId) });
    await loadMonitorManagement();
    showToast("排序已保存", "不可用供应商之间的顺序已更新。");
  } catch (err) { showToast("排序失败", err?.message || "无法保存服务器监控顺序。", "error"); }
}

async function deleteMonitorProvider(provider) {
  if (!window.confirm(`确定删除服务器监控供应商“${provider.name || provider.id}”吗？`)) return;
  try {
    await monitorManagementRequest({ action: "delete", provider_id: provider.id });
    await loadMonitorManagement(); await readHealthStatus({ quiet: true });
    showToast("已删除", `${provider.name || provider.id} 已从服务器监控中移除。`);
  } catch (err) { showToast("删除失败", err?.message || "无法删除服务器监控供应商。", "error"); }
}

async function requestMonitorProbe(provider, button) {
  button.disabled = true;
  try {
    const response = await fetch(controlUrl(`/api/status-management/providers/${encodeURIComponent(provider.id)}/probe`), {
      method: "POST",
      headers: { ...CONTROL_HEADER, "Content-Type": "application/json" },
      body: JSON.stringify({ models: provider.display_models || provider.models || [] }),
      cache: "no-store",
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
    showToast("检测已提交", "服务器正在检测该供应商，稍后刷新即可查看结果。");
    window.setTimeout(() => void readHealthStatus({ quiet: true }), 2500);
  } catch (err) { showToast("检测提交失败", err?.message || "无法提交立即检测。", "error"); }
  finally { button.disabled = false; }
}

function escapeText(value) {
  return String(value ?? "");
}

function showToast(title, message, tone = "success") {
  window.clearTimeout(toastTimer);
  const toast = document.createElement("div");
  toast.className = `toast${tone === "error" ? " error" : ""}`;
  toast.setAttribute("role", tone === "error" ? "alert" : "status");
  const icon = document.createElement("span");
  icon.className = "toast-icon";
  const iconGraphic = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  iconGraphic.classList.add("toast-icon-graphic");
  iconGraphic.setAttribute("viewBox", "0 0 24 24");
  iconGraphic.setAttribute("aria-hidden", "true");
  const iconPath = document.createElementNS("http://www.w3.org/2000/svg", "path");
  iconPath.setAttribute("d", tone === "error" ? "M12 7v6m0 4h.01" : "m6.5 12.5 3.5 3.5 7.5-8");
  iconGraphic.append(iconPath);
  icon.append(iconGraphic);
  const copy = document.createElement("div");
  const heading = document.createElement("strong");
  heading.textContent = title;
  const detail = document.createElement("span");
  detail.textContent = message;
  copy.append(heading, detail);
  const close = document.createElement("button");
  close.className = "toast-close";
  close.type = "button";
  close.setAttribute("aria-label", "关闭提示");
  close.textContent = "×";
  close.addEventListener("click", () => toast.remove());
  toast.append(icon, copy, close);
  const region = document.querySelector("#toast-region");
  region.replaceChildren(toast);
  window.requestAnimationFrame(() => toast.classList.add("show"));
  toastTimer = window.setTimeout(() => toast.remove(), tone === "error" ? 6000 : 4000);
}

function currentProvider(status) {
  return status?.providers?.find((provider) => provider.current) || null;
}

function formatTokenCount(value) {
  const count = Number(value || 0);
  if (!Number.isFinite(count)) return "0";
  const absoluteCount = Math.abs(count);
  const units = [
    { threshold: 1_000_000_000, suffix: "B" },
    { threshold: 1_000_000, suffix: "M" },
    { threshold: 1_000, suffix: "K" },
  ];
  const unit = units.find(({ threshold }) => absoluteCount >= threshold);
  if (!unit) return String(Math.round(count));
  const compact = Number((count / unit.threshold).toFixed(2));
  return `${compact}${unit.suffix}`;
}

function usageWindowLabel(value) {
  return {
    today: "今日",
    "24h": "近 24 小时",
    "7d": "近 7 天",
    "30d": "近 30 天",
    all: "全部",
    custom: "自定义时间",
  }[value] || "今日";
}

function positionUsageHistoryPopover() {
  if (!usageHistoryButton || !usageHistoryPopover.classList.contains("show")) return;
  const anchor = usageHistoryButton.getBoundingClientRect();
  const rect = usageHistoryPopover.getBoundingClientRect();
  const margin = 12;
  const left = Math.min(
    window.innerWidth - rect.width - margin,
    Math.max(margin, anchor.right - rect.width),
  );
  const preferredTop = anchor.bottom + 8;
  const top = preferredTop + rect.height <= window.innerHeight - margin
    ? preferredTop
    : Math.max(margin, anchor.top - rect.height - 8);
  usageHistoryPopover.style.left = `${Math.round(left)}px`;
  usageHistoryPopover.style.top = `${Math.round(top)}px`;
}

function usageSourceLabel(item) {
  return item?.usage_source === "estimated" ? "估算" : "上游";
}

function usageStatusLabel(item) {
  if (item?.succeeded === true) return "成功";
  const statusCode = Number(item?.status_code || 0);
  if (statusCode >= 200 && statusCode < 300) return "流级失败";
  return statusCode > 0 ? `HTTP ${statusCode} 失败` : "失败";
}

function usageHistoryMetaText(windowValue, totalCount, usage) {
  const failedCount = Number(usage?.failed_requests || 0);
  return [
    usageWindowLabel(windowValue),
    `${Number(totalCount || 0)} 条`,
    failedCount > 0 ? `${failedCount} 条失败` : null,
  ].filter(Boolean).join(" · ");
}

function renderUsageHistoryPopover() {
  if (!usageHistoryProvider) return;
  const usage = usageHistoryTotals || providerUsage(usageHistoryProvider.provider_id);
  usageHistoryTitle.textContent = `${usageHistoryProvider.name} · 请求记录`;
  usageHistoryMeta.textContent = usageHistoryMetaText(
    usageHistoryWindow,
    usageHistoryTotalCount,
    usage,
  );
  usageHistorySummary.replaceChildren();
  for (const [label, value, tone, suffix] of [
    ["总计", usage.total_tokens, "total", " Token"],
    ["成功", usage.successful_tokens, "success", ""],
    ["失败/中断", usage.failed_tokens, "failed", ""],
  ]) {
    const summaryItem = document.createElement("span");
    summaryItem.className = `usage-history-summary-item ${tone}`;
    summaryItem.textContent = `${label} ${formatTokenCount(value)}${suffix}`;
    usageHistorySummary.append(summaryItem);
  }

  const previousScrollTop = usageHistoryList.scrollTop;
  usageHistoryList.replaceChildren();
  if (usageHistoryItems.length === 0) {
    const empty = document.createElement("li");
    empty.className = "usage-history-empty";
    empty.textContent = usageHistoryError
      ? usageHistoryError
      : usageHistoryLoading ? "正在读取请求记录…" : "当前时间范围内没有请求记录";
    usageHistoryList.append(empty);
  } else {
    for (const item of usageHistoryItems) {
      const succeeded = item.succeeded === true;
      const row = document.createElement("li");
      row.className = `usage-history-item ${succeeded ? "succeeded" : "failed"}`;
      const top = document.createElement("div");
      top.className = "usage-history-item-top";
      const recordedAt = document.createElement("time");
      recordedAt.className = "usage-history-time";
      recordedAt.dateTime = new Date(Number(item.recorded_at)).toISOString();
      recordedAt.textContent = formatRetryTime(item.recorded_at);
      const model = document.createElement("strong");
      model.className = "usage-history-model";
      model.textContent = item.model || "unknown";
      model.title = item.model || "unknown";
      const total = document.createElement("strong");
      total.className = "usage-history-total";
      total.textContent = `${formatTokenCount(item.total_tokens)} Token`;
      top.append(recordedAt, model, total);

      const detail = document.createElement("div");
      detail.className = "usage-history-detail";
      for (const text of [
        `输入 ${formatTokenCount(item.input_tokens)}`,
        `输出 ${formatTokenCount(item.output_tokens)}`,
        Number(item.cached_tokens || 0) > 0
          ? `缓存 ${formatTokenCount(item.cached_tokens)}`
          : null,
        Number(item.reasoning_tokens || 0) > 0
          ? `推理 ${formatTokenCount(item.reasoning_tokens)}`
          : null,
      ].filter(Boolean)) {
        detail.append(Object.assign(document.createElement("span"), { textContent: text }));
      }
      const status = document.createElement("span");
      status.className = `usage-status-badge ${succeeded ? "succeeded" : "failed"}`;
      status.textContent = usageStatusLabel(item);
      detail.append(status);
      const source = document.createElement("span");
      source.className = `usage-source-badge${item.usage_source === "estimated" ? " estimated" : ""}`;
      source.textContent = usageSourceLabel(item);
      if (item.usage_source === "estimated" && item.estimate_method) {
        source.title = `本地估算 · ${item.estimate_method}`;
      }
      detail.append(source);
      row.append(top, detail);
      usageHistoryList.append(row);
    }
  }
  if (previousScrollTop > 0) usageHistoryList.scrollTop = previousScrollTop;
  usageHistoryMore.hidden = usageHistoryItems.length === 0
    || (!usageHistoryNextCursor && !usageHistoryLoading);
  usageHistoryMore.disabled = usageHistoryLoading;
  usageHistoryMore.textContent = usageHistoryLoading ? "正在加载…" : "加载更早记录";
}

async function readUsageHistory({ reset = false } = {}) {
  if (!usageHistoryProvider || !usageHistoryPopover.classList.contains("show")) return;
  if (usageHistoryLoading && !reset) return;
  if (!reset && !usageHistoryNextCursor) return;
  const providerId = usageHistoryProvider.provider_id;
  const selectedWindow = usageHistoryWindow;
  const cursor = reset ? null : usageHistoryNextCursor;
  const requestSequence = ++usageHistoryRequestSequence;
  usageHistoryLoading = true;
  usageHistoryError = null;
  if (reset) {
    usageHistoryItems = [];
    usageHistoryTotals = null;
    usageHistoryNextCursor = null;
    usageHistoryTotalCount = 0;
  }
  renderUsageHistoryPopover();
  try {
    const params = timeRangeParams("usage");
    params.set("provider_id", providerId);
    if (cursor) params.set("cursor", cursor);
    const response = await fetchControl(`${controlUrl("/api/usage-history")}?${params}`, { cache: "no-store" });
    if (!response.ok) throw new Error(await responseDetail(response, "无法读取请求记录"));
    const result = await response.json();
    if (
      requestSequence !== usageHistoryRequestSequence
      || usageHistoryProvider?.provider_id !== providerId
      || usageHistoryWindow !== selectedWindow
    ) return;
    usageHistoryItems = reset
      ? Array.isArray(result.items) ? result.items : []
      : [...usageHistoryItems, ...(Array.isArray(result.items) ? result.items : [])];
    usageHistoryNextCursor = result.next_cursor || null;
    usageHistoryTotalCount = Number(result.total_count || 0);
    usageHistoryTotals = result.total && typeof result.total === "object"
      ? result.total
      : null;
  } catch (error) {
    if (requestSequence === usageHistoryRequestSequence) {
      usageHistoryError = error?.message || "无法读取请求记录";
    }
  } finally {
    if (requestSequence === usageHistoryRequestSequence) {
      usageHistoryLoading = false;
      renderUsageHistoryPopover();
      positionUsageHistoryPopover();
    }
  }
}

function closeUsageHistoryPopover() {
  if (usageHistoryButton) usageHistoryButton.setAttribute("aria-expanded", "false");
  usageHistoryButton = null;
  usageHistoryProvider = null;
  usageHistoryItems = [];
  usageHistoryTotals = null;
  usageHistoryNextCursor = null;
  usageHistoryTotalCount = 0;
  usageHistoryLoading = false;
  usageHistoryError = null;
  usageHistoryRequestSequence += 1;
  usageHistoryPopover.classList.remove("show");
}

function openUsageHistoryPopover(button, provider) {
  closeActiveSessionsPopover();
  if (
    usageHistoryProvider?.provider_id === provider.provider_id
    && usageHistoryPopover.classList.contains("show")
  ) {
    closeUsageHistoryPopover();
    return;
  }
  closeProviderHealthPopover();
  hideRecoveryDetails({ force: true });
  hideHistoryDetail({ force: true });
  if (usageHistoryButton) usageHistoryButton.setAttribute("aria-expanded", "false");
  usageHistoryButton = button;
  usageHistoryProvider = provider;
  usageHistoryWindow = appliedTimeWindows.usage;
  usageHistoryItems = [];
  usageHistoryTotals = null;
  usageHistoryNextCursor = null;
  usageHistoryTotalCount = 0;
  usageHistoryError = null;
  button.setAttribute("aria-expanded", "true");
  usageHistoryPopover.classList.add("show");
  renderUsageHistoryPopover();
  positionUsageHistoryPopover();
  void readUsageHistory({ reset: true });
}

function providerUsage(providerId) {
  return latestStatus?.usage?.by_provider?.[providerId] || {
    request_count: 0,
    input_tokens: 0,
    output_tokens: 0,
    total_tokens: 0,
    cached_tokens: 0,
    estimated_requests: 0,
    successful_requests: 0,
    failed_requests: 0,
    successful_tokens: 0,
    failed_tokens: 0,
    last_request_at: null,
    last_success_at: null,
  };
}

function healthStatusUrl() {
  return typeof latestStatus?.health_status_url === "string"
    ? latestStatus.health_status_url.trim()
    : "";
}

function normalizeProviderEndpoint(value) {
  const raw = String(value || "").trim();
  if (!raw) return "";
  try {
    const parsed = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(raw) ? raw : "https://" + raw);
    const path = parsed.pathname.replace(/\/{2,}/g, "/").replace(/\/+$/, "");
    return parsed.host.toLocaleLowerCase() + (path === "/" ? "" : path);
  } catch (error) {
    return raw
      .toLocaleLowerCase()
      .replace(/^[a-z][a-z0-9+.-]*:\/\//i, "")
      .replace(/[?#].*$/, "")
      .replace(/\/+$/, "");
  }
}

function providerEndpointsMatch(left, right) {
  const normalizedLeft = normalizeProviderEndpoint(left);
  const normalizedRight = normalizeProviderEndpoint(right);
  if (!normalizedLeft || !normalizedRight) return false;
  if (normalizedLeft === normalizedRight) return true;
  const shorter = normalizedLeft.length < normalizedRight.length
    ? normalizedLeft
    : normalizedRight;
  const longer = shorter === normalizedLeft ? normalizedRight : normalizedLeft;
  return longer.startsWith(shorter) && longer.charAt(shorter.length) === "/";
}

function healthStatusForProvider(provider) {
  if (!Array.isArray(latestHealthStatus?.providers)) return null;
  const endpoint = normalizeProviderEndpoint(provider.endpoint);
  const exactMatch = latestHealthStatus.providers.find(
    (candidate) => normalizeProviderEndpoint(candidate?.base_url) === endpoint,
  );
  if (exactMatch) return exactMatch;
  const prefixMatches = latestHealthStatus.providers.filter(
    (candidate) => providerEndpointsMatch(candidate?.base_url, endpoint),
  );
  return prefixMatches.length === 1 ? prefixMatches[0] : null;
}

function normalizeHealthState(value) {
  return ["healthy", "degraded", "recovering", "down"].includes(value)
    ? value
    : "unknown";
}

function healthStateLabel(value) {
  return {
    healthy: "可用",
    degraded: "有波动",
    recovering: "恢复中",
    down: "暂不可用",
    unknown: "等待检测",
  }[normalizeHealthState(value)];
}

function healthStateTone(value) {
  return {
    healthy: "healthy",
    degraded: "warning",
    recovering: "warning",
    down: "down",
    unknown: "unknown",
  }[normalizeHealthState(value)];
}

function formatAvailability(value) {
  const availability = Number(value);
  if (!Number.isFinite(availability)) return "—";
  return Number(availability.toFixed(2)) + "%";
}

function formatLatency(value) {
  const milliseconds = Number(value);
  if (!Number.isFinite(milliseconds) || milliseconds < 0) return "—";
  if (milliseconds < 1000) return Math.round(milliseconds) + " ms";
  return Number((milliseconds / 1000).toFixed(1)) + " 秒";
}

function formatHealthTime(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

function formatRelativeHealthTime(value) {
  const recordedAt = new Date(value);
  if (Number.isNaN(recordedAt.getTime())) return "更新时间未知";
  const seconds = Math.max(0, Math.round((Date.now() - recordedAt.getTime()) / 1000));
  if (seconds < 10) return "刚刚更新";
  if (seconds < 60) return seconds + " 秒前更新";
  if (seconds < 3600) return Math.floor(seconds / 60) + " 分钟前更新";
  if (seconds < 86400) return Math.floor(seconds / 3600) + " 小时前更新";
  return Math.floor(seconds / 86400) + " 天前更新";
}

function historyEntries(history, limit) {
  const items = Array.isArray(history) ? history.slice(0, limit).reverse() : [];
  while (items.length < limit) items.unshift(null);
  return items;
}

function createHistoryBars(history, limit, label) {
  const bars = document.createElement("span");
  bars.className = limit > 16 ? "provider-health-history full" : "provider-health-history";
  const entries = historyEntries(history, limit);
  const states = entries.map((item) => normalizeHealthState(item?.state));
  const healthyCount = states.filter((state) => state === "healthy").length;
  const failedCount = states.filter((state) => state === "down").length;
  bars.setAttribute(
    "aria-label",
    label + "：" + healthyCount + " 次可用，" + failedCount + " 次不可用",
  );
  for (const [index, state] of states.entries()) {
    const mark = document.createElement("span");
    mark.className = "provider-health-mark " + healthStateTone(state);
    mark.setAttribute("aria-hidden", "true");
    mark.dataset.historyIndex = String(index);
    bars.append(mark);
  }
  bars.addEventListener("pointermove", (event) => {
    if (event.pointerType !== "mouse" || historyDetailPinned) return;
    const rect = bars.getBoundingClientRect();
    const index = Math.max(0, Math.min(
      entries.length - 1,
      Math.floor(((event.clientX - rect.left) / rect.width) * entries.length),
    ));
    showHistoryDetail(entries[index], label, bars.children[index]);
  });
  bars.addEventListener("pointerleave", (event) => {
    if (event.pointerType === "mouse" && !historyDetailPinned) hideHistoryDetail();
  });
  bars.addEventListener("click", (event) => {
    event.stopPropagation();
    const rect = bars.getBoundingClientRect();
    const index = Math.max(0, Math.min(
      entries.length - 1,
      Math.floor(((event.clientX - rect.left) / rect.width) * entries.length),
    ));
    if (!entries[index]) return;
    historyDetailPinned = true;
    showHistoryDetail(entries[index], label, bars.children[index]);
  });
  return bars;
}

function showHistoryDetail(entry, label, anchor) {
  if (!entry || !anchor) {
    if (!historyDetailPinned) hideHistoryDetail();
    return;
  }
  const state = normalizeHealthState(entry.state);
  const time = entry.recorded_at || entry.finished_at;
  const latency = entry.latency_ms ?? entry.latency;
  const title = document.createElement("strong");
  title.textContent = label;
  const meta = document.createElement("span");
  meta.textContent = [formatHealthTime(time), healthStateLabel(state),
    latency == null ? "" : formatLatency(latency)].filter(Boolean).join(" · ");
  historyDetailPopover.replaceChildren(title, meta);
  if (entry.error_summary || entry.error_code) {
    const reason = document.createElement("span");
    reason.textContent = "原因：" + (entry.error_summary || entry.error_code);
    historyDetailPopover.append(reason);
  }
  historyDetailPopover.classList.add("show");
  const rect = anchor.getBoundingClientRect();
  const popoverRect = historyDetailPopover.getBoundingClientRect();
  const margin = 10;
  const left = Math.min(
    window.innerWidth - popoverRect.width - margin,
    Math.max(margin, rect.left + rect.width / 2 - popoverRect.width / 2),
  );
  const above = rect.top - popoverRect.height - 8;
  const top = above >= margin ? above : rect.bottom + 8;
  historyDetailPopover.style.left = `${Math.round(left)}px`;
  historyDetailPopover.style.top = `${Math.round(top)}px`;
}

function hideHistoryDetail({ force = false } = {}) {
  if (historyDetailPinned && !force) return;
  historyDetailPinned = false;
  historyDetailPopover.classList.remove("show");
}

function healthModels(providerHealth) {
  const automaticModels = Array.isArray(providerHealth?.models)
    ? providerHealth.models
    : [];
  const automaticByName = new Map(
    automaticModels.map((model) => [String(model?.model || ""), model]),
  );
  const manualHistory = providerHealth?.manual_history &&
    typeof providerHealth.manual_history === "object"
    ? providerHealth.manual_history
    : {};
  const configuredNames = Array.isArray(providerHealth?.display_models)
    ? providerHealth.display_models
    : [];
  const names = [...new Set([
    ...configuredNames,
    ...automaticModels.map((model) => model?.model),
    ...Object.keys(manualHistory),
  ].filter(Boolean))];
  return names.map((name) => {
    const automatic = automaticByName.get(name);
    if (automatic) {
      return {
        model: name,
        state: normalizeHealthState(automatic.state),
        availability: automatic.availability,
        latestLatency: automatic.latest_latency,
        history: automatic.history,
        source: "automatic",
      };
    }
    const manualItems = Array.isArray(manualHistory[name]) ? manualHistory[name] : [];
    const latest = manualItems[0] || null;
    return {
      model: name,
      state: latest ? latest.success ? "healthy" : "down" : "unknown",
      availability: null,
      latestLatency: latest?.latency_ms,
      history: manualItems.map((item) => ({
        ...item,
        state: item?.success ? "healthy" : "down",
      })),
      source: "manual",
    };
  });
}

function createProviderHealthSummary(providerHealth) {
  const summary = document.createElement("span");
  summary.className = "provider-health-summary";
  const top = document.createElement("span");
  top.className = "provider-health-top";
  const label = document.createElement("span");
  label.className = "provider-health-label";
  const dot = document.createElement("span");
  dot.className = "provider-health-dot";
  dot.setAttribute("aria-hidden", "true");
  const stateText = document.createElement("span");
  const latency = document.createElement("span");
  latency.className = "provider-health-latency";
  const meta = document.createElement("span");
  meta.className = "provider-health-meta";
  const modelName = document.createElement("span");
  const availability = document.createElement("span");

  if (providerHealth) {
    const state = normalizeHealthState(providerHealth.state);
    dot.classList.add(healthStateTone(state));
    stateText.textContent = healthStateLabel(state);
    latency.textContent = formatLatency(providerHealth.latest_latency);
    modelName.textContent = providerHealth.display_models?.[0] ||
      providerHealth.models?.[0]?.model ||
      "未配置模型";
    availability.textContent = "24h " + formatAvailability(providerHealth.availability);
    summary.append(top, meta, createHistoryBars(providerHealth.history, 16, "最近 16 次检测"));
  } else {
    dot.classList.add("unknown");
    stateText.textContent = latestHealthStatus ? "未纳入检测" : "检测数据暂不可用";
    latency.textContent = "";
    modelName.textContent = latestHealthStatus
      ? "未匹配服务器供应商"
      : "等待服务器检测数据";
    availability.textContent = "";
    summary.append(top, meta, createHistoryBars([], 16, "暂无检测历史"));
  }

  label.append(dot, stateText);
  top.append(label, latency);
  meta.append(modelName, availability);
  return summary;
}

function createProviderHealthDetail(provider, providerHealth) {
  const detail = document.createElement("div");
  detail.className = "provider-health-detail";
  detail.id = "provider-health-detail-" + provider.provider_id;

  const heading = document.createElement("div");
  heading.className = "provider-health-detail-head";
  const title = document.createElement("strong");
  title.textContent = "服务器检测详情";
  const checked = document.createElement("span");
  checked.textContent = "最后探测 " + formatHealthTime(providerHealth.last_checked);
  const headingMeta = document.createElement("span");
  headingMeta.className = "provider-health-detail-meta";
  const close = document.createElement("button");
  close.type = "button";
  close.className = "provider-health-close";
  close.textContent = "×";
  close.title = "关闭检测详情";
  close.setAttribute("aria-label", "关闭检测详情");
  close.addEventListener("click", closeProviderHealthPopover);
  headingMeta.append(checked, close);
  heading.append(title, headingMeta);

  const models = healthModels(providerHealth);
  const metrics = document.createElement("div");
  metrics.className = "provider-health-metrics";
  for (const [label, value] of [
    ["24 小时可用率", formatAvailability(providerHealth.availability)],
    ["最近延迟", formatLatency(providerHealth.latest_latency)],
    ["检测模型", models.length + " 个"],
  ]) {
    const metric = document.createElement("span");
    const metricLabel = document.createElement("span");
    metricLabel.textContent = label;
    const metricValue = document.createElement("strong");
    metricValue.textContent = value;
    metric.append(metricLabel, metricValue);
    metrics.append(metric);
  }

  detail.append(heading, metrics);
  for (const model of models) {
    const row = document.createElement("div");
    row.className = "provider-health-model";
    const modelCopy = document.createElement("span");
    modelCopy.className = "provider-health-model-copy";
    const modelTitle = document.createElement("span");
    modelTitle.className = "provider-health-model-title";
    const modelDot = document.createElement("span");
    modelDot.className = "provider-health-dot " + healthStateTone(model.state);
    modelDot.setAttribute("aria-hidden", "true");
    const modelName = document.createElement("strong");
    modelName.textContent = model.model;
    const modelSummary = document.createElement("span");
    modelSummary.textContent = model.source === "manual"
      ? "手动检测" + healthStateLabel(model.state) + " · " + formatLatency(model.latestLatency)
      : healthStateLabel(model.state) + " · " + formatAvailability(model.availability);
    modelTitle.append(modelDot, modelName);
    modelCopy.append(modelTitle, modelSummary);

    const history = document.createElement("span");
    history.className = "provider-health-model-history";
    const historyLabel = document.createElement("span");
    historyLabel.className = "provider-health-history-label";
    const historyName = document.createElement("span");
    historyName.textContent = model.source === "manual" ? "最近点击检测" : "最近 60 次";
    const historyDirection = document.createElement("span");
    historyDirection.textContent = "较早 → 最近";
    historyLabel.append(historyName, historyDirection);
    history.append(
      historyLabel,
      createHistoryBars(model.history, 60, model.model + " 最近检测历史"),
    );
    row.append(modelCopy, history);
    detail.append(row);
  }
  return detail;
}

function positionProviderHealthPopover() {
  if (!healthDetailButton || !providerHealthPopover.classList.contains("show")) return;
  const anchor = healthDetailButton.getBoundingClientRect();
  const rect = providerHealthPopover.getBoundingClientRect();
  const margin = 12;
  const left = Math.min(
    window.innerWidth - rect.width - margin,
    Math.max(margin, anchor.right - rect.width),
  );
  const preferredTop = anchor.bottom + 8;
  const top = preferredTop + rect.height <= window.innerHeight - margin
    ? preferredTop
    : Math.max(margin, anchor.top - rect.height - 8);
  providerHealthPopover.style.left = `${Math.round(left)}px`;
  providerHealthPopover.style.top = `${Math.round(top)}px`;
}

function openProviderHealthPopover(button, provider, providerHealth) {
  closeActiveSessionsPopover();
  closeUsageHistoryPopover();
  hideHistoryDetail({ force: true });
  if (healthDetailButton === button && providerHealthPopover.classList.contains("show")) {
    closeProviderHealthPopover();
    return;
  }
  if (healthDetailButton) healthDetailButton.setAttribute("aria-expanded", "false");
  healthDetailButton = button;
  button.setAttribute("aria-expanded", "true");
  providerHealthPopover.replaceChildren(createProviderHealthDetail(provider, providerHealth));
  providerHealthPopover.classList.add("show");
  positionProviderHealthPopover();
}

function closeProviderHealthPopover() {
  if (healthDetailButton) healthDetailButton.setAttribute("aria-expanded", "false");
  healthDetailButton = null;
  providerHealthPopover.classList.remove("show");
  hideHistoryDetail({ force: true });
}

const providerPaths = {
 menu:'M3 6h18M3 12h18M3 18h18',
 sidebar:'M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Zm4 0v16m7-11-3 3 3 3',
 enter:'M20 5v8H4m5-5-5 5 5 5',
 panelTop:'M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2ZM3 9h18',
 panelSide:'M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2ZM9 3v18',
 time:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM12 6v6l4 2',
 pulse:'M2 12h5l3-8 4 16 3-8h5',
 shield:'M12 2 3.5 5v6c0 6 4 9 8.5 11 4.5-2 8.5-5 8.5-11V5L12 2ZM8.5 11.5l2.5 2.6 5-5',
 alert:'M12 3 1.5 21h21L12 3Zm0 6v5m0 3v.2',
 bars:'M4 20V10m5 10V4m6 16v-7m5 7V7',
 rotate:'M4 11a8 8 0 1 1 1.1 6.3M4 4v7h7',
 device:'M4 4h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V6q0-2 2-2Zm8 14v3m-5 0h10',
 box:'M12 2 3 7v10l9 5 9-5V7Zm0 20V12L3 7m9 5 9-5M7.5 4.5l9 5',
 terminal:'M4 5h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V7q0-2 2-2Zm3 4 3 3-3 3m6 0h4',
 phone:'M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2Zm4 17h2',
 user:'M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM4 21a8 8 0 0 1 16 0',
 power:'M12 2v10m-5-7a9 9 0 1 0 10 0',
 history:'M3 12a9 9 0 1 0 2-5.7L3 9m0-6v6h6m3-1v5l4 2',
 data:'M4 6a8 3.5 0 1 0 16 0 8 3.5 0 1 0-16 0ZM4 6v12a8 3.5 0 0 0 16 0V6M4 12a8 3.5 0 0 0 16 0',
 file:'M14 2H5v20h14V7Zm0 0v6h5M8 12h8m-8 4h6',
 mail:'M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2ZM2 6l10 8L22 6',
 swap:'M3 7h17l-4-4m5 14H4l4 4',
 globe:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Zm-20 0h20M12 2c-6 5-6 15 0 20 6-5 6-15 0-20Z',
 tune:'M3 5h18M6 12h12m-9 7h6',
 plus:'M12 5v14M5 12h14',close:'m6 6 12 12M6 18 18 6',search:'M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 1 1 13 0Zm-2 4.8 5.7 5.5',
 edit:'m14.5 5.5 4 4M4 16l12.8-12.8a1.5 1.5 0 0 1 2.2 0L21 5.3a1.5 1.5 0 0 1 0 2.1L8.2 20.2l-5.2.9Z',
 key:'M15.5 15a6.5 6.5 0 1 0-6.1-4.2L2 18.2V22h4v-3h3v-3l2.7-2.3A6.5 6.5 0 0 0 15.5 15ZM16 7.6h.3',
 gear:'M4 6h7m4 0h5M4 12h2m4 0h10M4 18h9m4 0h3M11 4v4M8 10v4M15 16v4',
 check:'m4 12 5 5L20 6',down:'m6 9 6 6 6-6',up:'m6 15 6-6 6 6',right:'m9 6 6 6-6 6',arrow:'M4 12h16m-6-6 6 6-6 6',
 calendar:'M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2ZM7 3v4m10-4v4M3 10h18',
 info:'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM12 11v5m0-9v.5',
 export:'M13 3h8v8m0-8-10 10m-2-8H5q-2 0-2 2v12q0 2 2 2h12q2 0 2-2v-4',
 bin:'M3 6h18M9 6V3h6v3m-10 0 1 14q0 1 1 1h10q1 0 1-1l1-14m-9 4v7m4-7v7',
 eye:'M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Zm13 0a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z',
 hide:'M3 3l18 18M9.4 5.4A10 10 0 0 1 12 5c6.5 0 10 7 10 7a17 17 0 0 1-3 4m-2.5 2A10 10 0 0 1 12 19C5.5 19 2 12 2 12a19 19 0 0 1 4.6-5.4m3.3 3.3a3 3 0 0 0 4.2 4.2',
 link:'M10 13a4 4 0 0 0 6 .4L20.4 9a4 4 0 0 0-5.6-5.6L12 6M14 11a4 4 0 0 0-6-.4L3.6 15a4 4 0 0 0 5.6 5.6L12 18',
 lock:'M6 10h12q2 0 2 2v7q0 2-2 2H6q-2 0-2-2v-7q0-2 2-2Zm1 0V7a5 5 0 0 1 10 0v3m-5 4v3',
 cloud:'M7 18a5 5 0 0 1-.8-10 6.5 6.5 0 0 1 12.6 1 4.5 4.5 0 0 1-.3 9H7Z',
 lift:'M12 21V7m-6 6 6-6 6 6M5 3h14',copy:'M9 8h10q2 0 2 2v9q0 2-2 2H9q-2 0-2-2v-9q0-2 2-2ZM3 15V5q0-2 2-2h10',
 back:'m10 6-6 6 6 6m-6-6h16',route:'M4 7h9l3 3M4 17h6l7-10h4m-4-3 4 3-4 3m-3 5 2 2h5m-4-3 4 3-4 3',
 subagent:'M9 3h6v5H9zM5 16H2v5h6v-5H5Zm14 0h-3v5h6v-5h-3ZM12 8v4m-7 4v-4h14v4',
 compaction:'M3 4h18M3 20h18M7 8l5 4 5-4M7 16l5-4 5 4',
 upmove:'M12 20V4m-7 7 7-7 7 7',downmove:'M12 4v16m-7-7 7 7 7-7'
};
function classicIconPath(name) {
  return providerPaths[name] || providerPaths.info;
}

function providerIcon(name){
 const dots=name==='grip'?[8,16].flatMap(x=>[5,12,19].map(y=>[x,y])):name==='more'?[[5,12],[12,12],[19,12]]:[];
 return '<svg class="ico" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+(dots.length?dots.map(([x,y])=>'<circle cx="'+x+'" cy="'+y+'" r="1.9" fill="currentColor" stroke="none"/>').join(''):'<path d="'+providerPaths[name]+'"/>')+'</svg>';
}
const providerColors = [
  ["#302c54", "#b6a6ff"], ["#173b3a", "#6fd8bd"], ["#203250", "#8fbfff"], ["#443024", "#f9b47f"],
  ["#25314e", "#a7bdff"], ["#3d283f", "#ed9ada"], ["#17394a", "#65cde7"], ["#323841", "#c3cadd"],
];
// Keep the same color when filtering, reordering or renaming a provider.
const providerColorIndexes = new Map();
const initialSegmenter = typeof Intl.Segmenter === "function" ? new Intl.Segmenter() : null;

function registerProviderColors(providers) {
  for (const { provider_id: id } of providers) {
    if (!providerColorIndexes.has(id)) {
      providerColorIndexes.set(id, providerColorIndexes.size % providerColors.length);
    }
  }
}

function providerAvatarData(id, name) {
  const [tile, tint] = providerColors[providerColorIndexes.get(id)] || ["#323e68", "#c6d0ff"];
  const label = name?.trim() || (id ? "?" : "+");
  const first = initialSegmenter?.segment(label).containing(0).segment || String.fromCodePoint(label.codePointAt(0));
  return { initial: /^[a-z]$/.test(first) ? first.toUpperCase() : first, style: { "--tile": tile, "--tint": tint } };
}

function providerAvatar(provider) {
  const avatar = document.createElement("span");
  avatar.className = "avatar";
  avatar.setAttribute("aria-hidden", "true");
  const { initial, style } = providerAvatarData(provider?.provider_id, provider?.name);
  for (const [key, value] of Object.entries(style)) avatar.style.setProperty(key, value);
  avatar.textContent = initial;
  return avatar;
}

function providerWaves(){
 return '<svg class="art" viewBox="0 0 232 96" fill="none" aria-hidden="true">'+Array.from({length:12},(_,i)=>'<path d="M'+(i*6)+' -12 C '+(58+i*8)+' '+(130-i*9)+', '+(121+i*3)+' '+(-63+i*6)+', 246 '+(45+i*6)+'" stroke="#889fff" stroke-opacity="'+(.045+i*.012)+'"/>').join('')+'</svg>';
}

function providerButton(label, icon, handler, className = "iconbtn", caption = "") {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.title = label;
  button.setAttribute("aria-label", label);
  button.innerHTML = providerIcon(icon);
  if (caption) button.append(caption);
  button.addEventListener("click", handler);
  return button;
}

for (const item of document.querySelectorAll("[data-provider-icon]")) {
  item.outerHTML = providerIcon(item.dataset.providerIcon);
}
for (const header of document.querySelectorAll("#provider-editor .dialogtop, #providers-view .route-header")) {
  header.insertAdjacentHTML("afterbegin", providerWaves());
}

function providerKeyLabel(provider) {
  if (provider?.api_key_count) return provider.api_key_count + " 个";
  return provider?.has_credentials ? "已配置" : "未配置";
}

function renderReserveList(current, retry) {
  const enabled = retry.enabled !== false && retry.failover_enabled;
  const others = latestStatus.providers.filter(p => p.backup_enabled && p.provider_id !== current?.provider_id
    && p.has_credentials && p.compatible !== false);
  text("#reserve-count", enabled ? others.length + " 个" : "已关闭");
  const list = document.querySelector("#reserve-list");
  const signature = JSON.stringify([enabled, retry.enabled, others.map(p => [p.provider_id, p.name])]);
  if (list.dataset.signature === signature) return;
  list.dataset.signature = signature;
  list.replaceChildren();
  if (!enabled || !others.length) {
    const message = enabled ? "暂无其他备用节点" : retry.enabled === false ? "请在重试设置开启自动重试" : "自动切换已关闭";
    list.append(Object.assign(document.createElement("div"), {className: "note", textContent: message}));
    return;
  }
  for (const p of others) {
    const item = document.createElement("div");
    item.className = "identity";
    item.append(providerAvatar(p));
    item.append(Object.assign(document.createElement("strong"), {className: "ell", textContent: p.name, title: p.name}));
    list.append(item);
  }
}

const providerRoleNames = {subagent: "子代理供应商", compaction: "上下文压缩供应商"};

function renderProviderRoles(status, current) {
  const panel = document.querySelector("#provider-roles");
  panel.hidden = !status.provider_roles || uiConfig.service_id === "claude";
  if (panel.hidden) return;
  for (const role of Object.keys(providerRoleNames)) {
    const id = status.provider_roles[role];
    const provider = id && status.providers.find(p => p.provider_id === id);
    const unavailable = Boolean(id && (!provider?.has_credentials || provider.compatible === false));
    const name = document.querySelector("#role-" + role);
    name.classList.toggle("inherited", !id);
    name.classList.toggle("unavailable", unavailable);
    name.textContent = id ? (unavailable ? "不可用 · " : "") + (provider?.name || "未知供应商") : "跟随主供应商";
    name.title = id ? name.textContent : "跟随主供应商" + (current ? " · " + current.name : "");
    const settings = status.role_model_settings?.[role] || {};
    const summary = document.querySelector("#role-" + role + "-model");
    summary.textContent = (settings.model || "模型跟随客户端") + " · " + (settings.reasoning_effort ? requestReasoningEffortLabel(settings.reasoning_effort) : "强度跟随客户端");
    summary.title = summary.textContent;
  }
}

function providerRoleButtons(provider) {
  if (!latestStatus?.provider_roles || uiConfig.service_id === "claude") return [];
  return Object.entries(providerRoleNames).map(([role, name]) => {
    const selected = latestStatus.provider_roles[role] === provider.provider_id;
    const label = (selected ? "取消" : "设为") + name;
    const button = providerButton(label, role, () => {
      closeProviderActions();
      void setProviderRole(role, selected ? null : provider);
    }, "", label);
    button.setAttribute("role", "menuitem");
    button.disabled = !selected && (!provider.has_credentials || provider.compatible === false);
    return button;
  });
}

function renderUsageSummary() {
  const total = latestStatus?.usage?.total || {};
  document.querySelector("#usage-total").textContent = formatTokenCount(total.total_tokens);
  document.querySelector("#usage-input").textContent = formatTokenCount(total.input_tokens);
  document.querySelector("#usage-output").textContent = formatTokenCount(total.output_tokens);
  document.querySelector("#usage-cached").textContent = formatTokenCount(total.cached_tokens);
  text("#usage-requests", Number(total.request_count || 0).toLocaleString("zh-CN"));
  const estimatedNote = document.querySelector("#usage-estimated-note");
  const estimated = Number(total.estimated_requests || 0);
  estimatedNote.hidden = manageProvidersMode || estimated === 0;
  estimatedNote.textContent = estimated > 0 ? `含 ${estimated} 个估算请求` : "";
}

function closeProviderActions(restoreFocus = false) {
  const wasOpen = Boolean(providerActionsId && providerActionsAnchor?.isConnected);
  const anchor = providerActionsAnchor;
  anchor?.setAttribute("aria-expanded", "false");
  anchor?.classList.remove("on");
  providerActionsMenu.hidden = true;
  providerActionsMenu.replaceChildren();
  providerActionsAnchor = null;
  providerActionsId = null;
  if (restoreFocus && anchor?.isConnected) anchor.focus();
  if (wasOpen && providerListRenderPending && !flushingProviderListRender) {
    providerListRenderPending = false;
    flushingProviderListRender = true;
    try {
      renderProviderList();
    } finally {
      flushingProviderListRender = false;
    }
  }
}

function positionProviderActions() {
  if (!providerActionsAnchor?.isConnected || providerActionsMenu.hidden) return;
  const anchor = providerActionsAnchor.getBoundingClientRect();
  const viewport = (manageProvidersMode ? document.querySelector("#provider-scroll") : providerList).getBoundingClientRect();
  const headerHeight = manageProvidersMode ? document.querySelector("#provider-scroll .labels").offsetHeight : 0;
  if (anchor.bottom <= Math.max(0, viewport.top + headerHeight) || anchor.top >= Math.min(innerHeight, viewport.bottom)) {
    closeProviderActions();
    return;
  }
  const rect = providerActionsMenu.getBoundingClientRect();
  const margin = 8;
  const left = Math.max(margin, Math.min(anchor.right - rect.width, window.innerWidth - rect.width - margin));
  const below = anchor.bottom + 6;
  const top = below + rect.height <= window.innerHeight - margin ? below : Math.max(margin, anchor.top - rect.height - 6);
  providerActionsMenu.style.left = `${Math.round(left)}px`;
  providerActionsMenu.style.top = `${Math.round(top)}px`;
}

function orderedProviderIds(ids, moving, target, below) {
  if (moving === target || !ids.includes(moving) || !ids.includes(target)) return ids;
  const next = ids.filter(id => id !== moving);
  next.splice(next.indexOf(target) + Number(below), 0, moving);
  return next;
}

function moveProvider(moving, target, below) {
  const ids = latestStatus.providers.map(p => p.provider_id);
  const next = orderedProviderIds(ids, moving, target, below);
  if (next.some((id, index) => id !== ids[index])) void saveProviderOrder(next);
}

function openProviderActions(provider, anchor, sortOnly = false) {
  const same = anchor === providerActionsAnchor;
  closeProviderActions();
  if (same || !anchor?.isConnected) return;
  closeUsageHistoryPopover();
  closeActiveSessionsPopover();
  providerActionsAnchor = anchor;
  providerActionsId = provider.provider_id;
  anchor.classList.add("on");
  anchor.setAttribute("aria-expanded", "true");
  providerActionsMenu.replaceChildren();
  const addAction = (label, icon, action, disabled = false, extraClass = "") => {
    const button = providerButton(label, icon, () => {
      closeProviderActions();
      void action();
    }, extraClass, label);
    button.disabled = disabled;
    button.setAttribute("role", "menuitem");
    providerActionsMenu.append(button);
  };
  const rows = [...providerList.children].map(row => row.dataset.providerId);
  const index = rows.indexOf(provider.provider_id);
  addAction("上移", "upmove", () => moveProvider(provider.provider_id, rows[index - 1], false), index <= 0);
  addAction("下移", "downmove", () => moveProvider(provider.provider_id, rows[index + 1], true), index >= rows.length - 1);
  if (!sortOnly) {
    providerActionsMenu.append(document.createElement("hr"));
    if (!provider.current) addAction("切换到此供应商", "route", () => selectProvider(provider), !provider.has_credentials || provider.compatible === false);
    providerActionsMenu.append(...providerRoleButtons(provider));
    if (uiConfig.features.provider_catalog) addAction("模型映射", "gear", () => openModelMappingEditor(provider));
    addAction(provider.hidden ? "恢复显示" : "隐藏供应商", provider.hidden ? "eye" : "hide", () => setProviderHidden(provider, !provider.hidden), provider.current);
    if (uiConfig.features.provider_catalog) {
      providerActionsMenu.append(document.createElement("hr"));
      addAction(
        provider.current ? "删除供应商（请先切换）" : "删除供应商", "bin",
        () => deleteProviderEditor(provider),
        provider.current,
        "danger",
      );
    }
  }
  providerActionsMenu.hidden = false;
  positionProviderActions();
}

function providerManagementRow(provider) {
  const row = document.createElement("article");
  row.className = "record gridline";
  row.dataset.providerId = provider.provider_id;
  row.setAttribute("aria-label", provider.name);
  const grip = providerButton("调整 " + provider.name + " 顺序", "grip", () => openProviderActions(provider, grip, true), "grip provider-more-button");
  grip.title = "拖动排序，或点击调整位置";
  grip.draggable = true;
  const identity = document.createElement("div");
  identity.className = "identity";
  identity.append(providerAvatar(provider));
  identity.append(Object.assign(document.createElement("strong"), {className:"ell", title:provider.name, textContent:provider.name}));
  if (provider.current || provider.hidden) {
    const tag = document.createElement("span");
    tag.className = provider.current ? "current" : "note";
    if (provider.current) tag.append(Object.assign(document.createElement("i"), {className:"dot"}));
    tag.append(provider.current ? "当前" : "已隐藏");
    identity.append(tag);
  }
  const url = providerAddress(provider);
  const address = Object.assign(document.createElement("div"), {className:"ell address", title:url, textContent:url});
  const count = document.createElement("span");
  count.className = provider.has_credentials ? "keycount" : "keycount zero";
  count.innerHTML = providerIcon("key");
  count.append(providerKeyLabel(provider));
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "switch";
  toggle.setAttribute("role", "switch");
  toggle.setAttribute("aria-label", provider.name + "作为备用节点");
  toggle.setAttribute("aria-checked", String(Boolean(provider.backup_enabled)));
  toggle.disabled = !provider.backup_enabled && (!provider.has_credentials || provider.compatible === false);
  if (toggle.disabled) toggle.title = "需要可用的凭据和兼容协议";
  toggle.addEventListener("click", () => void setProviderBackup(provider, !provider.backup_enabled));
  const backup = Object.assign(document.createElement("div"), {className:"btoggle"});
  backup.append(toggle);
  const actions = Object.assign(document.createElement("div"), {className:"rowactions"});
  if (uiConfig.features.provider_catalog) {
    actions.append(providerButton("编辑 " + provider.name, "edit", () => openProviderEditor(provider.provider_id), "editbtn", "编辑"));
  }
  const more = providerButton(provider.name + " 更多操作", "more", () => openProviderActions(provider, more), "iconbtn provider-more-button");
  for (const trigger of [grip, more]) {
    trigger.setAttribute("aria-haspopup", "menu");
    trigger.setAttribute("aria-controls", "provider-actions-menu");
    trigger.setAttribute("aria-expanded", "false");
  }
  actions.append(more);
  row.append(grip, identity, address, count, backup, actions);
  return row;
}

function renderProviderFailover() {
  const retry = latestStatus?.retry || {};
  providerFailoverToggle.disabled = failoverSaving || !latestStatus || retry.enabled === false;
  providerFailoverToggle.setAttribute("aria-checked", String(retry.failover_enabled === true));
  document.querySelector("#provider-failover-description").textContent = failoverSaving ? "正在保存…" : retry.failover_enabled
    ? (retry.enabled === false ? "需在重试设置开启自动重试" : "失败后自动切换") : "自动切换已关闭";
}

async function toggleProviderFailover() {
  if (controlRequestActive || failoverSaving || !latestStatus) return;
  const retry = latestStatus.retry || {};
  const enabled = retry.failover_enabled !== true;
  const payload = {
    enabled: retry.enabled !== false,
    failover_enabled: enabled,
    failover_attempts_per_provider: retry.failover_attempts_per_provider ?? 2,
    max_attempts: retry.max_attempts ?? 4,
    delay_seconds: retry.delay_seconds ?? 1,
    strategy: retry.strategy || "exponential",
    max_delay_seconds: retry.max_delay_seconds ?? 30,
    circuit_failure_threshold: retry.circuit_failure_threshold ?? 3,
    circuit_cooldown_seconds: retry.circuit_cooldown_seconds ?? 300,
  };
  failoverSaving = true;
  controlRequestActive = true;
  statusRequestSequence += 1;
  renderProviderFailover();
  try {
    const response = await fetch(`${controlUrl("/api/retry-policy")}?${timeRangeParams("usage")}`, {
      method: "POST", headers: { ...CONTROL_HEADER, "Content-Type": "application/json" },
      body: JSON.stringify(payload), cache: "no-store",
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const status = await response.json();
    const draft = savedRetry && JSON.stringify(retryPayloadFromForm()) !== JSON.stringify(savedRetry) ? retryPayloadFromForm() : null;
    retryFormLoaded = false;
    renderStatus(status);
    if (draft) {
      const baseline = savedRetry;
      populateRetryForm({ ...draft, failover_enabled: enabled });
      savedRetry = baseline;
      renderSettingsSummary();
    }
    showToast(enabled ? "备用节点切换已开启" : "备用节点切换已关闭", "设置已保存，新请求将使用更新后的策略。");
  } catch (error) {
    showToast("备用节点切换设置失败", error.message, "error");
  } finally {
    failoverSaving = false;
    controlRequestActive = false;
    renderProviderFailover();
  }
}

function providerAddress(provider) {
  if (!provider?.endpoint) return "—";
  return provider.endpoint_scheme ? provider.endpoint_scheme + "://" + provider.endpoint : provider.endpoint;
}

function filterProviders(providers, managing, scope, query) {
  return providers.filter(p => (managing || !p.hidden) && (scope === "all" || p.backup_enabled)
    && (p.name + " " + providerAddress(p)).toLocaleLowerCase().includes(query));
}

function providerEmptyMessage(query, scope, managing, catalogEnabled) {
  if (query) return "没有匹配的供应商";
  if (scope === "backup") return "暂无备用节点";
  if (!managing) return "暂无可见供应商，请进入管理";
  return catalogEnabled ? "暂无供应商，点击新增或从 CCS 导入" : "暂无供应商，请在 CC Switch 中配置后刷新";
}

function relativeProviderTime(timestamp) {
  if (!timestamp) return "—";
  const minutes = Math.floor((Date.now() - timestamp) / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return minutes + " 分钟前";
  if (minutes < 1440) return Math.floor(minutes / 60) + " 小时前";
  return Math.floor(minutes / 1440) + " 天前";
}

function renderProviderList() {
  if (!latestStatus || draggedProviderId) return;
  // Keep the open menu and its anchor stable while passive status polling updates
  // request counters. Apply the newest card data after the user closes the menu.
  if (providerActionsId && providerActionsAnchor?.isConnected && !flushingProviderListRender) {
    providerListRenderPending = true;
    return;
  }
  const query = searchInput.value.trim().toLocaleLowerCase();
  document.querySelector("#provider-reset-search").hidden = !searchInput.value;
  const signature = JSON.stringify([
    query,
    manageProvidersMode, providerFilter, latestStatus.provider_roles, latestRuntimeSettings?.show_provider_launch_command,
    latestRuntimeSettings?.show_status_upload, Boolean(latestRuntimeSettings),
    latestStatus.usage?.window,
    latestStatus.providers.map((provider) => [
      provider.provider_id,
      provider.api_key_count,
      provider.name,
      providerAddress(provider),
      provider.current,
      provider.backup_enabled,
      provider.has_credentials,
      provider.compatible,
      ...(manageProvidersMode ? [] : [
        provider.draining_requests,
        provider.active_requests,
        (provider.active_sessions || []).map(session => session.name),
        provider.status_upload_supported,
        provider.status_upload_reason,
        providerUsage(provider.provider_id),
        relativeProviderTime(providerUsage(provider.provider_id).last_request_at || providerUsage(provider.provider_id).last_success_at),
      ]),
      provider.hidden,
    ]),
  ]);
  if (signature === renderedListSignature) return;
  renderedListSignature = signature;
  closeProviderHealthPopover();
  const openUsageProviderId = usageHistoryProvider?.provider_id || null;
  const openActiveProviderId = activeSessionsPopover.classList.contains("show")
    ? activeSessionsProviderId
    : null;
  usageHistoryButton = null;
  activeSessionsButton = null;
  const directory = filterProviders(latestStatus.providers, manageProvidersMode, "all", "");
  for (const button of document.querySelectorAll("[data-provider-filter]")) {
    const selected = button.dataset.providerFilter === providerFilter;
    button.classList.toggle("active", selected);
    button.setAttribute("aria-pressed", String(selected));
    button.querySelector("b").textContent = button.dataset.providerFilter === "backup"
      ? directory.filter(p => p.backup_enabled).length : directory.length;
  }
  const providers = filterProviders(latestStatus.providers, manageProvidersMode, providerFilter, query);
  closeProviderActions();
  providerList.replaceChildren();
  for (const provider of providers) {
    if (manageProvidersMode) {
      providerList.append(providerManagementRow(provider));
      continue;
    }
    const row = document.createElement("article");
    row.className = "item panel" + (provider.current ? " selected" : "");
    row.dataset.providerId = provider.provider_id;
    row.setAttribute("aria-label", "供应商 " + provider.name);
    const top = document.createElement("div");
    top.className = "identity";
    top.append(providerAvatar(provider));
    const copy = document.createElement("div");
    const providerSelect = document.createElement("button");
    providerSelect.className = "name-button";
    providerSelect.type = "button";
    providerSelect.disabled = provider.current;
    providerSelect.setAttribute("aria-label", (provider.current ? "当前供应商 " : "切换到 ") + provider.name);
    providerSelect.setAttribute("aria-pressed", String(provider.current));
    providerSelect.append(Object.assign(document.createElement("strong"), {className:"ell", textContent:provider.name, title:provider.name}));
    const endpoint = document.createElement("span");
    endpoint.className = "address ell";
    endpoint.textContent = provider.endpoint.replace(/^https?:\/\//, "");
    endpoint.title = provider.endpoint;
    copy.append(providerSelect, endpoint);
    top.append(copy);
    const running = provider.active_requests > 0;
    const state = document.createElement(running ? "button" : "span");
    state.className = "badge" + (provider.current ? " live" : "");
    if (provider.current) state.innerHTML = providerIcon("check");
    if (running) {
      state.type = "button";
      state.classList.add("active-badge");
      state.append("运行中 " + provider.active_requests);
      state.setAttribute("aria-label", provider.name + "，" + provider.active_requests + " 个请求");
      state.setAttribute("aria-controls", "active-sessions-popover");
      state.setAttribute("aria-expanded", String(openActiveProviderId === provider.provider_id));
      state.addEventListener("mouseenter", () => openActiveSessionsPopover(state, provider));
      state.addEventListener("mouseleave", scheduleActiveSessionsPopoverClose);
      state.addEventListener("focus", () => openActiveSessionsPopover(state, provider));
      state.addEventListener("blur", scheduleActiveSessionsPopoverClose);
      state.addEventListener("click", () => {
        closeActiveSessionsPopover();
        openAllRequests();
      });
      if (openActiveProviderId === provider.provider_id) activeSessionsButton = state;
    } else if (!provider.has_credentials) {
      state.classList.add("missing");
      state.append("缺少认证");
    } else if (provider.current || provider.backup_enabled) {
      state.append(provider.current ? "当前" : "备用");
    }
    if (state.hasChildNodes()) top.append(state);
    const meta = Object.assign(document.createElement("div"), {className:"extras"});
    meta.append(...providerRoleButtons(provider));
    if (
      uiConfig.features.provider_launch_command
      && latestRuntimeSettings !== null
      && latestRuntimeSettings?.show_provider_launch_command !== false
    ) {
      const launchButton = document.createElement("button");
      launchButton.type = "button";
      launchButton.className = "launch-command";
      launchButton.textContent = "临时启动";
      launchButton.disabled = !provider.has_credentials;
      launchButton.title = provider.has_credentials
        ? "复制使用此供应商临时启动 Codex CLI 的命令"
        : "该供应商没有可用 Key";
      launchButton.setAttribute("aria-label", `复制 ${provider.name} 的 Codex CLI 临时启动命令`);
      launchButton.addEventListener("click", (event) => {
        event.stopPropagation();
        if (provider.has_credentials) void copyProviderCommand(provider, launchButton);
      });
      meta.append(launchButton);
    }
    if (
      uiConfig.features.status_upload === true
      && latestRuntimeSettings?.show_status_upload !== false
    ) {
      const uploadButton = document.createElement("button");
      uploadButton.type = "button";
      uploadButton.className = "status-upload-button";
      uploadButton.textContent = "上传检测";
      const uploadSupported = provider.status_upload_supported !== false && provider.has_credentials;
      uploadButton.disabled = !uploadSupported;
      uploadButton.title = uploadSupported
        ? "上传此供应商到服务器检测配置"
        : (provider.status_upload_reason || "该供应商没有可上传的标准凭据");
      uploadButton.setAttribute("aria-label", `上传 ${provider.name} 到状态服务`);
      uploadButton.addEventListener("click", (event) => {
        event.stopPropagation();
        if (uploadSupported) void openStatusUpload(provider);
      });
      meta.append(uploadButton);
    }
    const usage = providerUsage(provider.provider_id);
    const stats = Object.assign(document.createElement("div"), {className:"nums"});
    const tokenCell = document.createElement("button");
    tokenCell.className = "provider-token-cell";
    tokenCell.type = "button";
    tokenCell.disabled = uiConfig.features.usage_history === false || !Number(usage.request_count);
    tokenCell.setAttribute("aria-label", "查看 " + provider.name + " 的请求记录");
    tokenCell.setAttribute("aria-controls", "usage-history-popover");
    tokenCell.setAttribute("aria-expanded", String(openUsageProviderId === provider.provider_id));
    tokenCell.addEventListener("click", () => openUsageHistoryPopover(tokenCell, provider));
    if (openUsageProviderId === provider.provider_id) {
      usageHistoryButton = tokenCell;
      usageHistoryProvider = provider;
    }
    const last = usage.last_request_at || usage.last_success_at;
    const requestCount = uiConfig.features.usage_history === false ? "—" : Number(usage.request_count || 0).toLocaleString("zh-CN");
    for (const [cell, label, value, title] of [
      [tokenCell, "Token 用量", formatTokenCount(usage.total_tokens)],
      [document.createElement("div"), "请求次数", requestCount, usageWindowLabel(appliedTimeWindows.usage) + "已记录请求次数，活动请求单独显示"],
      [document.createElement("div"), "最近调用", relativeProviderTime(last), last ? new Date(last).toLocaleString("zh-CN") : "暂无请求"],
    ]) {
      cell.append(Object.assign(document.createElement("span"), {textContent:label}),
        Object.assign(document.createElement("b"), {textContent:value, title:title || value}));
      stats.append(cell);
    }
    const tokenNotes = [];
    if (!manageProvidersMode && Number(usage.request_count || 0) > 0) {
      tokenNotes.push("点击查看请求记录");
    }
    if (usage.estimated_requests > 0) tokenNotes.push(`含 ${usage.estimated_requests} 个估算请求`);
    tokenCell.title = tokenNotes.join(" · ");

    row.append(top, stats);
    if (provider.draining_requests) row.title = provider.draining_requests + " 个旧请求";
    if (meta.children.length) {
      const more = providerButton(provider.name + " 快捷操作", "more", () => {
        const same = providerActionsAnchor === more;
        closeProviderActions();
        if (same || !more.isConnected) return;
        providerActionsAnchor = more;
        providerActionsId = provider.provider_id;
        more.setAttribute("aria-expanded", "true");
        providerActionsMenu.replaceChildren(meta);
        providerActionsMenu.hidden = false;
        positionProviderActions();
      }, "iconbtn provider-more-button");
      more.setAttribute("aria-haspopup", "menu");
      more.setAttribute("aria-expanded", "false");
      for (const button of meta.children) {
        button.setAttribute("role", "menuitem");
        button.addEventListener("click", () => closeProviderActions());
      }
      top.append(more);
    }
    const select = () => {
      if (provider.current) return;
      if (!provider.has_credentials || provider.compatible === false) {
        showToast("无法切换供应商", "请检查供应商认证信息和请求协议。", "error");
        return;
      }
      void selectProvider(provider);
    };
    providerSelect.addEventListener("click", select);
    row.addEventListener("click", event => {
      if (!event.target.closest("button")) select();
    });
    providerList.append(row);
  }
  if (activeSessionsPopover.classList.contains("show")) {
    const activeProvider = latestStatus.providers.find(
      (provider) => provider.provider_id === activeSessionsProviderId,
    );
    if (!activeSessionsButton || !activeProvider) {
      closeActiveSessionsPopover();
    } else {
      renderActiveSessionsPopover(activeProvider);
      activeSessionsButton.setAttribute("aria-expanded", "true");
      positionActiveSessionsPopover();
    }
  }
  if (usageHistoryPopover.classList.contains("show")) {
    if (!usageHistoryButton) {
      closeUsageHistoryPopover();
    } else {
      usageHistoryButton.setAttribute("aria-expanded", "true");
      positionUsageHistoryPopover();
      const latestRequest = Number(
        providerUsage(usageHistoryProvider.provider_id).last_request_at
          || providerUsage(usageHistoryProvider.provider_id).last_success_at
          || 0,
      );
      const loadedLatest = Number(usageHistoryItems[0]?.recorded_at || 0);
      if (!usageHistoryLoading && latestRequest > loadedLatest) {
        void readUsageHistory({ reset: true });
      }
    }
  }
  emptyState.hidden = providers.length > 0;
  if (!providers.length) {
    text("#provider-empty-message", providerEmptyMessage(query, providerFilter, manageProvidersMode, uiConfig.features.provider_catalog));
    document.querySelector("#provider-show-all").hidden = !query && providerFilter === "all";
  }
  text("#provider-count", query ? "找到 " + providers.length + " 个供应商" :
    managingHint(directory, latestStatus.providers.length));
}

function managingHint(directory, total) {
  if (manageProvidersMode) return "共 " + total + " 个供应商，已隐藏 " + directory.filter(p => p.hidden).length + " 个";
  return "点击卡片切换供应商，点击 Token 用量查看记录";
}

function renderStatus(status) {
  footerMessage.classList.remove("warning");
  registerProviderColors(status.providers);
  const previousHealthStatusUrl = healthStatusUrl();
  latestStatus = status;
  const configuredHealthStatusUrl = healthStatusUrl();
  if (configuredHealthStatusUrl !== previousHealthStatusUrl) {
    healthRequestSequence += 1;
    healthRequestActive = false;
    latestHealthStatus = null;
    healthStatusError = null;
    renderedListSignature = null;
    if (configuredHealthStatusUrl && !document.querySelector("#monitor-view")?.hidden) readHealthStatus({ quiet: true });
  }
  renderUsageSummary();
  renderProviderFailover();
  const current = currentProvider(status);
  document.querySelector("#current-name").textContent = current?.name || "尚未选择";
  document.querySelector("#current-endpoint").textContent = providerAddress(current);
  document.querySelector("#active-requests").textContent = String(status.active_requests);
  const requestTabCount = document.querySelector("#request-tab-count");
  requestTabCount.hidden = Number(status.active_requests || 0) === 0;
  requestTabCount.textContent = String(status.active_requests || 0);
  populateRequestProviders();
  if (!sessionRoutePopover.hidden && !routeSaving && !draftRoute &&
      !sessionRoutePopover.querySelector('[aria-expanded="true"]')) {
    if (routeSettingsTab === "source") renderSourceRouteProviders();
    else renderSessionRouteProviders();
  }
  document.querySelector("#using-provider").hidden = !current;
  text("#auth-label", current?.api_key_count == null || (!current.api_key_count && current.has_credentials) ? "认证信息" : "API Key");
  text("#auth-state", current ? providerKeyLabel(current) : "—");
  document.querySelector("#current-name").title = current?.name || "";
  document.querySelector("#current-endpoint").title = providerAddress(current);
  document.querySelector("#wire-api").textContent = current?.wire_api
    ? (current.wire_api === "responses" ? "Responses · SSE" : current.wire_api === "anthropic_messages" ? "Messages · SSE" : escapeText(current.wire_api))
    : uiConfig.protocol_label;
  const last = status.last_status_code;
  text("#last-request", last == null ? "暂无请求" : "HTTP " + last);
  document.querySelector("#last-request").classList.toggle("good", last >= 200 && last < 400);
  const retry = status.retry || {};
  renderReserveList(current, retry);
  renderProviderRoles(status, current);
  const recoveryHistory = retry.history && typeof retry.history === "object"
    ? retry.history
    : null;
  const recoveryHistoryItems = Array.isArray(recoveryHistory?.items)
    ? recoveryHistory.items
    : Array.isArray(retry.recent_errors) ? retry.recent_errors : [];
  const recoveryHistoryCount = Number.isFinite(Number(recoveryHistory?.total_count))
    ? Number(recoveryHistory.total_count)
    : recoveryHistoryItems.length;
  const activeRecoveries = retry.active || [];
  const activeRecovery = activeRecoveries[0];
  const openCircuit = retry.circuit_open?.find(item => item.provider_id === current?.provider_id);
  const recoveryTitle = document.querySelector("#recovery-title");
  const recoveryDetail = document.querySelector("#recovery-detail");
  recovery.classList.toggle("active", Boolean(activeRecovery));
  recovery.classList.toggle("blocked", Boolean(openCircuit));
  if (activeRecovery) {
    recoveryTitle.textContent = activeRecoveries.length > 1
      ? `${activeRecoveries.length} 个请求正在自动恢复`
      : `正在自动恢复 · 第 ${activeRecovery.attempt}/${attemptLabel(activeRecovery.max_attempts)} 次`;
    recoveryDetail.textContent = formatRecoverySummary(activeRecovery, { waiting: true });
  } else if (openCircuit) {
    recoveryTitle.textContent = "当前供应商处于冷却期";
    recoveryDetail.textContent = "备用池冷却还剩约 " + Math.ceil(openCircuit.retry_after_seconds) + " 秒。";
  } else if (recoveryHistoryCount > 0) {
    recoveryTitle.textContent = `自动恢复已就绪 · 近 24 小时 ${recoveryHistoryCount} ${recoveryHistory?.grouped ? "个请求" : "条"}`;
    const latestError = recoveryHistoryItems[0];
    recoveryDetail.textContent = latestError
      ? `最近一次 · ${formatRecoverySummary(latestError)}`
      : "只在内容输出前重试，不会重放已经开始的响应。";
  } else {
    recoveryTitle.textContent = "自动恢复已就绪";
    recoveryDetail.textContent = "临时故障会在输出开始前自动重试。";
  }
  renderRecoveryErrors(retry);
  recovery.hidden = !activeRecovery && !openCircuit && !recoveryHistoryCount && retry.enabled !== false;
  if (retry.enabled === false && !activeRecovery && !openCircuit) {
    recoveryTitle.textContent = "自动恢复已关闭";
    recoveryDetail.textContent = "可在重试设置中开启。";
  }
  document.querySelector("#retry-state").textContent = activeRecovery
    ? `${activeRecoveries.length} 个重试中`
    : retry.enabled === false ? "已关闭" : "已启用";
  if (!retryFormLoaded) populateRetryForm(retry);
  else if (!document.querySelector("#settings-view").hidden) renderRetryPreview(retryPayloadFromForm());

  const drainingProviders = status.providers.filter(
    (provider) => Number(provider.draining_requests || 0) > 0,
  );
  const draining = document.querySelector("#draining");
  const drainingTitle = draining.querySelector("strong");
  const drainingDetail = draining.querySelector("span");
  draining.hidden = drainingProviders.length === 0;
  if (drainingProviders.length > 0) {
    drainingTitle.textContent = "旧请求仍在完成";
    drainingDetail.textContent = drainingProviders
      .map((provider) => `${provider.name}：${provider.draining_requests} 个`)
      .join("，");
  } else {
    drainingTitle.textContent = "没有旧请求正在处理";
    drainingDetail.textContent = "切换不会中断已经开始的流式响应。";
  }
  renderProviderList();
}

async function readStatus({ quiet = false, force = false } = {}) {
  if (controlRequestActive || statusRequestActive || (!force && document.hidden)) return;
  statusRequestActive = true;
  const requestSequence = ++statusRequestSequence;
  try {
    const params = timeRangeParams("usage");
    const response = await fetchControl(
      `${controlUrl("/api/status")}?${params}`,
      { cache: "no-store" },
    );
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const status = await response.json();
    if (requestSequence === statusRequestSequence) {
      renderStatus(status);
      if (!document.querySelector("#requests-view").hidden) {
        void readRequests({ refresh: true, quiet: true });
        if (!sessionRoutePopover.hidden && !draftRoute && !routeSaving &&
            !sessionRoutePopover.querySelector('[aria-expanded="true"]')) {
          if (routeSettingsTab === "source") void readSourceRoutes({ quiet: true });
          else void readSessionRoutes({ quiet: true });
        }
      }
    }
  } catch (error) {
    footerMessage.classList.add("warning");
    footerMessage.textContent = "无法连接本地中转，服务可能已经退出";
    if (!quiet) showToast("连接失败", "无法读取本地中转状态。", "error");
  } finally {
    statusRequestActive = false;
  }
}

async function readHealthStatus({ quiet = false } = {}) {
  const configuredUrl = healthStatusUrl();
  if (!configuredUrl) {
    latestHealthStatus = null;
    healthStatusError = null;
    return;
  }
  if (healthRequestActive) return;
  healthRequestActive = true;
  const requestSequence = ++healthRequestSequence;
  try {
    const requestUrl = statusUrlForWindow(configuredUrl);
    if (!requestUrl) throw new Error("检测地址无效");
    const response = await fetchControl(requestUrl, {
      cache: "no-store",
      mode: "cors",
    });
    if (!response.ok) throw new Error("HTTP " + response.status);
    const payload = await response.json();
    if (!payload || !Array.isArray(payload.providers)) {
      throw new Error("检测数据格式无效");
    }
    if (requestSequence !== healthRequestSequence) return;
    latestHealthStatus = payload;
    healthStatusError = null;
    if (!document.querySelector("#monitor-view")?.hidden) {
      monitorProviders = alignMonitorProviders(monitorProviders, payload.providers);
      renderMonitorManagement(latestHealthStatus);
    }
  } catch (error) {
    if (requestSequence !== healthRequestSequence) return;
    healthStatusError = error?.message || "无法读取服务器检测数据";
    if (!quiet) {
      showToast(
        "检测数据刷新失败",
        latestHealthStatus
          ? "继续显示上次成功获取的检测结果。"
          : "暂时无法连接服务器检测接口。",
        "error",
      );
    }
  } finally {
    if (requestSequence === healthRequestSequence) {
      healthRequestActive = false;
      renderedListSignature = null;
      renderProviderList();
    }
  }
}

async function setProviderHidden(provider, hidden) {
  if (controlRequestActive) return;
  statusRequestSequence++;
  controlRequestActive = true;
  try {
    const params = timeRangeParams("usage");
    const response = await fetch(
      `${controlUrl(`/api/providers/${encodeURIComponent(provider.provider_id)}/visibility`)}?${params}`,
      {
        method: "POST",
        headers: { ...CONTROL_HEADER, "Content-Type": "application/json" },
        body: JSON.stringify({ hidden }),
        cache: "no-store",
      },
    );
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      throw new Error(detail.detail || `HTTP ${response.status}`);
    }
    renderedListSignature = null;
    renderStatus(await response.json());
    showToast(hidden ? "供应商已隐藏" : "供应商已恢复", provider.name);
  } catch (error) {
    showToast("更新显示状态失败", error.message || "本地中转没有接受这次修改。", "error");
  } finally {
    controlRequestActive = false;
  }
}

async function setProviderRole(role, provider) {
  if (controlRequestActive) return;
  statusRequestSequence++;
  controlRequestActive = true;
  try {
    const response = await fetch(controlUrl("/api/providers/roles") + "?" + timeRangeParams("usage"), {
      method:"POST",
      headers:{...CONTROL_HEADER, "Content-Type":"application/json"},
      body:JSON.stringify({role, provider_id:provider?.provider_id ?? null}),
      cache:"no-store",
    });
    if (!response.ok) throw new Error(await responseDetail(response, "供应商角色设置失败"));
    renderStatus(await response.json());
    showToast(providerRoleNames[role] + "已更新", provider?.name || "跟随主供应商");
  } catch (error) {
    showToast("供应商角色设置失败", error.message || "本地中转没有接受这项设置。", "error");
  } finally {
    controlRequestActive = false;
  }
}

function setProviderRoleError(message = "") {
  providerRoleError.textContent = message;
  providerRoleError.hidden = !message;
}

function updateProviderRoleEfforts(value = providerRoleEffort.value) {
  const options = latestStatus?.role_model_options;
  const model = options?.models.find(item => item.model === providerRoleModel.value);
  const efforts = model?.reasoning_efforts || options?.reasoning_efforts || [];
  providerRoleEffort.replaceChildren(new Option("不指定（跟随客户端）", ""),
    ...efforts.map(effort => new Option(requestReasoningEffortLabel(effort), effort)));
  const invalid = Boolean(value && !efforts.includes(value));
  if (invalid) {
    const option = new Option(requestReasoningEffortLabel(value), value);
    option.disabled = true;
    providerRoleEffort.add(option);
  }
  providerRoleEffort.value = value;
  providerRoleEffort.setCustomValidity(invalid ? "当前模型不支持这一推理强度，请重新选择或不指定" : "");
  setProviderRoleError(invalid ? "当前模型不支持 " + value + "，请重新选择推理强度或不指定。" : "");
  for (const select of [providerRoleProvider, providerRoleModel, providerRoleEffort]) {
    select.dispatchEvent(new Event("studio:sync"));
  }
}

let providerRoleInitialValues;

function providerRoleValues() {
  return {
    provider_id: providerRoleProvider.value || null,
    model: providerRoleModel.value || null,
    reasoning_effort: providerRoleEffort.value || null,
  };
}

function openProviderRoleEditor(role) {
  if (!providerRoleNames[role] || !latestStatus?.role_model_options || uiConfig.service_id === "claude") return;
  const settings = latestStatus.role_model_settings?.[role] || {};
  const providerId = latestStatus.provider_roles[role] || "";
  providerRoleEditor.dataset.role = role;
  document.querySelector("#provider-role-title").textContent = (role === "subagent" ? "子代理" : "上下文压缩") + "设置";
  document.querySelector("#provider-role-provider-help").textContent = role === "subagent"
    ? "不指定时，跟随主供应商，保留原会话编号。"
    : "不指定时，沿用普通请求的供应商路由。";
  const notes = [
    "模型和推理强度可分别跟随客户端。",
    "指定模型时，优先使用这里的设置。",
  ];
  if (role === "subagent") {
    notes.push(
      "指定供应商后，子代理向该供应商发送请求时，用自身的 thread-id 作为会话编号。",
      "本地请求记录、父子归属和返回结果不变。",
    );
  }
  document.querySelector("#provider-role-help").replaceChildren(...notes.map(text => {
    const item = document.createElement("li");
    item.textContent = text;
    return item;
  }));
  providerRoleProvider.replaceChildren(new Option("不指定（沿用普通路由）", ""));
  for (const provider of latestStatus.providers) {
    const unavailable = !provider.has_credentials || provider.compatible === false;
    const option = new Option(provider.name + (unavailable ? "（不可用）" : ""), provider.provider_id);
    option.disabled = unavailable && provider.provider_id !== providerId;
    providerRoleProvider.add(option);
  }
  if (providerId && !latestStatus.providers.some(provider => provider.provider_id === providerId)) {
    providerRoleProvider.add(new Option("原供应商不可用", providerId));
  }
  providerRoleProvider.value = providerId;
  providerRoleModel.replaceChildren(new Option("不指定（跟随客户端）", ""),
    ...latestStatus.role_model_options.models.map(item => new Option(item.model, item.model)));
  providerRoleModel.value = settings.model || "";
  updateProviderRoleEfforts(settings.reasoning_effort || "");
  providerRoleInitialValues = providerRoleValues();
  providerRoleSave.disabled = false;
  providerRoleEditor.showModal();
}

function closeProviderRoleEditor() {
  if (!providerRoleSave.disabled) providerRoleEditor.close();
}

async function saveProviderRoleEditor(event) {
  event.preventDefault();
  if (controlRequestActive || !providerRoleForm.reportValidity()) return;
  const role = providerRoleEditor.dataset.role;
  // Polling can change latestStatus while this dialog is open.
  const changes = {};
  for (const [key, value] of Object.entries(providerRoleValues())) {
    if (value !== providerRoleInitialValues[key]) changes[key] = value;
  }
  if (!Object.keys(changes).length) return closeProviderRoleEditor();
  statusRequestSequence++;
  controlRequestActive = true;
  providerRoleSave.disabled = true;
  providerRoleForm.inert = true;
  setProviderRoleError();
  try {
    const response = await fetchControl(controlUrl("/api/providers/roles") + "?" + timeRangeParams("usage"), {
      method: "POST", headers: {...CONTROL_HEADER, "Content-Type": "application/json"},
      body: JSON.stringify({role, ...changes}), cache: "no-store",
    });
    if (!response.ok) throw new Error(await responseDetail(response, "角色设置保存失败"));
    renderStatus(await response.json());
    providerRoleEditor.close();
    showToast("角色设置已保存", "新请求将使用所选模型和推理强度。");
  } catch (error) {
    setProviderRoleError(error.message || "角色设置保存失败");
  } finally {
    providerRoleSave.disabled = false;
    providerRoleForm.inert = false;
    controlRequestActive = false;
  }
}

document.querySelectorAll("[data-configure-role]").forEach(button => {
  button.addEventListener("click", () => openProviderRoleEditor(button.dataset.configureRole));
});
providerRoleModel?.addEventListener("change", () => updateProviderRoleEfforts());
providerRoleEffort?.addEventListener("change", () => updateProviderRoleEfforts());
providerRoleForm?.addEventListener("submit", saveProviderRoleEditor);
document.querySelector("#provider-role-close")?.addEventListener("click", closeProviderRoleEditor);
document.querySelector("#provider-role-cancel")?.addEventListener("click", closeProviderRoleEditor);
providerRoleEditor?.addEventListener("cancel", event => { if (providerRoleSave.disabled) event.preventDefault(); });
document.querySelector("#provider-role-reset")?.addEventListener("click", () => {
  if (providerRoleSave.disabled) return;
  // Explicit reset writes all three fields, including previously unset ones.
  providerRoleInitialValues = {};
  providerRoleProvider.value = providerRoleModel.value = "";
  updateProviderRoleEfforts("");
});

async function persistProviderBackup(provider, enabled) {
  const providerIds = latestStatus.providers
    .filter(item => item.provider_id === provider.provider_id ? enabled : item.backup_enabled)
    .map(item => item.provider_id);
  const response = await fetch(controlUrl("/api/providers/backups") + "?" + timeRangeParams("usage"), {
    method:"POST",
    headers:{...CONTROL_HEADER, "Content-Type":"application/json"},
    body:JSON.stringify({provider_ids:providerIds}),
    cache:"no-store",
  });
  if (!response.ok) throw new Error(await responseDetail(response, "备用节点设置失败"));
  renderStatus(await response.json());
}

async function setProviderBackup(provider, enabled) {
  if (controlRequestActive) return;
  statusRequestSequence++;
  controlRequestActive = true;
  try {
    await persistProviderBackup(provider, enabled);
    showToast(enabled ? "已设为备用节点" : "已移出备用节点", provider.name);
  } catch (error) {
    showToast("备用节点设置失败", error.message || "本地中转没有接受这项设置。", "error");
  } finally {
    controlRequestActive = false;
  }
}

async function saveProviderOrder(providerIds) {
  if (controlRequestActive || !Array.isArray(providerIds) || providerIds.length !== latestStatus?.providers?.length) return;
  statusRequestSequence++;
  controlRequestActive = true;
  try {
    const params = timeRangeParams("usage");
    const response = await fetch(
      `${controlUrl("/api/providers/order")}?${params}`,
      {
        method: "POST",
        headers: { ...CONTROL_HEADER, "Content-Type": "application/json" },
        body: JSON.stringify({ provider_ids: providerIds }),
        cache: "no-store",
      },
    );
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    renderedListSignature = null;
    renderStatus(await response.json());
    showToast("供应商顺序已保存", "后续启动仍会使用当前顺序。");
  } catch (error) {
    renderedListSignature = null;
    renderProviderList();
    showToast("保存排序失败", "已恢复服务器中的供应商顺序。", "error");
  } finally {
    controlRequestActive = false;
  }
}

function newProviderKey(value = "") {
  return {id: "draft-" + ++nextKeyId, draft: true, value};
}

function providerKeyDraft(original, keys) {
  const keep = keys.filter(key => !key.draft).map(key => key.id);
  const add = [];
  const order = [];
  let retained = 0;
  for (const key of keys) {
    if (!key.draft) order.push(retained++);
    else if (key.value.trim()) {
      order.push(keep.length + add.length);
      add.push(key.value.trim());
    }
  }
  return {original, keep, add, order};
}

function closeProviderKeyMenu(restoreFocus = false) {
  if (!keyMenuAnchor) return;
  const trigger = keyMenuAnchor;
  keyMenuAnchor = null;
  trigger.setAttribute("aria-expanded", "false");
  providerKeyMenu.hidden = true;
  providerKeyMenu.replaceChildren();
  if (restoreFocus) trigger.focus({preventScroll:true});
}

function handleProviderKeyMenuKeydown(event) {
  const trigger = event.target.closest("[data-provider-key-menu-trigger]");
  if (trigger && event.key === "ArrowDown") {
    event.preventDefault();
    if (keyMenuAnchor !== trigger) trigger.click();
    providerKeyMenu.querySelector("button:enabled")?.focus();
    return;
  }
  if (!keyMenuAnchor) return;
  if (event.key === "Escape") {
    event.preventDefault();
    closeProviderKeyMenu(true);
    return;
  }
  if (event.key === "Tab") return closeProviderKeyMenu(true);
  if (!providerKeyMenu.contains(event.target)) return;
  const items = [...providerKeyMenu.querySelectorAll("button:enabled")];
  const index = items.indexOf(event.target);
  const next = {ArrowDown:index + 1, ArrowUp:index - 1, Home:0, End:items.length - 1}[event.key];
  if (next === undefined) return;
  event.preventDefault();
  items[(next + items.length) % items.length]?.focus();
}

function openProviderKeyMenu(trigger, index) {
  const same = keyMenuAnchor === trigger;
  closeProviderKeyMenu();
  if (same) return;
  keyMenuAnchor = trigger;
  trigger.setAttribute("aria-expanded", "true");
  function change(target) {
    const [key] = providerEditorKeys.splice(index, 1);
    if (target !== null) providerEditorKeys.splice(target, 0, key);
    resetKeyVisibility();
    renderProviderEditorKeys(target ?? Math.max(0, index - 1));
  }
  function addMenuAction(label, icon, handler, disabled = false, danger = false) {
    const button = providerButton(label, icon, () => {
      closeProviderKeyMenu();
      handler();
    }, danger ? "danger" : "", label);
    button.disabled = disabled;
    button.setAttribute("role", "menuitem");
    providerKeyMenu.append(button);
  }
  const singleKey = providerEditorKeys.length === 1;
  addMenuAction("设为首选", "lift", () => change(0), index === 0);
  addMenuAction("上移", "upmove", () => change(index - 1), index === 0);
  addMenuAction("下移", "downmove", () => change(index + 1), index === providerEditorKeys.length - 1);
  providerKeyMenu.append(document.createElement("hr"));
  addMenuAction("移除这条 Key", "bin", () => change(null), singleKey, true);
  addMenuAction("清空全部 Key", "bin", async () => {
    if (!await confirmProviderChange("清空全部 Key？", "修改会在保存后生效，取消编辑可撤销。", "清空")) return;
    providerEditorKeys = [];
    resetKeyVisibility();
    renderProviderEditorKeys(0);
  }, !providerEditorKeys.some(k => !k.draft || k.value.trim()), true);
  providerKeyMenu.hidden = false;
  const rect = trigger.getBoundingClientRect();
  const {width, height} = providerKeyMenu.getBoundingClientRect();
  const limit = providerEditor.querySelector(".actions").getBoundingClientRect().top;
  const above = rect.top - height - 9;
  const below = rect.bottom + 9;
  const top = below + height > limit && above >= 8 ? above : below;
  providerKeyMenu.style.left = Math.max(8, Math.min(innerWidth - width - 8, rect.right - width)) + "px";
  providerKeyMenu.style.top = Math.max(8, Math.min(innerHeight - height - 8, top)) + "px";
}

function resetKeyVisibility() {
  revealGeneration++;
  providerEditorRevealedKeyId = providerEditorRevealedKeyValue = "";
}

function updateKeyCount() {
  const count = providerEditorKeys.filter(k => !k.draft || k.value.trim()).length;
  providerEditorKeyCount.textContent = providerEditorKeys.length > 1 ? "· " + count + " 个已填写" : "";
}

function renderProviderEditorKeys(focusIndex = -1) {
  closeProviderKeyMenu();
  providerEditorKeyList.replaceChildren();
  if (!providerEditorKeys.length) providerEditorKeys.push(newProviderKey());
  const keybox = providerEditorKeyList.closest(".keybox");
  if (keybox.classList.contains("bad")) clearProviderFieldError(keybox);
  const multi = providerEditorKeys.length > 1;
  updateKeyCount();
  text("#provider-key-help", multi ? "第一条为首选，失败后按顺序尝试下一条。" : "支持一次粘贴多条，每行一条。");
  for (const [index, key] of providerEditorKeys.entries()) {
    const row = document.createElement("div");
    row.className = "keyline";
    row.innerHTML = providerIcon("key");
    const revealed = providerEditorRevealedKeyId === key.id;
    const input = document.createElement("input");
    input.type = revealed ? "text" : "password";
    input.id = "provider-key-" + index;
    input.setAttribute("aria-label", "API Key " + (index + 1));
    input.placeholder = "粘贴 API Key";
    input.autocomplete = "off";
    input.spellcheck = false;
    input.readOnly = !key.draft;
    input.value = key.draft ? key.value : revealed ? providerEditorRevealedKeyValue : "•".repeat(24);
    if (key.draft) {
      input.addEventListener("input", () => {
        key.value = input.value;
        updateKeyCount();
      });
      input.addEventListener("paste", event => {
        const value = event.clipboardData.getData("text");
        if (!/[\r\n]/.test(value)) return;
        event.preventDefault();
        const values = value.split(/[\r\n]+/).map(v => v.trim()).filter(Boolean);
        if (!values.length) return;
        providerEditorKeys.splice(index, 1, ...values.map(newProviderKey));
        resetKeyVisibility();
        renderProviderEditorKeys(index + values.length - 1);
      });
    }
    const actions = document.createElement("div");
    actions.className = "provider-key-actions";
    if (!index && multi) actions.append(Object.assign(document.createElement("span"), {className:"tag", textContent:"首选"}));
    actions.append(providerButton((revealed ? "隐藏" : "查看") + "第 " + (index + 1) + " 条 Key",
      revealed ? "hide" : "eye", () => revealProviderEditorKey(key)));
    if (multi || providerEditorId.value) {
      const more = providerButton("第 " + (index + 1) + " 条 Key 操作", "more", () => openProviderKeyMenu(more, index));
      more.dataset.providerKeyMenuTrigger = "";
      more.setAttribute("aria-expanded", "false");
      more.setAttribute("aria-haspopup", "menu");
      more.setAttribute("aria-controls", "provider-key-menu");
      actions.append(more);
    }
    row.append(input, actions);
    providerEditorKeyList.append(row);
  }
  if (focusIndex >= 0) document.querySelector("#provider-key-" + focusIndex)?.focus();
}

async function providerEditorKeyRequest(path, options = {}) {
  const response = await fetch(controlUrl(path), {
    ...options,
    headers: { ...CONTROL_HEADER, ...(options.headers || {}) },
    cache: "no-store",
  });
  if (!response.ok) throw new Error(await responseDetail(response, "API Key 操作失败"));
  return response.json();
}

async function revealProviderEditorKey(key) {
  const sequence = ++revealGeneration;
  if (providerEditorRevealedKeyId === key.id) {
    providerEditorRevealedKeyId = "";
    providerEditorRevealedKeyValue = "";
    renderProviderEditorKeys();
    return;
  }
  if (key.draft) {
    providerEditorRevealedKeyId = key.id;
    providerEditorRevealedKeyValue = "";
    renderProviderEditorKeys();
    return;
  }
  try {
    const payload = await providerEditorKeyRequest(`/api/providers/${encodeURIComponent(providerEditorId.value)}/keys/${encodeURIComponent(key.id)}/reveal`, { method: "POST" });
    if (sequence !== revealGeneration) return;
    providerEditorRevealedKeyId = key.id;
    providerEditorRevealedKeyValue = payload.value || "";
    renderProviderEditorKeys();
  } catch (error) {
    if (sequence === revealGeneration) setProviderEditorError(error?.message || "无法查看 API Key");
  }
}

function setProviderEditorError(message = "") {
  providerEditorError.textContent = message;
  providerEditorError.hidden = !message;
  if (message) providerEditorError.scrollIntoView({block:"nearest"});
}

function parseProviderEditorObject(value, fieldName) {
  let parsed;
  try {
    parsed = JSON.parse(value || "{}");
  } catch (error) {
    throw new Error(`${fieldName} 必须是有效的 JSON 对象`);
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error(`${fieldName} 必须是 JSON 对象`);
  }
  return parsed;
}

function providerEditorSnapshot() {
  return JSON.stringify({
    providerId: providerEditorId.value,
    name: providerEditorName.value,
    baseUrl: providerEditorBaseUrl.value,
    transport: providerEditorTransport.value,
    model: providerEditorModel.value,
    headers: providerEditorHeaders.value,
    query: providerEditorQuery.value,
    backup: providerEditorBackup.getAttribute("aria-checked"),
    keys: providerKeyDraft(originalKeyIds, providerEditorKeys),
  });
}

function confirmProviderChange(title, message, label) {
  const dialog = document.querySelector("#provider-confirm");
  if (dialog.open) return Promise.resolve(false);
  text("#provider-confirm-title", title);
  text("#provider-confirm-note", message);
  text("#provider-confirm .danger", label);
  dialog.returnValue = "";
  return new Promise(resolve => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "confirm"), {once:true});
    dialog.showModal();
  });
}

async function closeProviderEditor(force = false) {
  if (!force && providerEditorSaving) return false;
  if (!force && providerEditor.open && providerEditorInitialSnapshot
      && providerEditorSnapshot() !== providerEditorInitialSnapshot
      && !await confirmProviderChange("放弃本次修改？", "未保存的名称、地址和密钥改动将丢失。", "放弃修改")) return false;
  editorGeneration++;
  closeProviderKeyMenu();
  resetKeyVisibility();
  providerEditorKeys = [];
  originalKeyIds = [];
  providerEditorHeaders.value = providerEditorQuery.value = "";
  providerEditorKeyList.replaceChildren();
  providerEditorInitialSnapshot = "";
  setProviderEditorError();
  if (providerEditor.open && typeof providerEditor.close === "function") {
    providerEditor.close();
  } else {
    providerEditor.removeAttribute("open");
  }
  return true;
}

async function openProviderEditor(providerId = "") {
  if (uiConfig.features.provider_catalog !== true || providerEditorSaving) return;
  const sequence = ++editorGeneration;
  revealGeneration++;
  providerEditorId.value = providerId;
  providerEditorTitle.textContent = providerId ? "编辑供应商" : "新增供应商";
  providerEditorSave.textContent = providerId ? "保存修改" : "保存";
  const current = latestStatus?.providers.find(p => p.provider_id === providerId);
  document.querySelector("#provider-mark").replaceChildren(providerAvatar(current));
  providerEditorBackup.setAttribute("aria-checked", String(Boolean(current?.backup_enabled)));
  for (const field of providerEditor.querySelectorAll(".bad")) clearProviderFieldError(field);
  providerEditorName.value = "";
  providerEditorBaseUrl.value = "";
  providerEditorWireApi.value = "responses";
  providerEditorTransport.value = "httpx";
  providerEditorModel.value = "";
  providerEditorKeys = [];
  originalKeyIds = [];
  resetKeyVisibility();
  providerEditor.querySelector("details").open = false;
  renderProviderEditorKeys();
  providerEditorHeaders.value = "{}";
  providerEditorQuery.value = "{}";
  setProviderEditorError();
  providerEditorSave.disabled = true;
  if (providerId) {
    try {
      const response = await fetch(
        controlUrl(`/api/providers/${encodeURIComponent(providerId)}`),
        { cache: "no-store" },
      );
      if (!response.ok) throw new Error(await responseDetail(response, "无法读取供应商"));
      const provider = await response.json();
      if (sequence !== editorGeneration) return;
      providerEditorName.value = provider.name || "";
      providerEditorBaseUrl.value = provider.base_url || "";
      providerEditorWireApi.value = provider.wire_api || "responses";
      providerEditorTransport.value = provider.transport || "httpx";
      providerEditorModel.value = provider.model || "";
      providerEditorHeaders.value = JSON.stringify(provider.headers || {}, null, 2);
      providerEditorQuery.value = JSON.stringify(provider.query_params || {}, null, 2);
      providerEditorKeys = provider.api_keys || [];
      originalKeyIds = providerEditorKeys.map(key => key.id);
      renderProviderEditorKeys();
    } catch (error) {
      if (sequence !== editorGeneration) return;
      showToast("无法打开供应商", error?.message || "无法读取本地供应商配置", "error");
      return;
    }
  }
  providerEditorInitialSnapshot = providerEditorSnapshot();
  providerEditorSave.disabled = false;
  if (typeof providerEditor.showModal === "function") {
    providerEditor.showModal();
  } else {
    providerEditor.setAttribute("open", "");
  }
  providerEditor.querySelector(".formbody").scrollTop = 0;
  providerEditorName.focus({preventScroll:true});
  if (providerId) providerEditorName.setSelectionRange(providerEditorName.value.length, providerEditorName.value.length);
}

function clearProviderFieldError(field) {
  field.classList.remove("bad");
  field.querySelector(".error").textContent = "";
}

function providerFieldError(input, message) {
  const field = input.closest(".field, .keybox");
  field.classList.add("bad");
  field.querySelector(".error").textContent = message;
  input.focus();
  field.scrollIntoView({block:"nearest"});
}

async function saveProviderEditor(event) {
  event.preventDefault();
  if (providerEditorSaving) return;
  if (controlRequestActive) return setProviderEditorError("正在保存其他设置，请稍后再试");
  setProviderEditorError();
  const name = providerEditorName.value.trim();
  const baseUrl = providerEditorBaseUrl.value.trim();
  const providerId = providerEditorId.value;
  if (!name) return providerFieldError(providerEditorName, "请填写供应商名称。");
  const existing = latestStatus?.providers.find(p => p.provider_id === providerId);
  if (existing?.name !== name && latestStatus?.providers.some(p => p.provider_id !== providerId
    && p.name.toLocaleLowerCase() === name.toLocaleLowerCase())) {
    return providerFieldError(providerEditorName, "已有同名供应商，请换一个名称。");
  }
  try {
    const url = new URL(baseUrl);
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new Error();
  } catch {
    return providerFieldError(providerEditorBaseUrl, "请填写完整的 http 或 https 地址，不含凭据或查询参数。");
  }
  const seen = new Set();
  for (const [index, key] of providerEditorKeys.entries()) {
    if (!key.draft || !key.value.trim()) continue;
    const value = key.value.trim();
    if (seen.has(value)) return providerFieldError(document.querySelector("#provider-key-" + index), "此 Key 与前面重复。");
    seen.add(value);
  }
  let headers;
  let queryParams;
  try {
    headers = parseProviderEditorObject(providerEditorHeaders.value, "请求头");
    queryParams = parseProviderEditorObject(providerEditorQuery.value, "查询参数");
  } catch (error) {
    providerEditor.querySelector("details").open = true;
    return setProviderEditorError(error?.message || "配置格式无效");
  }
  const payload = {
    name, base_url:baseUrl,
    wire_api:providerEditorWireApi.value,
    transport:providerEditorTransport.value,
    model: providerEditorModel.value.trim(),
    headers, query_params:queryParams,
    key_draft:providerKeyDraft(originalKeyIds, providerEditorKeys),
  };
  const backup = providerEditorBackup.getAttribute("aria-checked") === "true";
  if (!payload.key_draft.order.length && !Object.keys(headers).length) {
    if (backup || !providerId) return providerFieldError(document.querySelector("#provider-key-0"), "请填写 API Key 或在高级设置中配置认证信息。");
    if (originalKeyIds.length && !await confirmProviderChange("清空已保存的 Key？", "保存后，这家供应商将没有可用的密钥。", "清空并保存")) return;
  }
  const sequence = editorGeneration;
  providerEditorSaving = controlRequestActive = true;
  statusRequestSequence++;
  providerEditorForm.inert = true;
  providerEditorSave.disabled = true;
  try {
    const path = providerId ? "/api/providers/" + encodeURIComponent(providerId) : "/api/providers";
    const response = await fetch(controlUrl(path) + "?" + timeRangeParams("usage"), {
      method:providerId ? "PUT" : "POST",
      headers:{...CONTROL_HEADER, "Content-Type":"application/json"},
      body:JSON.stringify(payload), cache:"no-store",
    });
    if (!response.ok) throw new Error(await responseDetail(response, "保存供应商失败"));
    const status = await response.json();
    if (sequence !== editorGeneration) return;
    const savedId = status.catalog?.provider_id || providerId;
    const saved = status.providers.find(p => p.provider_id === savedId);
    // The catalog write has committed. A separate backup failure must never repeat a create.
    await closeProviderEditor(true);
    searchInput.value = "";
    if (!backup) providerFilter = "all";
    renderStatus(status);
    if (!saved) {
      showToast("供应商已保存", "未在可用目录中找到此地址，请检查是否指向中转自身。", "error");
      return;
    }
    if (Boolean(saved.backup_enabled) !== backup) {
      try {
        await persistProviderBackup(saved, backup);
      } catch (error) {
        setProviderFilter("all", true);
        showToast("供应商已保存，备用设置未生效", error.message + "。请直接使用列表开关重试。", "error");
        return;
      }
    }
    const row = [...providerList.children].find(item => item.dataset.providerId === savedId);
    row?.scrollIntoView({block:"nearest"});
    showToast(providerId ? "供应商已更新" : "供应商已新增", "本地供应商目录已保存，路由已立即刷新");
  } catch (error) {
    if (sequence === editorGeneration) setProviderEditorError(error?.message || "保存供应商失败");
    else showToast("供应商已保存", "请刷新目录核对最新设置。", "error");
  } finally {
    providerEditorSaving = controlRequestActive = false;
    providerEditorForm.inert = false;
    providerEditorSave.disabled = false;
  }
}

async function deleteProviderEditor(provider) {
  if (controlRequestActive || !provider?.provider_id || !uiConfig.features.provider_catalog) return;
  if (latestStatus.providers.find(p => p.provider_id === provider.provider_id)?.current) return;
  if (!await confirmProviderChange("删除供应商？", "将从列表中移除「" + provider.name + "」及其密钥。此操作无法撤销。", "删除供应商")) return;
  statusRequestSequence++;
  controlRequestActive = true;
  try {
    const response = await fetch(controlUrl("/api/providers/" + encodeURIComponent(provider.provider_id)) + "?" + timeRangeParams("usage"), {
      method:"DELETE", headers:CONTROL_HEADER, cache:"no-store",
    });
    if (!response.ok) throw new Error(await responseDetail(response, "删除供应商失败"));
    renderStatus(await response.json());
    showToast("供应商已删除", provider.name + " 已从本地供应商目录移除");
  } catch (error) {
    showToast("删除供应商失败", error?.message || "请刷新后重试", "error");
  } finally {
    controlRequestActive = false;
  }
}

async function importProvidersFromCcSwitch() {
  if (controlRequestActive || uiConfig.features.provider_catalog !== true) return;
  const overwrite = providerImportMode?.value === "overwrite";
  if (overwrite && !await confirmProviderChange("覆盖已有供应商？", "将使用 CCS 中的同名配置覆盖本地修改。", "覆盖并导入")) return;
  statusRequestSequence++;
  controlRequestActive = true;
  importProvidersButton.disabled = true;
  try {
    const response = await fetch(controlUrl("/api/providers/import/cc-switch"), {
      method: "POST",
      headers: { ...CONTROL_HEADER, "Content-Type": "application/json" },
      body: JSON.stringify({ overwrite }),
      cache: "no-store",
    });
    if (!response.ok) throw new Error(await responseDetail(response, "CC Switch 导入失败"));
    const status = await response.json();
    renderedListSignature = null;
    renderStatus(status);
    const result = status.catalog || {};
    showToast(
      "CC Switch 导入完成",
      overwrite
        ? `新增 ${Number(result.added || 0)} 个，覆盖 ${Number(result.overwritten || 0)} 个`
        : `新增 ${Number(result.added || 0)} 个，跳过 ${Number(result.skipped || 0)} 个，未覆盖本地修改`,
    );
  } catch (error) {
    showToast("CC Switch 导入失败", error?.message || "无法读取 CCS 数据库", "error");
  } finally {
    controlRequestActive = false;
    importProvidersButton.disabled = false;
  }
}

function setProviderFilter(scope, reset = false) {
  closeProviderActions();
  providerFilter = scope;
  if (reset) searchInput.value = "";
  providerList.scrollTop = document.querySelector("#provider-scroll").scrollTop = 0;
  renderProviderList();
}

function toggleProviderManagement(scope = "all") {
  closeProviderActions();
  hideRecoveryDetails({force:true});
  manageProvidersMode = !manageProvidersMode;
  renderProviderManagementState();
  setProviderFilter(scope, true);
}

async function showSwitchPreview(provider) {
  try {
    const [recent, records, response] = await Promise.all([
      modelRecords(), modelRecords(provider.provider_id),
      fetchControl(controlUrl(`/api/providers/${encodeURIComponent(provider.provider_id)}/model-mappings`), { cache: "no-store" }),
    ]);
    const local = recent.find(item => item.model)?.model;
    if (!local || !response.ok) return;
    const { mappings } = await response.json();
    if (currentProvider(latestStatus)?.provider_id !== provider.provider_id) return;
    showToast(`${provider.name} · 按最近请求预检`, previewRoute(local, mappings, records) + "。可在供应商菜单 → 模型映射调整。");
  } catch {
    if (currentProvider(latestStatus)?.provider_id === provider.provider_id) showToast("预检不可用", "切换已生效，未能读取近期记录。");
  }
}

async function selectProvider(provider) {
  if (controlRequestActive || provider.current) return;
  controlRequestActive = true;
  const requestSequence = ++statusRequestSequence;
  try {
    const params = timeRangeParams("usage");
    const response = await fetch(
      `${controlUrl(`/api/providers/${encodeURIComponent(provider.provider_id)}/select`)}?${params}`,
      { method: "POST", headers: CONTROL_HEADER, cache: "no-store" },
    );
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const status = await response.json();
    if (requestSequence === statusRequestSequence) renderStatus(status);
    if (uiConfig.features.provider_catalog) void showSwitchPreview(provider);
    showToast(
      `已切换到 ${provider.name}`,
      "新请求立即生效；尚未输出且再次失败的旧请求将由新供应商接管。",
    );
  } catch (error) {
    showToast("切换失败", "本地中转没有接受这次切换。", "error");
  } finally {
    controlRequestActive = false;
  }
}

async function refreshProviders() {
  if (controlRequestActive) return;
  const button = document.querySelector("#refresh-button");
  button.disabled = true;
  controlRequestActive = true;
  const requestSequence = ++statusRequestSequence;
  try {
    const params = timeRangeParams("usage");
    const response = await fetch(`${controlUrl("/api/refresh")}?${params}`, {
      method: "POST",
      headers: CONTROL_HEADER,
      cache: "no-store",
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const status = await response.json();
    if (requestSequence === statusRequestSequence) renderStatus(status);
    showToast("已重新读取本地目录", `供应商列表已更新，共 ${latestStatus.providers.length} 个。`);
  } catch (error) {
    showToast("刷新失败", "无法读取本地供应商目录。", "error");
  } finally {
    controlRequestActive = false;
    button.disabled = false;
  }
}

async function saveRetrySettings(event) {
  event.preventDefault();
  if (document.querySelector("#save-retry-settings").disabled) return;
  const policy = retryPayloadFromForm();
  if (policy.strategy === "fixed" && policy.max_delay_seconds < policy.delay_seconds) {
    policy.max_delay_seconds = policy.delay_seconds;
  }
  if (policy.max_delay_seconds < policy.delay_seconds) {
    showToast("设置无效", "最大等待不能小于首次等待。", "error");
    return;
  }
  retryForm.inert = true;
  renderSettingsSummary();
  try {
    const response = await fetch(controlUrl("/api/retry-policy"), {
      method: "POST",
      headers: { ...CONTROL_HEADER, "Content-Type": "application/json" },
      body: JSON.stringify(policy),
      cache: "no-store",
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const status = await response.json();
    retryFormLoaded = false;
    renderStatus(status);
    showToast("重试设置已保存", "新请求将使用更新后的策略。", "success");
  } catch (error) {
    showToast("保存失败", "本地中转没有接受这组设置。", "error");
  } finally {
    retryForm.inert = false;
    renderSettingsSummary();
  }
}

async function validateRuntimeDatabase() {
  const button = document.querySelector("#validate-database");
  const databasePath = runtimeDatabaseInput.value.trim();
  if (!databasePath) {
    showToast("数据来源无效", "请输入 CC Switch 数据库路径。", "error");
    return;
  }
  button.disabled = true;
  try {
    const response = await fetch(controlUrl("/api/runtime-settings/validate-database"), {
      method: "POST",
      headers: { ...CONTROL_HEADER, "Content-Type": "application/json" },
      body: JSON.stringify({ database_path: databasePath }),
      cache: "no-store",
    });
    if (!response.ok) throw new Error(await responseDetail(response, "无法读取供应商数据库"));
    const result = await response.json();
    runtimeDatabaseInput.value = result.database_path;
    showToast(
      "数据来源可用",
      `已读取 ${result.provider_count} 个 ${uiConfig.provider_label} 供应商。`,
    );
  } catch (error) {
    showToast("数据来源不可用", error?.message || "无法读取供应商数据库。", "error");
  } finally {
    button.disabled = false;
  }
}

function normalizedHealthUrl(value) {
  const raw = value.trim();
  if (!raw) return "";
  const parsed = new URL(raw);
  if (!["http:", "https:"].includes(parsed.protocol) || parsed.username || parsed.password || parsed.hash) {
    throw new Error("检测地址必须是无凭据、无片段的 HTTP 或 HTTPS 地址");
  }
  return parsed.href;
}

async function testRuntimeHealthUrl() {
  const button = document.querySelector("#test-health-url");
  let url;
  try {
    url = normalizedHealthUrl(runtimeHealthUrlInput.value);
  } catch (error) {
    showToast("检测地址无效", error?.message || "请输入有效地址。", "error");
    return;
  }
  if (!url) {
    showToast("检测地址为空", "保存后将关闭服务器检测数据。", "success");
    return;
  }
  button.disabled = true;
  try {
    const response = await fetch(url, { cache: "no-store", mode: "cors" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const payload = await response.json();
    if (!payload || !Array.isArray(payload.providers)) throw new Error("检测数据格式无效");
    runtimeHealthUrlInput.value = url;
    showToast("检测地址可用", `接口返回 ${payload.providers.length} 个供应商状态。`);
  } catch (error) {
    showToast("检测地址不可用", error?.message || "无法读取服务器检测接口。", "error");
  } finally {
    button.disabled = false;
  }
}

async function saveRuntimeSettings(event) {
  event.preventDefault();
  if (document.querySelector("#save-runtime-settings").disabled) return;
  let payload;
  try {
    payload = runtimePayloadFromForm();
  } catch (error) {
    setRuntimeTab("connection");
    showToast("设置无效", error?.message || "超时必须是有效的整数分钟。", "error");
    return;
  }
  if (!Number.isInteger(payload.port) || payload.port < 1024 || payload.port > 65535) {
    showToast("端口无效", "端口必须是 1024 到 65535 之间的整数。", "error");
    return;
  }
  if (!payload.database_path) {
    setRuntimeTab("local");
    runtimeDatabaseInput.focus();
    showToast("数据来源无效", "请输入 CC Switch 数据库路径。", "error");
    return;
  }
  try {
    if (payload.health_status_url) payload.health_status_url = normalizedHealthUrl(payload.health_status_url);
  } catch (error) {
    setRuntimeTab(runtimeHealthUrlInput.closest("[data-runtime-panel]").dataset.runtimePanel);
    runtimeHealthUrlInput.focus();
    showToast("检测地址无效", error?.message || "请输入有效地址。", "error");
    return;
  }
  runtimeForm.inert = true;
  renderRuntimeSettingsSummary();
  try {
    const response = await fetch(controlUrl("/api/runtime-settings"), {
      method: "POST",
      headers: { ...CONTROL_HEADER, "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      cache: "no-store",
    });
    if (!response.ok) throw new Error(await responseDetail(response, "本地中转没有接受这组设置"));
    const settings = await response.json();
    renderRuntimeSettings(settings);
    renderedListSignature = null;
    await readStatus();
    await readHealthStatus({ quiet: true });
    showToast(
      "运行设置已保存",
      settings.restart_required
        ? "数据源和检测地址已生效；端口将在重新启动后生效。"
        : "数据源和检测地址已即时生效。",
    );
  } catch (error) {
    showToast("保存失败", error?.message || "本地中转没有接受这组设置。", "error");
  } finally {
    runtimeForm.inert = false;
    renderRuntimeSettingsSummary();
  }
}

async function copyDataDirectory() {
  const value = document.querySelector("#runtime-data-directory").textContent.trim();
  try {
    await navigator.clipboard.writeText(value);
    showToast("路径已复制", value);
  } catch (error) {
    showToast("复制失败", "浏览器没有允许写入剪贴板。", "error");
  }
}

function importToCcSwitch() {
  try {
    const deeplink = buildCcSwitchImportDeeplink({
      defaultModel: currentProvider(latestStatus)?.default_model,
      serviceId: uiConfig.service_id,
      endpoint: uiConfig.proxy_url,
      homepage: window.location.origin,
      providerName: uiConfig.display_name || "Codex Provider Hub",
    });
    window.location.assign(deeplink);
    window.setTimeout(() => {
      if (document.hasFocus()) {
        showToast("导入失败", "CC Switch 未安装或协议处理程序未注册。", "error");
      }
    }, 100);
  } catch (error) {
    showToast("导入失败", error?.message || "无法生成 CC Switch 导入地址。", "error");
  }
}

function modelDiagnosis(item) {
  if (item?.succeeded) return "曾成功";
  const error = item?.error_summary || "";
  if (item?.status_code === 404 && /模型不可用|not supported by any configured account/i.test(error)) return "模型被拒绝，请检查映射或账户组";
  if (item?.status_code === 403 && /交互式|客户端不符合|unsupported_client/i.test(error)) return "客户端受限，请用交互式客户端复测，不能据此判断模型";
  return "兼容性未知";
}

function previewRoute(local, mappings, records) {
  const exact = mappings.find(row => row.local_model === local);
  const fallback = mappings.find(row => row.local_model === "*");
  const model = exact?.upstream_model || fallback?.upstream_model || local;
  const last = records.find(item => (item.upstream_model || item.model) === model);
  const rule = exact ? "精确映射" : fallback ? "供应商默认" : "原样转发";
  return `${local} → ${model}（${rule}） · ${modelDiagnosis(last)}`;
}

function modelTrace(item) {
  const mode = { "codex-tui": "交互式标识", "codex-exec": "非交互标识", codex_exec: "非交互标识" }[item.client_hint] || "交互模式未知";
  return [item.provider_name || item.provider_id, item.source_name, mode,
    `请求 ${item.model} → 转发 ${item.upstream_model || item.model}`,
    item.upstream_response_model && `返回 ${item.upstream_response_model}`,
    `HTTP ${item.status_code || "—"} · 重试 ${item.retry_count || 0} 次`, modelDiagnosis(item), item.error_summary,
  ].filter(Boolean).join(" · ");
}

function observedRequest(records, since, local) {
  return records.find(item => item.started_at >= since && item.model && (!local || item.model === local));
}

async function modelRecords(providerId) {
  const params = new URLSearchParams({ window: "24h" });
  if (providerId) params.set("provider_id", providerId);
  const response = await fetchControl(`${controlUrl("/api/requests")}?${params}`, { cache: "no-store" });
  if (!response.ok) throw new Error("无法读取请求记录");
  return (await response.json()).items || [];
}

const modelDefault = document.querySelector("#model-default");
const modelPreview = document.querySelector("#model-preview");
const modelVerdict = document.querySelector("#model-verdict");
const modelWatch = document.querySelector("#model-watch");
const modelObservation = document.querySelector("#model-observation");
const modelSuggest = document.querySelector("#model-suggest");
let modelRecordsCache = [];
let editorSequence = 0;
let watchSequence = 0;

function exactMappings() {
  return [...modelMappingList.querySelectorAll(".model-mapping-row")].map(row => ({
    local_model: row.querySelector('input[aria-label="本地模型"]').value.trim(),
    upstream_model: row.querySelector('input[aria-label="远端模型"]').value.trim(),
  }));
}

function mappingDraft() {
  const rows = exactMappings();
  if (modelDefault.value.trim()) rows.push({ local_model: "*", upstream_model: modelDefault.value.trim() });
  return rows;
}

function refreshPreview() {
  const local = modelPreview.value.trim();
  modelVerdict.textContent = local ? previewRoute(local, mappingDraft(), modelRecordsCache) : "输入模型后预览转发路径";
  const success = modelRecordsCache.find(item => item.succeeded && item.model);
  const suggestion = success?.upstream_model || success?.model;
  modelSuggest.hidden = !suggestion || suggestion === modelDefault.value.trim();
  if (suggestion) {
    modelSuggest.textContent = `填入最近成功模型 ${suggestion} 作为默认值`;
    modelSuggest.onclick = () => { modelDefault.value = suggestion; refreshPreview(); };
  }
}

async function observeClient() {
  const token = ++watchSequence;
  const since = Date.now();
  const local = modelPreview.value.trim();
  const providerId = modelMappingEditor.dataset.providerId;
  modelWatch.disabled = true;
  modelObservation.textContent = `请从真实客户端向该供应商发送${local ? ` ${local} ` : ""}请求。仅观察已保存配置，等待 90 秒；并发请求请核对来源。`;
  try {
    while (Date.now() - since < 90000) {
      await new Promise(resolve => window.setTimeout(resolve, 3000));
      if (token !== watchSequence) return;
      const records = await modelRecords(providerId);
      if (token !== watchSequence) return;
      const item = observedRequest(records, since, local);
      if (item) {
        modelRecordsCache = records;
        refreshPreview();
        modelObservation.textContent = modelTrace(item);
        return;
      }
    }
    modelObservation.textContent = "未观察到匹配的已结束请求，请检查客户端地址、模型和会话路由。";
  } catch (error) {
    if (token === watchSequence) modelObservation.textContent = error.message;
  } finally {
    if (token === watchSequence) modelWatch.disabled = false;
  }
}

modelWatch?.addEventListener("click", observeClient);
modelMappingForm?.addEventListener("input", refreshPreview);
modelMappingEditor?.addEventListener("close", () => { ++watchSequence; ++editorSequence; });

function setModelMappingError(message = "") {
  modelMappingError.textContent = message;
  modelMappingError.hidden = !message;
}

function renderModelMappingRows(mappings = []) {
  modelMappingList.replaceChildren();
  for (const mapping of mappings) {
    const row = document.createElement("div");
    row.className = "model-mapping-row";
    const localModel = document.createElement("input");
    localModel.type = "text";
    localModel.maxLength = 240;
    localModel.value = mapping.local_model || "";
    localModel.placeholder = "gpt-5.6";
    localModel.setAttribute("aria-label", "本地模型");
    localModel.spellcheck = false;
    const arrow = document.createElement("span");
    arrow.className = "model-mapping-arrow";
    arrow.textContent = "→";
    arrow.setAttribute("aria-hidden", "true");
    const upstreamModel = document.createElement("input");
    upstreamModel.type = "text";
    upstreamModel.maxLength = 240;
    upstreamModel.value = mapping.upstream_model || "";
    upstreamModel.placeholder = "gpt-5.6-sol";
    upstreamModel.setAttribute("aria-label", "远端模型");
    upstreamModel.spellcheck = false;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "icon-button model-mapping-remove";
    remove.textContent = "×";
    remove.title = "删除映射";
    remove.setAttribute("aria-label", "删除映射");
    remove.addEventListener("click", () => {
      row.remove();
      refreshPreview();
      modelMappingEmpty.hidden = modelMappingList.children.length > 0;
    });
    row.append(localModel, arrow, upstreamModel, remove);
    modelMappingList.append(row);
  }
  modelMappingEmpty.hidden = modelMappingList.children.length > 0;
}

function closeModelMappingEditor() {
  setModelMappingError();
  if (modelMappingEditor.open && typeof modelMappingEditor.close === "function") {
    modelMappingEditor.close();
  } else {
    modelMappingEditor.removeAttribute("open");
  }
}

async function openModelMappingEditor(provider) {
  if (!provider || uiConfig.features.provider_catalog !== true) return;
  const sequence = ++editorSequence;
  ++watchSequence;
  modelRecordsCache = [];
  modelObservation.textContent = modelDefault.value = modelPreview.value = "";
  modelWatch.disabled = false;
  modelMappingEditor.dataset.providerId = provider.provider_id;
  modelMappingProvider.textContent = provider.name;
  renderModelMappingRows([]);
  refreshPreview();
  setModelMappingError();
  modelMappingSave.disabled = true;
  try {
    const response = await fetch(
      controlUrl(`/api/providers/${encodeURIComponent(provider.provider_id)}/model-mappings`),
      { cache: "no-store" },
    );
    if (!response.ok) throw new Error(await responseDetail(response, "无法读取模型映射"));
    const payload = await response.json();
    if (sequence !== editorSequence) return;
    modelDefault.value = payload.mappings?.find(row => row.local_model === "*")?.upstream_model || "";
    renderModelMappingRows((payload.mappings || []).filter(row => row.local_model !== "*"));
    refreshPreview();
    modelRecords(provider.provider_id).then(records => {
      if (sequence !== editorSequence) return;
      modelRecordsCache = records;
      if (!modelPreview.value) modelPreview.value = records.find(item => item.model)?.model || "";
      refreshPreview();
    }).catch(() => {
      if (sequence === editorSequence) modelVerdict.textContent = "历史不可用，仍可编辑映射";
    });
    modelMappingSave.disabled = false;
  } catch (error) {
    if (sequence !== editorSequence) return;
    setModelMappingError(error?.message || "无法读取模型映射");
  }
  if (typeof modelMappingEditor.showModal === "function") {
    modelMappingEditor.showModal();
  } else {
    modelMappingEditor.setAttribute("open", "");
  }
}

async function saveModelMappingEditor(event) {
  event.preventDefault();
  if (exactMappings().some(row => row.local_model === "*")) {
    setModelMappingError("* 已保留，请使用供应商默认模型输入框");
    return;
  }
  const mappings = mappingDraft();
  if (mappings.some((mapping) => !mapping.local_model || !mapping.upstream_model)) {
    setModelMappingError("本地模型和远端模型都不能为空");
    return;
  }
  if (new Set(mappings.map((mapping) => mapping.local_model)).size !== mappings.length) {
    setModelMappingError("本地模型不能重复");
    return;
  }
  const providerId = modelMappingEditor.dataset.providerId;
  modelMappingSave.disabled = true;
  setModelMappingError();
  try {
    const response = await fetch(
      controlUrl(`/api/providers/${encodeURIComponent(providerId)}/model-mappings`),
      {
        method: "PUT",
        headers: { ...CONTROL_HEADER, "Content-Type": "application/json" },
        body: JSON.stringify({ mappings }),
        cache: "no-store",
      },
    );
    if (!response.ok) throw new Error(await responseDetail(response, "保存模型映射失败"));
    const provider = latestStatus?.providers?.find((item) => item.provider_id === providerId);
    if (provider) {
      provider.model_mapping_count = mappings.length;
      provider.default_model = mappings.find(row => row.local_model === "*")?.upstream_model || null;
    }
    renderedListSignature = null;
    renderProviderList();
    closeModelMappingEditor();
    showToast("模型映射已保存", `${modelMappingProvider.textContent} 的新请求将立即使用映射。`);
  } catch (error) {
    setModelMappingError(error?.message || "保存模型映射失败");
  } finally {
    modelMappingSave.disabled = false;
  }
}

async function disableAutomaticMonitor(provider) {
  if (!window.confirm(`确定停止“${provider.name || provider.id}”的自动监控吗？之后仍可手动检测。`)) return;
  try {
    await monitorManagementRequest({
      action: "disable",
      provider_id: monitorProviderId(provider),
      probe_mode: "manual_only",
    });
    await loadMonitorManagement();
    showToast("已停止自动监控", `${provider.name || provider.id} 仍可手动检测。`);
  } catch (err) {
    showToast("停止失败", err?.message || "无法停止自动监控。", "error");
  }
}

async function copyProviderCommand(provider, button) {
  button.disabled = true;
  try {
    const response = await fetch(
      controlUrl(`/api/providers/${encodeURIComponent(provider.provider_id)}/launch-command`),
      { method: "POST", headers: CONTROL_HEADER, cache: "no-store" },
    );
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      throw new Error(detail.detail || `HTTP ${response.status}`);
    }
    const payload = await response.json();
    if (!payload || typeof payload.command !== "string" || !payload.command.trim()) {
      throw new Error("命令格式无效");
    }
    await navigator.clipboard.writeText(payload.command);
    showToast("临时启动命令已复制", `已为 ${provider.name} 生成 Codex CLI 临时启动命令。`);
  } catch (error) {
    showToast("复制临时启动命令失败", error?.message || "浏览器没有允许写入剪贴板。", "error");
  } finally {
    button.disabled = !provider.has_credentials;
  }
}

async function shutdownProxy() {
  if (!window.confirm(`退出本地中转后，${uiConfig.shutdown_client_name} 新请求将无法连接。确定退出吗？`)) return;
  try {
    const response = await fetch(controlUrl("/api/shutdown"), {
      method: "POST",
      headers: CONTROL_HEADER,
      cache: "no-store",
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    window.clearInterval(pollTimer);
    window.clearInterval(healthPollTimer);
    footerMessage.classList.add("warning");
    footerMessage.textContent = "本地中转正在退出，可以关闭此页面";
    showToast("本地中转正在退出", "再次使用时从桌面快捷方式启动。", "success");
  } catch (error) {
    showToast("退出失败", "本地中转仍在运行。", "error");
  }
}

let updateState = { supported: false, has_update: false, update_available: false, newer_available: false, current_version: "", latest_version: "", release_url: "" };

function renderUpdateResult(message, tone) {
  const box = document.querySelector("#update-result");
  if (!box) return;
  if (!message) {
    box.hidden = true;
    box.textContent = "";
    return;
  }
  box.hidden = false;
  box.textContent = "";
  const span = document.createElement("span");
  span.textContent = message;
  box.appendChild(span);
  if (tone === "update" && updateState.release_url) {
    const link = document.createElement("a");
    link.href = updateState.release_url;
    link.target = "_blank";
    link.rel = "noreferrer noopener";
    link.textContent = "打开 Releases 页面";
    link.style.marginLeft = "8px";
    box.appendChild(link);
  }
}

function applyUpdateState(state) {
  updateState = { ...updateState, ...state };
  const versionCode = document.querySelector("#update-current-version");
  if (versionCode) {
    versionCode.textContent = state.current_version
      ? `v${state.current_version}`
      : "—";
  }
  const applyButton = document.querySelector("#update-apply-button");
  if (applyButton) {
    const hasUpdate = state.update_available ?? state.has_update ?? updateState.has_update ?? false;
    applyButton.hidden = !(hasUpdate && updateState.supported);
  }
}

async function loadUpdateStatus() {
  try {
    const response = await fetch(controlUrl("/api/update"), { cache: "no-store" });
    if (!response.ok) return;
    applyUpdateState(await response.json());
  } catch (error) {
    /* 版本信息读取失败时静默降级 */
  }
}

async function checkForUpdate() {
  const button = document.querySelector("#update-check-button");
  if (button) button.disabled = true;
  renderUpdateResult("正在检查更新…", "info");
  try {
    const response = await fetch(controlUrl("/api/update/check"), {
      method: "POST",
      headers: CONTROL_HEADER,
      cache: "no-store",
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      updateState.release_url = payload.release_url || updateState.release_url;
      renderUpdateResult(payload.detail || `检查更新失败：HTTP ${response.status}`, "update");
      return;
    }
    applyUpdateState(payload);
    const hasUpdate = payload.update_available ?? payload.has_update ?? false;
    const newer = payload.newer_available ?? false;
    if (hasUpdate) {
      renderUpdateResult(`发现新版本 v${payload.latest_version}`, "update");
    } else if (newer) {
      renderUpdateResult(`发现新版本 v${payload.latest_version}，当前平台请手动下载安装。`, "update");
    } else {
      renderUpdateResult("当前已是最新版本。", "info");
    }
  } catch (error) {
    renderUpdateResult(error?.message || "无法连接更新服务。", "info");
  } finally {
    if (button) button.disabled = false;
  }
}

async function applyUpdate() {
  const button = document.querySelector("#update-apply-button");
  if (button) button.disabled = true;
  renderUpdateResult("正在下载并校验新版本…", "info");
  try {
    const response = await fetch(controlUrl("/api/update/apply"), {
      method: "POST",
      headers: CONTROL_HEADER,
      cache: "no-store",
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      updateState.release_url = payload.release_url || updateState.release_url;
      renderUpdateResult(payload.detail || `更新失败：HTTP ${response.status}`, "update");
      if (button) button.disabled = false;
      return;
    }
    window.clearInterval(pollTimer);
    window.clearInterval(healthPollTimer);
    renderUpdateResult("更新已就绪，正在重启到新版本…", "info");
    showToast("正在更新", "本地中转会自动重启到新版本。", "success");
  } catch (error) {
    renderUpdateResult(error?.message || "无法连接更新服务。", "info");
    if (button) button.disabled = false;
  }
}

searchInput.addEventListener("input", renderProviderList);
usageWindow.addEventListener("change", () => {
  if (usageWindow.value === "custom") {
    openTimeRangePopover("usage", usageWindow);
    return;
  }
  appliedTimeWindows.usage = usageWindow.value;
  persistTimeRange("usage");
  refreshForTimeRange("usage");
});
manageProvidersButton.addEventListener("click", () => toggleProviderManagement());
document.querySelector("#manage-reserves").addEventListener("click", () => toggleProviderManagement("backup"));
for (const button of document.querySelectorAll("[data-provider-filter]")) {
  button.addEventListener("click", () => setProviderFilter(button.dataset.providerFilter));
}
document.querySelector("#provider-reset-search").addEventListener("click", () => {
  setProviderFilter(providerFilter, true);
  searchInput.focus();
});
document.querySelector("#provider-show-all").addEventListener("click", () => {
  setProviderFilter("all", true);
  searchInput.focus();
});

function unmarkProviderDrop() {
  for (const row of providerList.querySelectorAll(".drop-above, .drop-below")) row.classList.remove("drop-above", "drop-below");
}

providerList.addEventListener("dragstart", event => {
  const grip = event.target.closest(".grip");
  if (!grip || controlRequestActive) return event.preventDefault();
  closeProviderActions();
  const row = grip.closest(".record");
  draggedProviderId = row.dataset.providerId;
  event.dataTransfer.effectAllowed = "move";
  event.dataTransfer.setData("text/plain", draggedProviderId);
  event.dataTransfer.setDragImage(row, 20, 20);
  row.classList.add("grabbed");
});
providerList.addEventListener("dragover", event => {
  const row = event.target.closest(".record");
  if (!draggedProviderId || !row) return;
  event.preventDefault();
  unmarkProviderDrop();
  if (row.dataset.providerId === draggedProviderId) return;
  row.classList.add(event.clientY < row.getBoundingClientRect().top + row.offsetHeight / 2 ? "drop-above" : "drop-below");
});
providerList.addEventListener("drop", event => {
  const row = event.target.closest(".record");
  if (!draggedProviderId || !row) return;
  event.preventDefault();
  moveProvider(draggedProviderId, row.dataset.providerId, row.classList.contains("drop-below"));
});
providerList.addEventListener("dragend", () => {
  draggedProviderId = null;
  unmarkProviderDrop();
  providerList.querySelector(".grabbed")?.classList.remove("grabbed");
  renderProviderList();
});
addProviderButton?.addEventListener("click", () => void openProviderEditor());
importProvidersButton?.addEventListener("click", () => void importProvidersFromCcSwitch());
providerEditorForm?.addEventListener("submit", saveProviderEditor);
providerEditorAddKeys.addEventListener("click", () => {
  const empty = providerEditorKeys.findIndex(key => key.draft && !key.value.trim());
  if (providerEditorKeys.length > 1 && empty >= 0) return document.querySelector("#provider-key-" + empty).focus();
  providerEditorKeys.push(newProviderKey());
  resetKeyVisibility();
  renderProviderEditorKeys(providerEditorKeys.length - 1);
});
providerEditorBackup.addEventListener("click", () => {
  providerEditorBackup.setAttribute("aria-checked", String(providerEditorBackup.getAttribute("aria-checked") !== "true"));
});
providerEditor.addEventListener("keydown", handleProviderKeyMenuKeydown);
providerEditor.addEventListener("pointerdown", event => {
  if (!event.target.closest("#provider-key-menu,[data-provider-key-menu-trigger]")) closeProviderKeyMenu();
});
providerEditor.addEventListener("input", event => {
  const field = event.target.closest(".bad");
  if (field) clearProviderFieldError(field);
  setProviderEditorError();
});
providerEditor.querySelector(".formbody").addEventListener("scroll", () => closeProviderKeyMenu());
providerEditor.querySelector("details").addEventListener("toggle", event => {
  if (event.target.open && providerEditor.open && providerEditorError.hidden) {
    event.target.scrollIntoView({block:"start"});
  }
});
window.addEventListener("resize", () => closeProviderKeyMenu());
providerEditor.addEventListener("cancel", event => {
  event.preventDefault();
  if (keyMenuAnchor) closeProviderKeyMenu(true);
  else closeProviderEditor();
});
providerEditor.addEventListener("click", event => {
  if (event.target !== providerEditor) return;
  const r = providerEditor.getBoundingClientRect();
  if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) closeProviderEditor();
});
providerEditorClose.addEventListener("click", () => closeProviderEditor());
providerEditorCancel.addEventListener("click", () => closeProviderEditor());
modelMappingForm?.addEventListener("submit", saveModelMappingEditor);
modelMappingAdd?.addEventListener("click", () => renderModelMappingRows([
  ...[...modelMappingList.querySelectorAll(".model-mapping-row")].map((row) => ({
    local_model: row.querySelector('input[aria-label="本地模型"]').value,
    upstream_model: row.querySelector('input[aria-label="远端模型"]').value,
  })),
  { local_model: "", upstream_model: "" },
]));
modelMappingClose?.addEventListener("click", closeModelMappingEditor);
modelMappingCancel?.addEventListener("click", closeModelMappingEditor);
providerFailoverToggle.addEventListener("click", () => void toggleProviderFailover());
document.querySelector("#refresh-button").addEventListener("click", refreshProviders);
document.querySelector("#copy-config").addEventListener("click", importToCcSwitch);
document.querySelector("#shutdown-button").addEventListener("click", shutdownProxy);
try {
  setSidebarCollapsed(localStorage.getItem("local-proxy-sidebar-collapsed") === "true");
  const savedSize = localStorage.getItem("local-proxy-requests-size");
  if (Array.from(requestSize.options).some(option => option.value === savedSize)) {
    requestSize.value = savedSize;
    requestPageSize = Number(savedSize);
  }
} catch {}
sidebarToggle.addEventListener("click", () => {
  const collapsed = sidebarToggle.getAttribute("aria-expanded") === "true";
  setSidebarCollapsed(collapsed);
  updateViewOverflow();
  try { localStorage.setItem("local-proxy-sidebar-collapsed", String(collapsed)); } catch {}
});
document.querySelector("#update-check-button").addEventListener("click", checkForUpdate);
document.querySelector("#update-apply-button").addEventListener("click", applyUpdate);
for (const button of document.querySelectorAll(".view-tab")) {
  button.addEventListener("click", () => {
    if (pageMenu.hasAttribute("popover")) pageMenu.hidePopover();
    switchView(button.dataset.view);
  });
}
for (const control of retryForm.querySelectorAll("input, select")) {
  control.addEventListener("change", renderSettingsSummary);
}
retryForm.addEventListener("submit", saveRetrySettings);
runtimeConversationTurnLimitInput.addEventListener("change", syncTurnLimitEditor);
runtimeTurnCount.addEventListener("input", syncTurnLimitEditor);
runtimeTurnMode.addEventListener("change", syncTurnLimitEditor);
for (const control of runtimeForm.querySelectorAll("input, select")) {
  control.addEventListener("input", () => {
    renderRuntimeSettingsSummary();
  });
  control.addEventListener("change", () => {
    if (control === runtimeResponseHeadersTimeoutInput) {
      syncTimeoutEditor(runtimeResponseHeadersTimeoutInput, runtimeResponseHeadersTimeoutMinutesInput);
    }
    if (control === runtimeStreamIdleTimeoutInput) {
      syncTimeoutEditor(runtimeStreamIdleTimeoutInput, runtimeStreamIdleTimeoutMinutesInput);
    }
    renderRuntimeSettingsSummary();
  });
}
document.querySelector("#debug-clear").addEventListener("click", clearDebugStorage);
runtimeForm.addEventListener("submit", saveRuntimeSettings);
runtimeForm.addEventListener("invalid", event => {
  const page = event.target.closest("[data-runtime-panel]");
  if (page?.hidden) setRuntimeTab(page.dataset.runtimePanel);
}, true);
for (const button of runtimeForm.querySelectorAll("[data-runtime-tab]")) {
  button.addEventListener("click", () => setRuntimeTab(button.dataset.runtimeTab));
}
document.querySelector("#undo-retry").addEventListener("click", () => populateRetryForm(savedRetry));
document.querySelector("#undo-runtime").addEventListener("click", () => renderRuntimeSettings(latestRuntimeSettings));
document.querySelector("#retry-backups").addEventListener("click", () => {
  switchView("providers");
  if (!manageProvidersMode) toggleProviderManagement("backup");
  else setProviderFilter("backup", true);
});
document.querySelector("#validate-database").addEventListener("click", validateRuntimeDatabase);
document.querySelector("#test-health-url").addEventListener("click", testRuntimeHealthUrl);
document.querySelector("#monitor-refresh")?.addEventListener("click", () => { void loadMonitorManagement(); void readHealthStatus({ quiet: true }); });
document.querySelector("#copy-data-directory").addEventListener("click", copyDataDirectory);
document.querySelector("#status-upload-close").addEventListener("click", closeStatusUploadModal);
document.querySelector("#status-upload-cancel").addEventListener("click", closeStatusUploadModal);
document.querySelector("#status-upload-submit").addEventListener("click", () => void submitStatusUpload());
document.querySelector("#status-upload-add-model").addEventListener("click", () => {
  const models = [...statusUploadModels.querySelectorAll("input")].map((input) => input.value);
  renderUploadModelFields([...models, ""]);
  statusUploadModels.lastElementChild?.querySelector("input")?.focus();
});
statusUploadChangeTarget.addEventListener("click", () => {
  statusUploadSsh.hidden = false;
  statusUploadChangeTarget.hidden = true;
  document.querySelector("#status-upload-password").focus();
});
usageHistoryClose.addEventListener("click", closeUsageHistoryPopover);
usageHistoryMore.addEventListener("click", () => void readUsageHistory());
usageHistoryList.addEventListener("scroll", () => {
  const remaining = usageHistoryList.scrollHeight
    - usageHistoryList.scrollTop
    - usageHistoryList.clientHeight;
  if (remaining < 48 && usageHistoryNextCursor && !usageHistoryLoading) {
    void readUsageHistory();
  }
});
requestWindow.addEventListener("change", () => {
  if (requestWindow.value === "custom") {
    openTimeRangePopover("requests", requestWindow);
    return;
  }
  appliedTimeWindows.requests = requestWindow.value;
  persistTimeRange("requests");
  refreshForTimeRange("requests");
});
window.addEventListener("local-proxy:request-stopped", () => void readRequests({ refresh: true, quiet: true }));
for (const control of [requestStatus, requestProvider, requestSource]) {
  control.addEventListener("change", () => void readRequests({ reset: true }));
}
document.querySelector("#range-today").addEventListener("click", () => {
  const now = Date.now();
  timeRangeStartDate.value = timeRangeEndDate.value = localDateValue(now);
  timeRangeStartTime.value = "00:00:00";
  timeRangeEndTime.value = localTimeValue(now);
  timeRangeError.hidden = true;
});
window.addEventListener("local-proxy:trend-range", ({ detail }) => {
  trendRangeApply = detail.apply;
  const initial = detail.range;
  openTimeRangePopover("trend", detail.anchor, initial && { start: initial.startAt, end: initial.endAt });
});
timeRangePopover.addEventListener("cancel", event => {
  event.preventDefault();
  closeTimeRangePopover({ restoreSelection: true });
});
for (const dialog of [sessionRoutePopover, timeRangePopover]) {
  dialog.addEventListener("click", event => {
    if (event.target !== dialog) return;
    const box = dialog.getBoundingClientRect();
    if (event.clientX >= box.left && event.clientX <= box.right && event.clientY >= box.top && event.clientY <= box.bottom) return;
    if (dialog === sessionRoutePopover) closeSessionRoutePopover();
    else closeTimeRangePopover({ restoreSelection: true });
  });
}
timeRangeClose.addEventListener("click", () => closeTimeRangePopover({ restoreSelection: true }));
timeRangeCancel.addEventListener("click", () => closeTimeRangePopover({ restoreSelection: true }));
timeRangeApply.addEventListener("click", applyCustomTimeRange);
document.querySelector("#request-clear").addEventListener("click", () => {
  requestQuery.value = "";
  requestQuery.dispatchEvent(new Event("input"));
  requestQuery.focus();
});
requestQuery.addEventListener("input", () => {
  document.querySelector("#request-clear").hidden = !requestQuery.value;
  window.clearTimeout(requestSearchTimer);
  requestSearchTimer = window.setTimeout(
    () => void readRequests({ reset: true }),
    240,
  );
});
document.querySelector("#requests-refresh").addEventListener(
  "click",
  () => {
    void readRequests({ reset: true });
    if (!sessionRoutePopover.hidden) {
      if (routeSettingsTab === "source") void readSourceRoutes({ quiet: true, force: true });
      else void readSessionRoutes({ quiet: true, force: true });
    }
  },
);
sessionRouteSettingsButton.addEventListener("click", () => {
  if (sessionRoutePopover.hidden) {
    openSessionRoutePopover();
  } else {
    closeSessionRoutePopover();
  }
});
document.querySelector("#session-route-close").addEventListener("click", closeSessionRoutePopover);
routeTabSession.addEventListener("click", () => {
  if (routeSettingsTab === "session") return;
  draftRoute = null;
  routeSettingsTab = "session";
  renderRouteSettingsTab();
  renderSessionRouteSettings();
  void readSessionRoutes();
});
routeTabSource.addEventListener("click", () => {
  if (routeSettingsTab === "source") return;
  draftRoute = null;
  routeSettingsTab = "source";
  renderRouteSettingsTab();
  renderSourceRouteSettings();
  void readSourceRoutes();
});
sessionRouteSessionSelect.addEventListener("change", () => {
  draftRoute = null;
  sessionRouteSelectedKey = sessionRouteSessionSelect.value;
  renderSessionRouteProviders();
});
sessionRouteProviderSelect.addEventListener("change", onRouteChange);
sourceRouteSourceSelect.addEventListener("change", () => {
  draftRoute = null;
  sourceRouteSelectedId = sourceRouteSourceSelect.value;
  renderSourceRouteProviders();
});
sourceRouteProviderSelect.addEventListener("change", onRouteChange);
document.querySelector("#route-cancel").addEventListener("click", closeSessionRoutePopover);
sessionRoutePopover.addEventListener("cancel", event => {
  event.preventDefault();
  closeSessionRoutePopover();
});
routeSave.addEventListener("click", async () => {
  if (routeSaving || routeSave.disabled) return;
  routeSaving = true;
  const source = routeSettingsTab === "source";
  const controls = [routeTabSession, routeTabSource, sourceRouteSourceSelect, sessionRouteSessionSelect];
  controls.forEach(button => { button.disabled = true; });
  updateRouteSave();
  try {
    const saved = await (source ? updateSelectedSourceRoute() : updateSelectedSessionRoute());
    if (saved) {
      routeSaving = false;
      closeSessionRoutePopover();
    }
  } finally {
    routeSaving = false;
    controls.forEach(button => { button.disabled = false; });
    if (source) renderSourceRouteProviders();
    else renderSessionRouteProviders();
  }
});
document.querySelector("#requests-next").addEventListener("click", () => void moveRequestPage(1));
document.querySelector("#requests-prev").addEventListener("click", () => void moveRequestPage(-1));
requestSize.addEventListener("change", changeRequestSize);
document.querySelector("#requests-jump").addEventListener("submit", event => {
  event.preventDefault();
  void goToRequestPage(requestTarget.valueAsNumber - 1);
});
providerList.addEventListener("scroll", () => {
  if (activeSessionsPopover.classList.contains("show")) positionActiveSessionsPopover();
  if (usageHistoryPopover.classList.contains("show")) positionUsageHistoryPopover();
}, { passive: true });
activeSessionsPopover.addEventListener("mouseenter", () => {
  window.clearTimeout(activeSessionsHideTimer);
});
activeSessionsPopover.addEventListener("mouseleave", scheduleActiveSessionsPopoverClose);
recoveryDetailsButton.addEventListener("click", () => {
  if (recoveryDetailsPinned) {
    hideRecoveryDetails({ force: true });
  } else {
    showRecoveryDetails({ pinned: true });
  }
});
recoveryDetailsButton.addEventListener("mouseenter", () => showRecoveryDetails());
recoveryDetailsButton.addEventListener("mouseleave", scheduleRecoveryDetailsHide);
recoveryDetailsButton.addEventListener("focus", () => showRecoveryDetails());
recoveryDetailsButton.addEventListener("blur", scheduleRecoveryDetailsHide);
recoveryPopover.addEventListener("mouseenter", () => window.clearTimeout(recoveryHideTimer));
recoveryPopover.addEventListener("mouseleave", scheduleRecoveryDetailsHide);
recoveryErrorList.addEventListener("scroll", () => {
  const remaining = recoveryErrorList.scrollHeight
    - recoveryErrorList.scrollTop
    - recoveryErrorList.clientHeight;
  if (
    remaining < 48
    && latestRecoveryHistory?.next_cursor
    && !recoveryHistoryRequestActive
  ) {
    void readRecoveryHistory({ loadMore: true });
  }
});
themeButton.addEventListener("click", () => {
  setThemeMenuOpen(themeMenu.hidden);
});
for (const item of themeMenu.querySelectorAll("[data-theme-value]")) {
  item.addEventListener("click", () => {
    applyTheme(item.dataset.themeValue, { persist: true });
    setThemeMenuOpen(false);
    themeButton.focus();
  });
}
document.addEventListener("pointerdown", (event) => {
  if (!event.target.closest?.("#provider-actions-menu, .provider-more-button")) closeProviderActions();
}, true);
window.addEventListener("resize", positionProviderActions);
window.addEventListener("scroll", positionProviderActions, true);
document.addEventListener("click", (event) => {
  if (!event.target.closest(".theme-control")) setThemeMenuOpen(false);
  if (!event.target.closest("#recovery") && !event.target.closest("#recovery-popover")) {
    hideRecoveryDetails({ force: true });
  }
  if (!event.target.closest("#provider-health-popover") && !event.target.closest(".provider-health-toggle")) {
    closeProviderHealthPopover();
  }
  if (!event.target.closest("#active-sessions-popover") && !event.target.closest(".active-badge")) {
    closeActiveSessionsPopover();
  }
  if (!event.target.closest("#usage-history-popover") && !event.target.closest(".provider-token-cell")) {
    closeUsageHistoryPopover();
  }
  if (!event.target.closest("#history-detail-popover") && !event.target.closest(".provider-health-history")) {
    hideHistoryDetail({ force: true });
  }
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !providerActionsMenu.hidden) {
    event.preventDefault();
    closeProviderActions(true);
    return;
  }
  if (event.key === "Escape" && statusUploadModal && !statusUploadModal.hidden) {
    closeStatusUploadModal();
    return;
  }
  if (event.key === "Escape" && !timeRangePopover.hidden) {
    closeTimeRangePopover({ restoreSelection: true });
    return;
  }
  if (event.key === "Escape" && !themeMenu.hidden) {
    setThemeMenuOpen(false);
    themeButton.focus();
  }
  if (event.key === "Escape" && recoveryPopover.classList.contains("show")) {
    hideRecoveryDetails({ force: true });
    recoveryDetailsButton.focus();
  }
  if (event.key === "Escape" && historyDetailPopover.classList.contains("show")) {
    hideHistoryDetail({ force: true });
  } else if (event.key === "Escape" && !sessionRoutePopover.hidden) {
    closeSessionRoutePopover();
    sessionRouteSettingsButton.focus();
  } else if (event.key === "Escape" && activeSessionsPopover.classList.contains("show")) {
    const button = activeSessionsButton;
    closeActiveSessionsPopover();
    button?.focus();
  } else if (event.key === "Escape" && usageHistoryPopover.classList.contains("show")) {
    const button = usageHistoryButton;
    closeUsageHistoryPopover();
    button?.focus();
  } else if (event.key === "Escape" && providerHealthPopover.classList.contains("show")) {
    const button = healthDetailButton;
    closeProviderHealthPopover();
    button?.focus();
  }
});
window.addEventListener("resize", () => {
  if (activeSessionsPopover.classList.contains("show")) positionActiveSessionsPopover();
  if (recoveryPopover.classList.contains("show")) positionRecoveryPopover();
  if (providerHealthPopover.classList.contains("show")) positionProviderHealthPopover();
  if (usageHistoryPopover.classList.contains("show")) positionUsageHistoryPopover();
  hideHistoryDetail({ force: true });
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) {
    void readStatus({ quiet: true, force: true });
    void readDebugStorage();
  }
});
themeMedia.addEventListener("change", () => {
  if (themePreference() === "system") applyTheme("system");
});

async function initialize() {
  await readUiConfig();
  await readRuntimeSettings({ quiet: true });
  restoreView();
  void readDebugStorage();
  window.setInterval(() => {
    if (document.hidden) return;
    const visible = !document.querySelector("#runtime-view").hidden && !document.querySelector("#runtime-forward").hidden;
    if (visible || Date.now() - lastDebugPoll >= 30000) void readDebugStorage();
  }, 5000);
  if (!uiConfig.proxy_url) text("#proxy-url", `${window.location.origin}/v1`);
  applyTheme(themePreference());
  readStatus({ force: true });
  loadUpdateStatus();
  window.setInterval(() => {
    if (document.hidden || !requestActiveItems.length || document.querySelector("#requests-view").hidden) return;
    const now = Date.now();
    requestList.querySelectorAll(".req-line.running").forEach(row => updateRequestClock(row, now));
  }, 1000);
  pollTimer = window.setInterval(() => readStatus({ quiet: true }), 1000);
  healthPollTimer = window.setInterval(
    () => { if (!document.hidden && !document.querySelector("#monitor-view")?.hidden) void readHealthStatus({ quiet: true }); },
    30000,
  );
}

void initialize();
