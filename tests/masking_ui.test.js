"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const vue = fs.readFileSync(path.join(__dirname, "../proxy_static/src/components/MaskingView.vue"), "utf8");
const css = fs.readFileSync(path.join(__dirname, "../proxy_static/src/masking.css"), "utf8");

function fixture(classic = false) {
  const hooks = [];
  let report = { settings: { enabled: false, rules: { key: 'API Key', email: '邮箱', phone: '手机号' } }, items: [{ id: 'a', counts: { key: 2 }, findings: [] }], summary: { checked: 1, masked: 1 }, types: { key: 2 }, next_cursor: null };
  const calls = [];
  let delayed;
  let failSave = false;
  const context = vm.createContext({
    defineProps: () => ({ classic }), nextTick: fn => Promise.resolve().then(fn), ref: value => ({ value }), computed: fn => ({ get value() { return fn(); } }), onMounted() {}, onBeforeUnmount: fn => hooks.push(fn), URLSearchParams,
    window: { clearInterval() {}, setInterval() { return 1; } }, document: { visibilityState: 'visible' },
    jsonOptions: (method, body) => ({ method, body }),
    controlFetch: async (url, options) => {
      calls.push({ url, options });
      if (options) { if (failSave) throw new Error('写入失败'); report.settings.enabled = options.body.enabled; return { ...report.settings }; }
      if (delayed) { const value = delayed; delayed = null; return value; }
      return structuredClone(report);
    },
  });
  vm.runInContext(vue.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, '') + '\nthis.ui = { load, toggle, settings, selected, selectedId, showRecords, showOverview, recordsOpen, summary, items, error, loading, saving, filter, kindFilter, typeOptions, period, cursor, resetAndLoad, hits, detailFindings, uniqueFindings, displayCounts, displayHits, browsingHistory, movePage, retryReport, page, visibleRecords, pageCount, filteredCount, issues, visibleHits };', context);
  return { ui: context.ui, calls, unmount: () => hooks.forEach(fn => fn()), delay: value => { delayed = value; }, report: value => { report = value; }, failSave: () => { failSave = true; } };
}

test('masking report starts on overview, opens records with details, filters them and persists the shared switch', async () => {
  const f = fixture();
  await f.ui.load();
  assert.equal(f.ui.recordsOpen.value, false);
  assert.equal(f.ui.selected.value, null);
  f.ui.period.value = '7d';
  await f.ui.showRecords('masked');
  assert.match(f.calls.at(-1).url, /window=7d&state=masked&kind=all/);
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

test('type filter is sent with status and changing it resets pagination', async () => {
  const f = fixture();
  await f.ui.load();
  f.ui.filter.value = 'masked';
  f.ui.kindFilter.value = 'email';
  f.ui.cursor.value = 'older';
  await f.ui.resetAndLoad();
  assert.match(f.calls.at(-1).url, /state=masked/);
  assert.match(f.calls.at(-1).url, /kind=email/);
  assert.equal(f.ui.cursor.value, null);
  assert.equal(f.ui.items.value[0].id, 'a');
  assert.deepEqual(Array.from(f.ui.typeOptions.value, option => option.id), ['key', 'email', 'phone']);
});

test('selected type is prioritized in detail previews and finding counts', async () => {
  const f = fixture();
  f.report({
    settings: { rules: { key: 'API Key', email: '邮箱' } },
    items: [{ id: 'mixed', counts: { key: 2, email: 2 }, findings: [
      { kind: 'key', label: 'API Key', placeholder: 'mask-key-1' },
      { kind: 'key', label: 'API Key', placeholder: 'mask-key-2' },
      { kind: 'email', label: '邮箱', placeholder: 'mask-email-1' },
      { kind: 'email', label: '邮箱', placeholder: 'mask-email-2' },
    ] }],
  });
  await f.ui.showRecords('all');
  assert.equal(f.ui.uniqueFindings.value[0].label, 'API Key');
  f.ui.kindFilter.value = 'email';
  assert.deepEqual(Array.from(f.ui.detailFindings.value, finding => finding.kind), ['email', 'email']);
  assert.deepEqual(Array.from(f.ui.uniqueFindings.value, finding => finding.label), ['邮箱', '邮箱']);
  assert.deepEqual({ ...f.ui.displayCounts.value }, { email: 2 });
  assert.equal(f.ui.displayHits.value, 2);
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
  assert.match(vue, /aria-label="脱敏类型筛选"/);
  assert.match(vue, /原始正文不保存/);
  assert.match(vue, /替换后的标记/);
  assert.match(css, /\.masking-report-page \.mr-shell/);
  assert.match(css, /\.masking-report-page \.mr-record-table/);
  assert.match(css, /\.masking-report-page \.mr-code/);
});

test('masking switches keep original retention beside the enable switch', () => {
  assert.match(vue, /class="mp-switch-label mr-toggle mr-retention-toggle"/);
  assert.match(vue, /:checked="settings\.retain_originals"/);
  assert.match(vue, /saveSettings\(\{ retain_originals: \$event\.target\.checked \}\)/);
  assert.doesNotMatch(vue, /class="mr-retention"/);
  assert.match(css, /\.masking-report-page \.mr-retention-toggle/);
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

test('original preview explains never retained, cleared, and expired values', () => {
  const component = fs.readFileSync(path.join(__dirname, '../proxy_static/src/components/OriginalPreview.vue'), 'utf8');
  assert.match(component, /记录时未建立缓存/);
  assert.match(component, /原值缓存已清除/);
  assert.match(component, /原值已过期/);
});

function maskBatch(start, count, more, extra = {}) {
  return {
    settings: { rules: { email: '邮箱' } }, summary: { checked: 1353, masked: 739 }, type_requests: { email: 239 },
    items: Array.from({ length: count }, (_, i) => ({
      id: 'item' + (i + start), counts: { email: 1, key: 2 }, findings: [{ kind: 'email', label: '邮箱', placeholder: 'test' }],
    })),
    next_cursor: more ? 1234 : null, ...extra,
  };
}

test('classic masking keeps the 24h total across 6-row pages and 50-row API batches on legacy services', async () => {
  const f = fixture(true);
  f.report(maskBatch(0, 50, true));
  await f.ui.showRecords('all');
  assert.equal(f.ui.pageCount.value, 226);
  for (let n = 1; n < 8; n++) await f.ui.movePage(1);
  assert.equal(f.ui.page.value, 7);
  assert.equal(f.calls.length, 1);
  f.report(maskBatch(50, 50, true, { summary: { checked: 1399 } }));
  await f.ui.movePage(1);
  assert.equal(f.ui.filteredCount.value, 1353);
  assert.equal(f.ui.pageCount.value, 226);
  assert.equal(f.ui.selected.value.id, 'item48');
  assert.deepEqual(Array.from(f.ui.visibleRecords.value, item => item.id), [48,49,50,51,52,53].map(i => 'item' + i));
  assert.match(f.calls[1].url, /before=1234$/);
  await f.ui.movePage(-1);
  assert.equal(f.ui.selected.value.id, 'item42');
  assert.equal(f.calls.length, 2);
});

test('classic masking uses exact totals where possible, never guesses a combined filter or exposes stale details', async () => {
  const f = fixture(true);
  f.report(maskBatch(0, 50, true));
  await f.ui.showRecords('masked');
  assert.equal(f.ui.filteredCount.value, 739);
  await f.ui.showRecords('all', 'email');
  assert.equal(f.ui.filteredCount.value, 239);
  assert.equal(f.ui.displayHits.value, 1);
  assert.equal(f.ui.visibleHits(f.ui.selected.value), 1);
  await f.ui.showRecords('masked', 'email');
  assert.equal(f.ui.pageCount.value, null);
  f.report(maskBatch(0, 50, true, { filtered_count: 55, next_cursor_id: 'tie-id' }));
  await f.ui.showRecords('masked', 'email');
  assert.equal(f.ui.pageCount.value, 10);
  f.report(maskBatch(50, 5, false, { filtered_count: 60 }));
  for (let n = 0; n < 10; n++) await f.ui.movePage(1);
  assert.match(f.calls.at(-1).url, /before=1234&before_id=tie-id/);
  assert.equal(f.ui.selected.value.id, 'item54');
  assert.equal(f.ui.filteredCount.value, 55);
  assert.equal(f.ui.visibleRecords.value.length, 1);
  f.ui.showOverview();
  assert.equal(f.ui.kindFilter.value, 'all');
  assert.equal(f.ui.page.value, 0);
  assert.equal(f.ui.selected.value, null);
});

test('a background report refresh cannot eat a page click or overwrite a newer filter', async () => {
  const f = fixture(true);
  f.report(maskBatch(0, 50, true));
  await f.ui.showRecords('all');
  let release;
  f.delay(new Promise(resolve => { release = resolve; }));
  const poll = f.ui.load(false, true);
  assert.equal(f.ui.loading.value, false);
  await f.ui.movePage(1);
  release(maskBatch(100, 50, true));
  await poll;
  assert.equal(f.ui.page.value, 1);
  assert.equal(f.ui.selected.value.id, 'item6');
  for (let n = 1; n < 7; n++) await f.ui.movePage(1);
  f.delay(new Promise(resolve => { release = resolve; }));
  const next = f.ui.movePage(1);
  f.report(maskBatch(501, 1, false));
  await f.ui.showRecords('warning');
  release(maskBatch(50, 50, true));
  await next;
  assert.equal(f.ui.selected.value.id, 'item501');
  assert.equal(f.ui.page.value, 0);
  assert.equal(f.ui.pageCount.value, 1);
});

test('a failed next batch can be retried from the same cursor without losing the current selection', async () => {
  const f = fixture(true);
  f.report(maskBatch(0, 50, true, { filtered_count: 61, next_cursor_id: 'row-49' }));
  await f.ui.showRecords('all');
  for (let n = 1; n < 8; n++) await f.ui.movePage(1);
  f.ui.selectedId.value = 'item45';
  f.delay(Promise.reject(new Error('offline')));
  await f.ui.movePage(1);
  assert.match(f.ui.error.value, /读取下一页失败/);
  assert.equal(f.ui.page.value, 7);
  assert.equal(f.ui.selected.value.id, 'item45');
  const last = f.calls.at(-1).url;
  assert.match(last, /before=1234&before_id=row-49/);
  f.report(maskBatch(50, 11, false));
  await f.ui.retryReport();
  assert.equal(f.calls.at(-1).url, last);
  assert.equal(f.ui.error.value, '');
  assert.equal(f.ui.page.value, 8);
  assert.equal(f.ui.selected.value.id, 'item48');
  assert.equal(f.ui.pageCount.value, 11);
});

test('background errors do not interrupt browsing, and selecting a new filter clears the failed cursor', async () => {
  const f = fixture(true);
  f.report(maskBatch(0, 50, true));
  await f.ui.showRecords('all');
  let fail;
  f.delay(new Promise((resolve, reject) => { fail = reject; }));
  const poll = f.ui.load(false, true);
  await f.ui.movePage(1);
  fail(new Error('stale'));
  await poll;
  assert.equal(f.ui.error.value, '');
  for (let n = 1; n < 7; n++) await f.ui.movePage(1);
  f.delay(Promise.reject(new Error('offline')));
  await f.ui.movePage(1);
  await f.ui.movePage(-1);
  assert.equal(f.ui.error.value, '');
  await f.ui.movePage(1);
  f.delay(Promise.reject(new Error('offline')));
  await f.ui.movePage(1);
  f.delay(Promise.reject(new Error('new filter')));
  await f.ui.showRecords('masked', 'email');
  assert.match(f.ui.error.value, /new filter/);
  f.report(maskBatch(90, 1, false));
  await f.ui.retryReport();
  assert.match(f.calls.at(-1).url, /state=masked&kind=email$/);
  assert.equal(f.ui.selected.value.id, 'item90');
});
