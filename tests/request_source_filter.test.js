"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const root = path.join(__dirname, "..", "proxy_static");
const modern = fs.readFileSync(path.join(root, "src/components/RequestsView.vue"), "utf8");
const classic = fs.readFileSync(path.join(root, "classic/app.js"), "utf8");
const rows = [
  {id: "first", name: "App", fingerprint: "abcdef012345", enabled: true},
  {id: "second", name: "App", fingerprint: "123456abcdef", enabled: false},
];

function modernFixture({ failSources = false, pending } = {}) {
  const calls = [];
  const watchers = [];
  const script = modern.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  const context = vm.createContext({
    ref: value => ({value}), computed: fn => ({get value() { return fn(); }}),
    defineProps: () => ({navigationProviderId: "", config: {}}), defineEmits: () => () => {},
    onMounted() {}, onBeforeUnmount() {}, watch: (_, callback) => watchers.push(callback),
    localStorage: {getItem: () => null, setItem() {}},
    window: {clearTimeout() {}, setTimeout() {}, setInterval() {}, clearInterval() {}},
    URLSearchParams, document: { hidden: false },
    controlFetch: async url => {
      calls.push(url);
      if (url === "/api/client-sources") {
        if (failSources) throw new Error("unavailable");
        return {items: rows};
      }
      if (url === "/api/status") return {providers: [], active_requests: 0};
      if (pending) return await pending(url);
      return {active: [], items: [{model: "filtered"}], total_count: 1, next_cursor: "next"};
    },
  });
  vm.runInContext(script + "\nthis.ui = { sourceFilter, sourceOptions, sourceError, providerFilter, query, nextCursor, historyItems, cacheTotals, error, loadRequests, loadMore, loadSources, requestParams };", context);
  return {ui: context.ui, calls, watchers};
}

test("modern source selection uses IDs, preserves pagination, and resets on provider navigation", async () => {
  const {ui, calls, watchers} = modernFixture();
  await ui.loadSources();
  assert.equal(ui.sourceOptions.value[2].label, "App · abcdef012345");
  assert.equal(ui.sourceOptions.value[3].label, "App · 123456abcdef（已停用）");
  ui.sourceFilter.value = "second";
  ui.providerFilter.value = "relay";
  ui.query.value = "needle";
  await ui.loadRequests();
  await ui.loadMore();
  const queries = calls.filter(url => url.startsWith("/api/requests?")).map(url => new URLSearchParams(url.split("?")[1]));
  assert.equal(queries[0].get("source_id"), "second");
  assert.equal(queries[0].get("provider_id"), "relay");
  assert.equal(queries[0].get("query"), "needle");
  assert.equal(queries[1].get("source_id"), "second");
  assert.equal(queries[1].get("cursor"), "next");
  ui.sourceFilter.value = "__none__";
  assert.equal(ui.requestParams().get("source_id"), "__none__");
  watchers[0]("other-provider");
  assert.equal(ui.sourceFilter.value, "");
  assert.equal(ui.requestParams().has("source_id"), false);
});

test("source-list errors leave request loading usable and retain a removed selection", async () => {
  const {ui} = modernFixture({failSources: true});
  ui.sourceFilter.value = "deleted";
  await ui.loadRequests();
  assert.match(ui.sourceError.value, /来源列表读取失败/);
  assert.equal(ui.error.value, "");
  assert.equal(ui.historyItems.value[0].model, "filtered");
  assert.equal(ui.sourceOptions.value.at(-1).label, "已移除的来源");
  assert.equal(ui.sourceOptions.value.at(-1).value, "deleted");
});

test("changing source during pagination discards the previous source response", async () => {
  let resolve;
  const waiting = new Promise(done => { resolve = done; });
  const {ui} = modernFixture({pending: () => waiting});
  ui.sourceFilter.value = "first";
  ui.nextCursor.value = "cursor";
  const load = ui.loadMore();
  ui.sourceFilter.value = "second";
  resolve({items: [{model: "old-source"}], next_cursor: null});
  await load;
  assert.equal(ui.historyItems.value.length, 0);
  assert.equal(ui.nextCursor.value, "cursor");
});

function classicFixture() {
  const calls = [];
  const requestSource = {value: "second", options: [], replaceChildren() { this.options = []; }, append(option) { this.options.push(option); }};
  const context = vm.createContext({
    requestSource, requestSourcesLoading: false, requestSourcesReadAt: 0,
    requestList: {}, requestLoading: false, requestActiveItems: [], requestHistoryItems: [],
    requestNextCursor: null, requestTotalCount: 0, requestCacheSummary: null, requestLoadedMore: false, requestError: null, requestSequence: 0,
    requestStatus: {value: "all"}, requestProvider: {value: "relay"}, requestQuery: {value: "needle"},
    document: {createElement: () => ({}), querySelector: () => ({})}, URLSearchParams,
    controlUrl: url => url, renderRequests() {}, showToast() {},
    timeRangeParams: () => new URLSearchParams({window: "24h"}),
    fetchControl: async url => {
      calls.push(url);
      return {ok: true, json: async () => url.includes("client-sources") ? {items: rows} : {items: [], total_count: 0, next_cursor: "next"}};
    },
  });
  const loader = classic.slice(classic.indexOf("async function readRequestSources"), classic.indexOf("function createRequestProviderCell"));
  const requests = classic.slice(classic.indexOf("async function readRequests"), classic.indexOf("function openAllRequests"));
  vm.runInContext(loader + requests + "\nthis.ui = {readRequestSources, readRequests};", context);
  return {context, calls, requestSource};
}

test("cache totals belong to the filter, not the cursor page, in both consoles", async () => {
  const summary = { request_count: 2, input_tokens: 1000, cached_tokens: 400 };
  const response = url => ({
    items: [], total_count: 2, next_cursor: "more",
    cache_summary: url.includes("source_id=second") && !url.includes("cursor=") ? summary : null,
  });
  const {context} = classicFixture();
  context.requestRecordKey = row => row.id;
  context.fetchControl = async url => ({ok: true, json: () => response(url)});
  await context.ui.readRequests({reset: true});
  assert.deepEqual(context.requestCacheSummary, summary);
  await context.ui.readRequests({loadMore: true});
  assert.deepEqual(context.requestCacheSummary, summary);
  context.requestSource.value = "first";
  await context.ui.readRequests({reset: true});
  assert.equal(context.requestCacheSummary, null);
  const {ui} = modernFixture({pending: response});
  ui.sourceFilter.value = "second";
  await ui.loadRequests();
  assert.deepEqual(ui.cacheTotals.value, summary);
  await ui.loadMore();
  assert.deepEqual(ui.cacheTotals.value, summary);
  ui.sourceFilter.value = "first";
  await ui.loadRequests();
  assert.equal(ui.cacheTotals.value, null);
});

test("classic source selection preserves disabled keys and filters initial and paginated requests", async () => {
  const {context, calls, requestSource} = classicFixture();
  await context.ui.readRequestSources();
  assert.equal(requestSource.value, "second");
  assert.equal(requestSource.options[3].textContent, "App · 123456abcdef（已停用）");
  await context.ui.readRequests({reset: true});
  await context.ui.readRequests({loadMore: true});
  const queries = calls.filter(url => url.startsWith("/api/requests?")).map(url => new URLSearchParams(url.split("?")[1]));
  assert.equal(queries[0].get("source_id"), "second");
  assert.equal(queries[0].get("provider_id"), "relay");
  assert.equal(queries[1].get("cursor"), "next");
  assert.equal(queries[1].get("source_id"), "second");
  requestSource.value = "";
  await context.ui.readRequests({reset: true});
  assert.equal(new URLSearchParams(calls.at(-1).split("?")[1]).has("source_id"), false);
});
