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

test("classic reasoning limit loads and saves both values and hides unsupported settings", () => {
  const nodes = new Map();
  const context = vm.createContext({
    uiConfig: { features: { reasoning_history_limit: true } },
    document: { querySelector: selector => {
      if (!nodes.has(selector)) nodes.set(selector, { classList: { toggle() {} }, lastChild: {} });
      return nodes.get(selector);
    } },
    latestStatus: null,
    runtimeHealthUrlInput: { value: "" }, runtimePortInput: { value: "17890" },
    runtimeDatabaseInput: { value: "source.db" }, runtimeConsoleUiInputs: [{ checked: true, value: "classic" }],
    runtimeResponseHeadersTimeoutInput: {}, runtimeResponseHeadersTimeoutMinutesInput: {},
    runtimeStreamIdleTimeoutInput: {}, runtimeStreamIdleTimeoutMinutesInput: {},
    runtimeDeepseekCompatibilityInput: {}, runtimeReasoningHistoryLimitInput: {}, runtimeToolHistoryLimitInput: {}, runtimeFullRequestLoggingInput: {},
    runtimeShowLaunchCommandInput: {}, runtimeShowStatusUploadInput: {},
    timeoutSecondsFromEditor: () => 300, setTimeoutEditor() {},
  });
  const functions = classic.slice(classic.indexOf("function runtimePayloadFromForm()"), classic.indexOf("async function responseDetail("));
  vm.runInContext(functions, context);
  context.renderRuntimeSettings({});
  assert.equal(context.runtimeReasoningHistoryLimitInput.checked, false);
  for (const enabled of [true, false]) {
    context.renderRuntimeSettings({ reasoning_history_limit_enabled: enabled });
    assert.equal(context.runtimeReasoningHistoryLimitInput.checked, enabled);
    assert.equal(context.runtimePayloadFromForm().reasoning_history_limit_enabled, enabled);
  }
  delete context.uiConfig.features.reasoning_history_limit;
  assert.equal(context.runtimePayloadFromForm().reasoning_history_limit_enabled, undefined);
  assert.match(html, /id="runtime-reasoning-history-limit-row"[^>]*hidden/);
  assert.match(classic, /querySelector\("#runtime-reasoning-history-limit-row"\)\?\.toggleAttribute\(\s*"hidden",\s*uiConfig.features.reasoning_history_limit !== true/);
  assert.match(html, /最近 300 项历史推理/);
});

test("Vue reasoning limit loads persisted state and saves only for Codex capability", async () => {
  const script = vue.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  for (const supported of [true, false]) {
    const sent = [];
    let persisted = true;
    const context = vm.createContext({
      ref: value => ({ value }), computed: fn => ({ get value() { return fn(); } }), onMounted() {},
      defineProps: () => ({ config: { features: { reasoning_history_limit: supported } } }),
      defineEmits: () => () => {},
      jsonOptions: (method, body) => ({ method, body }),
      controlFetch: async (url, options) => {
        if (!options) return url === "/api/update" ? {} : {
          reasoning_history_limit_enabled: persisted,
          upstream_response_headers_timeout_seconds: 120,
          upstream_stream_idle_timeout_seconds: 120,
        };
        sent.push(options.body);
        persisted = options.body.reasoning_history_limit_enabled;
        return { ...options.body, configured_port: options.body.port };
      },
    });
    vm.runInContext(`${script}\nthis.runtime = { settings, saveSettings, loadSettings, message };`, context);
    assert.equal(context.runtime.settings.value.reasoning_history_limit_enabled, false);
    await context.runtime.loadSettings();
    assert.equal(context.runtime.settings.value.reasoning_history_limit_enabled, true);
    for (const enabled of [false, true, false]) {
      context.runtime.settings.value.reasoning_history_limit_enabled = enabled;
      await context.runtime.saveSettings();
      assert.equal(context.runtime.message.value, "运行设置已保存。");
      assert.equal(sent.at(-1).reasoning_history_limit_enabled, supported ? enabled : undefined);
    }
  }
  assert.match(vue, /v-if="config.features\?\.reasoning_history_limit"/);
  assert.match(vue, /v-model="settings.reasoning_history_limit_enabled"/);
});
