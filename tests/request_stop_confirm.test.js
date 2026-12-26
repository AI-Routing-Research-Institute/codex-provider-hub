"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const root = path.join(__dirname, "..", "proxy_static");
const source = fs.readFileSync(path.join(root, "src/request-stop-confirm.js"), "utf8");
const key = "0x1.aaaap+30@42";
const rect = { left: 1160, right: 1204, width: 44, top: 350, bottom: 378 };

test("confirmation sits 8px above the trigger, flips near the top and stays within the viewport", async () => {
  const { stopPopoverPlacement: place } = await import("../proxy_static/src/request-stop-confirm.js");
  const box = { width: 302, height: 155 };
  const above = place(rect, box, 1366, 768);
  assert.equal(above.top + box.height, rect.top - 8);
  assert.equal(above.left + above.pointer, rect.left + rect.width / 2);
  assert.equal(above.below, false);
  const below = place({ ...rect, top: 18, bottom: 46 }, box, 1204, 700);
  assert.equal(below.top, 54);
  assert.equal(below.below, true);
  assert.equal(below.left + box.width, 1204 - 12);
  const narrow = place({ ...rect, left: 5 }, { ...box, width: 296 }, 320, 440);
  assert.equal(narrow.left, 12);
  assert(narrow.pointer >= 18);
});

// Exercise the shared controller without requiring a browser in the release runner.
function fixture() {
  const document = Object.assign(new EventTarget(), { documentElement: { clientWidth: 1366 } });
  const window = Object.assign(new EventTarget(), { innerHeight: 768 });
  const list = { isConnected: true, buttons: [], contains: b => list.buttons.includes(b), querySelectorAll: () => list.buttons };
  function button(id = key) {
    return {
      dataset: { stopKey: id }, isConnected: true,
      closest: selector => selector === "dialog" ? null : list,
      getBoundingClientRect: () => rect, contains() { return false; },
      focus() { document.activeElement = this; },
      setAttribute(name, value) { this[name] = value; },
      removeAttribute(name) { delete this[name]; },
    };
  }
  const cancel = Object.assign(new EventTarget(), { focus() { document.activeElement = this; } });
  const confirm = Object.assign(new EventTarget(), { focus() { document.activeElement = this; } });
  const title = {};
  const box = {
    style: { setProperty() {} }, classList: { toggle() {} },
    setAttribute() {}, remove() { document.visible = false; }, contains() { return false; },
    querySelector: selector => selector === ".stop-name" ? title : { append: text => { title.number = text; } },
    querySelectorAll: () => [cancel, confirm],
    getBoundingClientRect: () => ({ width: 302, height: 155 }),
  };
  document.body = { append() { document.visible = true; } };
  document.createElement = () => box;
  document.closest = () => null;
  class Observer { observe() {} disconnect() {} }
  class MutationObserver extends Observer { constructor(callback) { super(); list.refresh = callback; } }
  const context = vm.createContext({ document, window, AbortController, MutationObserver, ResizeObserver: Observer });
  vm.runInContext(source.replaceAll("export ", ""), context);
  const anchor = button();
  list.buttons = [anchor];
  const open = () => context.confirmRequestStop(anchor, {
    state: "running", timeline_key: key, session_display_name: "<abc> · 桌面", source_name: "桌面",
  });
  return { document, open, anchor, list, button, title, cancel, confirm };
}

test("cancel, Esc, outside click and a second click dismiss without accepting", async () => {
  const { document, open, anchor, title, cancel } = fixture();
  const pending = open();
  assert.equal(document.activeElement, cancel);
  assert.equal(title.textContent, "<abc>");
  assert.equal(title.number, "· #42");
  cancel.dispatchEvent(new Event("click"));
  assert.equal(await pending, null);
  assert.equal(document.activeElement, anchor);
  const keyboard = open();
  const escape = Object.assign(new Event("keydown", { cancelable: true }), { key: "Escape" });
  document.dispatchEvent(escape);
  assert(escape.defaultPrevented);
  assert.equal(await keyboard, null);
  const outside = open();
  document.dispatchEvent(new Event("click"));
  assert.equal(await outside, null);
  const again = open();
  assert.equal(await open(), null);
  assert.equal(await again, null);
  assert.equal(anchor["aria-controls"], undefined);
  assert.equal(document.visible, false);
});

test("polling can replace a row, but confirmation only follows the original full timeline key", async () => {
  const { open, list, button, anchor, confirm } = fixture();
  const pending = open();
  const replacement = button();
  list.buttons = [button("0x1.bbbbp+30@42"), replacement];
  list.refresh();
  assert.equal(anchor["aria-expanded"], "false");
  assert.equal(replacement["aria-expanded"], "true");
  confirm.dispatchEvent(new Event("click"));
  assert.equal(await pending, replacement);
  assert.equal(replacement["aria-expanded"], "false");
});

test("a missing, hidden, stopped or recycled target cannot be confirmed even before the next observer tick", async () => {
  for (const change of [
    f => { f.list.buttons = [f.button("0x1.bbbbp+30@42")]; },
    f => { f.anchor.disabled = true; },
    f => { f.anchor.dataset.stopKey = "0x1.bbbbp+30@42"; },
    f => { f.anchor.getBoundingClientRect = () => ({ ...rect, width: 0 }); },
  ]) {
    const f = fixture();
    const pending = f.open();
    change(f);
    f.confirm.dispatchEvent(new Event("click"));
    assert.equal(await pending, null);
    assert.equal(f.document.visible, false);
  }
});
