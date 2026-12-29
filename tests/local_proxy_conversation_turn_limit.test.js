"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const root = path.join(__dirname, "..", "proxy_static");
const classic = fs.readFileSync(path.join(root, "classic", "app.js"), "utf8");
const html = fs.readFileSync(path.join(root, "classic", "index.html"), "utf8");

test("history limit loads old settings, edits both modes and hides unsupported settings", () => {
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
    runtimeTurnCount: {}, runtimeTurnMode: {},
    runtimeShowLaunchCommandInput: {}, runtimeShowStatusUploadInput: {}, runtimeShowMonitorManagementInput: { checked: true },
    timeoutSecondsFromEditor: () => 300, setTimeoutEditor() {},
  });
  const functions = classic.slice(classic.indexOf("function runtimePayloadFromForm()"), classic.indexOf("async function responseDetail("));
  vm.runInContext(functions, context);
  context.renderRuntimeSettings({});
  assert.equal(context.runtimeConversationTurnLimitInput.checked, false);
  assert.equal(context.runtimeTurnCount.value, "99");
  assert.equal(context.runtimeTurnMode.value, "delete");
  for (const enabled of [true, false]) {
    context.renderRuntimeSettings({ conversation_turn_limit_enabled: enabled });
    assert.equal(context.runtimeConversationTurnLimitInput.checked, enabled);
    assert.equal(context.runtimePayloadFromForm().conversation_turn_limit_enabled, enabled);
    assert.equal(nodes.get("#runtime-turn-count-row").hidden, !enabled);
    assert.equal(nodes.get("#runtime-turn-mode-row").hidden, !enabled);
    assert.equal(context.runtimeTurnCount.disabled, !enabled);
    assert.equal(context.runtimeTurnMode.disabled, !enabled);
  }
  context.renderRuntimeSettings({
    conversation_turn_limit_enabled: true, conversation_turn_limit_count: 7, conversation_turn_limit_mode: "compact",
  });
  const hint = nodes.get("#runtime-turn-hint");
  assert.match(hint.textContent, /历史达到 6 轮.*Codex 压缩.*客户端统计可能偏高/);
  assert.match(hint.textContent, /7 天内.*修正.*本地日志/);
  assert.equal(context.runtimePayloadFromForm().conversation_turn_limit_count, 7);
  assert.equal(context.runtimePayloadFromForm().conversation_turn_limit_mode, "compact");
  context.runtimeTurnCount.value = "99";
  context.syncTurnLimitEditor();
  assert.match(hint.textContent, /历史达到 98 轮/);
  context.runtimeTurnMode.value = "delete";
  context.syncTurnLimitEditor();
  assert.equal(context.runtimePayloadFromForm().conversation_turn_limit_mode, "delete");
  assert.match(hint.textContent, /只发送最近 99 轮.*丢失/);
  context.runtimeTurnCount.value = "";
  context.syncTurnLimitEditor();
  assert.match(hint.textContent, /整数/);
  context.runtimeConversationTurnLimitInput.checked = false;
  context.syncTurnLimitEditor();
  assert.equal(context.runtimePayloadFromForm().conversation_turn_limit_count, 7);

  delete context.uiConfig.features.conversation_turn_limit;
  assert.equal(context.runtimePayloadFromForm().conversation_turn_limit_enabled, undefined);
  assert.equal(context.runtimePayloadFromForm().conversation_turn_limit_count, undefined);
  assert.equal(context.runtimePayloadFromForm().conversation_turn_limit_mode, undefined);
  assert.match(html, /id="runtime-conversation-turn-limit-row"[^>]*hidden/);
  assert.match(classic, /querySelector\("#runtime-conversation-turn-limit-row"\)\?\.toggleAttribute\(\s*"hidden",\s*uiConfig.features.conversation_turn_limit !== true/);
});

test("history controls default off and use an integer input and the settings picker", () => {
  assert.match(html, /限制历史对话轮次.*工具往返.*默认关闭/);
  assert.match(html, /id="runtime-turn-count" type="number" min="1".*step="1".*value="99" required disabled/);
  assert.match(html, /data-picker="setting" id="runtime-turn-mode"/);
  assert.match(html, /value="compact">自动压缩/);
  assert.match(html, /value="delete" selected>自动删除/);
  assert.doesNotMatch(html, /reasoning_history_limit|tool_history_limit|runtime-reasoning-history|runtime-tool-history/);
  assert.doesNotMatch(classic, /reasoning_history_limit|tool_history_limit|runtime-reasoning-history|runtime-tool-history/);
  const toggle = html.match(/<input\b[^>]*\bid="runtime-conversation-turn-limit"[^>]*>/)?.[0] || "";
  assert.match(toggle, /type="checkbox"/);
  assert.doesNotMatch(toggle, /\schecked\b/);
});
