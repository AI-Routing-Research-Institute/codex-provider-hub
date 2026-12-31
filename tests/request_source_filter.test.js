"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const root = path.join(__dirname, "..", "proxy_static");
const classic = fs.readFileSync(path.join(root, "classic/app.js"), "utf8");
const rows = [
  {id: "first", name: "App", fingerprint: "abcdef012345", enabled: true},
  {id: "second", name: "App", fingerprint: "123456abcdef", enabled: false},
];

function classicFixture() {
  const calls = [];
  const requestSource = {value: "second", options: [], replaceChildren() { this.options = []; }, append(option) { this.options.push(option); }};
  const context = vm.createContext({
    requestSource, requestSourcesLoading: false, requestSourcesReadAt: 0,
    requestRecordKey: row => row.id, requestList: {}, requestLoading: false, requestActiveItems: [], requestHistoryItems: [],
    requestNextCursor: null, requestTotalCount: 0, requestCacheSummary: null, requestLoadedMore: false, requestError: null, requestSequence: 0,
    requestStatus: {value: "all"}, requestProvider: {value: "relay"}, requestQuery: {value: "needle"},
    requestTarget: {form: {reset() {}}},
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

test("cache totals cover all pages of the selected filter", async () => {
  const summary = { request_count: 2, input_tokens: 1000, cached_tokens: 400 };
  const response = url => ({
    items: [], total_count: 2, next_cursor: "more",
    cache_summary: url.includes("source_id=second") && !url.includes("cursor=") ? summary : null,
  });
  const {context} = classicFixture();
  context.fetchControl = async url => ({ok: true, json: () => response(url)});
  await context.ui.readRequests({reset: true});
  assert.deepEqual(context.requestCacheSummary, summary);
  await context.ui.readRequests({loadMore: true});
  assert.deepEqual(context.requestCacheSummary, summary);
  context.requestSource.value = "first";
  await context.ui.readRequests({reset: true});
  assert.equal(context.requestCacheSummary, null);
});

test("source errors preserve a removed selection and leave history usable", async () => {
  const {context, requestSource} = classicFixture();
  requestSource.value = "deleted";
  await context.ui.readRequestSources();
  assert.equal(requestSource.options.at(-1).textContent, "已移除的来源");
  context.requestSourcesReadAt = 0;
  context.fetchControl = async url => url.includes("client-sources")
    ? { ok: false }
    : { ok: true, json: () => ({ items: [{model: "filtered"}] }) };
  await context.ui.readRequestSources();
  assert.match(requestSource.title, /来源列表读取失败/);
  await context.ui.readRequests({reset: true});
  assert.equal(context.requestHistoryItems[0].model, "filtered");
  assert.equal(context.requestError, null);
});

test("changing source during pagination discards the previous source response", async () => {
  const {context, requestSource} = classicFixture();
  await context.ui.readRequestSources();
  let resolve;
  const pending = new Promise(done => { resolve = done; });
  context.requestNextCursor = "cursor";
  context.fetchControl = url => url.includes("cursor=")
    ? pending
    : {ok: true, json: () => ({items: [{model: "new"}], next_cursor: "next"})};
  const load = context.ui.readRequests({loadMore: true});
  requestSource.value = "first";
  await context.ui.readRequests({reset: true});
  resolve({ok: true, json: () => ({items: [{model: "old"}]})});
  await load;
  assert.equal(context.requestHistoryItems.length, 1);
  assert.equal(context.requestHistoryItems[0].model, "new");
  assert.equal(context.requestNextCursor, "next");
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
  assert.equal(queries[0].get("query"), "needle");
  assert.equal(queries[1].get("cursor"), "next");
  assert.equal(queries[1].get("source_id"), "second");
  requestSource.value = "__none__";
  await context.ui.readRequests({reset: true});
  assert.equal(new URLSearchParams(calls.at(-1).split("?")[1]).get("source_id"), "__none__");
  requestSource.value = "";
  await context.ui.readRequests({reset: true});
  assert.equal(new URLSearchParams(calls.at(-1).split("?")[1]).has("source_id"), false);
});
