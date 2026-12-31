"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const helpers = import("../proxy_static/src/request-timing.js");
const cacheViews = import("../proxy_static/src/request-cache.js");

test("request details compute the same effective effort and mode as request cells", () => {
  const classic = fs.readFileSync(path.join(__dirname, "../proxy_static/classic/app.js"), "utf8");
  const component = fs.readFileSync(path.join(__dirname, "../proxy_static/src/components/RequestTimeline.vue"), "utf8");
  const computedLine = component.match(/^const effort = computed\(.+$/m)?.[0];
  assert.ok(computedLine, "execute the actual detail computed binding");
  const props = { item: {} };
  const context = vm.createContext({ props, computed: getter => ({ get value() { return getter(); } }) });
  context.window = context;
  vm.runInContext(classic.slice(classic.indexOf("function requestReasoningEffortLabel("), classic.indexOf("function requestResultLabel("))
    + "\n" + computedLine + "; this.readEffort = () => effort.value;", context);
  for (const [item, label, isPersistent] of [
    [{ reasoning_effort: "disabled", reasoning_mode: "persistent", reasoning_effort_override: "HIGH" }, "high", false],
    [{ reasoning_effort: "disabled", reasoning_mode: "persistent" }, "persistent ∞", true],
    [{ reasoning_effort: "ultra", reasoning_effort_update: "MAX" }, "max", false],
    [{ reasoning_effort: "minimal" }, "minimal", false],
    [{ reasoning_effort: "disabled" }, "disabled", false],
    [{}, "—", false],
  ]) {
    props.item = item;
    assert.equal(context.readEffort().label, label);
    assert.equal(context.readEffort().isPersistent, isPersistent);
  }
  assert.match(component, /class="request-reasoning" :class="\{ 'is-persistent': effort\.isPersistent \}">\{\{ effort\.label \}\}/);
});

test("session totals use compact units and keep exact signed counts for tooltips", async () => {
  const { sessionTokenStats } = await helpers;
  const sample = sessionTokenStats({ actual: 1572, logged: 245848 });
  assert.equal(sample.actual, "1.57K");
  assert.equal(sample.logged, "245.85K");
  assert.equal(sample.difference, "+244.28K");
  assert.deepEqual(sample.exact, { actual: "1,572", logged: "245,848", difference: "+244,276" });
  assert.equal(sample.label, "日志偏高");
  assert.match(sample.hint, /自动压缩/);
  const negative = sessionTokenStats({ actual: 1_250_000_000, logged: 1_249_000_000 });
  assert.equal(negative.actual, "1.25B");
  assert.equal(negative.logged, "1.25B");
  assert.equal(negative.difference, "-1M");
  assert.equal(negative.exact.difference, "-1,000,000");
  const threshold = sessionTokenStats({ actual: 999, logged: 1000 });
  assert.equal(threshold.actual, "999");
  assert.equal(threshold.logged, "1K");
  assert.equal(threshold.difference, "+1");
});

test("session differences and correction status use the original totals before rounding", async () => {
  const { sessionTokenStats, sessionRepairStatus } = await helpers;
  const lower = sessionTokenStats({ actual: 12345678901, logged: 12345678900 });
  assert.equal(lower.actual, "12.35B");
  assert.equal(lower.logged, lower.actual);
  assert.equal(lower.exact.actual, "12,345,678,901");
  assert.equal(lower.difference, "-1");
  assert.equal(lower.label, "日志偏低");
  assert.equal(lower.hint, "");
  assert.equal(sessionRepairStatus("succeeded", lower).label, "已跳过");
  const zero = sessionTokenStats({ actual: 0, logged: 0 });
  assert.equal(zero.label, "一致");
  assert.equal(zero.difference, "0");
  assert.equal(zero.actual, "0");
  assert.deepEqual(zero.exact, { actual: "0", logged: "0", difference: "0" });
});

test("missing session data stays distinct from zero and legacy details omit the section", async () => {
  const { sessionTokenStats } = await helpers;
  assert.equal(sessionTokenStats(undefined), null);
  for (const invalid of [null, {}, { actual: 1, logged: null }, { actual: "20", logged: 20 },
    { actual: 10, logged: -1 }, { actual: 2 ** 53, logged: 0 }]) {
    const summary = sessionTokenStats(invalid);
    assert.equal(summary.label, "暂无本地用量记录");
    assert.equal(summary.actual, undefined);
  }
});

test("log correction status follows the latest session, without treating an old success as current", async () => {
  const { sessionRepairStatus, sessionTokenStats } = await helpers;
  const normal = sessionTokenStats({ actual: 1572, logged: 1572 });
  const high = sessionTokenStats({ actual: 1572, logged: 245848 });
  const missing = sessionTokenStats(null);
  assert.equal(sessionRepairStatus(null, normal).label, "无需修正");
  assert.equal(sessionRepairStatus("unneeded", normal).label, "无需修正");
  assert.equal(sessionRepairStatus("pending", high).label, "等待修正");
  assert.match(sessionRepairStatus("pending", missing).hint, /7 天/);
  assert.equal(sessionRepairStatus("succeeded", normal).label, "修正成功");
  assert.match(sessionRepairStatus("succeeded", normal).hint, /下次/);
  assert.equal(sessionRepairStatus("failed", missing).label, "修正失败");
  for (const status of [null, "succeeded", "skipped", "unneeded"]) {
    assert.equal(sessionRepairStatus(status, high).label, "已跳过");
  }
  assert.equal(sessionRepairStatus(undefined, high), null);
  assert.equal(sessionRepairStatus(null, missing), null);
  assert.equal(sessionRepairStatus("pending", null), null);
});

test("list cache rates match details and use unrounded hit ratios for color", async () => {
  const { requestCache } = await cacheViews;
  const { upstreamCache } = await helpers;
  const example = { usage_source: "upstream", input_tokens: 120535, total_tokens: 120747, cached_tokens: 9344 };
  assert.deepEqual(requestCache(example), { rate: "7.75%", tone: "low" });
  assert.equal(upstreamCache(example).uncached, "111,191");
  for (const [cached_tokens, tone] of [[0, "low"], [29999, "low"], [30000, "normal"],
    [69999, "normal"], [70000, "good"], [89999, "good"], [90000, "high"], [100000, "high"]]) {
    const row = { ...example, input_tokens: 100000, cached_tokens, cache_reported: true };
    const details = { ...row, request_parts: { prompt_cache: { read_tokens: cached_tokens, input_tokens: 100000 } } };
    assert.deepEqual(requestCache(row), { rate: upstreamCache(details).rate, tone });
  }
  assert.equal(requestCache({ ...example, cached_tokens: 0, cache_reported: true }).rate, "0%");
  for (const overrides of [{ cached_tokens: 0 }, { cache_reported: false }, { input_tokens: 0 },
    { cached_tokens: 120536 }, { state: "running" }, { usage_source: "estimated" }]) {
    assert.equal(requestCache({ ...example, ...overrides }), null);
  }
});

test("cache summary displays weighted input totals and distinguishes missing from zero", async () => {
  const { cacheSummary } = await cacheViews;
  const data = { request_count: 6, input_tokens: 855198, cached_tokens: 56064 };
  const summary = cacheSummary(data);
  assert.equal(summary.rate, "6.56%");
  assert.equal(summary.amount, "已缓存 56.06K Token");
  assert.match(summary.title, /6 条.*56,064.*855,198/);
  assert.equal(cacheSummary({ ...data, cached_tokens: 0 }).rate, "0%");
  for (const invalid of [null, {}, { ...data, request_count: 0 }, { ...data, input_tokens: 0 },
    { ...data, cached_tokens: -1 }, { ...data, cached_tokens: 900000 }]) {
    assert.equal(cacheSummary(invalid), null);
  }
});

test("Codex cache rates use actual input, distinguish explicit zero and reject invalid data", async () => {
  const { upstreamCache } = await helpers;
  const row = { usage_source: "upstream", input_tokens: 4000, cached_tokens: 3072 };
  assert.deepEqual(upstreamCache(row), { rate: "76.8%", read: "3,072", total: "4,000", uncached: "928" });
  const detailed = (read_tokens, input_tokens = 4000) => ({
    ...row, request_parts: { prompt_cache: { read_tokens, input_tokens } },
  });
  assert.equal(upstreamCache(detailed(0)).rate, "0%");
  assert.equal(upstreamCache(detailed(4000)).rate, "100%");
  assert.equal(upstreamCache(detailed(1, 100000)).rate, "<0.01%");
  assert.equal(upstreamCache(detailed(99999, 100000)).rate, ">99.99%");
  assert.equal(upstreamCache({ ...row, cached_tokens: 0 }), null);
  assert.equal(upstreamCache({ ...row, usage_source: "estimated" }), null);
  assert.equal(upstreamCache({ state: "running" }), null);
  for (const invalid of [detailed(4001), detailed(-1), detailed(0, 0), detailed("20"), detailed(null)]) {
    assert.equal(upstreamCache(invalid), null);
  }
});

test("masking reports local prefix reuse separately from upstream tokens", async () => {
  const { maskingSummary, upstreamCache } = await helpers;
  const info = { stable: true, state: "masked", hits: 3, delta_bytes: -124, texts: 73, leading: 71 };
  assert.equal(maskingSummary(info), "替换 3 处 · 正文 −124 B · 前缀复用 71/73 段");
  assert.equal(upstreamCache({ request_parts: { masking: info } }), null);
  assert.equal(maskingSummary(null), "");
  assert.equal(maskingSummary({ state: "failed" }), "脱敏异常，已发送原文");
  assert.equal(maskingSummary({ state: "warning" }), "未执行脱敏，已发送原文");
  assert.equal(maskingSummary({ stable: false, hits: 0 }), "未命中敏感内容 · 单次请求隔离");
  assert.match(maskingSummary({ ...info, delta_bytes: 12, memory_warning: true }), /正文 \+12 B.*本地记忆受限/);
  const file = path.join(__dirname, "..", "proxy_static", "src", "components", "RequestTimeline.vue");
  assert.equal(fs.readFileSync(file, "utf8").match(/<RequestCache :current="current"/g).length, 1);
});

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

test("stream activity uses only the current attempt, not total elapsed or reasoning settings", async () => {
  const { timing } = await helpers;
  const row = {
    state: "running", phase: "preflighting_sse", started_at: 0, attempt_started_at: 100000,
    last_activity_at: 110000, attempt_response_bytes: 122880, stream_activity: "reasoning",
    retry_count: 1, error_kind: "http_503", error_summary: "busy",
  };
  const current = timing(row, 154999);
  assert.equal(current.stage, "模型推理中");
  assert.equal(current.progress.received, "已收 120 KB");
  assert.equal(current.progress.idle, "");
  assert.match(current.stageTitle, /第 2 次.*模型推理中.*本次已接收 120 KB.*最近收包.*上次 HTTP 503.*busy/);
  const idle = timing(row, 155000);
  assert.equal(idle.progress.idle, "45 秒无新数据");
  assert.equal(idle.label, "55s");
  assert.equal(idle.secondary, "累计 2:35");
  assert.equal(timing(row, 156250).progress.idle, "46 秒无新数据");
  const next = timing({ ...row, phase: "receiving", stream_activity: "output", last_activity_at: 156100 }, 156250);
  assert.equal(next.stage, "正文输出中");
  assert.equal(next.progress.idle, "");
  assert.equal(timing({ ...row, stream_activity: "tool" }, 150000).stage, "生成工具调用");
  assert.equal(timing({ ...row, stream_activity: "pending" }, 150000).stage, "检查首包");
  assert.equal(timing({ ...row, last_activity_at: 99000 }, 155000).progress.idle, "");
  for (const override of [
    { stream_activity: undefined, reasoning_effort: "xhigh" }, { attempt_response_bytes: null },
    { attempt_response_bytes: 0 }, { attempt_response_bytes: -1 }, { phase: "waiting_first_chunk" },
    { phase: "connecting" }, { phase: "retrying" }, { state: "succeeded" }, { state: "failed" },
  ]) {
    assert.equal(timing({ ...row, ...override }, 160000).progress, null);
  }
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
  assert.match(component, /images:\s*'图像'/);
  assert.match(component, /partWidth\(part\.value\)/);
  assert.match(component, /partShare\(part\.value\)/);
  assert.match(component, /const partColors = \{[^}]*images: '#[0-9a-f]+'/);
  assert.match(component, /background:part\.color/);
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
