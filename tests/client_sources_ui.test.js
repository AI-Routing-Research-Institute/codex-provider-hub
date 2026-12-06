"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const { webcrypto } = require("node:crypto");
const root = path.join(__dirname, "..", "proxy_static");
const vue = fs.readFileSync(path.join(root, "src/components/SourcesView.vue"), "utf8");

function fixture() {
  const sent = [];
  let rows = [];
  let fail = false;
  const script = vue.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  const context = vm.createContext({
    ref: value => ({ value }), onMounted() {}, crypto: webcrypto, Uint8Array,
    window: { confirm: () => true }, navigator: { clipboard: { writeText: async () => {} } },
    jsonOptions: (method, body) => ({ method, body }),
    controlFetch: async (url, options) => {
      if (!options) return { items: rows };
      sent.push({ url, ...options });
      if (fail) throw new Error("模拟保存失败");
      if (options.method === "POST") rows = [{ id: "source", name: options.body.name, enabled: true, fingerprint: "abc123" }];
      else if (options.method === "PUT") rows = [{ ...rows[0], name: options.body.name, enabled: options.body.enabled }];
      else rows = [];
      return {};
    },
  });
  vm.runInContext(script + "\nthis.ui = { items, form, editing, message, busy, reveal, generate, save, edit, toggle, remove, reset };", context);
  return { ui: context.ui, sent, fail: value => { fail = value; } };
}

test("source UI generates unique keys and supports create, blank-key edit, disable and delete", async () => {
  const { ui, sent } = fixture();
  ui.generate(); const first = ui.form.value.key;
  ui.generate(); assert.notEqual(first, ui.form.value.key);
  assert.match(ui.form.value.key, /^lp_[0-9a-f]{48}$/);
  ui.form.value.name = "手机";
  await ui.save();
  assert.equal(sent[0].method, "POST");
  assert.equal(ui.form.value.key, "");
  assert.equal(ui.reveal.value, false);
  assert.equal(ui.items.value[0].name, "手机");
  ui.edit(ui.items.value[0]);
  assert.equal(ui.form.value.key, "");
  ui.form.value.name = "电脑";
  await ui.save();
  assert.equal(sent[1].method, "PUT");
  assert.equal(sent[1].body.key, "");
  assert.equal(ui.items.value[0].name, "电脑");
  await ui.toggle(ui.items.value[0]);
  assert.equal(ui.items.value[0].enabled, false);
  await ui.remove(ui.items.value[0]);
  assert.equal(sent.at(-1).method, "DELETE");
  assert.equal(ui.items.value.length, 0);
});

test("failed saves retain the entered key for correction and release busy state", async () => {
  const f = fixture();
  f.ui.generate(); const key = f.ui.form.value.key;
  f.fail(true);
  await f.ui.save();
  assert.equal(f.ui.form.value.key, key);
  assert.equal(f.ui.busy.value, false);
  assert.match(f.ui.message.value, /保存失败/);
});

test("both consoles expose a source menu between usage and retry settings and explain LAN key requirements", () => {
  const html = fs.readFileSync(path.join(root, "classic/index.html"), "utf8");
  const tabs = fs.readFileSync(path.join(root, "src/components/ViewTabs.vue"), "utf8");
  const app = fs.readFileSync(path.join(root, "src/App.vue"), "utf8");
  const runtime = fs.readFileSync(path.join(root, "src/components/RuntimeView.vue"), "utf8");
  assert.match(html, /data-view="usage"[\s\S]*?data-view="sources"[\s\S]*?data-view="settings"/);
  assert.match(tabs, /id: 'usage'[\s\S]*?id: 'sources'[\s\S]*?id: 'settings'/);
  assert.match(app, /SourcesView v-if="activeView === 'sources'"/);
  for (const source of [runtime, html]) {
    assert.match(source, /其他设备必须携带.*Key；本机无需 Key，控制台仅本机可用/);
  }
  assert.doesNotMatch(vue, /v-html|localStorage|sessionStorage/);
  assert.match(vue, /v-if="loadError"/);
  assert.match(vue, /v-else-if="!items.length"/);
});
