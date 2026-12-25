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

function loadFunction(name, globals = {}) {
  const start = source.indexOf("function " + name + "(");
  assert.notEqual(start, -1, name);
  return vm.runInNewContext("(" + source.slice(start, source.indexOf("\n}", start) + 2) + ")", globals);
}

test("classic management has direct editing and protects the current supplier from deletion", () => {
  assert.match(html, /id="provider-actions-menu"[^>]+aria-label="供应商操作"/);
  assert.match(source, /openProviderEditor\(provider\.provider_id\), "editbtn", "编辑"/);
  assert.match(source, /provider\.current \? "删除供应商（请先切换）" : "删除供应商"/);
  assert.match(source, /addAction\([\s\S]*deleteProviderEditor\(provider\),[\s\S]*provider\.current,[\s\S]*"danger"/);
  assert.doesNotMatch(html, /id="provider-editor-delete"/);
});

test("classic API key action menu floats and disables single-key ordering actions", () => {
  assert.match(html, /<\/form>\s*<div id="provider-key-menu" class="menu" role="menu"/);
  assert.match(source, /const above = rect\.top - height/);
  assert.match(source, /"移除这条 Key", "bin", \(\) => change\(null\), singleKey/);
  assert.match(source, /"下移", "downmove", \(\) => change\(index \+ 1\), index === providerEditorKeys.length - 1/);
  assert.match(source, /role", "menuitem"/);
  assert.match(source, /event\.key === "ArrowDown"/);
  assert.match(source, /closeProviderKeyMenu\(true\)/);
  assert.match(styles, /\.menu \{[^}]*position:fixed/);
});

test("classic provider editor provides masked multi key management and collapsible advanced settings", () => {
  assert.match(html, /id="provider-editor-key-manager"/);
  assert.match(html, /id="provider-editor-key-list"/);
  assert.match(html, /id="provider-editor-backup"/);
  assert.match(html, /<details>\s*<summary>.*高级设置/);
  assert.match(source, /\/keys\/\$\{encodeURIComponent\(key\.id\)\}\/reveal/);
  assert.match(source, /providerEditorKeys = provider\.api_keys \|\| \[\]/);
  assert.match(source, /input\.readOnly = !key\.draft/);
  assert.match(source, /if \(sequence !== revealGeneration\) return/);
  assert.match(source, /providerEditorCancel\.addEventListener\("click", \(\) => closeProviderEditor\(\)\)/);
  assert.match(source, /providerEditorInitialSnapshot = providerEditorSnapshot\(\)/);
  assert.match(source, /await confirmProviderChange\("放弃本次修改？"/);
  assert.match(html, /id="provider-confirm"/);
  assert.match(source, /清空全部 Key/);
});

test("classic draft combines retained key ids and new values in the displayed order", () => {
  const draft = loadFunction("providerKeyDraft");
  const original = ["a", "b", "c"];
  const keys = [
    {draft:true, value:"  new  "}, {id:"b", masked:"hidden"},
    {draft:true, value:" "}, {draft:true, value:"another"}, {id:"a"},
  ];
  assert.deepEqual(JSON.parse(JSON.stringify(draft(original, keys))), {
    original, keep:["b","a"], add:["new","another"], order:[2,0,3,1],
  });
  assert.deepEqual(Array.from(draft(original, []).order), []);
});

test("classic provider cards keep natural row height and left list scroll", () => {
  assert.match(source, /providerList\.append\(providerManagementRow\(provider\)\)/);
  assert.match(styles, /\.cards \{[^}]*grid-auto-rows:max-content/);
  assert.match(styles, /\.cards \{[^}]*overflow:auto/);
  assert.match(styles, /\.list \{[^}]*overflow:auto/);
  assert.doesNotMatch(html, /id="manage-hint"/);
});

test("classic empty state distinguishes filtering from an unconfigured directory", () => {
  const message = loadFunction("providerEmptyMessage");
  assert.equal(message("missing", "backup", true, true), "没有匹配的供应商");
  assert.equal(message("", "backup", false, true), "暂无备用节点");
  assert.match(message("", "all", false, true), /进入管理/);
  assert.match(message("", "all", true, true), /新增/);
  assert.doesNotMatch(message("", "all", true, false), /新增/);
  assert.match(html, /id="provider-show-all"[^>]*>查看全部/);
});

test("classic backup filter, address search and filtered reorders preserve every id", () => {
  const fixture = [
    {provider_id:"a", name:"A", endpoint:"a.test", backup_enabled:true},
    {provider_id:"b", name:"B", endpoint:"b.test", hidden:true, backup_enabled:true},
    {provider_id:"c", name:"C", endpoint:"c.test"},
    {provider_id:"d", name:"D", endpoint:"D.test", endpoint_scheme:"http", backup_enabled:true},
  ];
  const filter = loadFunction("filterProviders", {providerAddress:loadFunction("providerAddress")});
  const ids = rows => rows.map(p => p.provider_id);
  assert.deepEqual(ids(filter(fixture, false, "backup", "")), ["a", "d"]);
  assert.deepEqual(ids(filter(fixture, true, "backup", "")), ["a", "b", "d"]);
  assert.deepEqual(ids(filter(fixture, true, "all", "http://d")), ["d"]);
  assert.deepEqual(ids(filter(fixture, true, "all", "none")), []);
  const move = loadFunction("orderedProviderIds");
  assert.deepEqual(move(ids(fixture), "d", "a", false), ["d", "a", "b", "c"]);
  assert.deepEqual(move(ids(fixture), "a", "d", true), ["b", "c", "d", "a"]);
  assert.deepEqual(move(ids(fixture), "missing", "a", true), ids(fixture));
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
