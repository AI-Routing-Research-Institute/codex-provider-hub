"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const root = path.join(__dirname, "..", "proxy_static");
const entry = fs.readFileSync(path.join(root, "src", "classic-features.js"), "utf8");
const source = fs.readFileSync(path.join(root, "classic", "app.js"), "utf8");
const html = fs.readFileSync(path.join(root, "classic", "index.html"), "utf8");
const css = fs.readFileSync(path.join(root, "src", "classic-features.css"), "utf8");

function eventTarget(properties = {}) {
  const listeners = new Map();
  return {
    ...properties,
    listeners,
    addEventListener(name, callback) { listeners.set(name, callback); },
    removeEventListener(name, callback) { if (listeners.get(name) === callback) listeners.delete(name); },
    fire(name, event) { listeners.get(name)?.(event); },
  };
}

function fixture({ enabled = true, active = false, hostExists = true } = {}) {
  const nodes = {
    '[data-view="usage"]': { hidden: !enabled },
    "#classic-usage-view": { hidden: !active },
    "#providers-view": { hidden: active },
    "#classic-features-host": hostExists ? { dataset: {} } : null,
    "#usage-share-button": eventTarget({ hidden: !enabled, disabled: true, isConnected: true, focus() { this.focused = true; } }),
    ".classic-feature-loading": { remove() { this.removed = true; } },
  };
  const document = { querySelector: selector => nodes[selector] || null };
  const events = eventTarget();
  const mounted = [];
  const unmounted = [];
  let render;
  const context = vm.createContext({
    document, window: events,
    createApp(component) { return { mount() { render = component.setup(); for (const callback of mounted) callback(); }, unmount() { for (const callback of unmounted) callback(); } }; },
    h: (type, props, children) => ({ type, props, children }),
    ref: value => ({ value }),
    onMounted: callback => mounted.push(callback),
    onBeforeUnmount: callback => unmounted.push(callback),
    Teleport: "Teleport", RequestTimeline: "RequestTimeline", StudioUsage: "StudioUsage", ShareCardDialog: "ShareCardDialog", SourcesView: "SourcesView", MaskingView: "MaskingView",
  });
  vm.runInContext(entry.slice(entry.indexOf("export function")).replaceAll("export function", "function").replace(/\nmountClassicFeatures\(\)\s*$/, ""), context);
  return { nodes, document, events, context, getRender: () => render() };
}

test("classic adds a usage tab after requests and a fixed today share action", () => {
  assert.ok(html.indexOf('data-view="requests"') < html.indexOf('data-view="usage"'));
  assert.ok(html.indexOf('data-view="usage"') < html.indexOf('data-view="settings"'));
  assert.match(html, /id="usage-share-button"[^>]+disabled>今日战报/);
  assert.match(html, /今日 00:00 至现在[^\n]+不跟随当前统计范围/);
  assert.match(html, /type="module" src="\.\/static\/assets\/classic-features\.js"/);
  assert.match(html, /href="\.\/static\/assets\/classic-features\.css"/);
  assert.match(entry, /import StudioUsage from '\.\/components\/StudioUsage\.vue'/);
  assert.match(entry, /import ShareCardDialog from '\.\/components\/ShareCardDialog\.vue'/);
  assert.doesNotMatch(entry, /from '\.\/App\.vue'|import '\.\/styles\.css'/);
});

test("usage mounts only while enabled and active, and unmounts when leaving", () => {
  const f = fixture();
  const app = f.context.mountClassicFeatures(f.document, f.events);
  assert.equal(f.getRender()[0], null);
  f.nodes["#classic-usage-view"].hidden = false;
  f.events.fire("local-proxy:classic-view-change");
  assert.equal(f.getRender()[0].children[0].type, "StudioUsage");
  f.nodes["#classic-usage-view"].hidden = true;
  f.events.fire("local-proxy:classic-view-change");
  assert.equal(f.getRender()[0], null);
  assert.equal(f.nodes[".classic-feature-loading"].removed, true);
  app.unmount();
  assert.equal(f.events.listeners.size, 0);
  assert.equal(f.nodes["#usage-share-button"].listeners.size, 0);
  assert.equal(f.nodes["#usage-share-button"].disabled, true);
});

test("restored active view mounts immediately and disabled history blocks both features", () => {
  const restored = fixture({ active: true });
  restored.context.mountClassicFeatures(restored.document, restored.events);
  assert.equal(restored.getRender()[0].children[0].type, "StudioUsage");
  const disabled = fixture({ enabled: false, active: true });
  disabled.context.mountClassicFeatures(disabled.document, disabled.events);
  disabled.nodes["#usage-share-button"].fire("click");
  assert.equal(disabled.getRender()[0], null);
  assert.equal(disabled.getRender()[1], null);
});

test("share opens, closes with focus return, and closes when leaving providers", () => {
  const f = fixture();
  f.context.mountClassicFeatures(f.document, f.events);
  f.nodes["#usage-share-button"].fire("click");
  assert.equal(f.getRender()[1].type, "ShareCardDialog");
  f.getRender()[1].props.onClose();
  assert.equal(f.getRender()[1], null);
  assert.equal(f.nodes["#usage-share-button"].focused, true);
  f.nodes["#usage-share-button"].fire("click");
  f.nodes["#providers-view"].hidden = true;
  f.events.fire("local-proxy:classic-view-change");
  assert.equal(f.getRender()[1], null);
});

test("missing mount container is harmless", () => {
  const f = fixture({ hostExists: false });
  assert.equal(f.context.mountClassicFeatures(f.document, f.events), null);
});

test("source management mounts in the classic peer menu and unmounts on exit", () => {
  const f = fixture();
  f.nodes["#sources-view"] = { hidden: true };
  f.context.mountClassicFeatures(f.document, f.events);
  assert.equal(f.getRender()[2], null);
  f.nodes["#sources-view"].hidden = false;
  f.events.fire("local-proxy:classic-view-change");
  assert.equal(f.getRender()[2].children[0].type, "SourcesView");
  f.nodes["#sources-view"].hidden = true;
  f.events.fire("local-proxy:classic-view-change");
  assert.equal(f.getRender()[2], null);
});

test("masking mounts only in its peer menu and unmounts on exit", () => {
  assert.ok(html.indexOf('data-view="requests"') < html.indexOf('data-view="masking"'));
  assert.ok(html.indexOf('data-view="masking"') < html.indexOf('data-view="usage"'));
  const f = fixture();
  f.nodes["#classic-masking-view"] = { hidden: true };
  f.context.mountClassicFeatures(f.document, f.events);
  assert.equal(f.getRender()[3], null);
  f.nodes["#classic-masking-view"].hidden = false;
  f.events.fire("local-proxy:classic-view-change");
  assert.equal(f.getRender()[3].children[0].type, "MaskingView");
  f.nodes["#classic-masking-view"].hidden = true;
  f.events.fire("local-proxy:classic-view-change");
  assert.equal(f.getRender()[3], null);
});

test("request details open from the list and close without changing tabs", () => {
  const f = fixture();
  f.context.mountClassicFeatures(f.document, f.events);
  assert.equal(f.getRender()[4], null);
  const detail = { timeline_key: "example" };
  f.events.fire("local-proxy:request-details", { detail });
  const dialog = f.getRender()[4];
  assert.equal(dialog.type, "RequestTimeline");
  assert.equal(dialog.props.item, detail);
  dialog.props.onClose();
  assert.equal(f.getRender()[4], null);
});

test("request count follows the selected usage range without changing active request actions", () => {
  const start = source.indexOf("const last = usage.last_request_at");
  const end = source.indexOf("const tokenNotes =", start);
  const block = source.slice(start, end);
  function renderCell(count, active, enabled = true) {
    const context = vm.createContext({
      document: { createElement() { return { children: [], append(...nodes) { this.children.push(...nodes); } }; } },
      tokenCell: { append() {} }, stats: { children: [], append(child) { this.children.push(child); } },
      formatTokenCount: () => "0", relativeProviderTime: () => "—",
      uiConfig: { features: { usage_history: enabled } },
      usage: { request_count: count },
      provider: { provider_id: "a", name: "A", active_requests: active },
      manageProvidersMode: false, openActiveProviderId: null,
      scheduleActiveSessionsPopoverClose() {},
      appliedTimeWindows: { usage: "7d" }, usageWindowLabel: value => value,
    });
    vm.runInContext(`${block}\nthis.cell = stats.children[1];`, context);
    return context.cell.children;
  }
  const active = renderCell(1234, 2);
  assert.equal(active.length, 2);
  assert.equal(active[0].textContent, "请求次数");
  assert.equal(active[1].textContent, "1,234");
  assert.equal(active[1].children.length, 0);
  assert.match(active[1].title, /7d/);
  assert.equal(renderCell(0, 0)[1].textContent, "0");
  assert.equal(renderCell(12, 0, false)[1].textContent, "—");
  const header = source.slice(source.indexOf("const running = provider.active_requests"), start);
  assert.match(header, /mouseenter[^\n]+openActiveSessionsPopover/);
  assert.match(header, /openAllRequests\(\)/);
  assert.match(source, /\[data-view="usage"\][^\n]+usage_history === false/);
});

test("feature CSS is isolated and built as an explicit packaged entry", () => {
  const config = fs.readFileSync(path.join(root, "vite.config.js"), "utf8");
  const assets = fs.readFileSync(path.join(root, "..", "local_proxy", "control_ui.py"), "utf8");
  assert.doesNotMatch(config, /index\.html|tailwindcss/);
  assert.match(config, /'classic-features': resolve\(__dirname, 'src\/classic-features\.js'\)/);
  assert.match(css, /@import "\.\/request-timeline\.css"/);
  assert.match(assets, /dist\/static\/assets\/classic-features\.js/);
  assert.match(assets, /dist\/static\/assets\/classic-features\.css/);
  assert.match(entry, /import '\.\/classic-studio\.css'/);
  const studio = fs.readFileSync(path.join(root, "src", "classic-studio.css"), "utf8");
  assert.match(studio, /\.studio-page \{[\s\S]*?\.usage-split \{ grid-template-columns:/);
  assert.doesNotMatch(css, /#classic-usage-view\s*\{[^}]*overflow:\s*(auto|scroll)/);
  assert.match(css, /\.classic-feature-surface \.share-card-modal \{/);
  assert.doesNotMatch(css, /(?:^|\n)\.usage-summary \{|(?:^|\n):root/);
});

function usageFixture(values = new Map()) {
  const component = fs.readFileSync(path.join(root, "src/components/StudioUsage.vue"), "utf8");
  const script = component.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  let unmount;
  const context = vm.createContext({
    document: { hidden: true, removeEventListener() {} },
    window: { matchMedia: () => ({ matches: false, removeEventListener() {} }), clearInterval() {} },
    localStorage: {
      getItem: key => values.get(key) ?? null,
      setItem: (key, value) => values.set(key, value),
      removeItem: key => values.delete(key),
    },
    ref: value => ({ value }),
    computed: fn => ({ get value() { return fn(); } }),
    periodOptions: [{value: "7d"}], chartOptions: [], URLSearchParams,
    onMounted() {}, onBeforeUnmount(callback) { unmount = callback; },
    rankUsage: () => [],
  });
  const ui = vm.runInContext(script + "\n;({ period, customRange, setPeriod, refresh, timeline, error })", context);
  return { context, ui, unmount };
}

test("usage restores valid custom ranges and falls back for invalid dates", () => {
  const values = new Map();
  usageFixture(values).ui.setPeriod("custom", { startAt: 100, endAt: 200 });
  const restored = usageFixture(values).ui;
  assert.equal(restored.period.value, "custom");
  assert.deepEqual({ ...restored.customRange.value }, { startAt: 100, endAt: 200 });
  for (const value of ['invalid json', '{"startAt":200,"endAt":100}', '{"startAt":"100","endAt":200}', '{"endAt":200}']) {
    values.set("local-proxy-usage-trend-range", value);
    const ui = usageFixture(values).ui;
    assert.equal(ui.customRange.value, null);
    assert.equal(ui.period.value, "7d");
  }
  restored.setPeriod("7d");
  assert.equal(values.has("local-proxy-usage-trend-range"), false);
});

test("usage skips hidden refreshes and ignores responses after leaving the page", async () => {
  const { context, ui, unmount } = usageFixture();
  const calls = [];
  let release;
  context.controlFetch = url => {
    calls.push(url);
    return url.includes("timeline") ? new Promise(resolve => { release = resolve; }) : { providers: [] };
  };
  await ui.refresh();
  assert.equal(calls.length, 0);
  context.document.hidden = false;
  const pending = ui.refresh();
  assert.deepEqual(calls, ["/api/usage-timeline?usage_window=7d", "/api/status?usage_window=7d"]);
  unmount();
  release({total: {}});
  await pending;
  assert.equal(ui.timeline.value, null);
  assert.equal(ui.error.value, "");
});
