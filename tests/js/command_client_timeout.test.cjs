"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

const web = path.resolve(__dirname, "../../canvas_web");

function client(timeoutMs) {
  const timers = new Map();
  let timerId = 0;
  const sent = [];
  const sandbox = {};
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.join(web, "command_client.js"), "utf8"), sandbox, { filename: "command_client.js" });
  const instance = sandbox.CommandClient.create({
    send: (message) => sent.push(message),
    sendIntent() {},
    setTimeout: (callback, delay) => { timers.set(++timerId, { callback, delay }); return timerId; },
    clearTimeout: (id) => { timers.delete(id); },
    now: () => 100,
    ...(timeoutMs == null ? {} : { timeoutMs }),
  });
  return { instance, timers, sent };
}

const tick = () => new Promise((resolve) => setImmediate(resolve));

test("commands keep the client default deadline", async () => {
  const { instance, timers } = client();
  const pending = instance.commandAsync("save", {});
  await tick();
  assert.equal(timers.size, 1);
  const [{ callback, delay }] = timers.values();
  assert.equal(delay, 120000);
  callback();
  const result = await pending;
  assert.equal(result.timeout, true);
});

test("a per-request timeoutMs of 0 waits for the host reply without a deadline", async () => {
  const { instance, timers, sent } = client();
  const pending = instance.commandAsync("open_file", {}, { timeoutMs: 0 });
  await tick();
  assert.equal(timers.size, 0, "no client-side timer while a native dialog is open");
  const request_id = sent[0].payload.request_id;
  assert.equal(instance.resolveCommandResult({ ok: true, request_id, path: "chosen.json" }), true);
  const result = await pending;
  assert.equal(result.ok, true);
  assert.equal(result.path, "chosen.json");
});

test("a per-request timeout overrides the client default", async () => {
  const { instance, timers } = client(5000);
  instance.commandAsync("generate", {}, { timeoutMs: 900000 });
  await tick();
  assert.deepEqual([...timers.values()].map((t) => t.delay), [900000]);
});

test("editor routes file-dialog commands through the no-deadline path", async () => {
  const { createCommandDispatch } = require(path.join(web, "command_dispatch.js"));
  const calls = [];
  const appEl = { inert: false };
  const dispatch = createCommandDispatch({
    commandClient: {
      commandAsync: (name, payload, options) => {
        calls.push({ name, payload, options });
        return Promise.resolve({ ok: true });
      },
    },
    getDesktopFileIo: () => true,
    getLastUiState: () => ({ document_path: null }),
    getAppElement: () => appEl,
  });
  assert.equal(dispatch.isFileDialogCommand("pick_output_folder", {}), true);
  assert.equal(dispatch.isFileDialogCommand("open_file", {}), true);
  assert.equal(dispatch.isFileDialogCommand("open_file", { path: "demo.json" }), false);
  await dispatch.commandAsync("pick_output_folder", {});
  await dispatch.commandAsync("validate", {});
  assert.deepEqual(calls[0].options, { timeoutMs: 0 });
  assert.equal(calls[1].options, undefined);
  assert.equal(appEl.inert, false);
});
