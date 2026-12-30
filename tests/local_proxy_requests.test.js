"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const sourcePath = path.join(__dirname, "..", "proxy_static", "classic", "app.js");
const source = fs.readFileSync(sourcePath, "utf8");
const htmlSource = fs.readFileSync(path.join(__dirname, "..", "proxy_static", "classic", "index.html"), "utf8");
const stylesSource = fs.readFileSync(path.join(__dirname, "..", "proxy_static", "classic", "styles.css"), "utf8");
const start = source.indexOf("function requestRecordKey");
const end = source.indexOf("function populateRequestProviders");
assert.notEqual(start, -1);
assert.notEqual(end, -1);

const context = vm.createContext({});
vm.runInContext(
  `${source.slice(start, end)}\nthis.api = {
    formatRequestDuration,
    formatHistoryTurns,
    requestReasoningEffortLabel,
    requestReasoningEffortView,
    requestResultLabel,
    requestActualProviderLabel,
  };`,
  context,
  { filename: sourcePath },
);

test("formats short and long request durations", () => {
  assert.equal(context.api.formatRequestDuration(420), "420ms");
  assert.equal(context.api.formatRequestDuration(4200), "4.2s");
  assert.equal(context.api.formatRequestDuration(125000), "2:05");
});

test("labels request reasoning effort", () => {
  const label = context.api.requestReasoningEffortLabel;
  for (const value of ["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"]) {
    assert.equal(label(value), value);
    assert.equal(label("  " + value.toUpperCase() + "  "), value);
  }
  for (const value of [undefined, null, "", "  ", 0, false]) assert.equal(label(value), "—");
  assert.equal(label("Custom-Effort"), "Custom-Effort");
  assert.equal(label("<img src=x onerror=alert(1)>"), "<img src=x onerror=alert(1)>");
  assert.equal(label("Ab".repeat(30)), "Ab".repeat(20));
  assert.equal(label("disabled"), "disabled");
  assert.equal(label("disabled", " PERSISTENT "), "persistent ∞");
});

test("history turns show the original count including zero and distinguish missing data", () => {
  assert.equal(context.api.formatHistoryTurns(0), "0 轮");
  assert.equal(context.api.formatHistoryTurns(105), "105 轮");
  for (const value of [undefined, null, false, -1, 1.5, "2"]) {
    assert.equal(context.api.formatHistoryTurns(value), "—");
  }
});

test("ten aligned columns retain model audit, reasoning, duration, details and stop action", () => {
  const studio = fs.readFileSync(path.join(__dirname, "..", "proxy_static", "src", "classic-studio.css"), "utf8");
  const header = htmlSource.slice(htmlSource.indexOf('class="req-head"'), htmlSource.indexOf('id="request-list"'));
  assert.equal(header.match(/<span/g).length, 10);
  assert.match(header, /模型 \/ 推理/);
  assert.match(header, /本次 \/ 累计[\s\S]*历史轮次[\s\S]*Token \/ 缓存/);
  assert.match(source, /turns\.textContent = formatHistoryTurns\(item\.history_turns\)/);
  assert.ok(htmlSource.includes('id="requests-cache"'));
  assert.match(source, /model\.title = \[modelName\.textContent, item\.upstream_model, item\.upstream_response_model\]/);
  assert.match(source, /item\.upstream_model_mismatch[\s\S]*?模型不一致/);
  assert.match(source, /model\.append\(reasoning\)/);
  assert.match(source, /actions\.append\(createStopButton\(item\)\)/);
  assert.match(source, /local-proxy:request-details/);
  assert.match(source, /row\.append\(status, startedAt, session, route, model, duration, turns, token, result, actions\)/);
  assert.match(studio, /\.req-line \.rturn \{ grid-area:turns/);
  assert.match(studio, /\.req-line,\.req-head \{ display:grid;[^}]*grid-template-columns:/);
  assert.match(studio, /\.req-head \.ract/);
  assert.ok(htmlSource.includes('id="requests-prev"') && htmlSource.includes('id="requests-next"'));
});

test("renders session attribution as two safe text lines with legacy fallback", () => {
  const start = source.indexOf('const session = document.createElement("span");', source.indexOf("function renderRequests"));
  const end = source.indexOf("const route = createRequestProviderCell(item);", start);
  assert.notEqual(start, -1);
  assert.notEqual(end, -1);
  function render(item) {
    const document = {
      createElement(tag) {
        return { tag, children: [], append(child) { this.children.push(child); } };
      },
    };
    const domContext = vm.createContext({ item, document });
    vm.runInContext(`${source.slice(start, end)}\nthis.cell = session;`, domContext);
    return domContext.cell;
  }
  const cell = render({ session_name: "未知会话", session_display_name: "主会话", session_label: "子 agent · review", session_tooltip: "主会话 · 直接父会话：中间任务" });
  assert.equal(cell.children.length, 2);
  assert.equal(cell.children[0].textContent, "主会话");
  assert.equal(cell.children[1].textContent, "子 agent · review");
  assert.equal(cell.title, "主会话 · 直接父会话：中间任务");
  const legacy = render({ session_name: "旧接口名称" });
  assert.equal(legacy.children.length, 1);
  assert.equal(legacy.children[0].textContent, "旧接口名称");
  assert.equal(render({}).children[0].textContent, "未知会话");
  const unsafe = render({ session_display_name: '<img src=x onerror=alert(1)>', session_label: '<script>evil</script>' });
  assert.equal(unsafe.children[0].textContent, '<img src=x onerror=alert(1)>');
  assert.equal(unsafe.children[0].innerHTML, undefined);
  assert.equal(unsafe.children[1].innerHTML, undefined);
});

test("session cells truncate long labels", () => {
  const classicStyles = fs.readFileSync(path.join(__dirname, "..", "proxy_static", "src", "classic-studio.css"), "utf8");
  assert.match(source, /request-session-cell twice context/);
  assert.match(classicStyles, /\.twice \{ min-width:0/);
  assert.match(classicStyles, /\.twice small[^{]*\{[^}]*white-space:nowrap; overflow:hidden; text-overflow:ellipsis/);
});

test("request reasoning resolves override, update and original without inferring a client mode", () => {
  const resolve = context.api.requestReasoningEffortView;
  const label = item => resolve(item).label;
  assert.equal(label({ reasoning_effort: "disabled" }), "disabled");
  assert.equal(label({ reasoning_effort: "disabled", reasoning_mode: "persistent" }), "persistent ∞");
  assert.equal(label({ reasoning_effort: "high", reasoning_effort_update: "disabled", reasoning_mode: "persistent" }), "persistent ∞");
  assert.equal(label({ reasoning_effort: "disabled", reasoning_effort_update: "max" }), "max");
  assert.equal(label({ reasoning_effort: "ultra", reasoning_effort_update: "MAX" }), "max");
  assert.equal(label({ reasoning_effort: "ULTRA" }), "ultra");
  assert.equal(label({ reasoning_mode: "persistent" }), "persistent ∞");
  assert.equal(label({ reasoning_effort: "high", reasoning_effort_update: "medium", reasoning_effort_override: " LOW " }), "low");
  assert.equal(label({ reasoning_effort: "high", reasoning_effort_update: "medium", reasoning_effort_override: " " }), "medium");
  assert.equal(label({ reasoning_effort: "high", reasoning_effort_update: null }), "high");
  assert.equal(label({ reasoning_effort: "Custom-Effort" }), "Custom-Effort");
  for (const override of ["none", "low", "medium", "high", "xhigh", "max"]) {
    const view = resolve({ reasoning_effort: "disabled", reasoning_mode: "persistent", reasoning_effort_override: override.toUpperCase() });
    assert.equal(view.label, override);
    assert.equal(view.isPersistent, false);
    assert.equal(view.mode, "");
  }
  assert.equal(resolve({ reasoning_effort_override: "Custom-Effort", reasoning_mode: "persistent" }).label, "Custom-Effort");
  assert.equal(resolve({ reasoning_effort_override: "disabled", reasoning_mode: "persistent" }).isPersistent, false);
  assert.equal(resolve({ reasoning_effort_override: {}, reasoning_mode: "persistent" }).isPersistent, true);
  assert.equal(resolve({ reasoning_mode: " PERSISTENT " }).isPersistent, true);
  assert.equal(label(), "—");
  assert.match(source, /item\.reasoning_tooltip/);
  assert.match(stylesSource, /\.request-reasoning\.is-persistent \{ color:/);
  assert.match(stylesSource, /\[data-theme="dark"\] \.request-reasoning\.is-persistent/);
});

test("request cells use resolved labels and modes while preserving safe text and model audit", () => {
  const start = source.indexOf('const reasoning = document.createElement("small");', source.indexOf("function renderRequests"));
  const end = source.indexOf("model.append(reasoning);", start);
  assert.ok(start > 0 && end > start);
  function render(item) {
    const classes = new Set();
    const cell = { classList: { toggle(name, enabled) { if (enabled) classes.add(name); }, add(name) { classes.add(name); } } };
    const dom = vm.createContext({ item, document: { createElement: () => cell }, requestReasoningEffortView: context.api.requestReasoningEffortView });
    vm.runInContext(source.slice(start, end), dom);
    return { cell, classes };
  }
  const persistent = render({ reasoning_effort: "disabled", reasoning_mode: "persistent" });
  assert.equal(persistent.cell.textContent, "persistent ∞");
  assert.ok(persistent.classes.has("is-persistent"));
  const overridden = render({ reasoning_effort: "disabled", reasoning_mode: "persistent", reasoning_effort_override: "HIGH", reasoning_tooltip: "角色指定" });
  assert.equal(overridden.cell.textContent, "high");
  assert.equal(overridden.cell.title, "角色指定");
  assert.ok(!overridden.classes.has("is-persistent"));
  const unsafe = render({ reasoning_effort: "<img src=x onerror=alert(1)>" });
  assert.equal(unsafe.cell.textContent, "<img src=x onerror=alert(1)>");
  assert.equal(unsafe.cell.innerHTML, undefined);
  assert.equal(render({ reasoning_effort: "max", upstream_model_mismatch: true }).cell.textContent, "max · 模型不一致");
  assert.equal(render({ model: "client", reasoning_effort: "ultra", upstream_model: "mapped" }).cell.textContent, "ultra → mapped");
});

test("the request list shows the stream failure and retains the detailed error", () => {
  const failed = {
    succeeded: false,
    status_code: 200,
    error_kind: "upstream_error",
    error_summary: "Upstream access forbidden",
    failure_label: "200 · 上游拒绝访问",
  };
  assert.equal(context.api.requestResultLabel(failed), failed.failure_label);
  assert.match(source, /item\.error_summary \|\| result\.textContent/);
  const retrying = { ...failed, state: "running", outcome: "retrying", retry_count: 5 };
  assert.equal(context.api.requestResultLabel(retrying), "第 6 次尝试");
});

test("labels running, successful, and failed request results", () => {
  assert.equal(
    context.api.requestResultLabel({ state: "running", phase: "connecting" }),
    "连接上游",
  );
  assert.equal(
    context.api.requestResultLabel({ state: "running", phase: "waiting_first_chunk" }),
    "等待首包",
  );
  assert.equal(
    context.api.requestResultLabel({ state: "running", outcome: "receiving" }),
    "接收中",
  );
  assert.equal(
    context.api.requestResultLabel({ state: "running", outcome: "retrying", retry_count: 2 }),
    "第 3 次尝试",
  );
  assert.equal(
    context.api.requestResultLabel({ succeeded: true, status_code: 200 }),
    "200",
  );
  assert.equal(
    context.api.requestResultLabel({ succeeded: false, error_summary: "响应流中断" }),
    "响应流中断",
  );
  assert.equal(
    context.api.requestResultLabel({
      succeeded: false,
      error_kind: "client_disconnected",
      error_summary: "客户端在响应完成前断开连接",
    }),
    "客户端取消",
  );
  assert.equal(
    context.api.requestResultLabel({
      succeeded: false,
      error_kind: "session_superseded",
      error_summary: "已由同会话新请求接管",
    }),
    "同会话新请求接管",
  );
  assert.match(source, /\["client_disconnected", "session_superseded"\]/);
  assert.match(source, /const CONTROL_REQUEST_TIMEOUT_MS = 8_000/);
  assert.match(source, /async function fetchControl\(/);
  assert.match(source, /本地中转响应超时，请检查服务是否卡住/);
  assert.match(source, /stream_idle_timeout: "上游长时间无数据"/);
  assert.match(source, /runtime-response-headers-timeout/);
  assert.match(source, /runtime-stream-idle-timeout/);
  assert.match(source, /upstream_response_headers_timeout_seconds/);
  assert.match(source, /upstream_stream_idle_timeout_seconds/);
});
test("keeps the actual provider visible in each request row", () => {
  assert.equal(
    context.api.requestActualProviderLabel({ state: "running", provider_name: "公司" }),
    "正在使用 · 公司",
  );
  assert.equal(
    context.api.requestActualProviderLabel({ state: "failed", provider_name: "zzzcoding" }),
    "zzzcoding",
  );
  assert.doesNotMatch(source, /request-route-select|claimRequestRouteControl/);
});
test("opens the request page without provider or status filters", () => {
  const openStart = source.indexOf("function openAllRequests");
  const openEnd = source.indexOf("function switchView");
  assert.notEqual(openStart, -1);
  assert.notEqual(openEnd, -1);
  const openSource = source.slice(openStart, openEnd);
  assert.match(openSource, /requestProvider\.value = ""/);
  assert.match(openSource, /requestStatus\.value = "all"/);
  assert.doesNotMatch(source, /悬停查看会话，点击进入请求页/);
});
test("labels duplicate routed sessions without exposing thread ids", () => {
  const start = source.indexOf("function sessionRouteOptionLabel");
  const end = source.indexOf("function renderSessionRouteProviders");
  assert.notEqual(start, -1);
  assert.notEqual(end, -1);
  const routeContext = vm.createContext({});
  vm.runInContext(
    `function formatRetryTime() { return "16:55:57"; }\n${source.slice(start, end)}\nthis.label = sessionRouteOptionLabel;`,
    routeContext,
    { filename: sourcePath },
  );

  assert.equal(
    routeContext.label({ name: "设备打卡", active: false, updated_at: 1 }, 2, 2),
    "设备打卡 · 会话 2/2 · 16:55:57",
  );
  assert.doesNotMatch(
    routeContext.label({ name: "设备打卡", active: false, updated_at: 1 }, 1, 1),
    /thread|session_key/i,
  );
});

test("throttles session route refreshes and keeps cached items while refreshing", () => {
  const start = source.indexOf("async function readSessionRoutes");
  const end = source.indexOf("function openSessionRoutePopover");
  assert.notEqual(start, -1);
  assert.notEqual(end, -1);
  const readSource = source.slice(start, end);

  assert.match(source, /const SESSION_ROUTE_CACHE_MS = 60_000/);
  assert.match(readSource, /if \(sessionRouteLoading\) return/);
  assert.match(readSource, /Date\.now\(\) - sessionRouteLastReadAt < SESSION_ROUTE_CACHE_MS/);
  assert.match(readSource, /if \(!hadItems\) sessionRouteItems = \[\]/);
  assert.match(source, /readSessionRoutes\(\{ quiet: true, force: true \}\)/);
});

test("serializes status polling and pauses hidden control tabs", () => {
  const start = source.indexOf("async function readStatus");
  const end = source.indexOf("async function readHealthStatus");
  assert.notEqual(start, -1);
  assert.notEqual(end, -1);
  const readStatusSource = source.slice(start, end);

  assert.match(source, /let statusRequestActive = false/);
  assert.match(
    readStatusSource,
    /controlRequestActive \|\| statusRequestActive \|\| \(!force && document\.hidden\)/,
  );
  assert.match(readStatusSource, /statusRequestActive = true/);
  assert.match(readStatusSource, /finally \{\s*statusRequestActive = false/);
  assert.match(source, /document\.addEventListener\("visibilitychange"/);
  assert.match(source, /readStatus\(\{ quiet: true, force: true \}\)/);
});

test("renders quiet request refreshes only after fresh data arrives", () => {
  const requestStart = source.indexOf("async function readRequests");
  const requestEnd = source.indexOf("function openAllRequests");
  const statusStart = source.indexOf("function renderStatus");
  const statusEnd = source.indexOf("async function readStatus");
  assert.notEqual(requestStart, -1);
  assert.notEqual(requestEnd, -1);
  assert.notEqual(statusStart, -1);
  assert.notEqual(statusEnd, -1);

  const beforeFetch = source.slice(requestStart, source.indexOf("await fetchControl(", requestStart));
  assert.deepEqual(beforeFetch.match(/.*renderRequests\(\);/g)?.map(line => line.trim()), ["if (!quiet) renderRequests();"]);
  assert.doesNotMatch(source.slice(statusStart, statusEnd), /renderRequests\(\)/);
});

test("request pagination crosses an API cursor without extra scroll containers", async () => {
  const api = { requestPage: 5, requestActiveItems: [0, 1], requestHistoryItems: Array.from({ length: 50 }, (_, i) => i + 2),
    REQUESTS_PER_PAGE: 8, requestTotalCount: 65, requestNextCursor: 'page2', requestLoading: false,
    requestError: null, requestSequence: 0, window: { innerWidth: 1200 }, renderRequests() {},
    async readRequests(options) {
      assert.equal(options.loadMore, true);
      this.requestSequence++;
      this.requestHistoryItems.push(...Array.from({ length: 13 }, (_, i) => i + 52));
      this.requestNextCursor = null;
    } };
  api.readRequests = api.readRequests.bind(api);
  vm.createContext(api);
  vm.runInContext(source.slice(source.indexOf("function pageSlice"), source.indexOf("function renderRequests()")), api);
  const shown = () => Array.from(api.pageSlice([...api.requestActiveItems, ...api.requestHistoryItems], api.requestPage, 8));
  await api.moveRequestPage(1);
  assert.deepEqual(shown(), [48, 49, 50, 51, 52, 53, 54, 55]);
  assert.equal(api.requestSequence, 1);
  await api.moveRequestPage(1);
  await api.moveRequestPage(1);
  assert.deepEqual(shown(), [64]);
  await api.moveRequestPage(1);
  assert.equal(api.requestPage, 8);
  await api.moveRequestPage(-1);
  assert.equal(api.requestPage, 7);
  api.requestPage = 0;
  await api.moveRequestPage(-1);
  assert.equal(api.requestPage, 0);
  assert.doesNotMatch(source, /(?:requestList|requestTableShell)\.addEventListener\("scroll"/);
});

test("uses route-aware draining request counts", () => {
  const start = source.indexOf("const drainingProviders");
  const end = source.indexOf("renderProviderList();", start);
  assert.notEqual(start, -1);
  assert.notEqual(end, -1);
  const drainingSource = source.slice(start, end);

  assert.match(drainingSource, /provider\.draining_requests/);
  assert.doesNotMatch(drainingSource, /!provider\.current/);
  assert.doesNotMatch(drainingSource, /provider\.active_requests/);
});

test("deduplicates active session names for the provider hover list", () => {
  const activeStart = source.indexOf("function activeSessionNames");
  const activeEnd = source.indexOf("function renderActiveSessionsPopover");
  assert.notEqual(activeStart, -1);
  assert.notEqual(activeEnd, -1);
  const activeContext = vm.createContext({});
  vm.runInContext(
    `${source.slice(activeStart, activeEnd)}\nthis.activeSessionNames = activeSessionNames;`,
    activeContext,
    { filename: sourcePath },
  );

  assert.deepEqual(
    Array.from(activeContext.activeSessionNames({
      active_sessions: [
        { name: "设备打卡" },
        { name: "设备打卡" },
        { name: "Codex服务可用检测" },
      ],
    })),
    ["设备打卡", "Codex服务可用检测"],
  );
});

test("a cursor fetch supersedes a quiet poll without losing a click or rows", async () => {
  const pending = [];
  const api = {
    requestList: {}, requestPage: 5, requestActiveItems: [0, 1],
    requestHistoryItems: Array.from({ length: 50 }, (_, i) => i + 2),
    REQUESTS_PER_PAGE: 8, requestTotalCount: 65, requestNextCursor: "page2", requestLoadedMore: false,
    requestLoading: false, requestRefreshing: false, requestSequence: 0, requestError: null,
    requestStatus: { value: "all" }, requestProvider: {}, requestSource: {}, requestQuery: { value: "" },
    window: { innerWidth: 1200 }, document: { querySelector: () => ({}) },
    renderRequests() {}, readRequestSources() {}, requestRecordKey: x => x,
    timeRangeParams: () => new URLSearchParams(), controlUrl: x => x,
    fetchControl: url => new Promise(resolve => pending.push({ url, send: payload => resolve({ ok: true, json: async () => payload }) })),
  };
  vm.createContext(api);
  vm.runInContext(source.slice(source.indexOf("function pageSlice"), source.indexOf("function renderRequests()")) +
    source.slice(source.indexOf("async function readRequests("), source.indexOf("function openAllRequests(")), api);
  const poll = api.readRequests({ quiet: true, refresh: true });
  assert.equal(api.requestRefreshing, true);
  const change = api.moveRequestPage(1);
  await api.moveRequestPage(1);
  assert.equal(pending.length, 2);
  assert.match(pending[1].url, /cursor=page2/);
  pending[1].send({ items: Array.from({ length: 13 }, (_, i) => i + 52), total_count: 65 });
  await change;
  pending[0].send({ items: [100], total_count: 1 });
  await poll;
  assert.equal(api.requestPage, 6);
  assert.equal(api.requestHistoryItems.length, 63);
  assert.equal(api.requestTotalCount, 65);
  assert.equal(api.requestLoading, false);
});
