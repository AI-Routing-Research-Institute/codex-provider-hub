"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const root = path.join(__dirname, "..", "proxy_static");
const classicApp = fs.readFileSync(path.join(root, "classic", "app.js"), "utf8");
const classicHtml = fs.readFileSync(path.join(root, "classic", "index.html"), "utf8");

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
