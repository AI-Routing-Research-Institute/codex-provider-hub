"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const root = path.join(__dirname, "..", "proxy_static");
const classic = fs.readFileSync(path.join(root, "classic", "app.js"), "utf8");
const html = fs.readFileSync(path.join(root, "classic", "index.html"), "utf8");

test("classic conversation limit loads and saves both values and hides unsupported settings", () => {
  const nodes = new Map();
  const context = vm.createContext({
    uiConfig: { features: { conversation_turn_limit: true } },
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
  assert.equal(context.runtimeConversationTurnLimitInput.checked, false);
  for (const enabled of [true, false]) {
    context.renderRuntimeSettings({ conversation_turn_limit_enabled: enabled });
    assert.equal(context.runtimeConversationTurnLimitInput.checked, enabled);
    assert.equal(context.runtimePayloadFromForm().conversation_turn_limit_enabled, enabled);
  }

  delete context.uiConfig.features.conversation_turn_limit;
  assert.equal(context.runtimePayloadFromForm().conversation_turn_limit_enabled, undefined);
  assert.match(html, /id="runtime-conversation-turn-limit-row"[^>]*hidden/);
  assert.match(classic, /querySelector\("#runtime-conversation-turn-limit-row"\)\?\.toggleAttribute\(\s*"hidden",\s*uiConfig.features.conversation_turn_limit !== true/);
});

test("the history toggle defaults off and explains deletion", () => {
  assert.match(html, /限制历史对话至 99 轮/);
  assert.match(html, /默认关闭.*直接删除更早历史.*丢失相应上下文/);
  assert.match(html, /普通与压缩请求均仅发送最近最多 99 轮/);
  assert.match(html, /压缩摘要不包含被删除的早期历史/);
  assert.doesNotMatch(html, /reasoning_history_limit|tool_history_limit|runtime-reasoning-history|runtime-tool-history/);
  assert.doesNotMatch(classic, /reasoning_history_limit|tool_history_limit|runtime-reasoning-history|runtime-tool-history/);
  const toggle = html.match(/<input\b[^>]*\bid="runtime-conversation-turn-limit"[^>]*>/)?.[0] || "";
  assert.match(toggle, /type="checkbox"/);
  assert.doesNotMatch(toggle, /\schecked\b/);
});
