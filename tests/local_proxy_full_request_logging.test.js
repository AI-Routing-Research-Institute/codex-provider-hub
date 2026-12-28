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
