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
