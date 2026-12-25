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

test("classic full logging loads and saves both values and hides unsupported settings", () => {
  const nodes = new Map();
  const context = vm.createContext({
    uiConfig: { features: { full_request_logging: true } },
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

test("Vue full logging loads persisted state and saves only for supported capabilities", async () => {
  const script = vue.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  for (const supported of [true, false]) {
    const sent = [];
    let persisted = true;
    const context = vm.createContext({
      ref: value => ({ value }), computed: fn => ({ get value() { return fn(); } }), onMounted() {},
      defineProps: () => ({ config: { features: { full_request_logging: supported } } }),
      defineEmits: () => () => {},
      jsonOptions: (method, body) => ({ method, body }),
      controlFetch: async (url, options) => {
        if (!options) return url === "/api/update" ? {} : {
          full_request_logging_enabled: persisted,
          upstream_response_headers_timeout_seconds: 120,
          upstream_stream_idle_timeout_seconds: 120,
        };
        sent.push(options.body);
        persisted = options.body.full_request_logging_enabled;
        return { ...options.body, configured_port: options.body.port };
      },
    });
    vm.runInContext(`${script}\nthis.runtime = { settings, saveSettings, loadSettings, message };`, context);
    assert.equal(context.runtime.settings.value.full_request_logging_enabled, false);
    await context.runtime.loadSettings();
    assert.equal(context.runtime.settings.value.full_request_logging_enabled, true);
    for (const enabled of [false, true, false]) {
      context.runtime.settings.value.full_request_logging_enabled = enabled;
      await context.runtime.saveSettings();
      assert.equal(context.runtime.message.value, "运行设置已保存。");
      assert.equal(sent.at(-1).full_request_logging_enabled, supported ? enabled : undefined);
    }
  }
  assert.match(vue, /v-if="config.features\?\.full_request_logging"/);
  assert.match(vue, /v-model="settings.full_request_logging_enabled"/);
});
