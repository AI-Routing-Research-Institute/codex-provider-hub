"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const root = path.join(__dirname, "..", "proxy_static", "classic");
const html = fs.readFileSync(path.join(root, "index.html"), "utf8");
const source = fs.readFileSync(path.join(root, "app.js"), "utf8");
const styles = fs.readFileSync(path.join(root, "styles.css"), "utf8");

test("classic conversion setting sends the selected value when the API advertises support", () => {
  const payloadFunction = source.slice(source.indexOf("function runtimePayloadFromForm()"), source.indexOf("function renderRuntimeSettingsSummary()"));
  const context = vm.createContext({
    uiConfig: { features: { deepseek_compatibility: true } },
    runtimeHealthUrlInput: { value: "" }, runtimeLanAccessInput: { checked: false }, runtimePortInput: { value: "17890" },
    runtimeDatabaseInput: { value: "source.db" }, runtimeConsoleUiInputs: [{ checked: true, value: "classic" }],
    runtimeResponseHeadersTimeoutInput: {}, runtimeResponseHeadersTimeoutMinutesInput: {},
    runtimeStreamIdleTimeoutInput: {}, runtimeStreamIdleTimeoutMinutesInput: {},
    timeoutSecondsFromEditor: () => 300,
    runtimeShowMonitorManagementInput: { checked: true },
    runtimeDeepseekCompatibilityInput: { checked: false },
  });
  vm.runInContext(payloadFunction, context);
  for (const enabled of [false, true, false]) {
    context.runtimeDeepseekCompatibilityInput.checked = enabled;
    assert.equal(context.runtimePayloadFromForm().deepseek_compatibility_enabled, enabled);
  }
  delete context.uiConfig.features.deepseek_compatibility;
  assert.equal(context.runtimePayloadFromForm().deepseek_compatibility_enabled, undefined);
  assert.equal(context.runtimePayloadFromForm().show_monitor_management, true);
  assert.match(styles, /\.setting-row\[hidden\]\s*\{\s*display:\s*none;/);
});

test("classic console saves the selected UI and reloads without an override", () => {
  assert.match(html, /name="runtime-console-ui" value="classic"/);
  assert.match(html, /name="runtime-console-ui" value="modern"/);
  assert.match(source, /console_ui: selectedConsoleUi \|\| "modern"/);
  assert.match(source, /settings\.console_ui \|\| "modern"/);
  assert.match(source, /window\.location\.href = nextUrl\.toString\(\)/);
  assert.match(source, /nextUrl\.toString\(\) === window\.location\.href/);
  assert.match(source, /window\.location\.reload\(\)/);
  assert.doesNotMatch(source, /setTimeout\(\(\) => \{[\s\S]*searchParams\.delete\("ui"\)/);
  assert.match(source, /searchParams\.delete\("ui"\)/);
  assert.match(styles, /\.setting-segmented/);
  assert.match(styles, /\.setting-readonly-row\s+code\s*\{[^}]*align-self:\s*center/s);
  assert.match(html, /id="update-github-link"/);
  assert.match(html, /href="https:\/\/github\.com\/AI-Routing-Research-Institute\/codex-provider-hub"/);
});

test("classic provider editor labels the model as a launch default", () => {
  assert.match(html, /id="provider-editor-model"/);
  assert.match(html, /启动默认模型/);
  assert.match(html, /转发时不覆盖客户端模型/);
  assert.doesNotMatch(html, /模型重写/);
  assert.match(source, /querySelector\("#provider-editor-model"\)/);
  assert.match(source, /providerEditorModel\.value = provider\.model \|\| ""/);
  assert.match(source, /model: providerEditorModel\.value\.trim\(\)/);
});

test("classic provider management keeps edit and delete in the operation menu", () => {
  assert.match(html, /id="provider-actions-menu"[^>]+aria-label="供应商操作"/);
  assert.match(source, /addAction\("编辑供应商", \(\) => openProviderEditor\(provider\.provider_id\)\)/);
  assert.match(source, /provider\.current \? "删除供应商（请先切换）" : "删除供应商"/);
  assert.match(source, /addAction\([\s\S]*deleteProviderEditor\(provider\),[\s\S]*provider\.current,[\s\S]*"danger"/);
  assert.match(source, /providerEditorDelete\.hidden = true/);
});

test("classic API key action menu floats and disables single-key ordering actions", () => {
  assert.match(source, /tools\.className = "provider-key-menu"/);
  assert.match(source, /row\.append\(tools\)/);
  assert.doesNotMatch(source, /providerEditorKeyList\.append\(tools\)/);
  assert.match(source, /singleKey \|\| index === 0/);
  assert.match(source, /singleKey \|\| index === providerEditorKeys\.length - 1/);
  assert.match(source, /role", "menuitem"/);
  assert.match(source, /event\.key === "ArrowDown"/);
  assert.match(source, /closeProviderKeyMenu\(true\)/);
  assert.match(styles, /\.provider-key-menu\s*\{[^}]*position:\s*absolute/s);
  assert.match(styles, /\.provider-key-menu\.opens-up/);
  assert.match(styles, /\.provider-key-menu-option:disabled/);
});

test("classic provider editor provides masked multi key management and collapsible advanced settings", () => {
  assert.match(html, /id="provider-editor-key-manager"/);
  assert.match(html, /id="provider-editor-key-list"/);
  assert.match(html, /id="provider-editor-new-keys"[^>]+placeholder="粘贴一条或多条 Key，每行一条"/);
  assert.match(html, /<details class="provider-editor-advanced">/);
  assert.match(source, /\/keys\/\$\{encodeURIComponent\(key\.id\)\}\/reveal/);
  assert.match(source, /providerEditorKeys = provider\.api_keys \|\| \[\]/);
  assert.match(source, /providerKeyEntry\.hidden = true/);
  assert.match(source, /providerEditorInitialSnapshot = providerEditorSnapshot\(\)/);
  assert.match(source, /有尚未保存的修改，确定放弃并关闭吗/);
  assert.match(html, /id="provider-editor-clear-keys"/);
  assert.match(styles, /\.provider-key-manager\s*\{/);
});

test("classic provider cards keep natural row height and left list scroll", () => {
  assert.match(styles, /\.provider-workspace\s*\{[^}]*grid-template-rows:\s*minmax\(0, 1fr\)[^}]*overflow:\s*hidden/s);
  assert.match(styles, /\.provider-cards\s*\{[^}]*flex:\s*1 1 0[^}]*grid-auto-rows:\s*max-content[^}]*overflow-x:\s*hidden[^}]*overflow-y:\s*auto/s);
  assert.match(styles, /\.provider-workspace \.provider-list-shell\s*\{[^}]*flex:\s*1 1 0[^}]*min-height:\s*0[^}]*overflow:\s*hidden/s);
  assert.match(styles, /\.provider-workspace \.provider-card\s*\{[^}]*min-height:\s*156px/s);
  assert.match(styles, /\.provider-card-name-line\s*\{[^}]*flex-wrap:\s*wrap/s);
  assert.match(source, /providerMetaHeader\.textContent = managing \? "管理供应商" : "供应商列表"/);
  assert.match(source, /if \(!manageProvidersMode\) topActions\.append\(state\)/);
  assert.match(source, /topActions\.append\(menuButton\);\s*footer\.append\(state\)/);
  assert.match(source, /meta\.children\.length \|\| provider\.draining_requests \|\| manageProvidersMode/);
  assert.doesNotMatch(html, /id="manage-hint"/);
});

test("classic session routing separates session and client-source routing tabs", () => {
  assert.match(html, /id="route-tab-session"/);
  assert.match(html, /id="route-tab-source"/);
  assert.match(html, /id="source-route-source"/);
  assert.match(html, /id="source-route-provider"/);
  assert.match(source, /\/api\/source-routes/);
  assert.match(source, /会话路由优先/);
  assert.match(styles, /\.route-settings-tabs/);
});
