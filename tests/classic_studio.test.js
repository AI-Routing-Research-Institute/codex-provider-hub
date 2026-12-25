"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const read = file => fs.readFileSync(path.join(__dirname, "../proxy_static", file), "utf8");
const app = read("classic/app.js");
const usage = [read("src/token-format.js"), read("src/studio-usage.js")].join("\n")
  .replace(/^import .*$/gm, "").replace(/^export /gm, "");
const calc = vm.runInNewContext(usage + "\n({ buildPoints, rankUsage, composition, formatMetric })");
const retryPreview = vm.runInNewContext(app.slice(app.indexOf("function retryPreview("), app.indexOf("function renderRetryPreview(")) + "\nretryPreview");

test("usage computes a weighted cumulative success rate and distinguishes no requests from zero success", () => {
  const data = [[0, 0, 0], [1, 0, 20], [4, 3, 100], [0, 0, 0]].map(([request_count, successful_requests, total_tokens], index) =>
    ({ request_count, successful_requests, total_tokens, start_at: index * 3600000 }));
  const values = (metric, cumulative) => Array.from(calc.buildPoints(data, "hour", metric, cumulative), item => item.value);
  assert.deepEqual(values("success", false), [null, 0, 75, null]);
  assert.deepEqual(values("success", true), [null, 0, 60, 60]);
  assert.deepEqual(values("tokens", true), [0, 20, 120, 120]);
  assert.deepEqual(values("requests", false), [0, 1, 4, 0]);
  assert.equal(calc.formatMetric("success", null), "—");
  assert.equal(calc.formatMetric("success", 0), "0.0%");
});

test("empty intervals make gaps, not zero-rate line segments, and single data points remain visible", () => {
  const plot = read("src/components/StudioPlot.vue").match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  const points = Array.from({ length: 20 }, (_, i) => ({ value: ({ 1: 0, 2: 100, 5: 80 })[i] ?? null }));
  const ctx = { defineProps: () => ({ metric: "success", chart: "trend", points }), watch() {},
    computed: f => ({ get value() { return f(); } }), ref: value => ({ value }) };
  const { segments, dots, area, bars } = vm.runInNewContext(usage + "\n" + plot + "\n({ segments, dots, area, bars })", ctx);
  assert.deepEqual(Array.from(segments.value, line => line.length), [2, 1]);
  assert.equal(dots.value.length, 1);
  assert.equal(area.value.match(/Z/g).length, 2);
  assert.equal(bars.value.match(/M/g).length, 3);
});

test("usage distribution totals one hundred cells and selecting a provider scopes the ranking", () => {
  const status = { providers: [{ provider_id: "a", name: "A" }, { provider_id: "b", name: "B" }],
    usage: { by_provider: { a: { total_tokens: 700 }, b: { total_tokens: 800 }, archived: { total_tokens: 900 }, c: { total_tokens: 0 } } } };
  const rows = calc.rankUsage(status, "", {});
  assert.deepEqual(Array.from(rows, row => row.id), ["archived", "b", "a"]);
  assert.equal(calc.composition(rows).length, 100);
  const selected = calc.rankUsage(status, "b", { total_tokens: 11 });
  assert.equal(selected.length, 1);
  assert.equal(selected[0].percent, 100);
  assert.equal(selected[0].amount, 11);
  assert.equal(calc.rankUsage(status, "b", { total_tokens: 0 }).length, 0);
});

test("retry preview respects retry limit, backoff cap, key order and immediate forward hops", () => {
  const providers = [{ name: "A", current: true, api_key_count: 2 }, { name: "B", api_key_count: 1 }]
    .map(item => ({ ...item, backup_enabled: true, has_credentials: true, compatible: true }));
  const policy = { enabled: true, failover_enabled: true, max_attempts: -1, failover_attempts_per_provider: 2,
    circuit_failure_threshold: 3, strategy: "exponential", delay_seconds: 1, max_delay_seconds: 3 };
  const steps = retryPreview(policy, providers);
  assert.deepEqual(Array.from(steps, step => step.label), ["A · Key 1", "A · Key 1", "A · Key 2", "A · Key 2", "B"]);
  assert.deepEqual(Array.from(steps, step => step.elapsed), [0, 1, 3, 6, 6]);
  assert.equal(retryPreview({ ...policy, enabled: false }, providers).length, 1);
  assert.equal(retryPreview({ ...policy, max_attempts: 2 }, providers).length, 2);
  assert.deepEqual(Array.from(retryPreview({ ...policy, failover_enabled: false, strategy: "fixed" }, providers), step => step.elapsed), [0, 1, 2, 3, 4]);
  assert.equal(retryPreview(policy, []).length, 0);
});
