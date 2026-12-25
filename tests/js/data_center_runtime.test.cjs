"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

const web = path.resolve(__dirname, "../../canvas_web");

class Element {
  constructor(id) {
    this.id = id;
    this.handlers = new Map();
    this.hidden = false;
    this.textContent = "";
    this.elements = {};
  }
  addEventListener(type, handler) { this.handlers.set(type, handler); }
  async submit() {
    const event = { target: this, preventDefault() { this.prevented = true; } };
    await this.handlers.get("submit")(event);
    return event;
  }
  contains(node) { return Object.values(this.elements).includes(node); }
}

function panel(results = []) {
  const sandbox = { console };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.join(web, "data_center_panel.js"), "utf8"), sandbox, { filename: "data_center_panel.js" });
  const elements = { status: new Element("status"), "data-runtime-form": new Element("data-runtime-form") };
  const form = elements["data-runtime-form"];
  for (const name of ["string_capacity", "event_queue_capacity", "command_queue_capacity"]) {
    form.elements[name] = { value: "", placeholder: "" };
  }
  const sent = [];
  sandbox.createDataCenterPanel({
    $: (id) => elements[id],
    command() {},
    commandAsync: async (name, payload) => { sent.push({ name, payload }); return results.shift() || { ok: true }; },
    getState: () => null,
    dataSdkReason: () => "",
    currentPageName: () => "main",
  });
  return { sandbox, form, status: elements.status, sent };
}

test("blank capacities fall back to the generator defaults", () => {
  const { sandbox } = panel();
  const parsed = sandbox.dataRuntimeCapacities({ string_capacity: " 512 ", event_queue_capacity: "", command_queue_capacity: "8" });
  assert.deepEqual(JSON.parse(JSON.stringify(parsed)), {
    runtime: { string_capacity: 512, event_queue_capacity: null, command_queue_capacity: 8 },
  });
});

test("capacities outside the contract range are refused before saving", () => {
  const { sandbox } = panel();
  for (const [key, value] of [["string_capacity", "1"], ["event_queue_capacity", "4097"], ["command_queue_capacity", "2.5"], ["string_capacity", "abc"]]) {
    const parsed = sandbox.dataRuntimeCapacities({ [key]: value });
    assert.match(parsed.error, /必须是 2–\d+ 的整数/, `${key}=${value}`);
    assert.equal(parsed.runtime, undefined);
  }
});

test("the runtime form saves its capacities with one command", async () => {
  const { form, sent, status } = panel([{ ok: false, error: "请先添加数据点或命令，再设置运行时容量" }]);
  form.elements.string_capacity.value = "128";
  form.elements.command_queue_capacity.value = "4";
  await form.submit();
  assert.equal(sent.length, 1);
  assert.equal(sent[0].name, "set_data_runtime");
  assert.deepEqual(JSON.parse(JSON.stringify(sent[0].payload)), {
    runtime: { string_capacity: 128, event_queue_capacity: null, command_queue_capacity: 4 },
  });
  assert.equal(status.textContent, "请先添加数据点或命令，再设置运行时容量");
  form.elements.event_queue_capacity.value = "1";
  await form.submit();
  assert.equal(sent.length, 1, "an invalid capacity is not sent");
  assert.match(status.textContent, /事件队列必须是 2–4096 的整数/);
});

test("a command's result type is chosen from the declared kinds", () => {
  const { sandbox } = panel();
  class Node {
    constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.handlers = {}; this.value = ""; }
    appendChild(child) { this.children.push(child); return child; }
    setAttribute(key, value) { this.attrs[key] = value; }
    addEventListener(type, handler) { this.handlers[type] = handler; }
  }
  const doc = { createElement: (tag) => new Node(tag) };
  const chosen = [];
  const select = sandbox.dataCommandResultSelect(doc, { id: "dev.count", result_type: "number" }, false, (value) => chosen.push(value));
  assert.deepEqual(select.children.map((option) => option.value), ["text", "none", "number", "boolean"]);
  assert.equal(select.value, "number");
  assert.equal(select.disabled, false);
  select.value = "none";
  select.handlers.change({ stopPropagation() {} });
  assert.deepEqual(chosen, ["none"]);
  const legacy = sandbox.dataCommandResultSelect(doc, { id: "dev.say" }, true, () => {});
  assert.equal(legacy.value, "text", "commands without a result type answer with text");
  assert.equal(legacy.disabled, true);
});
