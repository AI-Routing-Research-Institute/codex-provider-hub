"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const helpers = import("../proxy_static/src/request-timing.js");

test("a long-running attempt keeps ticking independently of total duration", async () => {
  const { timing } = await helpers;
  const item = { state: "running", phase: "receiving", started_at: 0, retry_count: 3, attempt_started_at: 100000 };
  const active = timing(item, 171000);
  assert.equal(active.phase, "接收中");
  assert.equal(active.label, "1:11");
  assert.equal(active.secondary, "累计 2:51");
  assert.equal(active.hint, "第 4 次尝试");
  assert.equal(timing(item, 172000).label, "1:12");
});

test("waiting shows a countdown separately and never invents another attempt", async () => {
  const { timing } = await helpers;
  const item = { state: "running", phase: "retrying", retry_at: 92000, started_at: 0, retry_count: 1 };
  const view = timing(item, 90001);
  assert.equal(view.countdown, "2s 后重试");
  assert.equal(view.label, "累计 1:30");
  assert.equal(view.hint, "已失败 1 次");
  assert.equal(timing(item, 93000).countdown, "准备重试");
});

test("success retains retries and old records never infer missing timings", async () => {
  const { timing } = await helpers;
  const row = { state: "succeeded", retry_count: 92, duration_ms: 771000, finished_at: 800000 };
  assert.equal(timing(row).label, "—");
  assert.equal(timing(row).secondary, "累计 12:51");
  assert.equal(timing(row).hint, "重试 92 次");
  assert.equal(timing({ ...row, attempt_started_at: 789000 }).label, "11s");
  assert.equal(timing({ ...row, retry_count: 0 }).secondary, "");
});

test("only identical adjacent failures of a single provider can be folded", async () => {
  const { groupEvents, errorName } = await helpers;
  const base = { kind: "http_503", provider_id: "a", summary: "busy" };
  const groups = groupEvents([
    { ...base, attempt: 6 }, { ...base, attempt: 5 }, { ...base, attempt: 4, provider_id: "b" },
    { ...base, attempt: 3 }, { ...base, attempt: 1 },
  ]);
  assert.deepEqual(groups.map(g => g.events.length), [2, 1, 1, 1]);
  assert.equal(errorName(base.kind), "HTTP 503");
});

test("narrow view hides repeated model names but keeps genuine route changes", async () => {
  const { modelRoute } = await helpers;
  assert.equal(modelRoute({ model: "x", upstream_response_model: "x" }), "");
  assert.equal(modelRoute({ model: "x", upstream_model: "x", upstream_response_model: "x" }), "");
  assert.equal(modelRoute({ model: "x", upstream_model: "y", upstream_response_model: "z" }), "→ y → z");
});

test("formats request and response body byte sizes without token units", async () => {
  const { formatBytes } = await helpers;
  assert.equal(formatBytes(null), "未记录");
  assert.equal(formatBytes(0), "0 B");
  assert.equal(formatBytes(1536), "1.5 KB");
  assert.equal(formatBytes(2 * 1024 * 1024), "2.0 MB");
});

test("formats breakdown segments as shares of the total", async () => {
  const { shareWidth, shareLabel } = await helpers;
  assert.equal(shareWidth(62, 100), "62%");
  assert.equal(shareLabel(62, 100), "62%");
  assert.equal(shareLabel(1, 10000), "<0.1%");
  assert.equal(shareLabel(0, 1000), "0%");
  assert.equal(shareWidth(1, 0), "0%");
});

test("request details show image bytes as a separate breakdown category", () => {
  const root = path.join(__dirname, "..", "proxy_static", "src");
  const component = fs.readFileSync(path.join(root, "components", "RequestTimeline.vue"), "utf8");
  const styles = fs.readFileSync(path.join(root, "request-timeline.css"), "utf8");
  assert.match(component, /images:\s*'图像'/);
  assert.match(component, /partWidth\(part\.value\)/);
  assert.match(component, /partShare\(part\.value\)/);
  assert.match(styles, /\.rt-breakdown-segment\.images, \.rt-legend-swatch\.images/);
});

test("live rows place phase and attempt together without replacing the previous error", async () => {
  const { timing, errorName } = await helpers;
  const item = { state: "running", started_at: 0, retry_count: 3, phase: "connecting", error_kind: "http_503" };
  const view = timing(item, 1000);
  assert.equal(view.status, "运行中");
  assert.equal(view.stage, "等待响应");
  assert.equal(view.attempt, "第 4 次");
  assert.equal(view.previous, "上次 HTTP 503");
  const wait = timing({ ...item, phase: "retrying", retry_at: 4000 }, 1000);
  assert.equal(wait.status, "重试中");
  assert.equal(wait.stage, "3s 后重试");
  assert.equal(wait.attempt, "已失败 3 次");
  assert.equal(errorName("manual_stop"), "用户主动结束");
  assert.equal(errorName("request_aborted"), "请求异常中止");
  assert.equal(errorName("http_400"), "HTTP 400");
});
