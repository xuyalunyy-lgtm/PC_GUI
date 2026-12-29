// Loaded only by test_webview2_sessions.py in its temporary copy of the editor.
(async function () {
  "use strict";
  const bridge = window.CanvasBridgeClient;
  const editor = window.EditorChrome;
  const props = document.getElementById("props");
  const web = window.chrome.webview;
  const events = [];
  const replies = [];
  const record = bridge._recordMessage;
  bridge._recordMessage = function (direction, message, ...args) {
    if (direction === "in" && message.type === "command_result") replies.push(message.result);
    if (direction === "out" && message.type === "command") events.push(message.name);
    return record.call(this, direction, message, ...args);
  };

  async function waitFor(predicate, label) {
    const deadline = Date.now() + 10000;
    while (!predicate()) {
      if (Date.now() > deadline) throw new Error("Timed out waiting for " + label);
      await new Promise(resolve => setTimeout(resolve, 40));
    }
  }

  async function command(name, payload) {
    const result = await editor.commandAsync(name, payload);
    if (!result.ok) throw new Error(name + " failed: " + result.error);
    return result;
  }

  function key(key, ctrlKey = false) {
    document.body.dispatchEvent(new KeyboardEvent("keydown", { key, ctrlKey, bubbles: true, cancelable: true }));
  }

  const slider = () => bridge.snapshot?.pages?.find(page => page.name === "main")?.widgets?.find(w => w.id === "level");
  try {
    await waitFor(() => slider() && bridge.uiProjection, "fixture");
    await new Promise(resolve => {
      web.addEventListener("message", event => {
        if (event.data?.messages?.some(item => item.type === "probe_run")) resolve();
      });
      web.postMessage({ type: "probe_ready" });
    });
    await command("select", { ids: ["level"] });
    await waitFor(() => props.dataset.selectionKey === '["level"]' && !props.elements.min_value.disabled, "slider selection");
    const input = props.elements.min_value;
    input.focus();
    input.value = "50";
    input.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: "50" }));
    await waitFor(() => replies.some(r => r.command === "apply_properties" && r.ok === false), "rejected minimum");
    await waitFor(() => props.elements.min_value.value === "0" && slider()?.value === 10, "inspector rollback");
    props.elements.min_value.blur();
    key("Delete");
    await waitFor(() => !slider() && events.includes("delete"), "Delete");
    key("z", true);
    await waitFor(() => slider()?.value === 10 && events.includes("undo"), "Ctrl+Z");
    await command("set_page", { page: "second" });
    await waitFor(() => bridge.options?.page === "second", "page change");
    key("s", true);
    await waitFor(() => replies.some(r => r.command === "save" && r.ok), "Ctrl+S");
    const closed = await command("request_close", { close_request_id: "probe" });
    if (!closed.allow) throw new Error("Close was still blocked");
    if (events.filter(name => name === "apply_properties").length !== 1) throw new Error("Rejected property was resent");
    web.postMessage({ type: "probe_done", ok: true });
  } catch (error) {
    web.postMessage({ type: "probe_done", ok: false, error: String(error), events,
      status: document.getElementById("status")?.textContent, minimum: props.elements.min_value?.value });
  }
})();
