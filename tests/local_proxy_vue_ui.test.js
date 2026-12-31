"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const root = path.join(__dirname, "..", "proxy_static", "src");
const apiPath = path.join(root, "api.js");
const apiSource = fs.readFileSync(apiPath, "utf8");

function loadApi(pathname, fetchImpl = async () => new Response("{}", {
  headers: { "Content-Type": "application/json" },
}), windowOverrides = {}) {
  const source = apiSource.replaceAll("export ", "");
  const context = vm.createContext({
    AbortController,
    Headers,
    Response,
    fetch: fetchImpl,
    window: {
      location: { pathname },
      setTimeout,
      clearTimeout,
      ...windowOverrides,
    },
  });
  vm.runInContext(
    `${source}\nthis.api = { controlBase, controlUrl, controlFetch, jsonOptions };`,
    context,
    { filename: apiPath },
  );
  return context.api;
}

test("derives service-specific and standalone control API bases", () => {
  assert.equal(loadApi("/control/codex/").controlBase, "/control/codex");
  assert.equal(loadApi("/control/claude/").controlBase, "/control/claude");
  assert.equal(loadApi("/").controlBase, "/control/codex");
  assert.equal(loadApi("/control/").controlUrl("/api/requests/key/stop"), "/control/api/requests/key/stop");
  assert.equal(loadApi("/control/claude/").controlUrl("api/status"), "/control/claude/api/status");
  assert.equal(
    loadApi("/control/codex/").controlUrl("/control/codex/api/codex-config"),
    "/control/codex/api/codex-config",
  );
});

test("sends the local control header and returns JSON", async () => {
  let observed;
  const api = loadApi("/control/codex/", async (url, options) => {
    observed = { url, options };
    return new Response('{"status":"ok"}', {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });

  const payload = await api.controlFetch("/api/status", { method: "POST" });

  assert.equal(payload.status, "ok");
  assert.equal(observed.url, "/control/codex/api/status");
  assert.equal(observed.options.cache, "no-store");
  assert.equal(observed.options.headers.get("X-Local-Proxy-Control"), "1");
});

test("surfaces backend error details", async () => {
  const api = loadApi("/control/codex/", async () => new Response(
    '{"detail":"供应商不存在"}',
    { status: 404, headers: { "Content-Type": "application/json" } },
  ));

  await assert.rejects(() => api.controlFetch("/api/providers/missing"), /供应商不存在/);
});

test("bounds control requests and reports stalled local proxy responses", async () => {
  let observed;
  const api = loadApi(
    "/control/codex/",
    async (url, options) => {
      observed = { url, options };
      if (options.signal.aborted) {
        const error = new Error("aborted");
        error.name = "AbortError";
        throw error;
      }
      return new Response("{}", { headers: { "Content-Type": "application/json" } });
    },
    { setTimeout: callback => { callback(); return 1; }, clearTimeout: () => {} },
  );

  await assert.rejects(
    () => api.controlFetch("/api/status"),
    /本地中转响应超时，请检查服务是否卡住/,
  );
  assert.equal(observed.options.signal.aborted, true);
  assert.match(apiSource, /const CONTROL_REQUEST_TIMEOUT_MS = 8_000/);
});

test("mounted features use the shared API helper and clean up polling timers", () => {
  for (const name of ["StudioUsage", "MaskingView", "RequestTimeline", "SourcesView", "ShareCardDialog", "OriginalPreview"]) {
    const source = fs.readFileSync(path.join(root, "components", name + ".vue"), "utf8");
    assert.match(source, /controlFetch/);
    assert.doesNotMatch(source, /fetch\(['"]\/control\//);
    if (source.includes("setInterval(")) {
      assert.match(source, /onBeforeUnmount/);
      assert.match(source, /clearInterval\(/);
    }
  }
});

test("Token report uses the shared dialog controls around the poster", () => {
  const dialog = fs.readFileSync(path.join(root, "components", "ShareCardDialog.vue"), "utf8");
  const styles = fs.readFileSync(path.join(root, "classic-features.css"), "utf8");

  assert.match(dialog, /<dialog [^>]*class="studio-page sheet share-card-modal"[^>]*aria-labelledby="share-card-title"/);
  assert.match(dialog, /panel\.value\.showModal\(\)/);
  assert.match(dialog, /@close="emit\('close'\)"[^>]*@click\.self="panel\.close\(\)"/);
  assert.match(dialog, /class="pop-top"[\s\S]*?<h2 id="share-card-title">今日 Token 战报<\/h2>/);
  assert.match(dialog, /class="iconbtn"[^>]*autofocus[^>]*@click="panel\.close\(\)"/);
  assert.match(dialog, /class="pop-content"[\s\S]*?<canvas[\s\S]*?class="sheet-actions"/);
  assert.match(dialog, /class="plain"[^>]*:disabled="loading \|\| !data"[^>]*@click="downloadCard"/);
  assert.match(dialog, /class="action primary"[^>]*:disabled="loading \|\| !data"[^>]*@click="copyCard"/);
  assert.doesNotMatch(dialog + styles, /share-terminal-button|share-card-actions-terminal/);
});

test("Token share poster redraws as the terminal-style card", () => {
  const shareCard = fs.readFileSync(path.join(root, "components", "ShareCardDialog.vue"), "utf8");
  const shareCardData = fs.readFileSync(path.join(root, "share-card.js"), "utf8");
  const styles = fs.readFileSync(path.join(root, "classic-features.css"), "utf8");

  assert.match(shareCard, /class="share-card-canvas share-card-canvas-terminal" width="384" height="664"/);
  assert.match(shareCard, /terminalCardTheme\(\)/);
  assert.match(shareCard, /document\.fonts\.ready/);
  assert.match(shareCard, /today's-usage\.log/);
  assert.match(shareCard, /dotR|drawTitlebar/);
  assert.match(shareCard, /tokens 消耗 · \$\{card\.badgeTitle\}/);
  assert.match(shareCard, /较昨日全天/);
  assert.match(shareCard, /独揽今日全部用量/);
  assert.match(shareCard, /最晚一战 \$\{card\.latestBattle\}/);
  assert.match(shareCard, /你正在敲代码/);
  assert.match(shareCard, /rgba\(255, 255, 255, 0\.012\)/);
  assert.match(shareCard, /createLinearGradient\(bodyLeft, heroNumY - 48, bodyRight, heroNumY\)/);
  assert.match(shareCard, /usage-timeline\?usage_window=today/);
  assert.match(shareCard, /今日时段分布/);
  assert.match(shareCard, /fillRect\(0, 0, cardWidth, cardHeight\)/);
  assert.match(shareCard, /context\.fillStyle = theme\.backdrop/);
  assert.match(shareCard, /fillRect\(-margin, -margin, canvasWidth, canvasHeight\)/);
  assert.match(shareCard, /context\.translate\(margin, margin\)/);
  assert.doesNotMatch(shareCard, /shadowColor/);
  assert.match(shareCardData, /export function terminalCardTheme\(/);
  assert.match(shareCardData, /ember1: '#ff5f2e'/);
  assert.match(shareCardData, /JetBrains Mono/);
  assert.match(shareCardData, /Space Grotesk/);
  assert.doesNotMatch(shareCardData, /posterStars/);
  assert.doesNotMatch(shareCardData, /posterLayout/);
  assert.match(styles, /\.share-card-canvas/);
});
