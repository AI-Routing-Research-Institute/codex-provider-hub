"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const { webcrypto } = require("node:crypto");
const root = path.join(__dirname, "..", "proxy_static");
const vue = fs.readFileSync(path.join(root, "src/components/SourcesView.vue"), "utf8");
const tokenFormatter = fs.readFileSync(path.join(root, "src/token-format.js"), "utf8").replace(/^export /gm, "");

function fixture(classic = false) {
  const sent = [];
  const clipboard = [];
  const hooks = [];
  const keys = new Map();
  let clipboardError = false;
  let delayedCopy;
  let rows = [];
  let fail = false;
  const script = vue.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  const context = vm.createContext({
    defineProps: () => ({ classic }), ref: value => ({ value }), computed: fn => ({get value() { return fn(); }}), nextTick: async () => {}, onBeforeUnmount: fn => hooks.push(fn), onMounted() {}, crypto: webcrypto, Uint8Array,
    window: { confirm: () => true, clearTimeout() {}, setTimeout() { return 1; }, clearInterval() {}, setInterval() { return 1; } }, navigator: { clipboard: { writeText: async key => { if (clipboardError) throw new Error("denied"); clipboard.push(key); } } },
    jsonOptions: (method, body) => ({ method, body }),
    controlFetch: async (url, options) => {
      if (!options) return { items: rows };
      sent.push({ url, ...options });
      if (fail) throw new Error("模拟保存失败");
      if (url.endsWith('/copy-key')) {
        if (delayedCopy) return await delayedCopy;
        return {key: keys.get(url.split('/').at(-2))};
      }
      if (options.method === "POST") { rows = [{ id: "source", name: options.body.name, enabled: options.body.enabled, fingerprint: "abc123", key_available: true }]; keys.set("source", options.body.key); }
      else if (options.method === "PUT") { rows = [{ ...rows[0], name: options.body.name, enabled: options.body.enabled }]; if (options.body.key) keys.set("source", options.body.key); }
      else rows = [];
      return rows[0] || {deleted: true};
    },
  });
  vm.runInContext(tokenFormatter + "\n" + script + "\nthis.ui = { items, form, editing, message, busy, reveal, generate, save, edit, toggle, remove, reset, copyEditorKey, copySaved, copying, copyFeedback, manualKey, clearManual, editorDialog, openAdd, closeEditor, onEditorCancel, onEditorClosed, formatTokenCount, formatExact, formatLast, visibleItems, summary, filter, search, clearFilters, usageAvailable, sourceTone };", context);
  context.ui.editorDialog.value = { open: false, showModal() { this.open = true; }, close() { this.open = false; } };
  return { ui: context.ui, sent, clipboard, fail: value => { fail = value; }, rejectClipboard: () => { clipboardError = true; }, delayCopy: promise => { delayedCopy = promise; }, unmount: () => hooks.forEach(fn => fn()) };
}

test("source UI generates unique keys and supports create, blank-key edit, disable and delete", async () => {
  const { ui, sent } = fixture();
  ui.generate(); const first = ui.form.value.key;
  ui.generate(); assert.notEqual(first, ui.form.value.key);
  assert.match(ui.form.value.key, /^sk-[0-9a-f]{48}$/);
  ui.form.value.name = "手机";
  await ui.save();
  assert.equal(sent[0].method, "POST");
  assert.equal(ui.form.value.key, "");
  assert.equal(ui.reveal.value, false);
  assert.equal(ui.editing.value, "");
  assert.equal(ui.items.value[0].name, "手机");
  ui.edit(ui.items.value[0]);
  assert.equal(ui.form.value.key, "");
  ui.form.value.name = "电脑";
  await ui.save();
  assert.equal(sent[1].method, "PUT");
  assert.equal(sent[1].body.key, "");
  assert.equal(ui.items.value[0].name, "电脑");
  await ui.toggle(ui.items.value[0]);
  assert.equal(ui.items.value[0].enabled, false);
  await ui.remove(ui.items.value[0]);
  assert.equal(sent.at(-1).method, "DELETE");
  assert.equal(ui.items.value.length, 0);
});

test("failed saves retain the entered key for correction and release busy state", async () => {
  const f = fixture();
  f.ui.generate(); const key = f.ui.form.value.key;
  f.fail(true);
  await f.ui.save();
  assert.equal(f.ui.form.value.key, key);
  assert.equal(f.ui.busy.value, false);
  assert.match(f.ui.message.value, /保存失败/);
});

test("both consoles expose a source menu between usage and retry settings and explain LAN key requirements", () => {
  const html = fs.readFileSync(path.join(root, "classic/index.html"), "utf8");
  const tabs = fs.readFileSync(path.join(root, "src/components/ViewTabs.vue"), "utf8");
  const app = fs.readFileSync(path.join(root, "src/App.vue"), "utf8");
  const runtime = fs.readFileSync(path.join(root, "src/components/RuntimeView.vue"), "utf8");
  assert.match(html, /data-view="usage"[\s\S]*?data-view="sources"[\s\S]*?data-view="settings"/);
  assert.match(tabs, /id: 'usage'[\s\S]*?id: 'sources'[\s\S]*?id: 'settings'/);
  assert.match(app, /SourcesView v-if="activeView === 'sources'"/);
  for (const source of [runtime, html]) {
    assert.match(source, /其他设备必须携带.*Key；本机无需 Key，控制台仅本机可用/);
  }
  assert.doesNotMatch(vue, /v-html|localStorage|sessionStorage/);
  assert.match(vue, /v-if="loadError"/);
  assert.match(vue, /v-else-if="!items.length"/);
});


test("generate, copy, save and copy again preserves the same key and allows further edits", async () => {
  const f = fixture();
  f.ui.form.value.name = "OpenClaw";
  f.ui.generate();
  const key = f.ui.form.value.key;
  await f.ui.copyEditorKey();
  assert.equal(f.ui.form.value.key, key);
  assert.equal(f.ui.message.value, "");
  assert.equal(f.clipboard[0], key);
  await f.ui.save();
  assert.equal(f.ui.items.value.length, 1);
  assert.equal(f.ui.form.value.key, "");
  await f.ui.copySaved(f.ui.items.value[0]);
  assert.equal(f.clipboard[1], key);
  assert.match(f.sent.at(-1).url, /copy-key$/);
  f.ui.edit(f.ui.items.value[0]);
  f.ui.form.value.name = "新名称";
  await f.ui.copyEditorKey();
  await f.ui.save();
  assert.equal(f.ui.items.value[0].name, "新名称");
  assert.equal(f.clipboard[2], key);
});

test("clipboard denial opens manual copy without losing draft; stale copy does not reveal after unmount", async () => {
  const f = fixture();
  f.ui.generate(); const key = f.ui.form.value.key;
  f.rejectClipboard();
  await f.ui.copyEditorKey();
  assert.equal(f.ui.manualKey.value, key);
  assert.equal(f.ui.form.value.key, key);
  f.ui.clearManual();
  assert.equal(f.ui.manualKey.value, "");
  let resolveCopy;
  f.delayCopy(new Promise(resolve => { resolveCopy = resolve; }));
  const pending = f.ui.copySaved({id: "source", key_available: true});
  f.unmount();
  resolveCopy({key});
  await pending;
  assert.equal(f.ui.manualKey.value, "");
  assert.equal(f.clipboard.length, 0);
});


test("switching drafts cancels a pending saved-key copy", async () => {
  const f = fixture();
  let finish;
  f.delayCopy(new Promise(resolve => { finish = resolve; }));
  const pending = f.ui.copySaved({id: "source", key_available: true});
  f.ui.reset();
  finish({key: "lp_disposable_stale_key_1234567890"});
  await pending;
  assert.equal(f.clipboard.length, 0);
  assert.equal(f.ui.manualKey.value, "");
  assert.equal(f.ui.copying.value, "");
});


test("add and edit dialogs open only on demand, close on success, and clear cancelled keys", async () => {
  const { ui } = fixture();
  assert.equal(ui.editorDialog.value.open, false);
  await ui.openAdd();
  assert.equal(ui.editorDialog.value.open, true);
  ui.form.value.name = "应用";
  ui.generate();
  await ui.save();
  assert.equal(ui.editorDialog.value.open, false);
  await ui.edit(ui.items.value[0]);
  assert.equal(ui.editorDialog.value.open, true);
  assert.equal(ui.form.value.name, "应用");
  ui.generate();
  ui.closeEditor();
  assert.equal(ui.form.value.key, "");
  assert.equal(ui.editorDialog.value.open, false);
  assert.equal(ui.formatLast(null), "从未调用");
  assert.equal(ui.formatTokenCount(123456), "123.46K");
  assert.equal(ui.formatExact(123456), "123,456");
});

test("failed modal saves stay open with the draft intact and block Esc while saving", async () => {
  const f = fixture();
  await f.ui.openAdd();
  f.ui.form.value.name = "应用";
  f.ui.generate();
  const key = f.ui.form.value.key;
  f.fail(true);
  await f.ui.save();
  assert.equal(f.ui.editorDialog.value.open, true);
  assert.equal(f.ui.form.value.key, key);
  f.ui.busy.value = true;
  let prevented = false;
  f.ui.onEditorCancel({preventDefault() { prevented = true; }});
  assert.equal(prevented, true);
});


test("card filters search without changing global source usage totals", () => {
  const { ui } = fixture();
  ui.items.value = [
    {id: "one", name: "OpenClaw", enabled: true, usage: {total_tokens: 120, request_count: 3}},
    {id: "two", name: "Cherry Studio", enabled: false, usage: {total_tokens: 80, request_count: 2}},
  ];
  assert.equal(ui.summary.value.totalTokens, 200);
  assert.equal(ui.summary.value.requestCount, 5);
  assert.equal(ui.summary.value.enabledCount, 1);
  ui.search.value = "  oPEN  ";
  assert.equal(ui.visibleItems.value.length, 1);
  assert.equal(ui.visibleItems.value[0].name, "OpenClaw");
  ui.filter.value = "disabled";
  assert.equal(ui.visibleItems.value.length, 0);
  assert.equal(ui.summary.value.totalTokens, 200);
  ui.clearFilters();
  ui.filter.value = "disabled";
  assert.equal(ui.visibleItems.value[0].name, "Cherry Studio");
  ui.clearFilters();
  assert.equal(ui.visibleItems.value.length, 2);
});

test("source cards keep cumulative usage and omit the 24-hour curve", () => {
  assert.doesNotMatch(vue, /cs-trend|sparkline|近 24 小时|token_trend/);
  assert.match(vue, /累计 Token/);
  assert.match(vue, /调用次数/);
  assert.match(vue, /最后调用/);
});

test("classic source creation generates a masked key and a late close cannot erase a reopened form", async () => {
  const { ui } = fixture(true);
  await ui.openAdd();
  const key = ui.form.value.key;
  assert.match(key, /^sk-[0-9a-f]{48}$/);
  assert.equal(ui.reveal.value, false);
  ui.generate();
  assert.notEqual(ui.form.value.key, key);
  assert.equal(ui.reveal.value, false);
  ui.closeEditor();
  assert.equal(ui.form.value.key, "");
  await ui.openAdd();
  ui.onEditorClosed();
  assert.match(ui.form.value.key, /^sk-[0-9a-f]{48}$/);
  ui.form.value.name = "测试应用";
  await ui.save();
  const source = ui.items.value[0];
  await ui.edit(source);
  assert.equal(ui.form.value.key, "");
  await ui.remove(source);
  assert.equal(ui.editorDialog.value.open, false);
  assert.equal(ui.items.value.length, 0);
});
