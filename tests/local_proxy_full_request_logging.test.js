"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const root = path.join(__dirname, "..", "proxy_static");
const classic = fs.readFileSync(path.join(root, "classic", "app.js"), "utf8");
const html = fs.readFileSync(path.join(root, "classic", "index.html"), "utf8");

test("classic full logging loads and saves both values and hides unsupported settings", () => {
  const nodes = new Map();
  const context = vm.createContext({
    uiConfig: { features: { full_request_logging: true } },
    document: { querySelector: selector => {
      if (!nodes.has(selector)) nodes.set(selector, { classList: { toggle() {} }, lastChild: {}, toggleAttribute() {}, dataset: {} });
      return nodes.get(selector);
    } },
    latestStatus: null, latestRuntimeSettings: null, savedRuntime: null,
    runtimeMenuPosition: {}, updateViewOverflow() {},
    runtimeForm: { querySelectorAll: () => [] }, runtimeSnapshot: () => "[]", setFormStatus() {},
    window: { location: { origin: "http://localhost" } }, text() {},
    runtimeHealthUrlInput: { value: "" }, runtimePortInput: { value: "17890" },
    runtimeDatabaseInput: { value: "source.db" },
    runtimeResponseHeadersTimeoutInput: {}, runtimeResponseHeadersTimeoutMinutesInput: {},
    runtimeStreamIdleTimeoutInput: {}, runtimeStreamIdleTimeoutMinutesInput: {},
    runtimeLanAccessInput: {}, runtimeDeepseekCompatibilityInput: {}, runtimeConversationTurnLimitInput: {}, runtimeFullRequestLoggingInput: {},
    runtimeShowLaunchCommandInput: {}, runtimeShowStatusUploadInput: {}, runtimeShowMonitorManagementInput: { checked: true },
    timeoutSecondsFromEditor: () => 300, setTimeoutEditor() {},
  });
  const functions = classic.slice(classic.indexOf("function runtimePayloadFromForm()"), classic.indexOf("async function responseDetail("));
  vm.runInContext(functions, context);
  context.renderRuntimeSettings({});
  assert.equal(context.runtimeFullRequestLoggingInput.checked, false);
  for (const enabled of [true, false]) {
    context.renderRuntimeSettings({ full_request_logging_enabled: enabled });
    assert.equal(context.runtimeFullRequestLoggingInput.checked, enabled);
    assert.equal(context.runtimePayloadFromForm().full_request_logging_enabled, enabled);
  }
  delete context.uiConfig.features.full_request_logging;
  assert.equal(context.runtimePayloadFromForm().full_request_logging_enabled, undefined);
  assert.match(html, /id="runtime-full-request-logging-row"[^>]*hidden/);
  assert.match(classic, /querySelector\("#runtime-full-request-logging-row"\)\?\.toggleAttribute\(\s*"hidden",\s*uiConfig.features.full_request_logging !== true/);
  assert.match(html, /默认关闭以减少开销/);
});

function storageContext() {
  const nodes = new Map();
  function node(id) {
    if (!nodes.has(id)) nodes.set(id, {
      dataset: {},
      setAttribute(name, value) { this[name] = value; },
      removeAttribute(name) { delete this[name]; },
    });
    return nodes.get(id);
  }
  const context = vm.createContext({
    uiConfig: { service_id: "claude", features: { full_request_logging: true } },
    document: { querySelector: node },
    text: (id, value) => { node(id).textContent = value; },
    latestRuntimeSettings: { full_request_logging_enabled: true },
    runtimeFullRequestLoggingInput: { checked: false },
    controlUrl: suffix => "/control/claude" + suffix,
    CONTROL_HEADER: { "X-Local-Proxy-Control": "1" },
    responseDetail: async response => response.message,
    showToast() {},
  });
  vm.runInContext(classic.slice(classic.indexOf("let latestDebugStorage = null;"), classic.indexOf("async function readRuntimeSettings(")), context);
  const GiB = 1024 ** 3;
  const normal = { size_bytes: 16 * 1024 ** 2, free_bytes: 40 * GiB, max_body_bytes: 16 * 1024 ** 2,
    max_queue_bytes: 64 * 1024 ** 2, size_level: "normal", can_clear: true, paused: false,
    pause_below_bytes: 5 * GiB, resume_at_bytes: 8 * GiB, skipped_requests: 0, interrupted_requests: 0 };
  node("#runtime-view").hidden = true;
  node("#runtime-forward").hidden = true;
  const runtime = node('[data-view="runtime"]');
  const forward = node('[data-runtime-tab="forward"]');
  return { context, node, normal, GiB, runtime, forward };
}

test("storage thresholds, disk pause and recovery are visible without modifying pending settings", () => {
  const { context, node, normal, GiB, runtime, forward } = storageContext();
  for (const [level, threshold] of [["warning", 1], ["high", 5], ["critical", 10]]) {
    context.renderDebugStorage({ ...normal, size_level: level, size_bytes: threshold * GiB });
    assert.equal(node("#debug-size").textContent, threshold + " GiB");
    assert.ok(node("#debug-notice").textContent.includes(threshold + " GiB"));
    assert.equal(runtime.dataset.debugAlert, threshold === 10 ? "warning" : undefined);
    assert.equal(forward.dataset.debugAlert, undefined);
  }
  context.renderDebugStorage({ ...normal, low_space: true, free_bytes: 5 * GiB });
  assert.match(node("#debug-notice").textContent, /不足 5 GiB/);
  assert.equal(runtime.dataset.debugAlert, "warning");
  node("#runtime-view").hidden = false;
  context.renderDebugStorage({ ...normal, paused: true, paused_at: 100, free_bytes: 4 * GiB,
    skipped_requests: 3, interrupted_requests: 2 });
  assert.match(node("#debug-notice").textContent, /暂停完整日志.*跳过 3 个请求.*2 条记录不完整.*照常转发.*8 GiB/);
  assert.equal(forward.dataset.debugAlert, "error");
  assert.equal(runtime.dataset.debugAlert, undefined);
  context.renderDebugStorage(normal);
  assert.equal(node("#debug-notice").hidden, true);
  assert.equal(forward.dataset.debugAlert, undefined);
  assert.equal(forward["aria-description"], undefined);
  assert.equal(runtime.title, undefined);
  assert.equal(node("#debug-body-limit").textContent, "16 MiB");
  assert.equal(node("#debug-queue-limit").textContent, "64 MiB");
  assert.equal(context.runtimeFullRequestLoggingInput.checked, false);
  assert.equal(context.latestRuntimeSettings.full_request_logging_enabled, true);
});

test("one log indicator follows navigation immediately, even while an older poll is pending", async () => {
  const { context, node, normal, runtime, forward, GiB } = storageContext();
  const large = { ...normal, size_level: "critical", size_bytes: 18 * GiB };
  const indicators = () => [runtime.dataset.debugAlert, forward.dataset.debugAlert];
  context.renderDebugStorage(large);
  assert.deepEqual(indicators(), ["warning", undefined]);
  let resolvePoll;
  context.fetchControl = () => new Promise(resolve => { resolvePoll = resolve; });
  const poll = context.readDebugStorage();
  node("#runtime-view").hidden = false;
  context.syncDebugIndicators();
  assert.deepEqual(indicators(), [undefined, "warning"]);
  assert.equal(runtime.title, undefined);
  assert.match(forward["aria-description"], /10 GiB/);
  node("#runtime-forward").hidden = false;
  context.syncDebugIndicators();
  assert.deepEqual(indicators(), [undefined, undefined]);
  resolvePoll({ ok: true, json: async () => ({ ...large, last_error: "日志写入失败" }) });
  await poll;
  assert.deepEqual(indicators(), [undefined, undefined]);
  assert.equal(forward.title, undefined);
  assert.equal(node("#runtime-request-debug-error").textContent, "日志写入失败");
  node("#runtime-view").hidden = true;
  context.syncDebugIndicators();
  assert.deepEqual(indicators(), ["error", undefined]);
  assert.equal(runtime.title, "日志写入失败");
  context.renderDebugStorage(normal);
  assert.deepEqual(indicators(), [undefined, undefined]);
  assert.equal(runtime.title, undefined);
});

test("clearing requires confirmation, stays protocol-local and ignores older poll replies", async () => {
  const { context, node, normal } = storageContext();
  context.renderDebugStorage(normal);
  const calls = [];
  let resolvePoll;
  context.fetchControl = (url, options) => {
    calls.push({url, options});
    if (options.method === "POST") return {ok: true, json: async () => ({...normal, size_bytes: 0, can_clear: false})};
    return new Promise(resolve => { resolvePoll = resolve; });
  };
  context.confirmProviderChange = async title => {
    assert.match(title, /Claude/);
    return false;
  };
  await context.clearDebugStorage();
  assert.equal(calls.length, 0);
  const pending = context.readDebugStorage();
  context.confirmProviderChange = async () => true;
  await context.clearDebugStorage();
  assert.equal(calls.length, 2);
  assert.equal(calls[0].url, "/control/claude/api/request-debug/storage");
  assert.equal(calls[1].url, "/control/claude/api/request-debug/clear");
  assert.equal(calls[1].options.headers["X-Local-Proxy-Control"], "1");
  assert.deepEqual(JSON.parse(calls[1].options.body), {confirm: true});
  resolvePoll({ok: true, json: async () => normal});
  await pending;
  assert.equal(node("#debug-clear").disabled, true);
  assert.equal(node("#debug-size").textContent, "0 B");
  assert.equal(node("#debug-written").textContent, "暂无记录");
  assert.equal(context.runtimeFullRequestLoggingInput.checked, false);
});

test("storage polling skips inactive pages and disables clearing on read errors", async () => {
  const {context, node, normal, runtime} = storageContext();
  let reads = 0;
  context.fetchControl = async () => { reads++; return {ok: false, message: "读取失败"}; };
  context.document.hidden = true;
  await context.readDebugStorage();
  context.document.hidden = false;
  context.uiConfig.features.full_request_logging = false;
  await context.readDebugStorage();
  assert.equal(reads, 0);
  context.uiConfig.features.full_request_logging = true;
  context.renderDebugStorage({ ...normal, low_space: true });
  assert.equal(runtime.dataset.debugAlert, "warning");
  await context.readDebugStorage();
  assert.equal(reads, 1);
  assert.equal(runtime.dataset.debugAlert, undefined);
  assert.equal(runtime["aria-description"], undefined);
  assert.equal(node("#debug-clear").disabled, true);
  assert.equal(node("#debug-notice").textContent, "读取失败");
});
