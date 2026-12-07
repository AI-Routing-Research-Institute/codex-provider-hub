"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const root = path.join(__dirname, "..", "proxy_static", "src");

function apiFixture() {
  const pending = [];
  const context = vm.createContext({
    window: { location: {pathname: "/control/codex/"}, setTimeout, clearTimeout },
    Headers, Response, AbortController,
    fetch: (url, options) => new Promise((resolve, reject) => { pending.push({url, options, resolve, reject}); }),
  });
  const source = fs.readFileSync(path.join(root, "api.js"), "utf8").replaceAll("export ", "");
  vm.runInContext(source + "\nthis.api={controlFetch,controlUrl};", context);
  function respond(index, payload = {}, status = 200) {
    pending[index].resolve(new Response(JSON.stringify(payload), {status, headers: {"Content-Type":"application/json"}}));
  }
  return {api: context.api, pending, respond};
}

test("concurrent status reads share one request and preserve parameter isolation", async () => {
  const {api, pending, respond} = apiFixture();
  const first = api.controlFetch("/api/status?usage_window=all");
  const second = api.controlFetch("/api/status?usage_window=all");
  assert.equal(pending.length, 1);
  respond(0, {active_requests: 2});
  assert.equal((await first).active_requests, 2);
  assert.equal((await second).active_requests, 2);
  assert.equal((await api.controlFetch("/api/status?usage_window=all")).active_requests, 2);
  const otherWindow = api.controlFetch("/api/status?usage_window=today");
  const otherService = api.controlFetch("/control/claude/api/status?usage_window=all");
  assert.equal(pending.length, 3);
  respond(1); respond(2);
  await Promise.all([otherWindow, otherService]);
});

test("mutations invalidate cached config and failed reads are retried", async () => {
  const {api, pending, respond} = apiFixture();
  const config = api.controlFetch("/api/ui-config"); respond(0, {port:1}); await config;
  await api.controlFetch("/api/ui-config");
  assert.equal(pending.length, 1);
  const change = api.controlFetch("/api/providers/demo/select", {method:"POST"});
  respond(1); await change;
  const fresh = api.controlFetch("/api/ui-config"); respond(2, {port:2});
  assert.equal((await fresh).port, 2);
  const failure = api.controlFetch("/api/status"); respond(3, {detail:"offline"}, 503);
  await assert.rejects(failure, /offline/);
  const retry = api.controlFetch("/api/status"); respond(4); await retry;
  assert.equal(pending.length, 5);
  assert.equal(api.controlUrl("/healthz"), "/healthz");
});

test("a pending pre-mutation response never repopulates the new read cache", async () => {
  const {api, pending, respond} = apiFixture();
  const old = api.controlFetch("/api/status");
  const change = api.controlFetch("/api/providers/demo/select", {method:"POST"});
  respond(1); await change;
  respond(0, {old:true}); await old;
  const fresh = api.controlFetch("/api/status");
  assert.equal(pending.length, 3);
  respond(2, {old:false});
  assert.equal((await fresh).old, false);
});

test("inactive and browser-hidden request pages do no polling work", async () => {
  const source = fs.readFileSync(path.join(root, "components/RequestsView.vue"), "utf8");
  let calls = 0;
  const context = vm.createContext({
    props: {active:false}, document: {hidden:false}, loading:{value:false},
    windowName:{value:"24h"}, customRange:{value:null}, error:{value:""}, reloadAfterCurrent:false,
    localStorage:{setItem() {}}, requestParams:()=>new URLSearchParams(),
    loadSources() {}, controlFetch:async()=>{ calls++; return {}; },
    activeItems:{}, historyItems:{}, totalCount:{}, nextCursor:{}, providers:{}, emit() {},
  });
  vm.runInContext(source.slice(source.indexOf("async function loadRequests()"), source.indexOf("async function loadMore()")), context);
  await context.loadRequests();
  context.props.active = true; context.document.hidden = true;
  await context.loadRequests();
  assert.equal(calls, 0);
  context.document.hidden = false;
  await context.loadRequests();
  assert.equal(calls, 2);
});

test("providers and trend keep state but stop polling inactive views; connection uses healthz", () => {
  const app = fs.readFileSync(path.join(root, "App.vue"), "utf8");
  for (const view of ["providers", "requests", "usage"]) assert.ok(app.includes(`:active="activeView === '${view}'"`));
  for (const component of ["ProvidersView", "RequestsView", "UsageTrendView"]) {
    const source = fs.readFileSync(path.join(root, "components", component + ".vue"), "utf8");
    assert.match(source, /props\.active === false/);
    assert.match(source, /visibilitychange/);
    assert.match(source, /removeEventListener\('visibilitychange'/);
  }
  const connection = fs.readFileSync(path.join(root, "components/ConnectionStrip.vue"), "utf8");
  assert.match(connection, /health\.services\?\.\[props\.config\.service_id\]/);
  assert.match(connection, /controlFetch\('\/healthz'\)/);
  assert.doesNotMatch(connection, /controlFetch\('\/api\/status'\)/);
});
