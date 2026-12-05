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

test("classic tool limit loads and saves both values and hides unsupported settings", () => {
  const nodes = new Map();
  const context = vm.createContext({
    uiConfig: { features: { tool_history_limit: true } },
    document: { querySelector: selector => {
      if (!nodes.has(selector)) nodes.set(selector, { classList: { toggle() {} }, lastChild: {} });
      return nodes.get(selector);
    } },
    latestStatus: null,
    runtimeHealthUrlInput: { value: "" }, runtimePortInput: { value: "17890" },
    runtimeDatabaseInput: { value: "source.db" }, runtimeConsoleUiInputs: [{ checked: true, value: "classic" }],
    runtimeResponseHeadersTimeoutInput: {}, runtimeResponseHeadersTimeoutMinutesInput: {},
    runtimeStreamIdleTimeoutInput: {}, runtimeStreamIdleTimeoutMinutesInput: {},
    runtimeDeepseekCompatibilityInput: {}, runtimeReasoningHistoryLimitInput: {}, runtimeToolHistoryLimitInput: {}, runtimeFullRequestLoggingInput: {}, runtimeReasoningHistoryCountInput: {}, runtimeToolHistoryCountInput: {},
    runtimeShowLaunchCommandInput: {}, runtimeShowStatusUploadInput: {},
    timeoutSecondsFromEditor: () => 300, setTimeoutEditor() {},
  });
  const functions = classic.slice(classic.indexOf("function runtimePayloadFromForm()"), classic.indexOf("async function responseDetail("));
  vm.runInContext(functions, context);
  context.renderRuntimeSettings({});
  assert.equal(context.runtimeToolHistoryLimitInput.checked, false);
  assert.equal(context.runtimeToolHistoryCountInput.value, "85");
  assert.equal(context.runtimeToolHistoryCountInput.disabled, true);
  for (const enabled of [true, false]) {
    context.renderRuntimeSettings({ tool_history_limit_enabled: enabled });
    assert.equal(context.runtimeToolHistoryLimitInput.checked, enabled);
    assert.equal(context.runtimePayloadFromForm().tool_history_limit_enabled, enabled);
  }
  context.renderRuntimeSettings({ tool_history_limit_enabled: true, tool_history_limit_count: 37 });
  assert.equal(context.runtimeToolHistoryCountInput.disabled, false);
  assert.equal(context.runtimePayloadFromForm().tool_history_limit_count, 37);
  for (const invalid of ["", "0", "1.5", "100001"]) {
    context.runtimeToolHistoryCountInput.value = invalid;
    assert.throws(() => context.runtimePayloadFromForm(), /整数/);
  }
  context.runtimeToolHistoryCountInput.value = "37";
  delete context.uiConfig.features.tool_history_limit;
  assert.equal(context.runtimePayloadFromForm().tool_history_limit_enabled, undefined);
  assert.match(html, /id="runtime-tool-history-limit-row"[^>]*hidden/);
  assert.match(classic, /querySelector\("#runtime-tool-history-limit-row"\)\?\.toggleAttribute\(\s*"hidden",\s*uiConfig.features.tool_history_limit !== true/);
  assert.match(html, /默认 85 组/);
});

test("Vue tool limit loads persisted state and saves only for Codex capability", async () => {
  const script = vue.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  for (const supported of [true, false]) {
    const sent = [];
    let persisted = true;
    const context = vm.createContext({
      ref: value => ({ value }), computed: fn => ({ get value() { return fn(); } }), onMounted() {},
      defineProps: () => ({ config: { features: { tool_history_limit: supported } } }),
      defineEmits: () => () => {},
      jsonOptions: (method, body) => ({ method, body }),
      controlFetch: async (url, options) => {
        if (!options) return url === "/api/update" ? {} : {
          tool_history_limit_enabled: persisted,
          upstream_response_headers_timeout_seconds: 120,
          upstream_stream_idle_timeout_seconds: 120,
        };
        sent.push(options.body);
        persisted = options.body.tool_history_limit_enabled;
        return { ...options.body, configured_port: options.body.port };
      },
    });
    vm.runInContext(`${script}\nthis.runtime = { settings, saveSettings, loadSettings, message };`, context);
    assert.equal(context.runtime.settings.value.tool_history_limit_enabled, false);
    assert.equal(context.runtime.settings.value.tool_history_limit_count, 85);
    await context.runtime.loadSettings();
    assert.equal(context.runtime.settings.value.tool_history_limit_enabled, true);
    for (const enabled of [false, true, false]) {
      context.runtime.settings.value.tool_history_limit_enabled = enabled;
      context.runtime.settings.value.tool_history_limit_count = 37;
      await context.runtime.saveSettings();
      assert.equal(context.runtime.message.value, "运行设置已保存。");
      assert.equal(sent.at(-1).tool_history_limit_enabled, supported ? enabled : undefined);
      assert.equal(sent.at(-1).tool_history_limit_count, supported ? 37 : undefined);
    }
    if (supported) {
      const countBefore = sent.length;
      for (const invalid of ["", 0, 1.5, 100001]) {
        context.runtime.settings.value.tool_history_limit_count = invalid;
        await context.runtime.saveSettings();
        assert.match(context.runtime.message.value, /保存失败.*整数/);
        assert.equal(sent.length, countBefore);
      }
    }
  }
  assert.match(vue, /v-if="config.features\?\.tool_history_limit"/);
  assert.match(vue, /v-model="settings.tool_history_limit_enabled"/);
});

test("both interfaces place the tool limit directly below the reasoning limit", () => {
  for (const source of [html, vue]) {
    assert.match(source, /限制历史 reasoning 项[\s\S]*?限制历史工具调用[\s\S]*?本地数据目录/);
  }
});
