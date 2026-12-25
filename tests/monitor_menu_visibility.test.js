"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const root = path.join(__dirname, "..", "proxy_static");
const vueTabs = fs.readFileSync(path.join(root, "src", "components", "ViewTabs.vue"), "utf8");
const vueRuntime = fs.readFileSync(path.join(root, "src", "components", "RuntimeView.vue"), "utf8");
const vueApp = fs.readFileSync(path.join(root, "src", "App.vue"), "utf8");
const classicApp = fs.readFileSync(path.join(root, "classic", "app.js"), "utf8");
const classicHtml = fs.readFileSync(path.join(root, "classic", "index.html"), "utf8");

test("Vue monitor menu follows the runtime setting and returns to providers when hidden", async () => {
  const tabsScript = vueTabs.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  for (const monitorEnabled of [true, false]) {
    const context = vm.createContext({
      computed: fn => ({ get value() { return fn(); } }),
      defineProps: () => ({ activeView: "providers", monitorEnabled }),
      defineEmits: () => () => {},
    });
    vm.runInContext(`${tabsScript}\nthis.visibleTabs = visibleTabs;`, context);
    const hasMonitorTab = context.visibleTabs.value.some(tab => tab.id === "monitor");
    assert.equal(hasMonitorTab, monitorEnabled);
  }

  const runtimeScript = vueRuntime.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  const emitted = [];
  const requests = [];
  const context = vm.createContext({
    ref: value => ({ value }),
    computed: fn => ({ get value() { return fn(); } }),
    onMounted() {},
    defineProps: () => ({ config: { features: {} } }),
    defineEmits: () => (name, value) => emitted.push([name, value]),
    jsonOptions: (method, body) => ({ method, body }),
    controlFetch: async (_url, options) => {
      if (!options) return {};
      requests.push(options.body);
      return { ...options.body, configured_port: options.body.port };
    },
  });
  vm.runInContext(`${runtimeScript}\nthis.runtime = { settings, saveSettings };`, context);
  context.runtime.settings.value.show_monitor_management = false;
  await context.runtime.saveSettings();
  assert.equal(requests[0].show_monitor_management, false);
  assert.deepEqual(emitted.at(-1), ["monitor-menu-visibility-change", false]);
  assert.match(vueRuntime, /显示监控管理/);
  assert.match(vueApp, /:monitor-enabled="showMonitorManagement"/);
  assert.match(vueApp, /@monitor-menu-visibility-change="setMonitorManagementVisibility"/);
  assert.match(vueApp, /activeView\.value === 'monitor'\) changeView\('providers'\)/);
});

test("classic monitor menu restores saved views safely and exposes the runtime toggle", () => {
  const normalize = classicApp.slice(classicApp.indexOf("function normalizeViewName("), classicApp.indexOf("function renderProviderManagementState("));
  for (const [setting, expected] of [[true, "monitor"], [false, "providers"]]) {
    const context = vm.createContext({ latestRuntimeSettings: { show_monitor_management: setting } });
    vm.runInContext(`${normalize}\nthis.normalizeViewName = normalizeViewName;`, context);
    assert.equal(context.normalizeViewName("monitor"), expected);
  }
  assert.match(classicHtml, /data-view="monitor"[^>]*hidden/);
  const toggle = classicHtml.match(/<input\b[^>]*\bid="runtime-show-monitor-management"[^>]*>/)?.[0] || "";
  assert.match(toggle, /type="checkbox"/);
  assert.match(toggle, /\schecked\b/);
  assert.match(classicApp, /show_monitor_management: runtimeShowMonitorManagementInput\.checked/);
  assert.match(classicApp, /settings\.show_monitor_management === false/);
  assert.match(classicApp, /await readRuntimeSettings\(\{ quiet: true \}\);\s*restoreView\(\)/);
  assert.match(classicApp, /if \(view !== savedView\) persistView\(view\)/);
  assert.match(classicApp, /if \(latestRuntimeSettings === null\) \{\s*runtimeShowMonitorManagementInput\.checked = true;\s*document\.querySelector\('\[data-view="monitor"\]'\)\?\.removeAttribute\("hidden"\);/);
});
