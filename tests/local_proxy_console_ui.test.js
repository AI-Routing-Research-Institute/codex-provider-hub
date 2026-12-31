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

test("collapsed navigation labels follow the visible mode without hiding debug alerts", () => {
  const tab = label => ({
    dataset: {}, firstChild: { textContent: label }, offsetWidth: 44,
    removeAttribute(name) { delete this[name]; },
  });
  const requests = tab("请求");
  const runtime = tab("运行设置");
  runtime.dataset.debugAlert = "warning";
  runtime.title = "磁盘空间偏低";
  const app = { classList: { toggle(name, value) { app[name] = value; } } };
  const more = { firstElementChild: {}, classList: { toggle() {} } };
  const sidebarToggle = {
    offsetWidth: 34,
    getAttribute(name) { return this[name]; },
    setAttribute(name, value) { this[name] = value; },
  };
  const pageMenu = {
    querySelectorAll: () => [requests, runtime],
    toggleAttribute(name, value) { this[name] = value; },
  };
  const elements = { ".app-window": app, ".view-tab.active": requests, "#more-pages": more };
  const context = vm.createContext({
    document: { querySelector: selector => elements[selector] },
    pageMenu, sidebarToggle, openPageMenu: { offsetWidth: 0 },
  });
  vm.runInContext(source.slice(source.indexOf("function setSidebarCollapsed("),
    source.indexOf('window.addEventListener("resize", updateViewOverflow)')), context);
  context.setSidebarCollapsed(true);
  context.updateViewOverflow();
  assert.equal(app["sidebar-collapsed"], true);
  assert.equal(sidebarToggle["aria-expanded"], "false");
  assert.equal(sidebarToggle["aria-label"], "展开侧边栏");
  assert.equal(requests.title, "请求");
  assert.equal(runtime.title, "磁盘空间偏低");
  assert.equal(runtime.dataset.navTitle, "运行设置");
  sidebarToggle.offsetWidth = 0;
  context.updateViewOverflow();
  assert.equal(requests.title, undefined);
  assert.equal(pageMenu.popover, false);
  context.openPageMenu.offsetWidth = 36;
  context.updateViewOverflow();
  assert.equal(pageMenu.popover, true);
  assert.equal(runtime.title, "磁盘空间偏低");
  assert.equal(runtime.dataset.navTitle, undefined);
  context.setSidebarCollapsed(false);
  assert.equal(app["sidebar-collapsed"], false);
  assert.equal(sidebarToggle["aria-expanded"], "true");
  assert.equal(sidebarToggle["aria-label"], "折叠侧边栏");
});

test("provider avatars keep their color and render the first grapheme as text", () => {
  const context = vm.createContext({
    document: { createElement: () => ({ setAttribute() {}, style: { setProperty(k, v) { this[k] = v; } } }) },
  });
  const avatars = source.slice(source.indexOf("const providerColors ="), source.indexOf("function providerWaves("));
  vm.runInContext(avatars, context);
  const providers = [{ provider_id: "one" }, { provider_id: "two" }];
  context.registerProviderColors(providers);
  const avatar = (name, provider_id = "one") => context.providerAvatar({ provider_id, name });
  assert.equal(avatar("  蓝海云").textContent, "蓝");
  assert.equal(avatar("alpha").textContent, "A");
  assert.equal(avatar("3D").textContent, "3");
  assert.equal(avatar("👩‍💻 Studio").textContent, "👩‍💻");
  assert.equal(avatar(" ").textContent, "?");
  assert.equal(context.providerAvatar().textContent, "+");
  const markup = avatar("<span>demo</span>");
  assert.equal(markup.textContent, "<");
  assert.equal(markup.innerHTML, undefined);
  const originalColor = avatar("蓝海云").style["--tile"];
  context.registerProviderColors(providers.reverse());
  assert.equal(originalColor, avatar("renamed").style["--tile"]);
  assert.notEqual(avatar("alpha").style["--tint"], avatar("alpha", "two").style["--tint"]);
});

function runtimeContext() {
  const app = { dataset: {} };
  const context = vm.createContext({
    document: { querySelector: selector => selector === ".app-window" ? app : { toggleAttribute() {} } },
    uiConfig: { features: { deepseek_compatibility: true } },
    runtimeHealthUrlInput: { value: "" }, runtimeLanAccessInput: { checked: false }, runtimePortInput: { value: "17890" },
    runtimeDatabaseInput: { value: "source.db" },
    runtimeResponseHeadersTimeoutInput: {}, runtimeResponseHeadersTimeoutMinutesInput: {},
    runtimeStreamIdleTimeoutInput: {}, runtimeStreamIdleTimeoutMinutesInput: {},
    timeoutSecondsFromEditor: () => 300,
    runtimeMenuPosition: { value: "top" },
    runtimeShowMonitorManagementInput: { checked: true },
    runtimeDeepseekCompatibilityInput: { checked: false },
    runtimeShowLaunchCommandInput: {}, runtimeShowStatusUploadInput: {},
    runtimeConversationTurnLimitInput: {}, runtimeFullRequestLoggingInput: {},
    runtimeForm: { querySelectorAll: () => [] },
    latestStatus: null, latestRuntimeSettings: null, savedRuntime: null,
    window: { location: { origin: "http://localhost" } },
    updateViewOverflow() {}, setTimeoutEditor() {}, setFormStatus() {}, text() {},
    runtimeSnapshot: () => context.runtimeMenuPosition.value,
  });
  vm.runInContext(source.slice(source.indexOf("function runtimePayloadFromForm()"), source.indexOf("async function readRuntimeSettings(")), context);
  return context;
}

test("classic conversion setting sends the selected value when the API advertises support", () => {
  const context = runtimeContext();
  for (const enabled of [false, true, false]) {
    context.runtimeDeepseekCompatibilityInput.checked = enabled;
    assert.equal(context.runtimePayloadFromForm().deepseek_compatibility_enabled, enabled);
  }
  assert.equal("console_ui" in context.runtimePayloadFromForm(), false);
  delete context.uiConfig.features.deepseek_compatibility;
  assert.equal(context.runtimePayloadFromForm().deepseek_compatibility_enabled, undefined);
  assert.equal(context.runtimePayloadFromForm().show_monitor_management, true);
  assert.match(styles, /\.setting-row\[hidden\]\s*\{\s*display:\s*none;/);
});

test("menu position stays unchanged until the server accepts the settings", async () => {
  const context = runtimeContext();
  const layout = context.document.querySelector(".app-window").dataset;
  const saved = { configured_port: 17890, database_path: "source.db" };
  const submitted = [];
  Object.assign(context, {
    controlUrl: path => path, CONTROL_HEADER: {}, renderedListSignature: null,
    readStatus() {}, readHealthStatus() {}, showToast() {},
    fetch: async (url, options) => {
      const { menu_position } = JSON.parse(options.body);
      submitted.push(menu_position);
      return { ok: submitted.length > 1, json: async () => ({ ...saved, menu_position }) };
    },
  });
  vm.runInContext(source.slice(source.indexOf("async function saveRuntimeSettings("), source.indexOf("async function copyDataDirectory(")), context);
  context.renderRuntimeSettings(saved);
  assert.equal(layout.menuPosition, "top");
  context.runtimeMenuPosition.value = "side";
  context.renderRuntimeSettingsSummary();
  assert.equal(layout.menuPosition, "top");
  context.renderRuntimeSettings(context.latestRuntimeSettings);
  assert.equal(context.runtimeMenuPosition.value, "top");
  context.runtimeMenuPosition.value = "side";
  await context.saveRuntimeSettings({ preventDefault() {} });
  assert.equal(layout.menuPosition, "top");
  assert.equal(context.runtimeMenuPosition.value, "side");
  await context.saveRuntimeSettings({ preventDefault() {} });
  assert.deepEqual(submitted, ["side", "side"]);
  assert.equal(layout.menuPosition, "side");
});

test("runtime settings omit the console selector and save in place even with an old response", async () => {
  assert.doesNotMatch(html, /runtime-console-ui|控制台界面|新版界面/);
  assert.doesNotMatch(source, /console_ui|runtimeConsoleUiInputs/);
  assert.doesNotMatch(styles, /\.setting-segmented/);
  assert.match(html, /id="runtime-show-monitor-management"/);
  assert.match(html, /data-theme-value="dark"/);
  const events = [];
  const context = vm.createContext({
    document: { querySelector: () => ({ disabled: false }) },
    runtimeForm: {}, renderRuntimeSettingsSummary() {},
    runtimePayloadFromForm: () => ({ port: 17890, database_path: "source.db" }),
    controlUrl: path => path, CONTROL_HEADER: {}, renderedListSignature: "before",
    fetch: async (url, options) => {
      events.push([url, options.method]);
      return { ok: true, json: async () => ({ console_ui: "modern", configured_port: 17890 }) };
    },
    renderRuntimeSettings: settings => events.push(settings.configured_port),
    readStatus: () => events.push("status"),
    readHealthStatus: () => events.push("health"),
    showToast: title => events.push(title),
  });
  vm.runInContext(source.slice(source.indexOf("async function saveRuntimeSettings("), source.indexOf("async function copyDataDirectory(")), context);
  await context.saveRuntimeSettings({ preventDefault() {} });
  assert.deepEqual(events, [["/api/runtime-settings", "POST"], 17890, "status", "health", "运行设置已保存"]);
  assert.equal(context.runtimeForm.inert, false);
});

test("runtime settings keep the update link accessible", () => {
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

test("backup failover controls are available", () => {
  assert.match(html, /id="failover-enabled"/);
  assert.match(html, /id="failover-attempts-per-provider"/);
  assert.match(source, /\/api\/providers\/backups/);
});

test("console toasts keep their icons and bottom placement", () => {
  assert.match(styles, /\.toast-region\s*\{[^}]*bottom:\s*24px/s);
  assert.match(styles, /\.toast-icon/);
  assert.match(styles, /\.toast \.toast-icon\s*\{[^}]*display:\s*grid[^}]*place-items:\s*center[^}]*align-self:\s*center[^}]*justify-self:\s*center[^}]*margin-top:\s*0/s);
  assert.match(styles, /\.toast-icon-graphic\s*\{[^}]*width:\s*16px[^}]*height:\s*16px[^}]*display:\s*block[^}]*stroke:\s*currentColor/s);
  assert.doesNotMatch(styles, /\.toast-icon-graphic\s*\{[^}]*transform:/s);
  assert.match(source, /createElementNS\("http:\/\/www\.w3\.org\/2000\/svg", "svg"\)/);
  assert.match(source, /tone === "error" \? "M12 7v6m0 4h\.01" : "m6\.5 12\.5 3\.5 3\.5 7\.5-8"/);
  assert.doesNotMatch(source, /icon\.textContent = tone === "error"/);
  assert.match(html, /styles\.css\?v=\d+/);
  assert.match(html, /app\.js\?v=\d+/);
  assert.doesNotMatch(styles, /\.toast-region\s*\{[^}]*top:/s);
});

test("provider operation menus keep deletion visible and protect the active supplier", () => {
  assert.match(source, /provider\.current \? "删除供应商（请先切换）" : "删除供应商"/);
  assert.match(source, /provider\.current,[\s\S]*"danger"/);
  assert.match(styles, /#provider-actions-menu \.danger:disabled \{[^}]*color: var\(--muted\)/s);
});

test("provider action menu keeps a stable supplier identity during status refresh", () => {
  assert.match(source, /let providerListRenderPending = false/);
  assert.match(source, /Keep the open menu and its anchor stable while passive status polling updates/);
  assert.match(source, /providerListRenderPending = true/);
});

test("provider key editor keeps entry actions in one row", () => {
  assert.match(html, /id="provider-editor-key-list"/);
  assert.match(source, /row\.append\(input, actions\)/);
  assert.match(source, /actions\.className = "provider-key-actions"/);
});
