"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const root = path.join(__dirname, "..", "proxy_static");
const classic = fs.readFileSync(path.join(root, "classic", "app.js"), "utf8");
const html = fs.readFileSync(path.join(root, "classic", "index.html"), "utf8");
const vue = fs.readFileSync(path.join(root, "src", "components", "RuntimeView.vue"), "utf8");

test("classic conversation limit loads and saves both values and hides unsupported settings", () => {
  const nodes = new Map();
  const context = vm.createContext({
    uiConfig: { features: { conversation_turn_limit: true } },
    document: { querySelector: selector => {
      if (!nodes.has(selector)) nodes.set(selector, { classList: { toggle() {} }, lastChild: {}, toggleAttribute() {}, dataset: {} });
      return nodes.get(selector);
    } },
    latestStatus: null, latestRuntimeSettings: null, savedRuntime: null,
    runtimeForm: { querySelectorAll: () => [] }, runtimeSnapshot: () => "[]", setFormStatus() {},
    window: { location: { origin: "http://localhost" } }, text() {},
    runtimeHealthUrlInput: { value: "" }, runtimePortInput: { value: "17890" },
    runtimeDatabaseInput: { value: "source.db" }, runtimeConsoleUiInputs: [{ checked: true, value: "classic" }],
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

test("Vue conversation limit loads persisted state and saves only for Codex capability", async () => {
  const script = vue.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  for (const supported of [true, false]) {
    const sent = [];
    let persisted = true;
    const context = vm.createContext({
      ref: value => ({ value }), computed: fn => ({ get value() { return fn(); } }), onMounted() {},
      defineProps: () => ({ config: { features: { conversation_turn_limit: supported } } }),
      defineEmits: () => () => {},
      jsonOptions: (method, body) => ({ method, body }),
      controlFetch: async (url, options) => {
        if (!options) return url === "/api/update" ? {} : {
          conversation_turn_limit_enabled: persisted,
          upstream_response_headers_timeout_seconds: 120,
          upstream_stream_idle_timeout_seconds: 120,
        };
        sent.push(options.body);
        persisted = options.body.conversation_turn_limit_enabled;
        return { ...options.body, configured_port: options.body.port };
      },
    });
    vm.runInContext(`${script}\nthis.runtime = { settings, saveSettings, loadSettings, message };`, context);
    assert.equal(context.runtime.settings.value.conversation_turn_limit_enabled, false);
    await context.runtime.loadSettings();
    assert.equal(context.runtime.settings.value.conversation_turn_limit_enabled, true);
    for (const enabled of [false, true, false]) {
      context.runtime.settings.value.conversation_turn_limit_enabled = enabled;
      await context.runtime.saveSettings();
      assert.equal(context.runtime.message.value, "运行设置已保存。");
      assert.equal(sent.at(-1).conversation_turn_limit_enabled, supported ? enabled : undefined);
    }
  }
  assert.match(vue, /v-if="config.features\?\.conversation_turn_limit"/);
  assert.match(vue, /v-model="settings.conversation_turn_limit_enabled"/);
});

test("both interfaces offer a single default-off history toggle and explain deletion", () => {
  for (const source of [html, vue]) {
    assert.match(source, /限制历史对话至 99 轮/);
    assert.match(source, /默认关闭.*直接删除更早历史.*丢失相应上下文/);
    assert.match(source, /普通与压缩请求均仅发送最近最多 99 轮/);
    assert.match(source, /压缩摘要不包含被删除的早期历史/);
    assert.doesNotMatch(source, /reasoning_history_limit|tool_history_limit|runtime-reasoning-history|runtime-tool-history/);
  }
  assert.doesNotMatch(classic, /reasoning_history_limit|tool_history_limit|runtime-reasoning-history|runtime-tool-history/);
  const toggle = html.match(/<input\b[^>]*\bid="runtime-conversation-turn-limit"[^>]*>/)?.[0] || "";
  assert.match(toggle, /type="checkbox"/);
  assert.doesNotMatch(toggle, /\schecked\b/);
});
