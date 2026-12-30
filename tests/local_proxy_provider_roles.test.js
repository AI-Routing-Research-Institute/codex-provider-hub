"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const dir = path.join(__dirname, "../proxy_static/classic");
const source = fs.readFileSync(path.join(dir, "app.js"), "utf8");
const html = fs.readFileSync(path.join(dir, "index.html"), "utf8");

function between(start, end) {
  const from = source.indexOf(start);
  const to = source.indexOf(end, from);
  assert.ok(from > 0 && to > from);
  return source.slice(from, to);
}

function fixture() {
  const elements = {};
  const calls = [];
  const notices = [];
  const main = { provider_id: "main", name: "主节点", has_credentials: true };
  const agent = { provider_id: "b", name: "<b>节点 B</b>", has_credentials: true, hidden: true };
  const status = { providers: [main, agent], provider_roles: {} };
  const context = vm.createContext({
    uiConfig: { service_id: "codex" },
    latestStatus: status,
    controlRequestActive: false,
    statusRequestSequence: 0,
    CONTROL_HEADER: { "X-Local-Proxy-Control": "1" },
    controlUrl: suffix => "/control/codex" + suffix,
    timeRangeParams: () => "usage_window=today",
    document: {
      querySelector: selector => elements[selector] ??= { classList: { toggle() {} }, addEventListener() {} },
      querySelectorAll: () => [],
    },
    providerRoleModel: { addEventListener() {} },
    providerRoleEffort: { addEventListener() {} },
    providerRoleForm: { addEventListener() {} },
    providerRoleEditor: { addEventListener() {} },
    providerButton: (label, icon, click) => ({ label, icon, click, setAttribute() {} }),
    closeProviderActions() {},
    renderStatus(next) { context.latestStatus = next; },
    showToast(...args) { notices.push(args); },
    responseDetail: async () => "保存失败",
    fetch: async (url, options) => {
      calls.push({ url, ...options });
      const { role, provider_id } = JSON.parse(options.body);
      const next = { ...context.latestStatus.provider_roles };
      if (provider_id) next[role] = provider_id;
      else delete next[role];
      return { ok: true, json: async () => ({ ...status, provider_roles: next }) };
    },
  });
  vm.runInContext(between("function requestReasoningEffortLabel(", "function requestReasoningEffortView(")
    + between("const providerRoleNames", "function renderUsageSummary")
    + between("async function setProviderRole(", "async function persistProviderBackup("), context);
  return { context, elements, calls, notices, main, agent, status };
}

test("both menus use the same actions and the route summary follows reserves", () => {
  assert.match(between("function openProviderActions(", "function providerManagementRow("), /providerRoleButtons\(provider\)/);
  assert.match(between("function renderProviderList(", "function renderStatus("), /providerRoleButtons\(provider\)/);
  assert.match(html, /id="reserve-list"[\s\S]*id="provider-roles"[\s\S]*id="role-subagent"[\s\S]*id="role-compaction"[\s\S]*id="route-notices"/);
  const { context, elements, main, agent, status } = fixture();
  context.renderProviderRoles(status, main);
  assert.equal(elements["#role-compaction"].textContent, "跟随主供应商");
  status.provider_roles.subagent = agent.provider_id;
  context.renderProviderRoles(status, main);
  assert.equal(elements["#role-subagent"].textContent, agent.name);
  assert.equal(elements["#role-subagent"].title, agent.name);
  assert.equal(elements["#role-subagent"].innerHTML, undefined);
  assert.equal(elements["#role-subagent-model"].textContent, "模型跟随客户端 · 强度跟随客户端");
  status.role_model_settings = { subagent: { model: "gpt-6.3-astra", reasoning_effort: "MAX" } };
  context.renderProviderRoles(status, main);
  assert.equal(elements["#role-subagent-model"].textContent, "gpt-6.3-astra · max");
  const [remove, assign] = context.providerRoleButtons({ ...agent, has_credentials: false });
  assert.equal(remove.label, "取消子代理供应商");
  assert.equal(remove.disabled, false);
  assert.equal(assign.label, "设为上下文压缩供应商");
  assert.equal(assign.disabled, true);
  context.uiConfig.service_id = "claude";
  context.renderProviderRoles(status, main);
  assert.equal(elements["#provider-roles"].hidden, true);
  assert.equal(context.providerRoleButtons(main).length, 0);
});

test("changing one role preserves the other, sends control header and handles failures", async () => {
  const { context, calls, notices, agent } = fixture();
  const click = async index => {
    context.providerRoleButtons(agent)[index].click();
    await new Promise(resolve => setImmediate(resolve));
  };
  await click(0);
  await click(1);
  await click(0);
  assert.equal(calls[0].url, "/control/codex/api/providers/roles?usage_window=today");
  assert.equal(calls[0].headers["X-Local-Proxy-Control"], "1");
  assert.deepEqual(calls.map(call => JSON.parse(call.body)), [
    { role: "subagent", provider_id: "b" }, { role: "compaction", provider_id: "b" },
    { role: "subagent", provider_id: null },
  ]);
  assert.deepEqual(context.latestStatus.provider_roles, { compaction: "b" });
  context.fetch = async () => ({ ok: false });
  await click(1);
  assert.equal(notices.at(-1)[1], "保存失败");
  assert.equal(context.controlRequestActive, false);
  assert.deepEqual(context.latestStatus.provider_roles, { compaction: "b" });
});
