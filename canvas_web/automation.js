/* WebView2 release-acceptance surface.  It is deliberately absent in normal
 * editing sessions so production pages do not acquire a test-only API. */
(function (global) {
  "use strict";

  if (new URLSearchParams(global.location.search).get("automation") !== "1") return;

  const bridge = global.CanvasBridgeClient;
  const chrome = global.EditorChrome;
  const now = function () { return global.performance.now(); };
  const browserErrors = [];
  let lastProgress = null;

  if (typeof global.addEventListener === "function") {
    global.addEventListener("error", function (event) {
      browserErrors.push({
        message: String(event.message || ""), source: String(event.filename || ""),
        line: event.lineno || 0, stack: String((event.error && event.error.stack) || ""),
      });
      if (browserErrors.length > 20) browserErrors.shift();
    });
    global.addEventListener("unhandledrejection", function (event) {
      browserErrors.push({ message: String((event.reason && event.reason.stack) || event.reason || "Unhandled rejection") });
      if (browserErrors.length > 20) browserErrors.shift();
    });
  }

  function failureDiagnostics() {
    const projection = (bridge && bridge.uiProjection) || {};
    const widget = projection.selected_widget || {};
    const props = document.getElementById("props");
    const host = document.getElementById("selected-value-sources");
    const status = document.getElementById("status");
    return {
      last_progress: lastProgress,
      revision: bridge && bridge.revision,
      options: bridge && bridge.options,
      projection: {
        revision: projection.revision, projection_sequence: projection.projection_sequence,
        selected_ids: projection.selected_ids,
        selected_widget: { id: widget.id, binding: widget.binding, data_bindings: widget.data_bindings },
        has_selected_value_sources: Object.prototype.hasOwnProperty.call(projection, "selected_value_sources"),
        selected_value_sources: projection.selected_value_sources == null ? null : projection.selected_value_sources,
      },
      inspector_selection_key: props ? props.dataset.selectionKey : null,
      value_source_host: host ? {
        selection_key: host.dataset.selectionKey,
        html: String(host.innerHTML || "").slice(0, 8000),
        child_count: host.childElementCount,
      } : null,
      status: status ? status.textContent : null,
      browser_errors: browserErrors.slice(),
    };
  }

  function sleep(ms) {
    return new Promise(function (resolve) { global.setTimeout(resolve, ms); });
  }

  function frame() {
    return new Promise(function (resolve, reject) {
      const timer = global.setTimeout(function () {
        reject(new Error("No animation frame produced by the visible WebView"));
      }, 1000);
      global.requestAnimationFrame(function () {
        global.clearTimeout(timer);
        resolve();
      });
    });
  }

  function percentile(values, ratio) {
    if (!values.length) return 0;
    const sorted = values.slice().sort(function (a, b) { return a - b; });
    const rank = (sorted.length - 1) * ratio;
    const lo = Math.floor(rank);
    const hi = Math.min(sorted.length - 1, lo + 1);
    return sorted[lo] + (sorted[hi] - sorted[lo]) * (rank - lo);
  }

  function summarize(values) {
    return {
      count: values.length,
      p50_ms: Number(percentile(values, 0.5).toFixed(3)),
      p95_ms: Number(percentile(values, 0.95).toFixed(3)),
      max_ms: Number((values.length ? Math.max.apply(Math, values) : 0).toFixed(3)),
    };
  }

  async function waitFor(predicate, label, timeoutMs) {
    const started = now();
    const timeout = Number(timeoutMs || 10000);
    while (now() - started < timeout) {
      if (predicate()) return;
      await sleep(16);
    }
    throw new Error("Timed out waiting for " + label);
  }

  function command(name, payload) {
    if (!chrome || typeof chrome.commandAsync !== "function") {
      return Promise.reject(new Error("Editor command surface is unavailable"));
    }
    const timeoutMs = 15000;
    return new Promise(function (resolve, reject) {
      const timer = global.setTimeout(function () {
        reject(new Error("Timed out waiting for command " + name));
      }, timeoutMs);
      chrome.commandAsync(name, payload || {}).then(function (result) {
        global.clearTimeout(timer);
        if (!result || result.ok === false) {
          reject(new Error((result && result.error) || (name + " failed")));
          return;
        }
        resolve(result);
      }, function (error) {
        global.clearTimeout(timer);
        reject(error);
      });
    });
  }

  function sceneNode(id) {
    const snapshot = global.CanvasApp && global.CanvasApp.getSceneSnapshot
      ? global.CanvasApp.getSceneSnapshot() : null;
    return snapshot && Array.isArray(snapshot.nodes)
      ? snapshot.nodes.find(function (node) { return node.id === id; }) : null;
  }

  function currentPage() {
    return String((bridge.options && bridge.options.page) || "");
  }

  async function selectWidgets(ids) {
    await command("select", { ids: ids });
    const selectionKey = JSON.stringify(ids);
    // A command result acknowledges the backend. The UI projection and its
    // inspector may arrive in a later WebView message or animation frame.
    await waitFor(function () {
      const props = document.getElementById("props");
      return JSON.stringify(bridge.options.selected_ids || []) === selectionKey
        && JSON.stringify((bridge.uiProjection || {}).selected_ids || []) === selectionKey
        && props && props.dataset.selectionKey === selectionKey;
    }, "rendered selection " + ids.join(", "));
  }

  function pointer(target, type, x, y, options) {
    const init = Object.assign({
      bubbles: true, cancelable: true, clientX: x, clientY: y,
      pointerId: 917, pointerType: "mouse", isPrimary: true,
      button: 0, buttons: type === "pointerup" ? 0 : 1,
    }, options || {});
    target.dispatchEvent(new PointerEvent(type, init));
  }

  async function resizeSelected(direction) {
    const handle = document.querySelector('.sel-handle[data-direction="' + direction + '"]');
    if (!handle) throw new Error("Missing resize handle " + direction);
    const rect = handle.getBoundingClientRect();
    const x = rect.left + rect.width / 2;
    const y = rect.top + rect.height / 2;
    pointer(handle, "pointerdown", x, y);
    const id = String(handle.dataset.id || "");
    const before = Object.assign({}, sceneNode(id));
    pointer(global, "pointermove", x + 16, y + 16);
    await frame();
    pointer(global, "pointerup", x + 16, y + 16);
    await frame();
    await waitFor(function () {
      const after = sceneNode(id);
      return after && before && (after.x !== before.x || after.y !== before.y || after.w !== before.w || after.h !== before.h);
    }, "authoritative resize " + direction, 5000);
  }

  async function setSelectedPage(page, id) {
    postAutomationProgress("set_page_begin", page);
    await command("set_page", { page: page });
    await waitFor(function () { return currentPage() === page; }, "page " + page);
    if (id) {
      postAutomationProgress("select_begin", id);
      await selectWidgets([id]);
    }
    postAutomationProgress("set_page_complete", page);
    await frame();
  }

  async function propertyEdit(id, value, sequence) {
    const input = document.querySelector('#props [name="text"]');
    if (!input) throw new Error("Inspector text input is unavailable");
    input.focus();
    const feedbackStarted = now();
    input.value = value;
    input.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: value }));
    await waitFor(function () {
      const node = sceneNode(id);
      return node && node.text === value;
    }, "local property preview", 1000);
    const feedback = now() - feedbackStarted;
    const beforeRevision = bridge.revision;
    const flushed = await chrome.flushPendingEdits();
    if (!flushed || flushed.ok === false) throw new Error((flushed && flushed.error) || "property flush failed");
    await waitFor(function () { return bridge.revision > beforeRevision && sceneNode(id) && sceneNode(id).text === value; }, "authoritative property commit", 5000);
    return { feedback_ms: feedback, sequence: sequence };
  }

  async function canvasNavigation() {
    const wrap = document.getElementById("stage-wrap");
    const rect = wrap.getBoundingClientRect();
    const x = rect.left + Math.min(80, rect.width / 2);
    const y = rect.top + Math.min(80, rect.height / 2);
    pointer(wrap, "pointerdown", x, y, { button: 1, buttons: 4, pointerId: 918 });
    pointer(wrap, "pointermove", x + 32, y + 22, { button: 1, buttons: 4, pointerId: 918 });
    pointer(wrap, "pointerup", x + 32, y + 22, { button: 1, buttons: 0, pointerId: 918 });
    wrap.dispatchEvent(new WheelEvent("wheel", { bubbles: true, cancelable: true, clientX: x, clientY: y, deltaY: -100, ctrlKey: true }));
    await frame();
  }

  function runtimePoint(id) {
    const state = bridge.uiProjection && bridge.uiProjection.runtime_data;
    return state && Array.isArray(state.points)
      ? state.points.find(function (item) { return item && item.id === id; }) : null;
  }

  async function waitForRuntimePoint(point, predicate, label) {
    const started = now();
    while (now() - started < 10000) {
      const result = await command("get_runtime_data", { point: point });
      const current = result && result.runtime_point;
      if (current && predicate(current)) {
        current.session_id = result.session_id || "";
        return current;
      }
      await sleep(40);
    }
    throw new Error("Timed out waiting for " + label);
  }

  async function runDataArbitration() {
    const point = "automation.text";
    const control = "p0_btn_0";
    await command("set_run_mode", { run: true });
    postAutomationProgress("data_run_mode");
    await command("inject_data", { point: point, value: "device-10", sequence: 10 });
    postAutomationProgress("data_injected");
    bridge.push({ type: "intent", intent: { type: "event", id: control, event: "value_changed", value: "ui-20" } });
    const pendingState = await waitForRuntimePoint(point, function (state) { return !!state.pending; }, "data write request");
    postAutomationProgress("data_write_pending");
    const pending = pendingState.pending;
    await command("inject_data", { point: point, value: "device-30", sequence: 12 });
    await command("confirm_data_write", {
      point: point,
      write_request_id: pending.write_request_id || pending.request_id,
      session_id: pendingState.session_id,
      accepted: true, value: "ui-20", sequence: 11,
    });
    await waitForRuntimePoint(point, function (state) {
      return !state.pending && state.display_value === "ui-20" && state.source === "session";
    }, "UI-owned data overlay");
    await command("release_data_override", { point: point });
    await waitForRuntimePoint(point, function (state) {
      return state.display_value === "device-30" && state.source === "data";
    }, "released device data");
    await command("set_run_mode", { run: false });
    return true;
  }

  async function startWasmAcceptance() {
    const app = global.CanvasApp;
    if (!app || typeof app.startWasmPreview !== "function") {
      throw new Error("WASM preview start surface is unavailable");
    }
    postAutomationProgress("wasm_start_requested");
    await app.startWasmPreview();
    await waitFor(function () {
      const state = app.getPerformanceSnapshot();
      return Number.isFinite(Number(state.painted_generation))
        && Number(state.painted_generation) === Number(state.requested_generation)
        && Number(state.scene_document_revision) === Number(bridge.revision);
    }, "initial WASM frame", 30000);
    postAutomationProgress("wasm_ready");
  }

  async function run(scenario) {
    scenario = scenario || {};
    if (!scenario.project || !Array.isArray(scenario.project.pages)) {
      throw new Error("Automation scenario must contain a project with pages");
    }
    const started = now();
    const frameDurations = [];
    let monitorFrames = true;
    let previousFrame = 0;
    function monitorFrame(timestamp) {
      if (!monitorFrames) return;
      if (previousFrame) frameDurations.push(timestamp - previousFrame);
      previousFrame = timestamp;
      global.requestAnimationFrame(monitorFrame);
    }
    global.requestAnimationFrame(monitorFrame);
    const timings = { property_feedback: [], property_commit: [], select: [], search: [], binding_preflight: [], source_explain: [], drag: [], resize: [], page_overlay: [], page_wasm: [], navigation: [] };
    // DOM startup initially sends ready before the WebView2 transport has
    // selected itself.  Repeat the handshake once automation is explicitly
    // started so the host cannot miss the first full document projection.
    bridge.ready();
    bridge.requestFullSync();
    postAutomationProgress("requested_initial_sync", "transport=" + String(bridge.transport || ""));
    // DOMContentLoaded precedes the host's initial `load` relay.  A v2 host
    // is allowed to send ui_state after that first load, so only require the
    // document snapshot and active page here; the first command establishes
    // the independent command-result/UI projection channel.
    await waitFor(function () {
      return !!(bridge.snapshot && bridge.options && bridge.options.page);
    }, "initial bridge state", 30000);
    postAutomationProgress("initial_sync_received", "revision=" + bridge.revision);
    const initialRevision = bridge.revision;
    await command("open_text", { text: JSON.stringify(scenario.project), discard: true });
    await waitFor(function () { return bridge.revision > initialRevision && currentPage(); }, "fixture load", 30000);
    postAutomationProgress("fixture_loaded", "revision=" + bridge.revision);
    const coldStart = now() - started;
    const pageCount = scenario.project.pages.length;
    const firstPage = String(scenario.project.initial_page || scenario.project.pages[0].name);
    const firstId = "p0_btn_42";
    await setSelectedPage(firstPage, firstId);
    const dataArbitrationOk = await runDataArbitration();
    await startWasmAcceptance();
    postAutomationProgress("data_arbitration_complete");
    await setSelectedPage(firstPage, firstId);

    const rounds = Math.max(1, Number(scenario.rounds || 1));
    for (let round = 0; round < rounds; round += 1) {
      postAutomationProgress("round_begin", String(round));
      let began = now();
      await selectWidgets([firstId]);
      await frame();
      timings.select.push(now() - began);

      began = now();
      await command("preflight_data_binding", {
        base_revision: bridge.revision, operation: "bind", target_page: firstPage,
        target_ids: [firstId], property: "text", point: "automation.text", mode: "read",
      });
      timings.binding_preflight.push(now() - began);
      await selectWidgets(["p0_btn_0"]);
      let sourceButton;
      await waitFor(function () {
        const host = document.getElementById("selected-value-sources");
        sourceButton = document.querySelector("#selected-value-sources button");
        return host && host.dataset.selectionKey === JSON.stringify(["p0_btn_0"]) && sourceButton;
      }, "selected value-source explanation");
      began = now(); sourceButton.click(); await frame(); timings.source_explain.push(now() - began);
      const sourcePanel = document.getElementById("value-source-popover"); if (sourcePanel) sourcePanel.hidden = true;
      await selectWidgets([firstId]);
      await frame();

      began = now();
      const propertyResult = await propertyEdit(firstId, "自动化文本 " + round, round + 1);
      timings.property_feedback.push(propertyResult.feedback_ms);
      timings.property_commit.push(now() - began);
      await command("apply_properties", {
        target_page: firstPage, target_ids: [firstId], target_widget_id: firstId,
        property_sequence: 100 + round, interaction_id: "automation-colour-" + round,
        patch: { bg_color: round % 2 ? "#2276d2" : "#2f8fe8", width: 48 + (round % 4) },
      });
      if (round === 0) {
        // Export exercises the same serialisation and clean-state path as an
        // immediate save without opening a native file-picker in unattended CI.
        await command("export_download", {});
      }
      await command("undo", {});
      await command("redo", {});

      for (const direction of ["n", "ne", "e", "se", "s", "sw", "w", "nw"]) {
        began = now();
        await resizeSelected(direction);
        timings.resize.push(now() - began);
      }

      began = now();
      await canvasNavigation();
      timings.navigation.push(now() - began);

      began = now();
      const search = document.getElementById("widget-search");
      if (search) {
        search.value = "p0_btn_42";
        search.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: "p0_btn_42" }));
        await frame();
        search.value = "";
        search.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "deleteContentBackward", data: null }));
      }
      timings.search.push(now() - began);

      const multi = Array.from({ length: 20 }, function (_unused, index) { return "p0_btn_" + index; });
      await selectWidgets(multi);
      await frame();
      await setSelectedPage(firstPage, firstId);

      const nextIndex = (round + 1) % pageCount;
      const page = String(scenario.project.pages[nextIndex].name);
      began = now();
      const wasmStarted = began;
      const priorPaint = Number((global.CanvasApp.getPerformanceSnapshot() || {}).painted_generation);
      await setSelectedPage(page, "p" + nextIndex + "_btn_42");
      timings.page_overlay.push(now() - began);
      await waitFor(function () {
        const state = global.CanvasApp.getPerformanceSnapshot();
        return Number.isFinite(Number(state.painted_generation))
          && Number(state.painted_generation) !== priorPaint
          && Number(state.painted_generation) === Number(state.requested_generation)
          && Number(state.scene_document_revision) === Number(bridge.revision);
      }, "preview sync", 10000);
      timings.page_wasm.push(now() - wasmStarted);
      await setSelectedPage(firstPage, firstId);
      postAutomationProgress("round_complete", String(round));
    }

    // A rapidly superseded page request must not redirect the following edit
    // or allow an old async preview/diagnostic result to reclaim focus.
    const staleTarget = Math.min(1, pageCount - 1);
    await command("set_page", { page: String(scenario.project.pages[staleTarget].name) });
    await command("set_page", { page: firstPage });
    await setSelectedPage(firstPage, firstId);
    await propertyEdit(firstId, "最终状态", rounds + 100);
    const staleGuardOk = currentPage() === firstPage && (bridge.options.selected_ids || [])[0] === firstId;

    const stressCycles = Math.max(0, Number(scenario.stress_cycles || 0));
    for (let index = 0; index < stressCycles; index += 1) {
      const pageIndex = index % pageCount;
      const page = String(scenario.project.pages[pageIndex].name);
      const id = "p" + pageIndex + "_btn_" + (index % 100);
      if (index % 5 === 0) await command("set_page", { page: page });
      else if (index % 5 === 1) await command("select", { ids: [id] });
      else if (index % 5 === 2) await command("apply_properties", {
        target_page: page, target_ids: [id], target_widget_id: id,
        property_sequence: 1000 + index, interaction_id: "automation-stress-" + index,
        patch: { text: "压力 " + index },
      });
      else if (index % 5 === 3) await command("undo", {});
      else await command("redo", {});
    }
    await frame();
    let snapshot;
    await waitFor(function () {
      snapshot = global.CanvasApp && global.CanvasApp.getPerformanceSnapshot
        ? global.CanvasApp.getPerformanceSnapshot() : {};
      return Number.isFinite(Number(snapshot.painted_generation))
        && Number(snapshot.painted_generation) === Number(snapshot.requested_generation)
        && Number(snapshot.scene_document_revision) === Number(bridge.revision);
    }, "final WASM frame", 30000);
    monitorFrames = false;

    const bridgeTelemetry = bridge.getTelemetry ? bridge.getTelemetry() : {};
    const longFrames = frameDurations.filter(function (duration) { return duration > 33; }).length;
    return {
      ok: true,
      run_id: String(scenario.run_id || ""),
      elapsed_ms: Number((now() - started).toFixed(3)),
      cold_start_to_editable_ms: Number(coldStart.toFixed(3)),
      timings: Object.keys(timings).reduce(function (result, key) { result[key] = summarize(timings[key]); return result; }, {}),
      frontend: snapshot,
      bridge: bridgeTelemetry,
      backend: (bridge.uiProjection && bridge.uiProjection.runtime_metrics) || {},
      revision: bridge.revision,
      revision_continuous: Number(bridgeTelemetry.revision_discontinuities || 0) === 0,
      stale_guard_ok: staleGuardOk,
      data_arbitration_ok: dataArbitrationOk,
      browser_errors: browserErrors.slice(),
      stress_cycles: stressCycles,
      frame_count: frameDurations.length,
      frame_p95_ms: Number(percentile(frameDurations, 0.95).toFixed(3)),
      long_frame_ratio: frameDurations.length ? Number((longFrames / frameDurations.length).toFixed(5)) : 1,
    };
  }

  function postAutomationResult(result) {
    if (global.chrome && global.chrome.webview && typeof global.chrome.webview.postMessage === "function") {
      global.chrome.webview.postMessage({ type: "automation_result", result: result });
    }
  }

  function postAutomationProgress(stage, detail) {
    lastProgress = { stage: String(stage || "unknown"), detail: detail == null ? "" : String(detail) };
    if (global.chrome && global.chrome.webview && typeof global.chrome.webview.postMessage === "function") {
      global.chrome.webview.postMessage({
        type: "automation_progress",
        stage: String(stage || "unknown"),
        detail: detail == null ? "" : String(detail),
      });
    }
  }

  // The SDK host starts automation through the normal WebView message channel
  // rather than ExecuteScriptAsync.  This avoids serialising a Promise as an
  // empty object on older Evergreen runtimes and exercises the production
  // transport in exactly the same direction as editor commands.
  if (global.chrome && global.chrome.webview && typeof global.chrome.webview.addEventListener === "function") {
    global.chrome.webview.addEventListener("message", function (event) {
      let message = event && event.data;
      if (typeof message === "string") {
        try { message = JSON.parse(message); } catch (_error) { return; }
      }
      if (message && Array.isArray(message.messages)) {
        message = message.messages.find(function (item) { return item && item.type === "automation_start"; }) || null;
      }
      if (!message || message.type !== "automation_start" || !message.scenario) return;
      if (global.chrome.webview.postMessage) global.chrome.webview.postMessage({ type: "automation_started" });
      postAutomationProgress("started");
      // Keep failures observable even on runtimes that serialise a returned
      // object differently. The native host treats this as diagnostic-only;
      // `automation_result` remains the completion contract.
      run(message.scenario).then(function (result) {
        postAutomationProgress("completed");
        postAutomationResult(result);
      }, function (error) {
        const text = String((error && error.stack) || error);
        let diagnostics;
        try { diagnostics = failureDiagnostics(); }
        catch (diagnosticError) { diagnostics = { error: String(diagnosticError) }; }
        postAutomationProgress("failed", text);
        postAutomationResult({ ok: false, error: text, diagnostics: diagnostics });
      });
    });
  }

  global.AgentGuiAutomation = Object.freeze({ run: run, version: 1 });
})(window);
