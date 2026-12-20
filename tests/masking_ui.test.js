"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const vue = fs.readFileSync(path.join(__dirname, "../proxy_static/src/components/MaskingView.vue"), "utf8");
const css = fs.readFileSync(path.join(__dirname, "../proxy_static/src/masking.css"), "utf8");

function fixture() {
  const hooks = [];
  let report = { settings: { enabled: false, rules: { key: 'API Key' } }, items: [{ id: 'a', counts: { key: 2 }, findings: [] }], summary: { checked: 1, masked: 1 }, types: { key: 2 }, next_cursor: null };
  const calls = [];
  let delayed;
  let failSave = false;
  const context = vm.createContext({
    nextTick: fn => Promise.resolve().then(fn), ref: value => ({ value }), computed: fn => ({ get value() { return fn(); } }), onMounted() {}, onBeforeUnmount: fn => hooks.push(fn), URLSearchParams,
    window: { clearInterval() {}, setInterval() { return 1; } }, document: { visibilityState: 'visible' },
    jsonOptions: (method, body) => ({ method, body }),
    controlFetch: async (url, options) => {
      calls.push({ url, options });
      if (options) { if (failSave) throw new Error('写入失败'); report.settings.enabled = options.body.enabled; return { ...report.settings }; }
      if (delayed) { const value = delayed; delayed = null; return value; }
      return structuredClone(report);
    },
  });
  vm.runInContext(vue.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, '') + '\nthis.ui = { load, toggle, settings, selected, selectedId, showRecords, showOverview, recordsOpen, summary, items, error, loading, saving, filter, period, cursor, resetAndLoad, hits, browsingHistory };', context);
  return { ui: context.ui, calls, unmount: () => hooks.forEach(fn => fn()), delay: value => { delayed = value; }, report: value => { report = value; }, failSave: () => { failSave = true; } };
}

test('masking report starts on overview, opens records with details, filters them and persists the shared switch', async () => {
  const f = fixture();
  await f.ui.load();
  assert.equal(f.ui.recordsOpen.value, false);
  assert.equal(f.ui.selected.value, null);
  f.ui.period.value = '7d';
  await f.ui.showRecords('masked');
  assert.match(f.calls.at(-1).url, /window=7d&state=masked/);
  assert.equal(f.ui.selected.value.id, 'a');
  assert.equal(f.ui.hits(f.ui.selected.value), 2);
  f.ui.showOverview();
  assert.equal(f.ui.recordsOpen.value, false);
  assert.equal(f.ui.period.value, '7d');
  await f.ui.toggle(true);
  assert.equal(f.ui.settings.value.enabled, true);
  const save = f.calls.find(call => call.options);
  assert.equal(save.url, '/api/masking/settings');
  assert.equal(save.options.method, 'PUT');
  assert.equal(save.options.body.enabled, true);
});

test('default details follow the latest record while manually selected details survive refresh', async () => {
  const f = fixture();
  function setRows(ids) {
    f.report({ items: ids.map(id => ({ id })), settings: {}, summary: {}, types: {} });
    return f.ui.load();
  }
  await f.ui.showRecords('all');
  await setRows(['a']);
  await setRows(['b', 'a']);
  assert.equal(f.ui.selected.value.id, 'b');
  f.ui.selectedId.value = 'a';
  await setRows(['c', 'b', 'a']);
  assert.equal(f.ui.selected.value.id, 'a');
  await setRows(['c']);
  assert.equal(f.ui.selected.value.id, 'c');
  await setRows([]);
  assert.equal(f.ui.selected.value, null);
});

test('state filtering and pagination do not mix older requests into a newer filter', async () => {
  const f = fixture();
  let release;
  f.delay(new Promise(resolve => { release = resolve; }));
  const old = f.ui.load();
  f.ui.filter.value = 'failed';
  await f.ui.resetAndLoad();
  release({ items: [{ id: 'stale' }], settings: {}, summary: {}, types: {} });
  await old;
  assert.equal(f.ui.items.value[0].id, 'a');
  assert.ok(f.calls.at(-1).url.includes('state=failed'));
  f.ui.cursor.value = 1;
  await f.ui.load(true);
  assert.equal(f.ui.items.value.length, 1);
  assert.equal(f.ui.browsingHistory.value, true);
});

test('save failure leaves switch unchanged and unmount ignores pending reads', async () => {
  const f = fixture();
  await f.ui.load();
  f.failSave();
  await f.ui.toggle(true);
  assert.equal(f.ui.settings.value.enabled, false);
  // A successful read must not erase the failed-save message.
  assert.match(f.ui.error.value, /写入失败/);
  let release;
  f.delay(new Promise(resolve => { release = resolve; }));
  const pending = f.ui.load();
  f.unmount();
  release({ items: [{ id: 'stale' }] });
  await pending;
  assert.equal(f.ui.items.value[0].id, 'a');
  const count = f.calls.length;
  await f.ui.load();
  assert.equal(f.calls.length, count);
});

test('records keep a bounded scrolling list and persistent details', () => {
  assert.match(vue, /v-else class="mr-records-workspace"/);
  assert.match(vue, /<aside class="mp-detail mr-panel mr-detail"/);
  assert.doesNotMatch(vue, /关闭详情|closeDetails/);
  assert.match(css, /\.mr-records-workspace \.mr-table-wrap\s*\{[^}]*overflow:\s*auto/);
  assert.match(css, /\.mr-records-workspace \.mr-record-table th\s*\{[^}]*position:\s*sticky/);
  assert.match(css, /\.app-window:has\(\.mr-records-page\)\s*\{[^}]*100dvh/);
});

test('masking report follows the report sample information hierarchy', () => {
  assert.match(vue, /class="masking-page masking-report-page"/);
  assert.match(vue, /脱敏报告/);
  assert.match(vue, /class="[^"]*mr-stats/);
  assert.match(vue, /class="mr-record-table"/);
  assert.match(vue, /<th>会话 \/ 供应商<\/th>/);
  assert.match(vue, /class="mr-detail-meta"/);
  assert.match(vue, /原始正文不保存/);
  assert.match(vue, /替换后的标记/);
  assert.match(css, /\.masking-report-page \.mr-shell/);
  assert.match(css, /\.masking-report-page \.mr-record-table/);
  assert.match(css, /\.masking-report-page \.mr-code/);
});

test('original preview loads only on click, conceals on exit and ignores a late response', async () => {
  const component = fs.readFileSync(path.join(__dirname, '../proxy_static/src/components/OriginalPreview.vue'), 'utf8');
  const record = { id: 'a', originals_available: true, preview_until: Date.now() / 1000 + 86400 };
  const calls = [];
  let pending, expire, unmount;
  const context = vm.createContext({
    defineProps: () => ({ record, group: { token: 'marker' } }),
    ref: value => ({ value }), computed: fn => ({ get value() { return fn(); } }),
    watch: (_, cb) => cb(), onMounted() {}, onBeforeUnmount: cb => { unmount = cb; },
    setTimeout: cb => { expire = cb; return 1; }, clearTimeout() {},
    document: { removeEventListener() {} },
    controlFetch: (url, options) => {
      calls.push([url, options.method]);
      return new Promise(resolve => { pending = resolve; });
    },
  });
  vm.runInContext(component.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, '') + '\nthis.ui = { value, available, toggle };', context);
  const ui = context.ui;
  assert.equal(ui.value.value, null);
  assert.equal(calls.length, 0);
  const first = ui.toggle();
  pending({ value: 'example' });
  await first;
  assert.equal(ui.value.value, 'example');
  await ui.toggle();
  assert.equal(ui.value.value, null);
  assert.deepEqual(calls, [['/api/masking/original/a/marker', 'POST']]);
  const second = ui.toggle();
  unmount();
  pending({ value: 'late' });
  await second;
  assert.equal(ui.value.value, null);
  expire();
  assert.equal(ui.available.value, false);
});
