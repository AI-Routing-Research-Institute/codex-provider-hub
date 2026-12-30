"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../proxy_static/classic/app.js"), "utf8");
const html = fs.readFileSync(path.join(__dirname, "../proxy_static/classic/index.html"), "utf8");

function fixture() {
  const elements = {};
  const calls = [];
  const notices = [];
  class Element {
    constructor() {
      this.options = [];
      this.dataset = {};
      this.value = "";
      this.events = {};
      this.open = false;
    }
    add(option) { this.options.push(option); }
    replaceChildren(...options) { this.children = this.options = options; this.value = options[0]?.value || ""; }
    addEventListener(type, callback) { this.events[type] = callback; }
    dispatchEvent(event) { this.events[event.type]?.(event); return true; }
    setCustomValidity(message) { this.validationMessage = message; }
    showModal() { this.open = true; }
    close() { this.open = false; }
    reportValidity() { return !elements["#provider-role-effort"].validationMessage; }
  }
  for (const suffix of ["editor", "form", "provider", "model", "effort", "error", "save", "title", "close", "cancel", "reset", "provider-help", "help"]) {
    elements["#provider-role-" + suffix] = new Element();
  }
  const codexStatus = {
    providers: [
      { provider_id: "main", name: "主供应商", has_credentials: true },
      { provider_id: "agent", name: "<b>子节点</b>", has_credentials: true },
      { provider_id: "missing", name: "未配置认证", has_credentials: false },
    ],
    provider_roles: { subagent: "agent" },
    role_model_settings: { subagent: { model: "gpt-6-luna", reasoning_effort: "none" }, compaction: { reasoning_effort: "low" } },
    role_model_options: {
      models: [
        { model: "gpt-6.3-astra", reasoning_efforts: ["low", "medium", "high", "xhigh", "max"] },
        { model: "gpt-6-luna", reasoning_efforts: ["none", "low", "medium", "high", "xhigh", "max"] },
      ],
      reasoning_efforts: ["none", "low", "medium", "high", "xhigh", "max"],
    },
  };
  const context = vm.createContext({
    latestStatus: structuredClone(codexStatus),
    uiConfig: { service_id: "codex" },
    providerRoleNames: { subagent: "子代理供应商", compaction: "上下文压缩供应商" },
    providerRoleEditor: elements["#provider-role-editor"],
    providerRoleForm: elements["#provider-role-form"],
    providerRoleProvider: elements["#provider-role-provider"],
    providerRoleModel: elements["#provider-role-model"],
    providerRoleEffort: elements["#provider-role-effort"],
    providerRoleError: elements["#provider-role-error"],
    providerRoleSave: elements["#provider-role-save"],
    controlRequestActive: false,
    statusRequestSequence: 0,
    CONTROL_HEADER: { "X-Local-Proxy-Control": "1" },
    Event,
    Option: function Option(text, value) { this.textContent = text; this.value = value; },
    document: { querySelector: selector => elements[selector], querySelectorAll: () => [], createElement: tag => ({ tagName: tag.toUpperCase() }) },
    controlUrl: suffix => "/control/codex" + suffix,
    timeRangeParams: () => "usage_window=today",
    renderStatus(next) { context.latestStatus = next; },
    showToast(...args) { notices.push(args); },
    responseDetail: async () => "保存失败",
    fetchControl: async (url, options) => {
      calls.push({ url, ...options });
      const payload = JSON.parse(options.body);
      const next = structuredClone(context.latestStatus);
      const entry = { ...next.role_model_settings[payload.role] };
      for (const key of ["model", "reasoning_effort"]) {
        if (!(key in payload)) continue;
        if (payload[key] === null) delete entry[key];
        else entry[key] = payload[key];
      }
      if (Object.keys(entry).length) next.role_model_settings[payload.role] = entry;
      else delete next.role_model_settings[payload.role];
      if ("provider_id" in payload) {
        if (payload.provider_id) next.provider_roles[payload.role] = payload.provider_id;
        else delete next.provider_roles[payload.role];
      }
      return { ok: true, json: async () => next };
    },
  });
  vm.runInContext(source.slice(source.indexOf("function requestReasoningEffortLabel("), source.indexOf("function requestReasoningEffortView("))
    + source.slice(source.indexOf("function setProviderRoleError("), source.indexOf("async function persistProviderBackup(")), context);
  return { context, elements, calls, notices };
}

test("official model and raw effort choices follow the model and require an explicit compatible selection", () => {
  const { context, elements } = fixture();
  assert.match(html, /data-configure-role="subagent"/);
  assert.match(html, /data-configure-role="compaction"/);
  context.openProviderRoleEditor("subagent");
  assert.equal(elements["#provider-role-editor"].open, true);
  assert.equal(elements["#provider-role-title"].textContent, "子代理设置");
  assert.equal(elements["#provider-role-provider"].value, "agent");
  assert.equal(elements["#provider-role-provider"].options.find(option => option.value === "agent").textContent, "<b>子节点</b>");
  assert.equal(elements["#provider-role-provider"].options.find(option => option.value === "missing").disabled, true);
  assert.equal(elements["#provider-role-model"].options[0].textContent, "不指定（跟随客户端）");
  assert.equal(elements["#provider-role-effort"].value, "none");
  assert.deepEqual(elements["#provider-role-effort"].options.slice(1).map(option => option.textContent), ["none", "low", "medium", "high", "xhigh", "max"]);
  assert.deepEqual(elements["#provider-role-effort"].options.slice(1).map(option => option.value), ["none", "low", "medium", "high", "xhigh", "max"]);
  elements["#provider-role-model"].value = "gpt-6.3-astra";
  context.updateProviderRoleEfforts();
  assert.match(elements["#provider-role-effort"].validationMessage, /不支持/);
  assert.equal(elements["#provider-role-effort"].options.at(-1).disabled, true);
  elements["#provider-role-effort"].value = "high";
  context.updateProviderRoleEfforts();
  assert.equal(elements["#provider-role-effort"].validationMessage, "");
  assert.equal(elements["#provider-role-error"].hidden, true);
});

test("numbered role guidance replaces subagent session details when switching to compaction", () => {
  const { context, elements } = fixture();
  assert.match(html, /<dialog id="provider-role-editor"[^>]*aria-describedby="provider-role-help"/);
  assert.match(html, /<ol id="provider-role-help">/);
  const notes = () => elements["#provider-role-help"].children.map(item => {
    assert.equal(item.tagName, "LI");
    return item.textContent;
  });
  context.openProviderRoleEditor("subagent");
  const subagentNotes = notes();
  assert.match(elements["#provider-role-provider-help"].textContent, /不指定.*跟随主供应商.*保留原会话编号/);
  assert.match(subagentNotes[0], /模型和推理强度.*跟随客户端/);
  assert.match(subagentNotes[1], /指定模型.*优先/);
  assert.match(subagentNotes[2], /指定供应商.*子代理.*自身的 thread-id.*会话编号/);
  assert.match(subagentNotes[3], /本地请求记录、父子归属和返回结果不变/);
  elements["#provider-role-cancel"].events.click();
  context.openProviderRoleEditor("compaction");
  assert.equal(elements["#provider-role-provider-help"].textContent, "不指定时，沿用普通请求的供应商路由。");
  assert.deepEqual(notes(), subagentNotes.slice(0, 2));
  assert.doesNotMatch(notes().join(""), /会话编号|thread-id|子代理/);
  elements["#provider-role-cancel"].events.click();
  delete context.latestStatus.provider_roles.subagent;
  context.openProviderRoleEditor("subagent");
  assert.equal(elements["#provider-role-provider"].value, "");
  assert.deepEqual(notes(), subagentNotes);
  assert.match(elements["#provider-role-provider-help"].textContent, /跟随主供应商.*保留原会话编号/);
});

test("effort labels use the shared formatter without changing stored values or model filtering", () => {
  const { context, elements } = fixture();
  context.latestStatus.role_model_options.models[1].reasoning_efforts = ["none", "HIGH"];
  context.openProviderRoleEditor("subagent");
  const select = elements["#provider-role-effort"];
  assert.deepEqual(select.options.map(option => [option.textContent, option.value]), [
    ["不指定（跟随客户端）", ""], ["none", "none"], ["high", "HIGH"],
  ]);
  context.updateProviderRoleEfforts("Custom-Effort".repeat(4));
  assert.equal(select.options.at(-1).textContent, "Custom-Effort".repeat(4).slice(0, 40));
  assert.equal(select.options.at(-1).value, "Custom-Effort".repeat(4));
  assert.equal(select.options.at(-1).disabled, true);
});

test("saving and resetting preserve the other role and failures retain an editable draft", async () => {
  const { context, elements, calls } = fixture();
  context.openProviderRoleEditor("subagent");
  elements["#provider-role-model"].value = "gpt-6.3-astra";
  elements["#provider-role-effort"].value = "max";
  context.updateProviderRoleEfforts();
  await context.saveProviderRoleEditor({ preventDefault() {} });
  assert.equal(calls[0].headers["X-Local-Proxy-Control"], "1");
  assert.deepEqual(JSON.parse(calls[0].body), { role: "subagent", model: "gpt-6.3-astra", reasoning_effort: "max" });
  assert.equal(context.latestStatus.role_model_settings.compaction.reasoning_effort, "low");
  assert.equal(elements["#provider-role-editor"].open, false);
  context.openProviderRoleEditor("subagent");
  elements["#provider-role-reset"].events.click();
  assert.equal(elements["#provider-role-provider"].value, "");
  assert.equal(context.latestStatus.provider_roles.subagent, "agent");
  await context.saveProviderRoleEditor({ preventDefault() {} });
  assert.deepEqual(JSON.parse(calls[1].body), { role: "subagent", provider_id: null, model: null, reasoning_effort: null });
  assert.equal(context.latestStatus.role_model_settings.subagent, undefined);
  context.openProviderRoleEditor("compaction");
  elements["#provider-role-model"].value = "gpt-6.3-astra";
  const save = context.fetchControl;
  context.fetchControl = async () => ({ ok: false });
  await context.saveProviderRoleEditor({ preventDefault() {} });
  assert.equal(elements["#provider-role-editor"].open, true);
  assert.equal(elements["#provider-role-model"].value, "gpt-6.3-astra");
  assert.equal(elements["#provider-role-error"].textContent, "保存失败");
  assert.equal(context.controlRequestActive, false);
  assert.equal(elements["#provider-role-save"].disabled, false);
  context.latestStatus.provider_roles.compaction = "main";
  context.latestStatus.role_model_settings.compaction.reasoning_effort = "medium";
  context.fetchControl = save;
  await context.saveProviderRoleEditor({ preventDefault() {} });
  assert.deepEqual(JSON.parse(calls.at(-1).body), { role: "compaction", model: "gpt-6.3-astra" });
  assert.equal(context.latestStatus.provider_roles.compaction, "main");
  assert.equal(context.latestStatus.role_model_settings.compaction.reasoning_effort, "medium");
});

test("saving one field preserves other windows' provider, model and effort updates after polling", async () => {
  const { context, elements, calls } = fixture();
  context.openProviderRoleEditor("subagent");
  const refreshed = structuredClone(context.latestStatus);
  refreshed.provider_roles.subagent = "main";
  refreshed.role_model_settings.subagent = { model: "gpt-6.3-astra", reasoning_effort: "high" };
  context.renderStatus(refreshed);
  elements["#provider-role-effort"].value = "low";
  await context.saveProviderRoleEditor({ preventDefault() {} });
  assert.deepEqual(JSON.parse(calls[0].body), { role: "subagent", reasoning_effort: "low" });
  assert.equal(context.latestStatus.provider_roles.subagent, "main");
  assert.deepEqual(context.latestStatus.role_model_settings.subagent, { model: "gpt-6.3-astra", reasoning_effort: "low" });

  context.openProviderRoleEditor("subagent");
  context.latestStatus.role_model_settings.subagent.reasoning_effort = "medium";
  elements["#provider-role-provider"].value = "";
  await context.saveProviderRoleEditor({ preventDefault() {} });
  assert.deepEqual(JSON.parse(calls[1].body), { role: "subagent", provider_id: null });
  assert.equal(context.latestStatus.role_model_settings.subagent.reasoning_effort, "medium");
});

test("cancel and reopen discard pending reset; unchanged selections close without posting stale values", async () => {
  const { context, elements, calls, notices } = fixture();
  context.openProviderRoleEditor("subagent");
  elements["#provider-role-reset"].events.click();
  elements["#provider-role-cancel"].events.click();
  context.openProviderRoleEditor("compaction");
  elements["#provider-role-effort"].value = "high";
  context.latestStatus.provider_roles.compaction = "agent";
  context.latestStatus.role_model_settings.compaction.reasoning_effort = "max";
  elements["#provider-role-effort"].value = "low";
  await context.saveProviderRoleEditor({ preventDefault() {} });
  assert.equal(elements["#provider-role-editor"].open, false);
  assert.equal(calls.length, 0);
  assert.equal(notices.length, 0);
  assert.equal(context.latestStatus.role_model_settings.compaction.reasoning_effort, "max");
});

test("explicit reset clears all fields even before polling sees another window's changes", async () => {
  const { context, elements, calls } = fixture();
  delete context.latestStatus.role_model_settings.compaction;
  context.openProviderRoleEditor("compaction");
  elements["#provider-role-reset"].events.click();
  await context.saveProviderRoleEditor({ preventDefault() {} });
  assert.deepEqual(JSON.parse(calls[0].body), { role: "compaction", provider_id: null, model: null, reasoning_effort: null });
});

test("clearing only effort does not revalidate an unavailable provider", async () => {
  const { context, elements, calls } = fixture();
  context.latestStatus.provider_roles.subagent = "missing";
  context.openProviderRoleEditor("subagent");
  elements["#provider-role-effort"].value = "";
  await context.saveProviderRoleEditor({ preventDefault() {} });
  assert.deepEqual(JSON.parse(calls[0].body), { role: "subagent", reasoning_effort: null });
  assert.equal(context.latestStatus.provider_roles.subagent, "missing");
  assert.deepEqual(context.latestStatus.role_model_settings.subagent, { model: "gpt-6-luna" });
});

test("model and effort may be inherited independently and Claude has no role editor", async () => {
  const { context, elements, calls } = fixture();
  context.openProviderRoleEditor("compaction");
  elements["#provider-role-effort"].value = "";
  elements["#provider-role-model"].value = "gpt-6.3-astra";
  context.updateProviderRoleEfforts();
  await context.saveProviderRoleEditor({ preventDefault() {} });
  assert.deepEqual(JSON.parse(calls[0].body), { role: "compaction", model: "gpt-6.3-astra", reasoning_effort: null });
  context.openProviderRoleEditor("compaction");
  elements["#provider-role-model"].value = "";
  elements["#provider-role-effort"].value = "low";
  context.updateProviderRoleEfforts();
  await context.saveProviderRoleEditor({ preventDefault() {} });
  assert.deepEqual(JSON.parse(calls[1].body), { role: "compaction", model: null, reasoning_effort: "low" });
  context.uiConfig.service_id = "claude";
  context.openProviderRoleEditor("subagent");
  assert.equal(elements["#provider-role-editor"].open, false);
});
