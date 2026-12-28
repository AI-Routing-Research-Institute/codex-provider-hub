"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const root = path.join(__dirname, "..", "proxy_static");
const classicHtml = fs.readFileSync(path.join(root, "classic", "index.html"), "utf8");
const classic = fs.readFileSync(path.join(root, "classic", "app.js"), "utf8");
const classicStyles = fs.readFileSync(path.join(root, "classic", "styles.css"), "utf8");

test("classic console manages provider model mappings", () => {
  assert.match(classicHtml, /id="model-mapping-editor"/);
  assert.match(classicHtml, /本地模型[\s\S]*远端模型/);
  assert.match(classic, /openModelMappingEditor\(provider\)/);
  assert.match(classic, /\/model-mappings`/);
  assert.match(classic, /method:\s*"PUT"/);
  assert.match(classic, /body:\s*JSON\.stringify\(\{ mappings \}\)/);
  assert.match(classic, /本地模型和远端模型都不能为空/);
  assert.match(classic, /本地模型不能重复/);
  assert.match(classic, /modelMappingSave\.disabled = true;[\s\S]*renderModelMappingRows\(\(payload\.mappings \|\| \[\]\)\.filter[\s\S]*modelMappingSave\.disabled = false;/);
  assert.match(classicStyles, /\.model-mapping-row/);
  assert.match(
    classicStyles,
    /@media\s*\(max-width:\s*600px\)[\s\S]*\.model-mapping-row/s,
  );
});

const api = {};
require("node:vm").runInNewContext(classic.slice(classic.indexOf("function modelDiagnosis"), classic.indexOf("async function modelRecords")), api);

test("preview follows exact, default, passthrough and separates client restrictions", () => {
  const rows = [{ local_model: "*", upstream_model: "astra" }, { local_model: "sol", upstream_model: "exact" }];
  assert.match(api.previewRoute("sol", rows, []), /sol → exact.*未知/);
  assert.match(api.previewRoute("new", rows, [{model: "old", upstream_model: "astra", succeeded: true}]), /new → astra.*曾成功/);
  assert.match(api.previewRoute("sol", [], [{model: "sol", status_code: 404, error_summary: "模型不可用"}]), /原样转发.*模型被拒绝/);
  assert.match(api.modelDiagnosis({status_code: 403, error_summary: "仅支持交互式"}), /客户端受限/);
  assert.match(api.modelDiagnosis({status_code: 404, error_summary: "route missing"}), /未知/);
});

test("real client observation excludes stale and unrelated models and preserves unknown modes", () => {
  const item = {started_at: 100, provider_id: "xc", model: "sol", upstream_model: "astra", client_hint: "codex_cli_rs"};
  assert.equal(api.observedRequest([item], 101, "sol"), undefined);
  assert.equal(api.observedRequest([item], 99, "other"), undefined);
  assert.match(api.modelTrace(api.observedRequest([item], 99, "sol")), /xc.*模式未知.*sol.*astra/);
  assert.match(api.modelTrace({...item, client_hint: "codex_exec"}), /非交互标识/);
});

test("switch preview never applies delayed results to another provider", async () => {
  const notices = [];
  const ctx = { ...api, latestStatus: {provider_id: "other"}, currentProvider: value => value,
    modelRecords: async () => [{ model: "sol" }], controlUrl: path => path,
    fetchControl: async () => ({ok: true, json: async () => ({mappings: [{local_model: "*", upstream_model: "astra"}]})}),
    showToast: (...args) => notices.push(args) };
  require("node:vm").runInNewContext(classic.slice(classic.indexOf("async function showSwitchPreview"), classic.indexOf("async function selectProvider")), ctx);
  const provider = {provider_id: "xc", name: "XC"};
  await ctx.showSwitchPreview(provider);
  assert.equal(notices.length, 0);
  ctx.latestStatus = provider;
  await ctx.showSwitchPreview(provider);
  assert.match(notices[0][1], /sol → astra/);
});
