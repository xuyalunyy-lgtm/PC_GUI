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
  let workflowEvidence = null;
  let performanceEvidence = null;
  let trace = null;

  function startTrace() {
    const previous = bridge._recordMessage;
    const messages = [];
    const propertyEdits = [];
    const environment = {
      device_pixel_ratio: global.devicePixelRatio,
      viewport_css_px: [global.innerWidth, global.innerHeight],
      screen_css_px: [global.screen.width, global.screen.height],
      user_agent: global.navigator.userAgent,
    };
    bridge._recordMessage = function (direction, message, bytes) {
      const key = (direction === "in" ? "inbound" : "outbound") + "_bytes";
      const before = this.telemetry[key];
      previous.call(this, direction, message, bytes);
      const payload = message.payload || message.result || message.intent;
      messages.push({
        direction: direction, type: message.type, sequence: message.sequence,
        bytes: this.telemetry[key] - before, at_ms: now(),
        name: message.name || (payload && (payload.command || payload.type)),
        request_id: payload && payload.request_id,
        interaction_id: payload && payload.interaction_id,
        ok: message.type === "command_result" && payload ? payload.ok : undefined,
      });
    };
    return { environment: environment, messages: messages, property_edits: propertyEdits };
  }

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

  async function traceReport() {
    if (!trace) return undefined;
    const ua = global.navigator.userAgentData;
    if (ua && ua.getHighEntropyValues) {
      try { trace.environment.user_agent_data = await ua.getHighEntropyValues(["fullVersionList"]); }
      catch (_err) { /* The user agent is still available on older runtimes. */ }
    }
    const columns = ["direction", "type", "sequence", "bytes", "at_ms", "name", "request_id", "interaction_id", "ok"];
    return Object.assign({}, trace, {
      message_columns: columns,
      messages: trace.messages.map(function (row) { return columns.map(function (key) { return row[key]; }); }),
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
      workflow: workflowEvidence,
      performance: performanceEvidence && {
        ...performanceEvidence,
        timings: Object.fromEntries(Object.entries(performanceEvidence.timings)
          .filter(([, samples]) => samples.length).map(([key, samples]) => [key, summarize(samples)])),
      },
      revision: bridge && bridge.revision,
      document_project: bridge && bridge.snapshot && bridge.snapshot.project,
      frontend: global.CanvasApp && global.CanvasApp.getPerformanceSnapshot
        ? global.CanvasApp.getPerformanceSnapshot() : null,
      preview_mode: (document.getElementById("preview-mode") || {}).textContent || null,
      preview_mode_title: (document.getElementById("preview-mode") || {}).title || null,
      decoded_preview: global.CanvasApp?.inspectPreview?.(32, 32) || null,
      options: bridge && bridge.options,
      projection: {
        revision: projection.revision, projection_sequence: projection.projection_sequence,
        selected_ids: projection.selected_ids,
        selected_widget: { id: widget.id, text: widget.text, width: widget.width, binding: widget.binding, data_bindings: widget.data_bindings },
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
        reject(new Error("No animation frame produced by the visible WebView (visibility=" +
          document.visibilityState + ", focused=" + document.hasFocus() + ")"));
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

  async function resizeSelected(direction, round) {
    const handle = document.querySelector('.sel-handle[data-direction="' + direction + '"]');
    if (!handle) throw new Error("Missing resize handle " + direction);
    const rect = handle.getBoundingClientRect();
    const x = rect.left + rect.width / 2;
    const y = rect.top + rect.height / 2;
    const id = String(handle.dataset.id || "");
    const before = sceneNode(id);
    if (!before) throw new Error("No scene geometry for resize target " + id);
    const revision = bridge.revision;
    // Move beyond both grid rounding and the 6px edge snap radius. A single
    // 8px step can snap back to the starting edge in the dense 500-widget fixture.
    const scale = Number(document.getElementById("stage").dataset.scale) || 1;
    const step = Math.max(16, 2 * (Number(bridge.options.grid_size) || 1));
    const sign = round % 2 ? -1 : 1;
    const offset = (size, nearEdge) => {
      const shrinks = nearEdge ? sign > 0 : sign < 0;
      return (shrinks && size < 8 + step ? -sign : sign) * step * scale;
    };
    const nextX = x + offset(before.w, direction.includes("w"));
    const nextY = y + offset(before.h, direction.includes("n"));
    pointer(handle, "pointerdown", x, y);
    pointer(global, "pointermove", nextX, nextY);
    await frame();
    pointer(global, "pointerup", nextX, nextY);
    const expected = sceneNode(id);
    if (!expected || (expected.x === before.x && expected.y === before.y && expected.w === before.w && expected.h === before.h)) {
      throw new Error("Resize " + direction + " did not change canvas geometry for " + id);
    }
    await frame();
    await waitFor(function () {
      if (bridge.revision <= revision) return false;
      const page = bridge.snapshot.pages.find((item) => item.name === currentPage());
      const widget = page?.widgets.find((item) => item.id === id);
      return widget && widget.x === expected.x && widget.y === expected.y
        && widget.width === expected.w && widget.height === expected.h;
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
    const originalRecord = bridge._recordMessage;
    let dispatched, acknowledged, requestId;
    bridge._recordMessage = function (direction, message, bytes) {
      const payload = message.payload || message.result;
      if (direction === "out" && message.name === "apply_properties" && payload?.request_id) {
        requestId = payload.request_id;
        dispatched = now();
      } else if (direction === "in" && message.type === "command_result" && requestId
                 && payload?.request_id === requestId && payload.ok) acknowledged = now();
      return originalRecord.call(this, direction, message, bytes);
    };
    try {
      const result = await editInspectorText(id, value, sequence);
      return {...result, input_dispatch: dispatched - result.input_at_ms,
        dispatch_ack: acknowledged - dispatched, input_ack: acknowledged - result.input_at_ms};
    } finally {
      bridge._recordMessage = originalRecord;
    }
  }

  async function editInspectorText(id, value, sequence) {
    const input = document.querySelector('#props [name="text"]');
    if (!input) throw new Error("Inspector text input is unavailable");
    input.focus();
    const pageName = currentPage();
    // The debounced commit can finish while the two feedback frames are pending.
    const beforeRevision = bridge.revision;
    const feedbackStarted = now();
    input.value = value;
    const traceStart = trace ? trace.messages.length : 0;
    input.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: value }));
    await waitFor(function () {
      const node = sceneNode(id);
      return node && node.text === value;
    }, "local property preview", 1000);
    const local = now() - feedbackStarted;
    // The local overlay must get a paint opportunity before measuring feedback.
    await frame();
    await frame();
    const feedback = now() - feedbackStarted;
    const flushed = await chrome.flushPendingEdits();
    if (!flushed || flushed.ok === false) throw new Error((flushed && flushed.error) || "property flush failed");
    await waitFor(function () {
      const page = bridge.snapshot.pages.find((item) => item.name === pageName);
      return bridge.revision > beforeRevision && page?.widgets.find((item) => item.id === id)?.text === value;
    }, "authoritative property commit", 5000);
    if (trace) {
      const requests = trace.messages.slice(traceStart).filter(function (row) {
        return row.direction === "out" && row.name === "apply_properties" && row.request_id;
      });
      trace.property_edits.push({
        input_at_ms: feedbackStarted, feedback_ms: feedback,
        authoritative_ms: now() - feedbackStarted,
        request_ids: requests.map(function (row) { return row.request_id; }),
      });
    }
    return { feedback_ms: feedback, sequence: sequence, input_local: local, input_at_ms: feedbackStarted };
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

  function hasCurrentPreviewFrame(state) {
    return global.CanvasApp.isPreviewFrameCurrent(state);
  }

  // Match the exact request. A diagnostic update can also advance the
  // projection sequence while a repeated click is still in flight.
  function observeSelection(id, sample, projected) {
    const record = bridge._recordMessage;
    const apply = bridge.onUiState;
    const sequence = bridge.uiProjection?.projection_sequence || 0;
    let requestId, intentId;
    function commandReply(result, channel) {
      if (!projected && requestId && sample.reply == null && result?.request_id === requestId && result.ok) {
        sample.reply = now();
        sample.channel = channel;
      }
    }
    bridge._recordMessage = function (direction, message, bytes) {
      const body = message.intent || message.payload || message.result;
      if (direction === "out" && (message.name || message.intent?.type) === "select"
          && body?.ids?.length === 1 && body.ids[0] === id) {
        sample.sent = now();
        sample.transport = message.type;
        requestId = body.request_id;
        intentId = message.intent?.interaction_id;
      } else if (direction === "in" && message.type === "command_result") {
        commandReply(message.result || message, "command_result");
      }
      return record.call(this, direction, message, bytes);
    };
    bridge.onUiState = function (next) {
      // A UI delta can carry the result before the standalone ACK. Only
      // count accepted projections and the first matching successful reply.
      commandReply(next.command_result, "ui_state");
      const arrived = now();
      const result = apply.call(this, next);
      if (projected && sample.sent != null && sample.reply == null && next.projection_sequence > sequence
          && (intentId ? next.selection_interaction_id === intentId
            : requestId && next.command_result?.request_id === requestId && next.command_result.ok)
          && next.current_page === currentPage() && next.revision === bridge.revision
          && next.selected_ids?.length === 1 && next.selected_ids[0] === id) {
        sample.reply = arrived;
        sample.projection_sequence = next.projection_sequence;
        projected();
      }
      return result;
    };
    return () => { bridge._recordMessage = record; bridge.onUiState = apply; };
  }

  function selectionSegments(sample, start, panel, end) {
    return { dispatch_ms: sample.sent - start, reply_ms: sample.reply - sample.sent,
      panel_ms: panel - sample.reply, frame_ms: end - panel, elapsed_ms: end - start };
  }

  function selectionMatches(widget) {
    const key = JSON.stringify([widget.id]);
    const projected = bridge.uiProjection?.selected_widget;
    const boxes = document.querySelectorAll("#selection .sel-box");
    const active = document.querySelectorAll("#widget-tree .widget-tree-row.active");
    const rect = boxes[0]?.style;
    return JSON.stringify(bridge.options.selected_ids) === key
      && JSON.stringify(bridge.uiProjection?.selected_ids) === key
      && projected?.id === widget.id && projected.text === widget.text && projected.width === widget.width
      && document.getElementById("props").dataset.selectionKey === key
      && document.querySelector('#props [name="text"]')?.value === widget.text
      && document.querySelector('#props [name="width"]')?.value === String(widget.width)
      && active.length === 1 && active[0].dataset.widget === widget.id
      && boxes.length === 1 && boxes[0].dataset.id === widget.id
      && parseFloat(rect.left) === widget.x && parseFloat(rect.top) === widget.y
      && parseFloat(rect.width) === widget.width && parseFloat(rect.height) === widget.height;
  }

  async function clickSelection(widget, row) {
    let click;
    if (row) click = () => row.click();
    else {
      const stage = document.getElementById("stage");
      const bounds = stage.getBoundingClientRect();
      const scale = Number(stage.dataset.scale);
      // The fixture overlaps 48x24 buttons on a 12x8 grid. Use the exposed
      // strip of the rightmost column and avoid its selection handles.
      const x = bounds.left + (widget.x + 36) * scale;
      const y = bounds.top + (widget.y + 5) * scale;
      const target = document.elementFromPoint(x, y);
      requireWorkflow(target && stage.contains(target) && !target.closest(".sel-handle")
        && global.CanvasInteract.hitTest(widget.x + 36, widget.y + 5)?.id === widget.id,
        "Canvas target is covered: " + widget.id);
      click = () => {
        pointer(target, "pointerdown", x, y);
        pointer(global, "pointerup", x, y);
      };
    }
    const sample = {};
    let projected, timer;
    const confirmed = new Promise((resolve, reject) => {
      projected = resolve;
      timer = global.setTimeout(() => reject(new Error("No fresh selection projection for " + widget.id)), 5000);
    });
    const restore = observeSelection(widget.id, sample, projected);
    try {
      const start = now();
      click();
      await confirmed;
      while (!selectionMatches(widget)) {
        if (now() - start > 3000) throw new Error("Selection panel, tree or box mismatch for " + widget.id);
        await frame();
      }
      const panel = now();
      await frame();
      const end = now();
      requireWorkflow(selectionMatches(widget), "Selection changed before paint: " + widget.id);
      return { id: widget.id, page: currentPage(), transport: sample.transport,
        projection_sequence: sample.projection_sequence, ...selectionSegments(sample, start, panel, end) };
    } finally {
      global.clearTimeout(timer);
      restore();
    }
  }

  function pageLink(page) {
    return document.querySelector('#page-list li[data-page="' + CSS.escape(page) + '"] .page-link');
  }

  async function openCanvasPage(page) {
    // Start hit testing as soon as the new scene exists, before waiting for
    // the inspector or WASM. Polling on a timer here would hide a busy page.
    const load = bridge.onLoad;
    try {
      await new Promise((resolve, reject) => {
        const timer = global.setTimeout(() => reject(new Error("No canvas scene for " + page)), 10000);
        bridge.onLoad = function (...args) {
          const result = load.apply(this, args);
          if (currentPage() === page && global.CanvasInteract.scene?.page === page) {
            global.clearTimeout(timer);
            resolve();
          }
          return result;
        };
        pageLink(page).click();
      });
    } finally {
      bridge.onLoad = load;
    }
  }

  async function chinesePageFrame(page, release, input, text, widget, source) {
    const link = pageLink(page);
    const prior = global.CanvasApp.getPerformanceSnapshot();
    const canvas = document.getElementById("lvgl-canvas");
    requireWorkflow(hasCurrentPreviewFrame(prior) && !canvas.hidden, "Chinese edit started without a real WASM frame");
    const start = now();
    if (input) inputValue(input, text);
    link.click();
    while (now() - start < 10000) {
      await frame();
      const state = global.CanvasApp.getPerformanceSnapshot();
      if (!canvas.hidden && state.painted_page !== currentPage()) throw new Error("Stale WASM page was visible");
      if (currentPage() !== page || state.painted_page !== page || canvas.hidden || !hasCurrentPreviewFrame(state)
          || state.painted_generation === prior.painted_generation || state.painted_lvgl_release !== release) continue;
      const elapsed = now() - start;
      const saved = bridge.snapshot.pages.find(p => p.name === source).widgets.find(w => w.id === widget.id);
      const base = bridge.previewBase;
      const program = base?.program;
      requireWorkflow(saved.text === text && bridge.revision === prior.painted_document_revision + (input ? 1 : 0)
        && base?.revision === bridge.revision && program?.generation === state.painted_generation
        && program.initial_page === page && program.resource_scope === state.painted_resource_scope,
        "Chinese edit or WASM generation mismatch on " + page);
      if (!input) {
        const handle = program.handles[widget.id];
        requireWorkflow(sceneNode(widget.id)?.text === text
          && program.ops.some(op => op.op === "set_text" && op.handle === handle && op.text === text),
          "Returned WASM program has stale Chinese text for " + widget.id);
      }
      return { elapsed_ms: elapsed, page, text, id: widget.id, revision: bridge.revision,
        previous_generation: prior.painted_generation, generation: state.painted_generation,
        runtime_revision: state.painted_runtime_revision, scope: state.painted_resource_scope, release,
        frame_current: state.frame_current, visible: !canvas.hidden };
    }
    throw new Error("No current visible Chinese edit WASM frame on " + page);
  }

  async function runInteractionChecks(scenario, original) {
    const pages = bridge.snapshot.pages;
    const multi = pages.length > 1;
    const samples = { original_select: original.select, same_page: [], reselect: [], tree: [] };
    if (multi) Object.assign(samples, { after_page: [], page_followup: [], chinese_away: [], chinese_return: [] });
    const checks = { ok: false, samples, timings: {}, original_page_wasm: original.page_wasm };
    if (multi) {
      checks.first_page_wasm = original.page_wasm[0];
      checks.slowest_page_wasm = original.page_wasm.reduce((worst, row) => row.elapsed_ms > worst.elapsed_ms ? row : worst);
    }
    const errors = browserErrors.length;
    try {
      await chrome.commands.execute("fit");
      await frame();
      for (let i = 0; i < scenario.rounds; i++) {
        postAutomationProgress("interaction_checks", i);
        if (multi) {
          const next = (pages.findIndex(p => p.name === currentPage()) + 1) % pages.length;
          await openCanvasPage(pages[next].name);
        }
        const index = pages.findIndex(p => p.name === currentPage());
        const widget = n => pages[index].widgets.find(w => w.id === "p" + index + "_btn_" + n);
        if (multi) {
          samples.after_page.push(await clickSelection(widget(59)));
          samples.page_followup.push(await clickSelection(widget(119)));
          // The next group measures continuous selection on a loaded page.
          // Do not charge the tail of the previous page compile to this group.
          await waitFor(() => hasCurrentPreviewFrame(global.CanvasApp.getPerformanceSnapshot()), "same-page WASM");
        }
        const first = widget(bridge.options.selected_ids?.[0] === widget(89).id ? 109 : 89), second = widget(149);
        samples.same_page.push(await clickSelection(first));
        samples.same_page.push(await clickSelection(second));
        samples.reselect.push(await clickSelection(second));
        const host = document.getElementById("widget-tree");
        const bounds = host.getBoundingClientRect();
        const row = Array.from(host.querySelectorAll(".widget-tree-row:not(.active)")).find(element => {
          const rect = element.getBoundingClientRect();
          return rect.height && rect.top >= bounds.top && rect.bottom <= bounds.bottom
            && element.contains(document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2));
        });
        requireWorkflow(row, "No visible alternate tree row");
        const selected = pages[index].widgets.find(w => w.id === row.dataset.widget);
        samples.tree.push(await clickSelection(selected, row));
        if (multi) {
          const source = currentPage();
          const away = pages[(index + 1) % pages.length].name;
          const release = scenario.project.lvgl_release || "9.5.0";
          await waitFor(() => hasCurrentPreviewFrame(global.CanvasApp.getPerformanceSnapshot()), "pre-edit WASM");
          const text = "即时切页" + String.fromCodePoint(0x4e00 + i) + i;
          const input = document.querySelector('#props [name="text"]');
          samples.chinese_away.push(await chinesePageFrame(away, release, input, text, selected, source));
          samples.chinese_return.push(await chinesePageFrame(source, release, null, text, selected, source));
        }
      }
      requireWorkflow(browserErrors.length === errors && !bridge.getTelemetry().revision_discontinuities,
        "Interaction checks encountered browser or document errors");
      checks.ok = true;
    } catch (err) {
      checks.error = String(err.stack || err);
    }
    for (const [key, rows] of Object.entries(samples)) {
      checks.timings[key] = summarize(rows.map(row => row.elapsed_ms));
      if (!key.startsWith("chinese_")) {
        checks.timings[key].segments = Object.fromEntries(["dispatch_ms", "reply_ms", "panel_ms", "frame_ms"]
          .map(segment => [segment, summarize(rows.map(row => row[segment]))]));
      }
    }
    return checks;
  }

  async function startWasmAcceptance() {
    const app = global.CanvasApp;
    if (!app || typeof app.startWasmPreview !== "function") {
      throw new Error("WASM preview start surface is unavailable");
    }
    postAutomationProgress("wasm_start_requested");
    await app.startWasmPreview();
    await waitFor(() => hasCurrentPreviewFrame(app.getPerformanceSnapshot()), "initial WASM frame", 30000);
    postAutomationProgress("wasm_ready");
  }

  function keyboard(target, key, options) {
    target.dispatchEvent(new KeyboardEvent("keydown", Object.assign({
      key: key, bubbles: true, cancelable: true,
    }, options || {})));
  }

  function inputValue(input, value) {
    if (!input) throw new Error("Expected editor input is missing");
    input.focus();
    input.value = value;
    input.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: value }));
  }

  function requireWorkflow(condition, message) {
    if (!condition) throw new Error(message);
  }

  function visibleFeedback() {
    const element = document.getElementById("preview-operation-status");
    if (!element || element.hidden) return false;
    const style = global.getComputedStyle(element);
    const rect = element.getBoundingClientRect();
    return style.display !== "none" && style.visibility !== "hidden" && Number(style.opacity) > 0
      && rect.width > 0 && rect.height > 0 && rect.right > 0 && rect.bottom > 0
      && rect.left < global.innerWidth && rect.top < global.innerHeight;
  }

  async function verifyPreviewKernels() {
    const canvas = document.getElementById("lvgl-canvas");
    const app = global.CanvasApp;
    const runs = [];
    const inputs = [];
    const originalIntent = bridge.intent;
    bridge.intent = function (intent) {
      if (intent?.source === "wasm") inputs.push(intent);
      return originalIntent.apply(this, arguments);
    };
    const sample = () => Array.from(canvas.getContext("2d").getImageData(32, 32, 1, 1).data);
    const green = () => sample()[1] > 140 && sample()[0] < 90;
    const blue = () => sample()[2] > 140 && sample()[1] < 140;
    const current = release => {
      const state = app.getPerformanceSnapshot();
      return hasCurrentPreviewFrame(state) && state.painted_lvgl_release === release && !canvas.hidden;
    };
    function gesture(phase, x, y) {
      const rect = canvas.getBoundingClientRect();
      pointer(phase === "pointerdown" ? canvas : global, phase,
        rect.left + x * rect.width / canvas.width, rect.top + y * rect.height / canvas.height);
    }
    try {
      // Use the same identifiers and page names on every load to expose stale state.
      for (const release of ["8.4.0", "9.5.0", "8.4.0"]) {
        const spec = {
          framework: "lvgl", lvgl_release: release, lvgl_version: release[0], project: "preview_switch_" + runs.length,
          screen: {width: 480, height: 320}, initial_page: "main", pages: [
            {name: "main", widgets: [
              {id: "save", type: "button", x: 20, y: 20, width: 140, height: 48, text: "保存参数",
                style: {bg_color: "#2468AE"}, styles: [{state: "pressed", props: {bg_color: "#19CC5A"}}],
                events: {clicked: {action: "navigate", page: "next"}}},
              {id: "level", type: "slider", x: 20, y: 120, width: 200, height: 20, value: 25},
            ]},
            {name: "next", widgets: []},
          ],
        };
        await command("open_text", {text: JSON.stringify(spec), discard: true});
        await waitFor(() => bridge.snapshot?.project === spec.project && bridge.options.lvgl_release === release
          && sceneNode("save") && currentPage() === "main", "switch project to " + release);
        if (runs.length) gesture("pointerup", 180, 130);
        if (bridge.options.run_mode) await command("set_run_mode", {run: false});
        await selectWidgets(["save"]);
        await startWasmAcceptance();
        await waitFor(() => current(release) && blue(), release + " default pixels");
        const revision = bridge.revision;
        const resting = sample();
        await command("set_preview_state", {state: "pressed"});
        await waitFor(() => current(release) && green(), release + " temporary pressed style");
        const pressed = sample();
        await command("set_preview_state", {state: "default"});
        await waitFor(() => current(release) && blue(), release + " restored default pixels");
        requireWorkflow(bridge.revision === revision && !bridge.uiProjection.dirty, "State preview modified the design");
        await command("set_run_mode", {run: true});
        await waitFor(() => bridge.options.run_mode && app.useWasmInput() && current(release), release + " run frame");
        requireWorkflow(app.inspectPreview(0, 0, "level")?.value === 25, "Slider state leaked across SDKs");
        const start = inputs.length;
        gesture("pointerdown", 32, 32);
        await waitFor(green, release + " pressed pixels");
        gesture("pointerup", 32, 32);
        await waitFor(() => currentPage() === "next" && current(release), release + " single click navigation");
        const emitted = inputs.slice(start);
        const clicks = emitted.flatMap(i => i.events).filter(e => e.event === "clicked").length;
        requireWorkflow(clicks === 1 && emitted.every(i => i.lvgl_release === release), "Stale or duplicate LVGL input");
        runs.push({release, resting, pressed, clicks});
        if (runs.length < 3) {
          await command("set_page", {page: "main"});
          await waitFor(() => currentPage() === "main" && current(release), "slider page");
          gesture("pointerdown", 70, 130);
          gesture("pointermove", 180, 130);
          // Numeric input is batched until release. Inspect LVGL itself while the pointer is held.
          await waitFor(() => app.inspectPreview(0, 0, "level")?.value > 60,
            release + " held slider before switching SDK");
          runs.at(-1).dragged_value = app.inspectPreview(0, 0, "level").value;
        }
      }
      await command("set_run_mode", {run: false});
      return {ok: true, runs};
    } finally {
      bridge.intent = originalIntent;
    }
  }

  async function verifySimulatorData() {
    const byId = (id) => document.getElementById(id);
    const next = () => byId("binding-wizard-next").click();
    for (const release of ["8.4.0", "9.5.0"]) {
      const table = release === "8.4.0";
      const project = {
        project: "playback_" + release[0], framework: "lvgl", lvgl_version: release[0], lvgl_release: release,
        screen: {width: 320, height: 240}, initial_page: "main",
        pages: [{name: "main", widgets: [{id: "sample", type: table ? "table" : "slider", width: 220, height: 100}]}],
      };
      await command("open_text", {text: JSON.stringify(project), discard: true});
      await waitFor(() => bridge.snapshot?.project === project.project, "mock data fixture " + release);
      await selectWidgets(["sample"]);
      const entry = byId(table ? "btn-simulator-data" : "btn-binding-wizard");
      const open = async () => {
        const group = entry.closest("details");
        if (group) group.open = true;
        requireWorkflow(!entry.hidden && !entry.disabled, "Cannot connect simulator data on " + release);
        entry.click();
        await waitFor(() => !byId("binding-wizard").hidden, "simulator binding wizard");
        next();
      };
      await open();
      if (!table) byId("binding-source-mock").click();
      const preset = byId("binding-mock-preset");
      requireWorkflow(preset.getClientRects().length, "Missing simulator choices");
      if (table) {
        inputValue(byId("binding-mock-values"), "温度|23");
        requireWorkflow(byId("binding-wizard-next").disabled, "Single frame was accepted");
        inputValue(byId("binding-mock-values"), "温度|23\n\n温度|35\n电量|75%");
      } else {
        preset.value = "battery";
        preset.dispatchEvent(new Event("change", {bubbles: true}));
      }
      inputValue(byId("binding-mock-interval"), "1.25");
      next();
      const first = byId("binding-playback-value").textContent;
      byId("binding-playback-next").click();
      requireWorkflow(first && byId("binding-playback-value").textContent !== first, "Mock frame did not advance");
      next();
      await waitFor(() => !byId("binding-wizard-apply").disabled, "simulator preflight " + release);
      byId("binding-wizard-apply").click();
      const saved = () => bridge.snapshot.pages[0].widgets[0].simulator_data?.[table ? "display" : "value"];
      await waitFor(() => byId("binding-wizard").hidden && saved()?.interval_ms === 1250, "saved simulator settings");
      requireWorkflow(saved().preset === (table ? "custom" : "battery") && !bridge.snapshot.data_contract,
        "Simulation changed the device contract");
      await open();
      requireWorkflow(!byId("binding-mock-remove").hidden && byId("binding-mock-interval").value === "1.25",
        "Saved simulator values not restored");
      byId("binding-mock-remove").click();
      next();
      next();
      await waitFor(() => !byId("binding-wizard-apply").disabled, "remove simulator data");
      byId("binding-wizard-apply").click();
      await waitFor(() => byId("binding-wizard").hidden && !saved(), "removed simulator data");
    }
    return {ok: true};
  }

  async function verifyFeatureDiscovery() {
    const byId = (id) => document.getElementById(id);
    const palette = byId("command-palette");
    const launcher = byId("btn-command-palette");
    const search = palette.querySelector("input");
    async function searchFor(query) {
      if (palette.hidden) launcher.click();
      await waitFor(() => !palette.hidden && document.activeElement === search, "visible feature search");
      inputValue(search, query);
    }
    async function resultFor(query, id) {
      await searchFor(query);
      const row = palette.querySelector('[data-command-id="' + id + '"]');
      requireWorkflow(row, "Missing search result: " + query + " / " + id);
      return row;
    }
    async function choose(query, id) {
      const row = await resultFor(query, id);
      requireWorkflow(!row.disabled, "Feature is unexpectedly disabled: " + row.textContent);
      row.click();
      await waitFor(() => palette.hidden && !chrome.commands.get(id).busy, "feature destination: " + id);
    }
    const rect = launcher.getBoundingClientRect();
    requireWorkflow(rect.width > 0 && launcher.contains(document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2)),
      "Feature search is not clickable on the main toolbar");

    const legacy = { project: "feature_discovery", framework: "lvgl", lvgl_version: "8",
      screen: { width: 320, height: 240 }, initial_page: "main",
      pages: [{ name: "main", widgets: [] }, { name: "settings", widgets: [] }] };
    await command("open_text", { text: JSON.stringify(legacy), discard: true });
    await waitFor(() => bridge.snapshot?.project === legacy.project && bridge.uiProjection.lvgl_release === "8.4.0", "legacy V8 draft");
    await selectWidgets([]);
    const beforeSearch = bridge.revision;
    for (const [query, id, reason] of [["自动排列", "layout", "父容器"], ["scale", "add-scale", "添加仪表"], ["显示传感器数值", "bind-data", "9.5.0"]]) {
      await searchFor(query);
      requireWorkflow(!palette.querySelector(`[data-command-id="${id}"]`) && palette.querySelector(".command-guidance").textContent.includes(reason),
        "Unavailable feature should be guidance, not an action: " + id);
    }
    keyboard(search, "Escape");
    byId("btn-add-widget").click();
    await waitFor(() => !byId("add-widget-popover").hidden, "V8 widget picker");
    inputValue(byId("widget-type-search"), "scale");
    requireWorkflow(!byId("type-bar").querySelector('[data-type="scale"]:not([hidden])'), "V8 picker offered Scale");
    byId("btn-close-add").click();
    requireWorkflow(bridge.snapshot.lvgl_version === "8" && bridge.revision === beforeSearch, "Search modified the loaded V8 draft");

    await choose("添加容器", "add-container");
    await waitFor(() => bridge.uiProjection.selected_widget?.type === "container", "new layout container");
    const containerId = bridge.uiProjection.selected_widget.id;
    const widget = (id) => bridge.snapshot.pages[0].widgets.find((item) => item.id === id);
    const props = byId("props");
    const group = (name) => props.querySelector(`[data-group="${name}"]`);
    const absentField = (name) => props.elements[name].disabled && props.elements[name].closest(".color-field, label").hidden &&
      !props.elements[name].getClientRects().length;
    requireWorkflow(group("identity").hidden && group("data").hidden && byId("btn-binding-wizard").hidden, "Empty container groups are visible on V8");
    await choose("Flex 自动排列", "layout");
    const layoutType = byId("props").elements.layout_type;
    requireWorkflow(document.activeElement === layoutType && layoutType.closest("details").open, "Layout field was not revealed");
    layoutType.value = "flex";
    layoutType.dispatchEvent(new Event("change", { bubbles: true }));
    byId("btn-apply-layout").click();
    await waitFor(() => widget(containerId)?.layout?.type === "flex", "applied Flex layout");

    await choose("按钮按下变色", "add-button");
    await waitFor(() => bridge.uiProjection.selected_widget?.type === "button", "new child button");
    const buttonId = bridge.uiProjection.selected_widget.id;
    requireWorkflow(widget(buttonId).parent === containerId, "Added button did not go into the selected container");
    requireWorkflow(absentField("asset") && absentField("checked") && absentField("x") && absentField("y") &&
      !props.elements.width.disabled && !props.elements.text.disabled, "Button or Flex child properties are incorrect");
    await choose("按钮按下变色", "pressed-style");
    const color = byId("props").elements.pressed_bg_color;
    requireWorkflow(document.activeElement === color && color.closest("details").open, "Pressed-state field was not revealed");
    const colorDialog = byId("color-palette");
    const swatch = (name) => props.querySelector(`[data-field="${name}"] .color-swatch`);
    async function openSwatch(name) {
      swatch(name).click();
      // Reopening immediately after Apply waits for the previous property acknowledgement.
      await waitFor(() => colorDialog.open && colorDialog.dataset.field === name, name + " color palette");
    }
    await openSwatch("pressed_bg_color");
    requireWorkflow(colorDialog.open && byId("color-default").hidden && byId("color-apply").disabled,
      "Opening a theme default must not supply an override");
    inputValue(byId("color-custom"), "#zz");
    requireWorkflow(byId("color-apply").disabled && byId("color-custom").getAttribute("aria-invalid") === "true",
      "Incomplete custom color can be applied");
    inputValue(byId("color-custom"), "#19cc5a");
    byId("color-apply").click();
    await waitFor(() => widget(buttonId)?.styles?.some((rule) => rule.state === "pressed" && rule.props.bg_color === "#19CC5A"), "persisted pressed style");
    await choose("跳转页面", "events");
    const form = byId("props").elements;
    requireWorkflow(document.activeElement === form.event_trigger, "Event editor did not receive focus");
    form.event_trigger.value = "clicked";
    form.event_trigger.dispatchEvent(new Event("change", { bubbles: true }));
    form.event_action.value = "navigate";
    form.event_action.dispatchEvent(new Event("change", { bubbles: true }));
    requireWorkflow(form.event_page.getClientRects().length > 0 && absentField("event_target") && absentField("event_callback"),
      "Navigate did not reveal just its destination");
    form.event_page.value = "settings";
    form.event_page.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => widget(buttonId)?.events?.clicked?.page === "settings", "configured navigation");

    await choose("设备 SDK", "display-target");
    requireWorkflow(byId("display-library").open && document.activeElement === byId("target-lvgl"), "SDK settings not reached");
    byId("target-lvgl").value = "9.5.0";
    byId("target-save").click();
    await waitFor(() => !byId("display-library").open && bridge.uiProjection.lvgl_release === "9.5.0", "V9 device target");
    requireWorkflow(!(await resultFor("scale", "add-scale")).disabled, "Scale remained unavailable on LVGL 9");
    keyboard(search, "Escape");
    await startWasmAcceptance();
    byId("btn-run").click();
    await waitFor(() => bridge.options.run_mode && global.CanvasApp.useWasmInput()
      && hasCurrentPreviewFrame(global.CanvasApp.getPerformanceSnapshot()), "interactive LVGL frame");
    requireWorkflow(!props.getClientRects().length && !byId("btn-add-widget").getClientRects().length &&
      byId("inspector-edit").getClientRects().length > 0, "Preview exposed design controls");
    const button = sceneNode(buttonId);
    const canvas = byId("lvgl-canvas");
    const bounds = canvas.getBoundingClientRect();
    const x = button.x + 12;
    const y = button.y + 12;
    const clientX = bounds.left + x * bounds.width / canvas.width;
    const clientY = bounds.top + y * bounds.height / canvas.height;
    const sample = () => Array.from(canvas.getContext("2d").getImageData(x, y, 1, 1).data);
    const resting = sample();
    pointer(canvas, "pointerdown", clientX, clientY);
    await waitFor(() => {
      const [r, g, b] = sample();
      return g > r + 50 && g > b + 30 && g > resting[1] + 10;
    }, "custom pressed background in the LVGL framebuffer");
    const pressed = sample();
    pointer(global, "pointerup", clientX, clientY);
    await waitFor(() => currentPage() === "settings", "click navigated to settings");
    byId("btn-design").click();
    await waitFor(() => !bridge.options.run_mode && !chrome.commands.get("design").busy, "edit after navigation");
    await setSelectedPage("main", buttonId);
    byId("btn-add-widget").click();
    await waitFor(() => !byId("add-widget-popover").hidden, "add-widget search");
    inputValue(byId("widget-type-search"), "电量");
    const bar = byId("type-bar").querySelector('button[data-type="bar"]:not([hidden])');
    requireWorkflow(bar && bar.getBoundingClientRect().width > 0, "Widget use search did not find a progress bar");
    bar.click();
    await waitFor(() => bridge.uiProjection.selected_widget?.type === "bar", "progress bar for the sensor");
    byId("btn-close-add").click();
    const barId = "value";  // A reserved generated C identifier; the DSL name stays unchanged.
    await command("apply_properties", { target_page: "main", target_ids: [bridge.uiProjection.selected_widget.id], patch: { id: barId } });
    await waitFor(() => bridge.uiProjection.selected_widget?.id === barId, "renamed sensor bar");
    requireWorkflow(absentField("text") && absentField("font_size") && absentField("pressed_bg_color") && !form.value.disabled, "Range field filtering failed");
    await choose("显示传感器数值", "bind-data");
    requireWorkflow(!byId("binding-wizard").hidden && byId("binding-target-summary").textContent.includes(barId), "Wrong data binding target");
    byId("binding-wizard-next").click();
    byId("binding-new-id").closest("details").open = true;
    inputValue(byId("binding-new-id"), "device.temperature");
    inputValue(byId("binding-new-default"), "23");
    byId("binding-wizard-next").click();
    byId("binding-wizard-next").click();
    await waitFor(() => !byId("binding-wizard-apply").disabled, "valid sensor binding preflight");
    byId("binding-wizard-apply").click();
    await waitFor(() => byId("binding-wizard").hidden && widget(barId)?.binding?.value?.point === "device.temperature", "persisted sensor binding");
    await choose("用 C 更新控件", "external-api");
    const external = byId("external-control-properties");
    requireWorkflow(external.contains(document.activeElement), "External-control search did not focus a property");
    const property = (name) => external.querySelector('[data-external-control-property="' + name + '"]');
    requireWorkflow(!property("value"), "Bound property was offered as an independent setter");
    property("visible").click();
    await waitFor(() => widget(barId)?.external_control?.properties?.includes("visible"), "enabled firmware setter");
    const api = "ui_page_main_value_widget_set_visible";
    await waitFor(() => byId("external-control-api-preview").textContent.includes(api + "("), "generated setter in the Inspector");
    const code = await command("request_code", {});
    requireWorkflow(Object.entries(code.files).some(([name, contents]) => name.endsWith(".h") && contents.includes(api + "(")), "Advertised setter missing from generated headers");
    await selectWidgets([barId, buttonId]);
    requireWorkflow(absentField("value") && absentField("text") && group("event").hidden && group("external-control").hidden &&
      byId("component-summary-name").hidden && !form.height.disabled, "Mixed selection exposed non-common properties");
    props.requestSubmit();
    const flushed = await chrome.flushPendingEdits();
    requireWorkflow(flushed.ok && widget(barId).external_control.properties.includes("visible") &&
      widget(buttonId).events.clicked.page === "settings" && !widget(buttonId).external_control,
      "Submitting shared properties changed hidden settings");
    await selectWidgets([buttonId]);
    group("appearance").open = true;
    await openSwatch("text_color");
    byId("color-presets").querySelector('[data-color="#FFFFFF"]').click();
    inputValue(byId("color-hue"), "240");
    keyboard(byId("color-tone"), "End");
    keyboard(byId("color-tone"), "ArrowDown", { shiftKey: true });
    requireWorkflow(byId("color-custom").value === "#0000E6", "Hue, saturation and brightness did not yield the expected RGB value");
    byId("color-apply").click();
    await waitFor(() => widget(buttonId).style?.text_color === "#0000E6", "applied spectrum text color");
    await openSwatch("pressed_bg_color");
    byId("color-default").click();
    byId("color-apply").click();
    await waitFor(() => !widget(buttonId).styles?.some((rule) => rule.state === "pressed" && rule.props?.bg_color),
      "restored button press feedback");
    inputValue(form.border_color, "#123abc");
    requireWorkflow(swatch("border_color").style.getPropertyValue("--swatch") === "#123ABC", "Typed hex did not update the swatch");
    form.border_color.blur();
    await waitFor(() => widget(buttonId).style?.border_color === "#123abc", "manual border color");
    await selectWidgets([barId, buttonId]);
    requireWorkflow(swatch("border_color").classList.contains("is-mixed") && !swatch("text_color").getClientRects().length,
      "Mixed colors and inapplicable colors should look different");
    const mixedRevision = bridge.revision;
    const chooseBlack = async () => {
      await openSwatch("border_color");
      requireWorkflow(colorDialog.open && byId("color-palette-context").textContent.includes("混合值") && byId("color-apply").disabled,
        "Mixed colors must start without a replacement value");
      byId("color-presets").querySelector('[data-color="#000000"]').click();
    };
    await chooseBlack();
    byId("color-cancel").click();
    requireWorkflow(bridge.revision === mixedRevision && !widget(barId).style?.border_color &&
      widget(buttonId).style.border_color === "#123abc", "Cancel changed the selection's colors");
    await chooseBlack();
    byId("color-apply").click();
    await waitFor(() => [barId, buttonId].every((id) => widget(id).style?.border_color === "#000000"), "applied mixed border color");
    requireWorkflow(bridge.revision === mixedRevision + 1, "One color selection should make one edit");
    await openSwatch("border_color");
    byId("color-default").click();
    byId("color-apply").click();
    await waitFor(() => [barId, buttonId].every((id) => !widget(id).style?.border_color), "removed color overrides");
    await openSwatch("border_color");
    await selectWidgets([barId]);
    requireWorkflow(!colorDialog.open, "Changing the selection left a stale color dialog open");
    return { ok: true, releases: ["8.4.0", "9.5.0"], container: containerId, pressed_button: buttonId,
      resting_rgba: resting, pressed_rgba: pressed, navigated_to: "settings", bound_bar: barId, generated_setter: api,
      contextual_inspector: true, color_palette: true };
  }

  async function verifyProjectColors() {
    const byId = (id) => document.getElementById(id);
    const list = byId("color-project-list");
    const section = byId("color-project-section");
    const more = byId("color-project-more");
    const shown = () => Array.from(list.children, (button) => button.dataset.color);
    const swatch = (color) => list.querySelector(`[data-color="${color}"]`);
    const open = () => chrome.commands.execute("color-palette");
    const first = { id: "paint", type: "label", text: "#BADBAD", width: 96, height: 24 };
    const fixture = { project: "project_colors", framework: "lvgl", lvgl_version: "8",
      screen: { width: 320, height: 240, bg_color: "#102030" }, initial_page: "main",
      pages: [
        { name: "main", style: { bg_color: "#204060" }, widgets: [first] },
        { name: "other", widgets: [{ id: "range", type: "slider", width: 96, height: 24,
          style: { bg_color: "#204060", border_color: "#984223", knob_color: "#ABCDEF", indicator_color: "#283849" },
          styles: [{ part: "knob", state: "focused", props: { bg_color: "#abcdef" } }] }] },
      ], components: [{ name: "card", width: 96, height: 24, widgets: [{ id: "action", type: "button", width: 96, height: 24,
        style: { bg_color: "#543210", border_color: "#346789", text_color: "#56789A" },
        styles: [{ state: "pressed", props: { bg_color: "#92ab86" } }] }] }] };
    async function load(project) {
      await command("open_text", { text: JSON.stringify(project), discard: true });
      await selectWidgets(["paint"]);
    }
    await load(fixture);
    const initial = bridge.revision;
    const pressed = "#92AB86";
    await open();
    requireWorkflow(!section.hidden && shown().length === 8 && !more.hidden, "Project palette should start with one row");
    more.click();
    const expected = ["#102030", "#204060", "#984223", "#ABCDEF", "#283849", "#543210", "#346789", "#56789A", pressed];
    requireWorkflow(shown().length === expected.length && expected.every(swatch), "Project palette omitted styles or included unrelated strings");
    swatch(pressed).click();
    for (const chip of document.querySelectorAll("#color-palette button[data-color]")) {
      const channels = chip.dataset.color.slice(1).match(/../g).map((part) => parseInt(part, 16));
      requireWorkflow(getComputedStyle(chip).backgroundColor === `rgb(${channels.join(", ")})`,
        "Workbench styling changed the displayed swatch " + chip.dataset.color);
    }
    requireWorkflow(getComputedStyle(byId("color-sample")).backgroundColor === getComputedStyle(swatch(pressed)).backgroundColor,
      "The selected project swatch and the color sample differ");
    byId("color-cancel").click();
    await open();
    requireWorkflow(!swatch(pressed) && bridge.revision === initial && !bridge.uiProjection.dirty, "Cancel changed the old V8 draft or its recent colors");
    more.click();
    swatch(pressed).click();
    byId("color-apply").click();
    await chrome.flushPendingEdits();
    await waitFor(() => bridge.snapshot.pages[0].widgets[0].style?.bg_color === pressed, "component state color reused on page");
    await open();
    requireWorkflow(shown()[0] === pressed && bridge.revision === initial + 1, "Applied project color was not promoted in one edit");
    byId("color-cancel").click();

    const border = byId("props").elements.border_color;
    inputValue(border, "#31415a");
    await open();
    requireWorkflow(bridge.snapshot.pages[0].widgets[0].style?.border_color === "#31415a" &&
      shown()[0] === "#31415A" && shown()[1] === pressed, "Opening immediately after typing did not use the confirmed color");
    byId("color-cancel").click();
    await command("undo", {});
    await selectWidgets(["paint"]);
    await open();
    more.click();
    requireWorkflow(!swatch("#31415A") && shown()[0] === pressed, "Undo left an unused recent color in the project palette");
    byId("color-cancel").click();

    const other = { ...fixture, components: [], pages: [{ name: "main", widgets: [{ ...first, style: { text_color: pressed } }] }] };
    await load(other);
    await open();
    requireWorkflow(shown().join() === ["#102030", pressed].join() && more.hidden, "A same-named project inherited swatches or recent order");
    byId("color-cancel").click();
    await load({ ...other, screen: { width: 320, height: 240 }, pages: [{ name: "main", widgets: [first] }] });
    await open();
    requireWorkflow(section.hidden && !list.children.length && !byId("color-presets").hidden, "An empty project should only offer built-in colors");
    byId("color-cancel").click();
    return { ok: true, unique: expected.length, component_state_color: pressed };
  }

  async function verifyDesignReview() {
    const $ = id => document.getElementById(id);
    const start = { id: "start", type: "button", text: "Start", x: 8, y: 12, width: 90, height: 32,
      events: {clicked: {action: "navigate", page: "other"}}, external_control: {properties: ["text"]} };
    const original = {project: "design_review", framework: "lvgl", lvgl_version: "9", screen: {width: 320, height: 240},
      initial_page: "main", pages: [{name: "main", widgets: [start, ...["left", "right"].map((id, i) => (
        { id, type: "component", component: "card", x: 110 + i * 95, width: 90, height: 32 }))]}, {name: "other", widgets: []}],
      components: [{name: "card", width: 90, height: 32, widgets: [{id: "face", type: "button", width: 90, height: 32,
        style: {bg_color: "#124433", radius: 3}, styles: [{state: "pressed", props: {bg_color: "#448866"}}]}]}]};
    function attach(id, file) {
      const transfer = new DataTransfer();
      transfer.items.add(file);
      $(id).files = transfer.files;
      $(id).dispatchEvent(new Event("change", {bubbles: true}));
    }
    const png = canvas => new Promise(resolve => canvas.toBlob(blob => resolve(new File([blob], "设计稿.png", {type: "image/png"}))));
    const open = async () => {
      $("design-review-open").click();
      await waitFor(() => $("design-review").open, "design review dialog");
    };
    const button = () => bridge.snapshot.pages[0].widgets[0];
    await command("open_text", {text: JSON.stringify(original), discard: true});
    await waitFor(() => bridge.snapshot?.project === original.project, "review document");
    await selectWidgets(["start"]);
    await startWasmAcceptance();
    const initial = bridge.revision;
    const image = await png($("lvgl-canvas"));
    await open();
    attach("reference-file", image);
    await waitFor(() => !$("design-reference-layer").hidden, "reference overlay");
    requireWorkflow(getComputedStyle($("design-reference-layer")).pointerEvents === "none", "Reference intercepted editing");
    $("reference-pixels").open = true;
    await waitFor(() => $("reference-map").width === 320, "reference pixels");
    $("reference-frame").click();
    requireWorkflow($("reference-diff").textContent.includes("：0 / 76800"), "WASM reference comparison: " + $("reference-diff").textContent);
    const capture = document.createElement("canvas");
    capture.width = 320; capture.height = 240;
    const ctx = capture.getContext("2d");
    ctx.drawImage($("lvgl-canvas"), 0, 0);
    const pixel = ctx.getImageData(20, 20, 1, 1);
    pixel.data[0] ^= 255;
    ctx.putImageData(pixel, 20, 20);
    attach("reference-capture", await png(capture));
    await waitFor(() => $("reference-diff").textContent.includes("：1 / 76800") && $("reference-diff").textContent.includes("(20, 20)–(20, 20)"), "single-pixel native screenshot difference");
    $("review-files").open = true;
    $("review-baseline").click();
    $("review-close").click();
    requireWorkflow(bridge.revision === initial && !bridge.uiProjection.dirty, "Importing the reference or baseline edited the document");
    await command("set_page", {page: "other"});
    await waitFor(() => $("design-reference-layer").hidden, "per-page reference isolation");
    await setSelectedPage("main", "start");
    requireWorkflow(!$("design-reference-layer").hidden, "Returning to the page lost the reference");
    await command("set_run_mode", {run: true});
    await waitFor(() => $("design-reference-layer").hidden, "reference hidden during interaction");
    await command("set_run_mode", {run: false});
    await selectWidgets(["start"]);
    await command("apply_properties", {patch: {y: 20}});
    await waitFor(() => button().y === 20, "local position edit");
    const local = bridge.revision;
    const updated = JSON.parse(JSON.stringify(original));
    Object.assign(updated.pages[0].widgets[0], {y: 24, width: 140, events: {}});
    updated.components[0].widgets[0].style.radius = 8;
    await open();
    attach("review-updated", new File([JSON.stringify(updated)], "新版.json", {type: "application/json"}));
    $("review-compare").click();
    await waitFor(() => $("review-rows").children.length === 3, "visual three-way review");
    requireWorkflow(bridge.revision === local && !$("review-rows").querySelector('[data-conflict="true"] input').checked &&
      $("review-rows").textContent.includes("2 个实例"), "Conflicts or shared component impact were not shown");
    $("review-none").click();
    requireWorkflow($("review-apply").disabled, "An empty review was applicable");
    $("review-safe").click();
    $("review-apply").click();
    await waitFor(() => !$("design-review").open && button().width === 140, "review confirmation");
    requireWorkflow(bridge.revision === local + 1 && button().y === 20 && button().events.clicked.page === "other" &&
      button().external_control.properties[0] === "text" && bridge.snapshot.components[0].widgets[0].style.radius === 8,
      "Selective merge lost the local edit, callback, setter or component");
    await command("undo");
    await waitFor(() => button().width === 90 && bridge.snapshot.components[0].widgets[0].style.radius === 3, "single undo for design review");
    await open();
    $("review-appearance").open = true;
    $("review-copy").click();
    await waitFor(() => $("review-rows").children.length === 3, "reuse component appearance");
    $("review-cancel").click();
    requireWorkflow(!button().style && $("review-results").hidden, "Cancelling copied a style");
    $("review-copy").click();
    await waitFor(() => !$("review-apply").disabled, "appearance confirmation");
    $("review-apply").click();
    await waitFor(() => button().styles?.[0]?.props.bg_color === "#448866", "copied pressed style");
    requireWorkflow(button().y === 20 && button().text === "Start", "Style reuse changed layout or text");
    await command("open_text", {text: JSON.stringify({...original, lvgl_version: "8"}), discard: true});
    await waitFor(() => bridge.uiProjection.lvgl_release === "8.4.0" && $("design-reference-layer").hidden, "V8 design document");
    await startWasmAcceptance();
    await open();
    requireWorkflow(!$("reference-frame").hidden && !$("review-baseline-label").textContent &&
      !$("review-updated").files.length, "New document inherited a draft or V8 has no WASM comparison");
    $("reference-section").open = true;
    attach("reference-file", await png($("lvgl-canvas")));
    await waitFor(() => !$("design-reference-layer").hidden, "V8 reference overlay");
    $("reference-pixels").open = true;
    $("reference-frame").click();
    requireWorkflow($("reference-diff").textContent.includes("：0 / 76800"), "V8 frame comparison failed");
    ctx.drawImage($("lvgl-canvas"), 0, 0);
    const pixel8 = ctx.getImageData(20, 20, 1, 1);
    pixel8.data[0] ^= 255;
    ctx.putImageData(pixel8, 20, 20);
    attach("reference-capture", await png(capture));
    await waitFor(() => $("reference-diff").textContent.includes("：1 / 76800"), "V8 comparison uses supplied PNG");
    $("review-close").click();
    return {ok: true, native_png_changed_pixels: 1, shared_instances: 2};
  }

  async function verifyWorkbenchColors() {
    const main = { name: "main", widgets: [
      { id: "picture", type: "image", asset: "missing-palette-fixture.png", width: 32, height: 32 },
    ] };
    const project = { project: "issue_colors", framework: "lvgl", lvgl_version: "8", screen: { width: 320, height: 240 },
      initial_page: "main", pages: [main, { name: "unused", widgets: [] }] };
    await command("open_text", { text: JSON.stringify(project), discard: true });
    await selectWidgets(["picture"]);

    const ratios = {};
    // Read the result of the CSS cascade. Translucent ink or surfaces would need compositing first.
    function luminance(rgb) {
      const match = /^rgb\((\d+), (\d+), (\d+)\)$/.exec(rgb);
      requireWorkflow(match, "Expected an opaque sRGB color, got " + rgb);
      const linear = match.slice(1).map((channel) => {
        const value = Number(channel) / 255;
        return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
    }
    function checkContrast(name, ink, background, minimum = 4.5) {
      const [dark, light] = [luminance(ink), luminance(background)].sort((a, b) => a - b);
      const ratio = (light + 0.05) / (dark + 0.05);
      requireWorkflow(ratio >= minimum, `${name} contrast ${ratio.toFixed(2)} is below ${minimum}:1`);
      ratios[name] = Number(ratio.toFixed(2));
    }
    const style = (selector, pseudo) => getComputedStyle(document.querySelector(selector), pseudo);
    const theme = document.getElementById("workspace-theme");
    const revision = bridge.revision;
    const originalTheme = theme.value;
    async function chooseTheme(value) {
      theme.value = value;
      theme.dispatchEvent(new Event("change", { bubbles: true }));
      await waitFor(() => bridge.uiProjection.workspace_layout?.theme === value && style("#left").colorScheme === value, "workspace theme " + value);
      requireWorkflow(bridge.revision === revision && style("#screen").colorScheme === "dark", "Workspace theme changed the device or document");
    }
    await chooseTheme(originalTheme === "light" ? "dark" : "light");
    await chooseTheme(originalTheme);
    requireWorkflow(style("#left").colorScheme === originalTheme && style("#screen").colorScheme === "dark",
      "The editor color scheme leaked into the device preview");
    await startWasmAcceptance();
    requireWorkflow(global.CanvasApp.getPerformanceSnapshot().painted_lvgl_release === "8.4.0"
      && document.getElementById("screen").dataset.previewFallback === "overlay"
      && style("#stage-slot").boxShadow !== "none" && style("#screen").boxShadow === "none",
      "The 8.4 WASM artboard lost its frame or the transparent screen cast a second shadow");
    const generate = style('#toolbar [data-cmd="generate"]');
    checkContrast("primary", generate.color, generate.backgroundColor);
    const mode = style("#toolbar .mode-switch button.on");
    checkContrast("active_mode", mode.color, mode.backgroundColor);
    checkContrast("selected_detail", style(".widget-tree-row.active .tree-detail").color, style(".widget-tree-row.active").backgroundColor);
    for (const search of document.querySelectorAll("#left .nav-search")) {
      // The left rail shows one tab at a time; only its fields have a layout to check.
      if (!search.querySelector("input").getClientRects().length) continue;
      const input = search.querySelector("input").getBoundingClientRect();
      const icon = search.querySelector("svg").getBoundingClientRect();
      requireWorkflow(icon.width > 0 && icon.left >= input.left && icon.right <= input.right &&
        Math.abs((icon.top + icon.bottom - input.top - input.bottom) / 2) <= 1,
        "Navigation search icon is outside the field or not centered: " + search.querySelector("input").id);
    }
    checkContrast("placeholder", style("#page-search", "::placeholder").color, style("#page-search").backgroundColor);
    checkContrast("field_edge", style("#page-search").borderTopColor, style("#left").backgroundColor, 3);
    const pageSearch = document.getElementById("page-search");
    const layers = document.getElementById("left-tab-layers");
    if (layers.getAttribute("aria-selected") !== "true") layers.click();
    if (document.getElementById("page-panel-content").hidden) document.getElementById("page-panel-toggle").click();
    await waitFor(() => pageSearch.getClientRects().length, "visible page search");
    pageSearch.focus();
    await waitFor(() => document.activeElement === pageSearch && pageSearch.matches(":focus-visible"),
      "page search keyboard focus");
    const focused = style("#page-search");
    requireWorkflow(focused.outlineStyle !== "none" && parseFloat(focused.outlineWidth) >= 2, "Search lost its focus ring");
    checkContrast("focus_ring", focused.outlineColor, style("#left").backgroundColor, 3);

    const badges = ["issue-count-total", "drawer-issue-count"].map((id) => document.getElementById(id));
    async function issueTone(severity, total) {
      await waitFor(() => badges.every((badge) => badge.dataset.severity === severity && badge.textContent === String(total)),
        `both issue counts showing ${total} (${severity})`);
      const [top, drawer] = badges.map((badge) => getComputedStyle(badge));
      requireWorkflow(top.color === drawer.color && top.backgroundColor === drawer.backgroundColor, "Issue colors disagree across panels");
      checkContrast("issues_" + severity, top.color, top.backgroundColor);
      return top.color;
    }
    const error = await issueTone("error", 2); // Missing image plus unreachable page.
    await command("delete", {});
    const warning = await issueTone("warning", 1);
    await command("delete_page", { page: "unused" });
    const quiet = await issueTone("info", 0);
    requireWorkflow(new Set([error, warning, quiet]).size === 3, "Issue severity colors remained stale after fixes");
    return { ok: true, contrast: ratios };
  }

  async function verifyWorkbenchChrome() {
    const byId = (id) => document.getElementById(id);
    const toolbar = byId("toolbar");
    const trigger = byId("btn-add-widget");
    const picker = byId("add-widget-popover");
    const summary = toolbar.querySelector(".toolbar-more summary");
    summary.click();
    // The interface language switch is hidden until an English catalog ships; the theme switch lives in the same menu.
    requireWorkflow(byId("workspace-theme").getClientRects().length && byId("workspace-theme").labels.length,
      "The workspace menu did not expose its theme control");
    keyboard(summary, "Escape");
    requireWorkflow(!summary.parentElement.open && document.activeElement === summary, "Esc lost focus from the workspace menu");

    trigger.click();
    await waitFor(() => !picker.hidden, "anchored widget picker");
    const anchor = trigger.getBoundingClientRect();
    const box = picker.getBoundingClientRect();
    requireWorkflow(getComputedStyle(picker.querySelector(".chips")).gridTemplateColumns.split(" ").length === 3,
      "Widget cards are not a three-column grid");
    requireWorkflow(box.top >= anchor.bottom && box.left >= 0 && box.right <= innerWidth && box.bottom <= innerHeight &&
      trigger.getAttribute("aria-expanded") === "true" && document.activeElement === byId("widget-type-search"),
      "The widget picker is clipped, covers its trigger or failed to focus search");
    keyboard(document.activeElement, "Escape");
    requireWorkflow(picker.hidden && trigger.getAttribute("aria-expanded") === "false" && document.activeElement === trigger,
      "Esc did not return to the Add widget action");
    const currentPage = document.querySelector('#page-list button[aria-current="page"]');
    const selectedRow = document.querySelector('#widget-tree [aria-selected="true"]');
    requireWorkflow(currentPage?.closest("li").dataset.page === bridge.uiProjection.current_page &&
      selectedRow?.dataset.widget === bridge.uiProjection.selected_ids[0], "Navigation does not identify the active page and widget");
    const screen = bridge.snapshot.screen;
    requireWorkflow(byId("status-target").textContent === `LVGL ${bridge.uiProjection.lvgl_release} · ${screen.width} × ${screen.height}` &&
      byId("status-bar").contains(byId("preview-mode")), "Footer does not identify the current project and preview backend");
    const caption = byId("artboard-name").parentElement.getBoundingClientRect();
    requireWorkflow(byId("artboard-name").textContent === bridge.uiProjection.current_page &&
      byId("artboard-size").textContent === `${screen.width} × ${screen.height}` &&
      caption.top >= byId("canvas-toolbar").getBoundingClientRect().bottom && caption.bottom <= byId("screen").getBoundingClientRect().top,
      "Artboard caption is stale or overlaps the toolbar or device pixels");
    return { ok: true };
  }

  async function verifyComponentInspector() {
    const byId = (id) => document.getElementById(id);
    const fixture = {project: "contextual_components", framework: "lvgl", lvgl_release: "8.4.0", lvgl_version: "8",
      screen: {width: 320, height: 240}, initial_page: "main",
      components: [
        {name: "plain", width: 80, height: 32, widgets: [{id: "light", type: "led", width: 20, height: 20}]},
        {name: "captioned", width: 80, height: 32, props: {caption: "Ready"}, widgets: [
          {id: "action", type: "button", text: "{{caption}}", width: 80, height: 32},
        ]},
      ], pages: [{name: "main", widgets: [
        {id: "first", type: "component", component: "plain", width: 80, height: 32},
        {id: "second", type: "component", component: "captioned", x: 90, width: 80, height: 32},
        {id: "picture", type: "image", asset: "placeholder.png", width: 40, height: 40},
      ]}]};
    await command("open_text", {text: JSON.stringify(fixture), discard: true});
    await waitFor(() => bridge.snapshot?.project === fixture.project, "component Inspector fixture");
    await selectWidgets(["first"]);
    requireWorkflow(byId("component-props").hidden && !byId("props").elements.prop__title, "Inspector invented a component property");
    await selectWidgets(["second"]);
    const caption = byId("props").elements.prop__caption;
    requireWorkflow(!byId("component-props").hidden && caption.placeholder === "Ready", "Declared component defaults not available");
    byId("component-props").open = true;
    inputValue(caption, "Start");
    caption.blur();
    await waitFor(() => bridge.snapshot.pages[0].widgets[1].props?.caption === "Start", "instance override committed");
    await selectWidgets(["picture"]);
    const align = byId("props").elements.image_align;
    requireWorkflow(!align.closest("label").hidden && align.querySelector('[value="stretch"]').disabled &&
      align.querySelector('[value="stretch"]').hidden, "V8 offered unsupported image stretching");
    byId("display-library-open").click();
    await waitFor(() => byId("display-library").open, "image variant settings");
    requireWorkflow(!byId("image-variants").hidden && byId("variant-remove").hidden, "Image variants did not reflect the asset");
    byId("display-library-close").click();
    await selectWidgets(["second"]);
    await command("enter_component", {id: "second"});
    await selectWidgets(["action"]);
    requireWorkflow(byId("screen").dataset.previewFallback === "dom" && byId("lvgl-canvas").hidden
      && getComputedStyle(byId("screen")).boxShadow !== "none",
      "The approximate component view lost its DOM paint layer for Windows text antialiasing");
    requireWorkflow(byId("props").querySelector('[data-group="event"]').hidden &&
      byId("btn-binding-wizard").hidden, "V8 component definition offered unavailable editing actions");
    byId("display-library-open").click();
    await waitFor(() => byId("display-library").open, "component library in definition scope");
    requireWorkflow(byId("image-variants").hidden && byId("shared-insert").hidden, "Library actions ignored scope or selection");
    byId("display-library-close").click();
    const back = byId("scope-breadcrumb");
    requireWorkflow(!back.disabled && back.getClientRects().length, "Component return action is inaccessible");
    requireWorkflow(byId("artboard-name").textContent === "captioned", "Artboard still identifies the page inside a component");
    back.click();
    await waitFor(() => !bridge.options.edit_scope && back.disabled, "returned from component to page");
    requireWorkflow(byId("artboard-name").textContent === "main", "Artboard still identifies the component after returning");
    return {ok: true, declared_override: "caption", sdk: "8.4.0"};
  }

  async function verifyComponentImpact() {
    const byId = id => document.getElementById(id);
    const card = (id, x, component = "card") => ({ id, x, type: "component", component, width: 80, height: 32 });
    const fixture = {project: "shared_impact", framework: "lvgl", lvgl_release: "9.5.0", lvgl_version: "9",
      screen: {width: 320, height: 240}, initial_page: "home", components: [
        {name: "card", width: 80, height: 32, widgets: [{id: "caption", type: "label", text: "Ready"}]},
        {name: "wrapper", width: 80, height: 32, widgets: [card("inner", 0)]},
      ], pages: [{name: "home", widgets: [card("a", 0), card("b", 110)]},
        {name: "settings", widgets: [card("outer", 0, "wrapper")]}]};
    await command("open_text", {text: JSON.stringify(fixture), discard: true});
    await waitFor(() => bridge.snapshot?.project === fixture.project && sceneNode("a"), "shared component fixture");
    await selectWidgets(["a"]);
    await command("nudge", {keysym: "Right"});
    requireWorkflow(byId("component-impact").hidden, "Instance movement displayed global impact");
    await command("enter_component", {id: "a"});
    const impact = byId("component-impact");
    await waitFor(() => !impact.hidden && impact.getClientRects().length, "definition impact");
    requireWorkflow(impact.textContent.includes("2 个页面") && impact.textContent.includes("3 个实例"),
      "Wrong shared definition counts");
    impact.click();
    const rows = () => [...byId("component-location-list").querySelectorAll("button")];
    await waitFor(() => rows().length === 3, "concrete instance locations");
    const target = rows().find(button => button.dataset.page === "settings");
    requireWorkflow(target?.textContent.includes("outer › inner"), "Missing nested path");
    target.click();
    await waitFor(() => currentPage() === "settings" && bridge.uiProjection.selected_ids?.[0] === "outer"
      && impact.hidden && !bridge.options.edit_scope, "nested instance location");
    return {ok: true, pages: 2, instances: 3, page: currentPage(), path: ["outer", "inner"]};
  }

  async function verifyGettingStarted(scenario, commands) {
    const byId = id => document.getElementById(id);
    await command("new_project", {discard: true});
    const start = commands.length;
    await chrome.commands.execute("welcome");
    byId("welcome-guide").click();
    const guide = byId("starter-guide");
    const next = byId("starter-next");
    await waitFor(() => bridge.snapshot?.project === "lvgl_control_gallery" && currentPage() === "basic"
      && bridge.uiProjection.selected_ids?.[0] === "save" && !guide.hidden && sceneNode("save"), "guided example");
    await frame();
    const stage = byId("stage");
    const bounds = stage.getBoundingClientRect();
    const scale = Number(stage.dataset.scale) || 1;
    const widget = sceneNode("save");
    const x = bounds.left + (widget.x + widget.w / 2) * scale;
    const y = bounds.top + (widget.y + widget.h / 2) * scale;
    pointer(stage, "pointerdown", x, y);
    pointer(global, "pointermove", x + 24 * scale, y);
    await frame();
    pointer(global, "pointerup", x + 24 * scale, y);
    const after = () => bridge.snapshot.pages[0].widgets.find(w => w.id === "save").x;
    await waitFor(() => after() !== widget.x && next.dataset.action === "save", "guided drag and save prompt");
    // The service test exercises the native file picker's returned destination.
    // The host workflow exports this actual dragged example to its own test directory.
    if (scenario.guide_folder) await command("generate", {folder: scenario.guide_folder});
    byId("starter-close").click();
    const actions = commands.slice(start).map(item => item.name);
    requireWorkflow(guide.hidden && !actions.some(name => ["start_simulator", "install_native_sdk"].includes(name)),
      "The guide required a native toolchain");
    return {ok: true, widget: "save", before_x: widget.x, after_x: after(), actions,
      gestures_to_save_prompt: 2, exported: !!scenario.guide_folder};
  }

  async function verifyStarterCanvas() {
    const byId = id => document.getElementById(id);
    await command("new_project", { discard: true });
    const create = chrome.commands.execute("new");
    await waitFor(() => byId("project-starter-dialog").open, "starter picker");
    requireWorkflow(byId("starter-options").children.length === 4, "Missing project starter");
    // The wizard selects a starter card first and creates the project on submit.
    byId("starter-options").querySelector('[data-starter="industrial"]').click();
    byId("project-starter-dialog").querySelector('button[value="create"]').click();
    await create;
    await waitFor(() => bridge.snapshot.project === "industrial", "industrial starter");
    const widgets = () => bridge.snapshot.pages[0].widgets;
    const before = JSON.stringify(widgets());
    byId("page-background").click();
    inputValue(byId("color-custom"), "#385273");
    requireWorkflow(!bridge.snapshot.pages[0].style?.bg_color, "Draft page color committed before Apply");
    byId("color-apply").click();
    await waitFor(() => bridge.snapshot.pages[0].style?.bg_color === "#385273", "page background commit");
    requireWorkflow(before === JSON.stringify(widgets()), "Page color changed widget styles");
    await selectWidgets(["trend"]);
    const samples = byId("props").elements.samples;
    inputValue(samples, "10, 80, 30");
    await chrome.flushPendingEdits();
    requireWorkflow(String(widgets().find(w => w.id === "trend").samples) === "10,80,30", "Inspector lost chart values");
    samples.blur();
    keyboard(document.body, "d", { ctrlKey: true });
    await waitFor(() => widgets().some(w => w.id === "trend_copy"), "duplicate shortcut");
    await chrome.commands.execute("fit");
    const stage = byId("stage");
    const scale = Number(stage.dataset.scale);
    stage.dispatchEvent(new WheelEvent("wheel", { bubbles: true, cancelable: true, deltaY: -100, ctrlKey: true }));
    await waitFor(() => byId("zoom-mode").value === "manual" && Number(stage.dataset.scale) > scale, "wheel zoom from fit");
    keyboard(document.body, "0", { ctrlKey: true });
    await waitFor(() => byId("zoom-mode").value === "fit", "fit shortcut");
    keyboard(document.body, "?", { shiftKey: true });
    await waitFor(() => byId("shortcut-dialog").open, "shortcut help");
    byId("shortcut-dialog").close();
    return { ok: true, samples: 3, starter: "industrial" };
  }

  async function runEditorWorkflow(scenario) {
    const started = now();
    const checks = {};
    const commands = [];
    const observed = [];
    const programs = [];
    workflowEvidence = { checks: checks, commands: commands, programs: programs };
    const originalPush = bridge.push;
    const originalResult = bridge.onCommandResult;
    const originalPreview = bridge.onPreviewProgram;
    // Observe the real transport without replacing any editor command. The
    // chronology proves a mode change waited for the property acknowledgement.
    bridge.push = function (message) {
      if (message && message.type === "command") {
        commands.push({ name: message.name, request_id: (message.payload || {}).request_id || "" });
        observed.push({ type: "command", name: message.name, payload: message.payload || {} });
      }
      if (message && message.type === "client_error") {
        browserErrors.push({ message: String(message.error || "Bridge client error"), message_type: String(message.message_type || "") });
      }
      return originalPush.apply(this, arguments);
    };
    bridge.onCommandResult = function (result) {
      observed.push({ type: "result", request_id: result && result.request_id, ok: result && result.ok });
      return originalResult.apply(this, arguments);
    };
    bridge.onPreviewProgram = function (message) {
      const program = message && message.program;
      if (program) {
        const texts = {};
        const handles = program.handles || {};
        const checked = {};
        Object.keys(handles).forEach(function (id) {
          const op = (program.ops || []).find(function (item) { return item.op === "set_text" && item.handle === handles[id]; });
          if (op) texts[id] = op.text;
          const state = (program.ops || []).find(function (item) { return item.op === "set_state" && item.handle === handles[id]; });
          if (state) checked[id] = !!state.checked;
        });
        programs.push({
          document_revision: message.document_revision, runtime_revision: message.runtime_revision,
          generation: program.generation, page: message.page, texts: texts, checked: checked, error: message.error || "",
        });
        if (programs.length > 20) programs.shift();
      }
      return originalPreview.apply(this, arguments);
    };
    try {
      bridge.ready();
      bridge.requestFullSync();
      await waitFor(function () { return bridge.snapshot && bridge.options && bridge.options.page; }, "workflow initial sync", 30000);
      postAutomationProgress("workflow_preview_kernels");
      checks.preview_kernels = await verifyPreviewKernels();
      checks.simulator_data = await verifySimulatorData();
      postAutomationProgress("workflow_feature_discovery");
      checks.feature_discovery = await verifyFeatureDiscovery();
      checks.component_inspector = await verifyComponentInspector();
      checks.component_impact = await verifyComponentImpact();
      checks.project_colors = await verifyProjectColors();
      checks.workbench_colors = await verifyWorkbenchColors();
      checks.selection_tools = await global.verifySelectionTools({
        bridge, command, selectWidgets, waitFor, requireWorkflow, sceneNode, pointer, keyboard,
      });
      checks.design_review = await verifyDesignReview();
      checks.starter_canvas = await verifyStarterCanvas();
      checks.getting_started = await verifyGettingStarted(scenario, commands);
      const firstPage = String(scenario.project.initial_page || scenario.project.pages[0].name);
      const firstId = String(scenario.project.pages[0].widgets[0].id);
      if (scenario.publication) {
        await command("open_file", { path: scenario.publication.document, discard: true });
      } else {
        await command("open_text", { text: JSON.stringify(scenario.project), discard: true });
      }
      // Opening a document replaces the preview session and can reset its
      // revision. Match the loaded document and rendered node, not the old
      // session's revision or the independent UI projection revision.
      await waitFor(function () {
        return bridge.snapshot && bridge.snapshot.project === scenario.project.project
          && currentPage() === firstPage && sceneNode(firstId);
      }, "workflow fixture");
      await setSelectedPage(firstPage, firstId);
      checks.workbench_chrome = await verifyWorkbenchChrome();
      await startWasmAcceptance();
      // Last five commands of the R0 trace. Observe the actual LVGL pixels
      // and the program that painted them, not an optimistic Inspector value.
      const canvas = document.getElementById("lvgl-canvas");
      const node = sceneNode(firstId);
      const sample = () => Array.from(canvas.getContext("2d").getImageData(node.x + 12, node.y + 10, 1, 1).data);
      const originalPixel = sample();
      const base = bridge.revision;
      await chrome.commands.execute("color-palette");
      requireWorkflow(document.getElementById("color-palette").open, "Color palette command did not open the dialog");
      const existing = document.querySelector('#color-project-list [data-color="#CC2244"]');
      if (scenario.project_color) {
        requireWorkflow(existing, "Color from the other page is missing in the project palette");
        existing.click();
      } else inputValue(document.getElementById("color-custom"), "#cc2244");
      document.getElementById("color-apply").click();
      await waitFor(() => bridge.snapshot.pages[0].widgets[0].style?.bg_color === "#CC2244", "applied custom color");
      await command("undo", {});
      await command("redo", {});
      requireWorkflow(bridge.revision === base + 3, "Edit/undo/redo did not commit three revisions");
      const editRevision = bridge.revision;
      await waitFor(function () {
        const state = global.CanvasApp.getPerformanceSnapshot();
        return hasCurrentPreviewFrame(state)
          && programs.some(p => p.document_revision === editRevision && p.generation === state.painted_generation)
          && sample().join() === "206,32,66,255"; // #CC2244 after RGB565 bit replication
      }, "redone LVGL framebuffer", 10000);
      const settled = global.CanvasApp.getPerformanceSnapshot();
      checks.preview_edit_history = { ok: settled.scene_document_revision === editRevision && settled.painted_document_revision === editRevision, before: base,
        revision: editRevision, scene_revision: settled.scene_document_revision,
        painted_generation: settled.painted_generation, original_rgba: originalPixel, final_rgba: sample() };
      checks.preview_edit_history.painted_revision = settled.painted_document_revision;
      requireWorkflow(checks.preview_edit_history.ok, "Incremental scene revision " + settled.scene_document_revision
        + " differs from committed/painted revision " + editRevision);

      postAutomationProgress("workflow_command_palette");
      keyboard(document, "k", { ctrlKey: true });
      await waitFor(function () {
        const palette = document.getElementById("command-palette");
        return palette && !palette.hidden && palette.contains(document.activeElement);
      }, "Ctrl+K command palette");
      const palette = document.getElementById("command-palette");
      const search = palette.querySelector("input");
      const registry = chrome.commands;
      requireWorkflow(registry && typeof registry.list === "function", "Command registry is unavailable");
      const coverage = ["open", "generate", "run", "design", "native", "undo", "redo"];
      coverage.forEach(function (id) {
        requireWorkflow(registry.get(id), "Missing editor command " + id);
        requireWorkflow(palette.querySelector('[data-command-id="' + id + '"]'), "Missing palette command " + id);
      });
      // Opening/generating are covered by their actual registry/palette entries;
      // unattended acceptance never invokes a native file picker or build.
      checks.command_palette = { ok: true, shortcut: "Ctrl+K", command_ids: coverage };
      const target = palette.querySelector('[data-command-id="log"]');
      const rows = Array.from(palette.querySelectorAll("[data-command-id]"));
      const targetIndex = rows.indexOf(target);
      requireWorkflow(targetIndex > 0, "Log command must be reachable after the first palette row");
      for (let index = 0; index < targetIndex; index += 1) keyboard(search, "ArrowDown");
      requireWorkflow(target.classList.contains("active"), "ArrowDown did not select the log command");
      keyboard(search, "ArrowUp");
      requireWorkflow(rows[targetIndex - 1].classList.contains("active"), "ArrowUp did not select the previous command");
      keyboard(search, "ArrowDown");
      keyboard(search, "Enter");
      await waitFor(function () {
        const drawer = document.getElementById("bottom-drawer");
        return palette.hidden && drawer && !drawer.hidden && drawer.querySelector('.side-panel[data-panel="log"].is-open');
      }, "selected palette command execution");
      checks.palette_keyboard = { ok: true, executed: "log", index: targetIndex };
      document.getElementById("btn-close-drawer").click();

      postAutomationProgress("workflow_page_panel");
      const toggle = document.getElementById("page-panel-toggle");
      const content = document.getElementById("page-panel-content");
      const resizer = document.getElementById("page-panel-resizer");
      const tree = document.getElementById("widget-tree");
      requireWorkflow(toggle && content && resizer && tree, "Page panel controls are unavailable");
      if (content.hidden) toggle.click();
      await frame();
      const expandedHeight = tree.getBoundingClientRect().height;
      toggle.click();
      await frame();
      requireWorkflow(content.hidden && toggle.getAttribute("aria-expanded") === "false", "Page panel did not collapse accessibly");
      const collapsedHeight = tree.getBoundingClientRect().height;
      requireWorkflow(collapsedHeight > expandedHeight, "Collapsing pages did not give the widget tree more space");
      requireWorkflow(JSON.parse(global.localStorage.getItem("uiproductivity.pagePanel.v1")).collapsed === true, "Collapsed page state was not saved");
      toggle.click();
      await frame();
      requireWorkflow(!content.hidden && toggle.getAttribute("aria-expanded") === "true", "Page panel did not expand");
      const beforeResize = document.getElementById("page-panel").getBoundingClientRect().height;
      keyboard(resizer, "ArrowUp");
      await frame();
      const afterResize = document.getElementById("page-panel").getBoundingClientRect().height;
      requireWorkflow(afterResize < beforeResize, "Page panel keyboard resize did not reduce its height");
      keyboard(resizer, "ArrowDown");
      await frame();
      const handleRect = resizer.getBoundingClientRect();
      const dragX = handleRect.left + handleRect.width / 2;
      const dragY = handleRect.top + handleRect.height / 2;
      const beforeDrag = document.getElementById("page-panel").getBoundingClientRect().height;
      pointer(resizer, "pointerdown", dragX, dragY);
      pointer(resizer, "pointermove", dragX, dragY + 24);
      pointer(resizer, "pointerup", dragX, dragY + 24);
      await frame();
      const afterDrag = document.getElementById("page-panel").getBoundingClientRect().height;
      requireWorkflow(afterDrag > beforeDrag, "Page panel pointer resize did not increase its height");
      checks.page_panel = { ok: true, tree_expanded_height: expandedHeight, tree_collapsed_height: collapsedHeight, keyboard_resize_delta: afterResize - beforeResize, pointer_resize_delta: afterDrag - beforeDrag };

      postAutomationProgress("workflow_ime_navigation");
      await selectWidgets([firstId]);
      const textInput = document.querySelector('#props [name="text"]');
      requireWorkflow(textInput && !textInput.disabled, "Inspector text input is unavailable");
      const nextPage = scenario.project.pages.find((page) => page.name !== firstPage).name;
      textInput.focus();
      const composingRevision = bridge.revision;
      const composingStart = commands.length;
      textInput.dispatchEvent(new CompositionEvent("compositionstart", { bubbles: true }));
      textInput.value = "zhong";
      textInput.dispatchEvent(new InputEvent("input", { bubbles: true, isComposing: true, inputType: "insertCompositionText", data: "zhong" }));
      keyboard(textInput, "F5", { isComposing: true });
      keyboard(textInput, "z", { ctrlKey: true, isComposing: true });
      const blocked = await chrome.commandAsync("set_page", { page: nextPage });
      requireWorkflow(blocked && blocked.ok === false && blocked.blocked && blocked.property_error,
        "Composition did not block page navigation");
      requireWorkflow(textInput.value === "zhong" && bridge.revision === composingRevision && currentPage() === firstPage
        && !bridge.options.run_mode && !commands.slice(composingStart).some((entry) =>
          ["set_page", "apply_properties", "set_run_mode", "undo"].includes(entry.name)),
        "Composition dispatched a shortcut, committed unfinished text or left the page");

      const composedText = "中文组字完成";
      const navigationStart = observed.length;
      textInput.value = composedText;
      textInput.dispatchEvent(new CompositionEvent("compositionend", { bubbles: true, data: composedText }));
      await command("set_page", { page: nextPage });
      await waitFor(() => currentPage() === nextPage, "page switch after composition");
      const navigationEvents = observed.slice(navigationStart);
      const property = navigationEvents.find((event) => event.type === "command" && event.name === "apply_properties");
      const acknowledged = property && navigationEvents.findIndex((event) =>
        event.type === "result" && event.request_id === property.payload.request_id && event.ok === true);
      const switched = navigationEvents.findIndex((event) => event.type === "command" && event.name === "set_page");
      const savedText = bridge.snapshot.pages.find((page) => page.name === firstPage).widgets.find((widget) => widget.id === firstId).text;
      requireWorkflow(acknowledged > 0 && switched > acknowledged && savedText === composedText && bridge.revision === composingRevision + 1,
        "The page changed before the completed composition was committed exactly once");
      checks.ime_navigation = { ok: true, composition_revision: composingRevision, committed_revision: bridge.revision };
      await setSelectedPage(firstPage, firstId);

      postAutomationProgress("workflow_mode_commit");
      await selectWidgets([firstId]);
      const oldText = String((bridge.uiProjection.selected_widget || {}).text || "");
      const changedText = "预览提交成功";
      const observationStart = observed.length;
      inputValue(document.querySelector('#props [name="text"]'), changedText);
      // F5 must wait for the pending edit, even before the debounce or blur.
      keyboard(document.activeElement, "F5");
      await waitFor(function () { return bridge.options.run_mode === true; }, "interactive preview after property commit");
      await waitFor(function () { return (bridge.uiProjection.selected_widget || {}).text === changedText; }, "committed selected text");
      const modeEvents = observed.slice(observationStart);
      const applyIndex = modeEvents.findIndex(function (event) { return event.type === "command" && event.name === "apply_properties"; });
      const runIndex = modeEvents.findIndex(function (event) { return event.type === "command" && event.name === "set_run_mode" && event.payload.run === true; });
      const applyRequest = applyIndex >= 0 && modeEvents[applyIndex].payload.request_id;
      const resultIndex = modeEvents.findIndex(function (event) { return event.type === "result" && event.request_id === applyRequest && event.ok !== false; });
      requireWorkflow(applyIndex >= 0 && resultIndex > applyIndex && runIndex > resultIndex, "Preview mode was sent before the property commit was acknowledged");
      checks.mode_commit = { ok: true, command_order: modeEvents.filter(function (event) { return event.type === "command"; }).map(function (event) { return event.name; }) };
      await waitFor(function () { return !registry.get("run").busy && registry.get("design").enabled; }, "preview action completion");
      document.getElementById("btn-design").click();
      await waitFor(function () { return bridge.options.run_mode === false; }, "return to design mode");
      await waitFor(function () { return !registry.get("design").busy; }, "design action completion");
      await selectWidgets([firstId]);

      postAutomationProgress("workflow_shortcut_redo");
      if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
      const commandStart = commands.length;
      keyboard(document, "z", { ctrlKey: true });
      await waitFor(function () { return (bridge.uiProjection.selected_widget || {}).text === oldText; }, "Ctrl+Z undo");
      keyboard(document, "Z", { ctrlKey: true, shiftKey: true });
      await waitFor(function () { return (bridge.uiProjection.selected_widget || {}).text === changedText; }, "Ctrl+Shift+Z redo");
      const undoRedo = commands.slice(commandStart).filter(function (entry) { return entry.name === "undo" || entry.name === "redo"; }).map(function (entry) { return entry.name; });
      requireWorkflow(JSON.stringify(undoRedo) === JSON.stringify(["undo", "redo"]), "Undo/redo shortcuts dispatched incorrect commands");
      checks.shortcut_redo = { ok: true, dispatched: undoRedo };

      postAutomationProgress("workflow_mode_validation");
      await selectWidgets([firstId]);
      const widthInput = document.querySelector('#props [name="width"]');
      const previousWidth = widthInput.value;
      inputValue(widthInput, "invalid-width");
      requireWorkflow(widthInput.getAttribute("aria-invalid") === "true", "Invalid property was not marked");
      const invalidCommandStart = commands.length;
      document.getElementById("btn-run").click();
      await waitFor(function () {
        const status = document.getElementById("preview-operation-status");
        return status && status.dataset.state === "error";
      }, "mode validation error feedback");
      requireWorkflow(bridge.options.run_mode === false, "Invalid properties allowed interactive preview");
      requireWorkflow(!commands.slice(invalidCommandStart).some(function (entry) { return entry.name === "set_run_mode"; }), "Invalid mode switch reached the backend");
      requireWorkflow(document.activeElement === widthInput, "Invalid property did not receive focus");
      checks.mode_validation = { ok: true, error: document.getElementById("preview-operation-status").textContent, focused_field: widthInput.name };
      requireWorkflow(visibleFeedback(), "Invalid property feedback is not visible");
      inputValue(widthInput, previousWidth);
      const flushed = await chrome.flushPendingEdits();
      requireWorkflow(flushed && flushed.ok !== false, "Corrected property failed to commit");
      document.getElementById("btn-run").click();
      await waitFor(function () { return bridge.options.run_mode === true; }, "preview after corrected property");
      await waitFor(function () { return !registry.get("run").busy && registry.get("design").enabled; }, "corrected preview action completion");
      document.getElementById("btn-design").click();
      await waitFor(function () { return bridge.options.run_mode === false; }, "final design mode");
      await waitFor(function () { return !registry.get("design").busy; }, "corrected design action completion");

      postAutomationProgress("workflow_rapid_mode_switch");
      const modeRounds = [];
      for (let round = 0; round < 5; round += 1) {
        const requestStart = observed.length;
        document.getElementById("btn-run").click();
        document.getElementById("btn-design").click();
        document.getElementById("btn-run").click();
        await waitFor(function () {
          return bridge.options.run_mode === true && !registry.get("run").busy
            && !registry.get("design").busy && hasCurrentPreviewFrame(global.CanvasApp.getPerformanceSnapshot());
        }, "rapid run/design/run completion");
        const requested = observed.slice(requestStart).filter(function (entry) {
          return entry.type === "command" && entry.name === "set_run_mode";
        }).map(function (entry) { return entry.payload.run; });
        requireWorkflow(JSON.stringify(requested) === JSON.stringify([true]), "Rapid mode clicks did not coalesce to the latest run intent");
        modeRounds.push(requested);
        if (round < 4) {
          document.getElementById("btn-design").click();
          await waitFor(function () {
            return bridge.options.run_mode === false && !registry.get("design").busy
              && hasCurrentPreviewFrame(global.CanvasApp.getPerformanceSnapshot());
          }, "design mode between rapid switch rounds");
        }
      }
      await sleep(100);
      requireWorkflow(bridge.options.run_mode === true, "Late design request replaced the latest run request");
      checks.preview_mode_switch = { ok: true, rounds: modeRounds };

      postAutomationProgress("workflow_switch_clicks");
      const switchId = "workflow_switch";
      const switchNode = sceneNode(switchId);
      requireWorkflow(!!switchNode && global.CanvasApp.useWasmInput(), "Switch interaction is not using the real WASM preview");
      const stage = document.getElementById("stage");
      const stageRect = stage.getBoundingClientRect();
      const stageScale = Number(stage.dataset.scale) || 1;
      const switchX = stageRect.left + (switchNode.x + switchNode.w / 2) * stageScale;
      const switchY = stageRect.top + (switchNode.y + switchNode.h / 2) * stageScale;
      const switchTarget = stage;
      function nativeSwitchValue() {
        const inspection = global.CanvasApp.inspectPreview(0, 0, switchId);
        return inspection && inspection.value;
      }
      function clickSwitch() {
        pointer(switchTarget, "pointerdown", switchX, switchY);
        pointer(global, "pointerup", switchX, switchY);
      }
      function switchSettled(expected) {
        const latest = programs[programs.length - 1];
        return hasCurrentPreviewFrame(global.CanvasApp.getPerformanceSnapshot())
          && nativeSwitchValue() === Number(expected) && latest && latest.checked[switchId] === expected;
      }
      requireWorkflow(nativeSwitchValue() === 0, "Switch did not start unchecked");
      const switchValues = [];
      let expectedChecked = false;
      for (let click = 0; click < 6; click += 1) {
        expectedChecked = !expectedChecked;
        clickSwitch();
        await waitFor(function () { return switchSettled(expectedChecked); }, "authoritative switch click " + click);
        switchValues.push(nativeSwitchValue());
      }
      const rapidValues = [];
      for (let click = 0; click < 7; click += 1) {
        expectedChecked = !expectedChecked;
        clickSwitch();
        const value = nativeSwitchValue();
        requireWorkflow(value === Number(expectedChecked), "Rapid switch click was lost or applied twice");
        rapidValues.push(value);
      }
      await waitFor(function () { return switchSettled(expectedChecked); }, "rapid switch authoritative final value");
      await sleep(100);
      requireWorkflow(switchSettled(expectedChecked), "Late switch echo replaced the latest native value");
      pointer(switchTarget, "pointerdown", switchX, switchY);
      pointer(global, "pointercancel", switchX, switchY, { buttons: 0 });
      requireWorkflow(nativeSwitchValue() === Number(expectedChecked), "Cancelled pointer toggled the native switch");
      await sleep(100);
      requireWorkflow(switchSettled(expectedChecked), "Cancelled pointer changed the authoritative switch state");
      requireWorkflow(bridge.snapshot.pages[0].widgets.find(function (widget) { return widget.id === switchId; }).checked === false,
        "Runtime switch clicks changed the design value");
      checks.preview_switch_clicks = { ok: true, native_values: switchValues, rapid_native_values: rapidValues, checked: expectedChecked, cancel_preserved: true };
      document.getElementById("btn-design").click();
      await waitFor(function () {
        return bridge.options.run_mode === false && !registry.get("design").busy
          && hasCurrentPreviewFrame(global.CanvasApp.getPerformanceSnapshot());
      }, "design mode after switch interaction");

      postAutomationProgress("workflow_dsl_validation");
      async function choosePaletteCommand(id) {
        keyboard(document, "k", { ctrlKey: true });
        await waitFor(function () { return !palette.hidden; }, "command palette for " + id);
        const row = palette.querySelector('[data-command-id="' + id + '"]');
        requireWorkflow(row && !row.disabled, "Palette command is unavailable: " + id);
        row.click();
        await waitFor(function () { return !registry.get(id).busy; }, "palette command completion " + id);
      }
      await choosePaletteCommand("dsl");
      const dsl = document.getElementById("dsl");
      const validDsl = JSON.stringify(bridge.snapshot, null, 2);
      const invalidDsl = "{ invalid workflow draft";
      inputValue(dsl, invalidDsl);
      const invalidDslStart = commands.length;
      const invalidDslEvents = observed.length;
      document.getElementById("btn-run").click();
      await waitFor(function () {
        return !registry.get("run").busy && document.getElementById("preview-operation-status").dataset.state === "error";
      }, "invalid DSL preview rejection");
      requireWorkflow(bridge.options.run_mode === false, "Invalid DSL entered preview mode");
      requireWorkflow(!commands.slice(invalidDslStart).some(function (entry) { return entry.name === "set_run_mode"; }), "Invalid DSL reached the mode command");
      requireWorkflow(document.activeElement === dsl && dsl.value === invalidDsl, "Invalid DSL draft was not retained and focused");
      const validationStart = commands.length;
      await choosePaletteCommand("validate");
      requireWorkflow(!commands.slice(validationStart).some(function (entry) { return entry.name === "validate"; }), "Validation ran against the old document despite an invalid DSL draft");
      requireWorkflow(document.activeElement === dsl && dsl.value === invalidDsl, "Validation did not retain and focus the invalid DSL draft");
      const dslEvents = observed.slice(invalidDslEvents);
      const failedFlushes = dslEvents.filter(function (event) { return event.type === "command" && event.name === "flush_edits"; }).filter(function (event) {
        return dslEvents.some(function (response) { return response.type === "result" && response.request_id === event.payload.request_id && response.ok === false; });
      });
      requireWorkflow(failedFlushes.length === 2, "Both preview and validation must reject the invalid DSL through the backend");
      inputValue(dsl, validDsl);
      document.getElementById("btn-run").click();
      await waitFor(function () { return bridge.options.run_mode === true && !registry.get("run").busy; }, "preview after corrected DSL");
      checks.dsl_validation = { ok: true, rejected_draft_actions: ["run", "validate"], rejected_flushes: failedFlushes.length, corrected_draft_preview: true };
      document.getElementById("btn-design").click();
      await waitFor(function () { return bridge.options.run_mode === false && !registry.get("design").busy; }, "design after corrected DSL");
      document.getElementById("btn-close-drawer").click();
      await selectWidgets([firstId]);
      let paintedProgram;
      await waitFor(function () {
        const state = global.CanvasApp.getPerformanceSnapshot();
        paintedProgram = programs.slice().reverse().find(function (program) {
          return Number(program.document_revision) === Number(bridge.revision)
            && Number(program.runtime_revision) === Number(state.scene_runtime_revision)
            && program.page === firstPage && program.texts[firstId] === changedText;
        });
        return paintedProgram && hasCurrentPreviewFrame(state)
          && state.painted_generation === Number(paintedProgram.generation);
      }, "workflow final WASM frame", 30000);
      const finalWidget = bridge.snapshot.pages.find(function (page) { return page.name === firstPage; }).widgets.find(function (widget) { return widget.id === firstId; });
      requireWorkflow(finalWidget.text === changedText && sceneNode(firstId).text === changedText
        && (bridge.uiProjection.selected_widget || {}).text === changedText, "Document, scene and inspector text diverged");
      checks.preview_render = { ok: true, program: paintedProgram, widget_text: changedText };

      postAutomationProgress("workflow_layout_feedback");
      const props = document.getElementById("props");
      const propsWidth = props.getBoundingClientRect().width;
      const groups = Array.from(props.querySelectorAll(":scope > .prop-group")).filter(function (group) { return !group.hidden; });
      requireWorkflow(propsWidth > 100 && groups.length > 0, "Inspector groups are unavailable");
      const groupWidths = groups.map(function (group) { return group.getBoundingClientRect().width; });
      requireWorkflow(groupWidths.every(function (width) { return width >= propsWidth * 0.95; }), "Inspector groups do not span the available panel width");
      checks.inspector_layout = { ok: true, props_width: propsWidth, group_widths: groupWidths };
      requireWorkflow(visibleFeedback(), "Successful preview feedback is not visible");
      requireWorkflow(document.getElementById("preview-operation-status").dataset.state === "success", "Successful correction left preview feedback in an error state");
      checks.preview_feedback = { ok: true, state: "success", message: document.getElementById("preview-operation-status").textContent };


      if (scenario.native_validation) {
        postAutomationProgress("workflow_native_validation");
        const nativeStart = commands.length;
        let nativeStarted = false;
        try {
          document.getElementById("btn-sim").click();
          nativeStarted = true;
          await waitFor(function () {
            const feedback = document.getElementById("preview-operation-status");
            if (!registry.get("native").busy && feedback.dataset.state === "error") throw new Error("Native validation was rejected: " + feedback.textContent);
            return visibleFeedback() && feedback.dataset.state === "pending";
          }, "visible native validation progress");
          await waitFor(function () {
            const stage = String(bridge.uiProjection.simulator_stage || "idle");
            const log = document.getElementById("log");
            if (stage === "failed") throw new Error("Native validation failed: " + String((log && (log.value || log.textContent)) || "").slice(-5000));
            return stage === "running" && !registry.get("native").busy;
          }, "native simulator running", Number(scenario.native_timeout_ms || 180000));
          requireWorkflow(visibleFeedback() && document.getElementById("preview-operation-status").dataset.state === "success", "Native validation success feedback is not visible");
          const startedMessage = document.getElementById("preview-operation-status").textContent;
          document.getElementById("btn-sim").click();
          await waitFor(function () { return bridge.uiProjection.simulator_stage === "idle" && !registry.get("native").busy; }, "native simulator stopped", 15000);
          nativeStarted = false;
          requireWorkflow(visibleFeedback() && document.getElementById("preview-operation-status").dataset.state === "success", "Native stop feedback is not visible");
          const nativeCommands = commands.slice(nativeStart).map(function (entry) { return entry.name; });
          requireWorkflow(nativeCommands.includes("start_simulator") && nativeCommands.includes("stop_simulator"), "Native validation did not use the editor command path");
          checks.native_validation = { ok: true, started_stage: "running", final_stage: "idle", started_message: startedMessage, stopped_message: document.getElementById("preview-operation-status").textContent };
        } finally {
          if (nativeStarted) await command("stop_simulator", {});
        }
      }
      requireWorkflow(document.getElementById("bottom-drawer").hidden, "Background updates reopened the closed drawer");
      if (scenario.publication) {
        postAutomationProgress("workflow_publication");
        const saved = await command("save", {});
        const exported = await command("generate", { folder: scenario.publication.output });
        requireWorkflow(saved.ok && saved.dirty === false && exported.ok, "Save or native C export failed");
        requireWorkflow(saved.revision === bridge.revision && exported.revision === saved.revision,
          "Export does not describe the saved revision");
        checks.publication = { ok: true, saved_revision: saved.revision, exported_revision: exported.revision, widget_text: changedText };
      }
      requireWorkflow(browserErrors.length === 0, "Uncaught browser errors: " + JSON.stringify(browserErrors));
      return {
        ok: true, kind: "editor-workflow", run_id: String(scenario.run_id || ""),
        elapsed_ms: Number((now() - started).toFixed(3)), checks: checks,
        commands: commands, revision: bridge.revision,
        frontend: global.CanvasApp.getPerformanceSnapshot(),
        final_state: failureDiagnostics(), browser_errors: browserErrors.slice(),
      };
    } finally {
      bridge.push = originalPush;
      bridge.onCommandResult = originalResult;
      bridge.onPreviewProgram = originalPreview;
    }
  }

  async function checkResourceWorkbench(fixture, checks) {
    const dialog = document.getElementById("resource-workbench");
    const get = selector => dialog.querySelector(selector);
    const ready = () => dialog.open && dialog.getAttribute("aria-busy") === "false";
    const find = text => Array.from(dialog.querySelectorAll("button")).find(b => b.textContent.includes(text));
    async function until(predicate, title) {
      await waitFor(() => {
        const error = get("#rw-status.error");
        if (error) throw new Error(title + " · " + error.textContent);
        return ready() && predicate();
      }, title, 30000);
    }
    document.getElementById("status-resources").click();
    await until(() => get(".rank tbody tr"), "resource analysis");
    const gif = Array.from(dialog.querySelectorAll(".rank tbody tr")).find(tr => tr.textContent.includes(".gif"));
    gif.click();
    find("加入图片试算").click();
    await until(() => get("#rw-status.gain"), "GIF trial");
    get('[data-view="trial"]').click();
    await until(() => {
      const frames = Array.from(dialog.querySelectorAll(".frame canvas"));
      return frames.length === 2 && frames.every(c => c.width === 240 && c.height === 140 &&
        c.getContext("2d").getImageData(32, 32, 1, 1).data[3] === 255);
    }, "isolated comparison frames");
    checks.comparison = true;
    get("#rw-actions input").click();
    const revision = bridge.revision;
    get("#rw-actions button.primary").click();
    await waitFor(() => !dialog.open && bridge.revision > revision, "single trial apply");
    await command("undo", {});
    await command("generate", { folder: fixture.output });
    const path = fixture.document.replaceAll("\\", "/");
    const expected = path.replace(/\/project-a\/project\.json$/, "/test-ui");
    requireWorkflow(/\/run-[0-9a-f]{32}\/test-ui$/.test(expected) &&
      fixture.target.replaceAll("\\", "/") === expected, "Unsafe workbench fixture");
    document.getElementById("firmware-sync-open").click();
    await until(() => find("预览同步差异"), "synchronization entry");
    const targetMatches = () => Array.from(dialog.querySelectorAll(".box p")).some(p => p.textContent === fixture.target);
    requireWorkflow(targetMatches(), "Unexpected firmware target");
    for (const operation of ["预览同步差异", "预览回滚"]) {
      find(operation).click();
      await until(() => get("#rw-actions input"), operation);
      requireWorkflow(targetMatches(), "Firmware target changed");
      get("#rw-actions input").click();
      get("#rw-actions button.primary").click();
      await until(() => get("#rw-status.gain") && get(".files"), "verify firmware changes");
      requireWorkflow(get(".files").value.includes(".c"), "Missing compilation list");
    }
    checks.synchronized_and_rolled_back = true;
    get("#rw-close").click();
  }

  async function runProjectResources(scenario) {
    const fixture = scenario.resources;
    const checks = {};
    workflowEvidence = { checks: checks };
    const programs = [];
    const previousPreview = bridge.onPreviewProgram;
    workflowEvidence.programs = programs;
    bridge.onPreviewProgram = function (msg) {
      programs.push({ revision: msg.document_revision, generation: msg.preview_generation, delta: msg.preview_delta?.kind,
        images: (msg.program?.ops || []).filter(op => op.op === "load_image").map(op => op.asset) });
      return previousPreview.apply(this, arguments);
    };
    const canvas = document.getElementById("lvgl-canvas");
    const projection = () => bridge.uiProjection || {};
    const assetUrl = (widget) => global.CanvasInteract.getNode(widget)?.asset_url;
    const visible = (element) => !!(element && !element.hidden && element.getClientRects().length);
    const fetchAsset = (url) => global.fetch(url, { cache: "no-store" });
    const pixel = ([x, y]) => Array.from(canvas.getContext("2d").getImageData(x, y, 1, 1).data);
    const matched = (actual, expected) => actual.every((channel, index) => channel === expected[index]);
    const originalPush = bridge.push;
    const migrations = [];
    bridge.push = function (message) {
      if (message && message.type === "command" && message.name === "migrate_legacy_assets") migrations.push(message.payload);
      return originalPush.apply(this, arguments);
    };

    async function openProjectFile(entry, widget, staleUrl) {
      const previousToken = projection().asset_context_token;
      await command("open_file", { path: entry.document, discard: true });
      if (staleUrl) {
        checks.stale_status = (await fetchAsset(staleUrl)).status;
        requireWorkflow(checks.stale_status === 404, "Old project asset URL was not revoked when switching to B");
      }
      await waitFor(() => projection().document_path === entry.document && projection().asset_context_token
        && projection().asset_context_token !== previousToken && assetUrl(widget)?.startsWith(
          "/assets/project/" + projection().asset_context_token + "/"), "resource context for " + entry.document);
      return { url: assetUrl(widget), token: projection().asset_context_token };
    }

    async function waitForPixel(point, expected, label, previousGeneration) {
      let rgba;
      let painted;
      await waitFor(() => {
        const state = global.CanvasApp.getPerformanceSnapshot();
        painted = state.painted_generation;
        if (canvas.hidden || painted === previousGeneration || !hasCurrentPreviewFrame(state)) return false;
        rgba = pixel(point);
        checks.last_sample = { label, rgba, generation: painted, previous_generation: previousGeneration };
        return matched(rgba, expected);
      }, label + " (expected RGBA " + expected.join(", ") + ")", 15000);
      return { rgba: rgba, generation: painted };
    }

    try {
      bridge.ready();
      bridge.requestFullSync();
      await waitFor(() => bridge.snapshot && projection().asset_context_token, "resource workflow initial sync", 30000);
      postAutomationProgress("resources_open_a");
      const first = await openProjectFile(fixture.first, "picture");
      await startWasmAcceptance();
      checks.first = await waitForPixel(fixture.png_point, fixture.first.rgba, "project A framebuffer");
      const gifFrames = new Map();
      await waitFor(() => {
        const rgba = pixel(fixture.gif_point);
        if (fixture.gif_rgba.some(expected => matched(rgba, expected))) gifFrames.set(rgba.join(","), rgba);
        return gifFrames.size === fixture.gif_rgba.length;
      }, "both wide-GIF frames in a component", 10000);
      checks.gif_frames = Array.from(gifFrames.values());
      if (fixture.first.target) await checkResourceWorkbench(fixture.first, checks);
      else await command("generate", { folder: fixture.first.output });

      postAutomationProgress("resources_open_b");
      // Probe the old URL as soon as B's open command is acknowledged, before
      // waiting for B's WASM frame. A must not become an alias of B's image.
      const second = await openProjectFile(fixture.second, "picture", first.url);
      requireWorkflow(first.url !== second.url, "Projects A and B share an image URL");
      checks.second = await waitForPixel(fixture.png_point, fixture.second.rgba, "project B framebuffer", checks.first.generation);
      await command("generate", { folder: fixture.second.output });

      postAutomationProgress("resources_legacy_migration");
      const legacy = await openProjectFile(fixture.legacy, "legacy_picture");
      const listed = (projection().legacy_assets || []).find(row => row.asset === fixture.legacy.asset);
      requireWorkflow(listed && listed.source === fixture.legacy.source, "Wrong or missing legacy resource source");
      const missing = (projection().issues || []).find(issue => issue.code === "image.missing_file" && issue.widget_id === "legacy_picture");
      requireWorkflow(missing && missing.property === "asset", "Missing asset was not located at its image widget");
      const notMigrated = await fetchAsset(legacy.url);
      requireWorkflow(notMigrated.status === 404, "Legacy resource was served without migration");
      // Even before migration the new host must not display B's last image.
      await waitFor(() => {
        const state = global.CanvasApp.getPerformanceSnapshot();
        return !canvas.hidden && hasCurrentPreviewFrame(state) && state.painted_generation !== checks.second.generation;
      }, "missing-resource frame before migration");
      checks.unresolved_rgba = pixel(fixture.png_point);
      requireWorkflow(!matched(checks.unresolved_rgba, fixture.second.rgba), "Unresolved image reused the previous project's pixels");
      document.getElementById("btn-open-drawer").click();
      const panel = document.getElementById("legacy-assets");
      const button = document.getElementById("btn-migrate-legacy-assets");
      const modal = document.getElementById("confirm-modal");
      const actions = document.getElementById("confirm-modal-actions");
      requireWorkflow(visible(panel) && visible(button) && panel.textContent.includes(listed.source), "Migration source/action is not visible in the issue drawer");

      const failedSave = await chrome.commands.execute("save");
      requireWorkflow(failedSave.asset_conflict === true && failedSave.error && modal.hidden
        && document.getElementById("status").textContent.includes(failedSave.error), "Saving unresolved resources did not show a readable error without overwrite");
      checks.missing_save = failedSave.error;

      button.click();
      requireWorkflow(visible(modal) && document.getElementById("confirm-modal-hint").textContent.includes(listed.source), "Confirmation did not show the source being copied");
      Array.from(actions.children).find(action => action.textContent === "取消").click();
      const afterCancel = await fetchAsset(legacy.url);
      requireWorkflow(modal.hidden && migrations.length === 0 && afterCancel.status === 404, "Cancel dispatched migration or exposed the legacy resource");
      checks.cancel_status = afterCancel.status;

      const beforeMigration = global.CanvasApp.getPerformanceSnapshot().painted_generation;
      const revision = projection().revision;
      button.click();
      requireWorkflow(visible(modal), "Could not reopen migration confirmation");
      Array.from(actions.children).find(action => action.textContent === "确认迁入").click();
      await waitFor(() => projection().document_path === fixture.legacy.document && projection().asset_context_token !== legacy.token
        && panel.hidden && Array.isArray(projection().legacy_assets) && !projection().legacy_assets.length,
        "resource context and issue list to update after migration");
      const sent = migrations[0];
      requireWorkflow(migrations.length === 1 && sent.base_revision === revision && sent.token === legacy.token
        && sent.confirmed.length === 1 && sent.confirmed[0].asset === listed.asset
        && sent.confirmed[0].source === listed.source && sent.confirmed[0].digest === listed.digest,
        "Migration did not confirm the current document revision, source and digest");
      const migratedURL = assetUrl("legacy_picture");
      const migratedResponse = await fetchAsset(migratedURL);
      checks.migrated_http = { url: migratedURL, status: migratedResponse.status };
      requireWorkflow(migratedResponse.ok, "Approved image was not available at the active project URL");
      checks.migrated = await waitForPixel(fixture.png_point, fixture.legacy.rgba, "migrated resource framebuffer", beforeMigration);
      document.getElementById("btn-close-drawer").click();
      requireWorkflow(browserErrors.length === 0, "Uncaught browser errors: " + JSON.stringify(browserErrors));
      return { ok: true, kind: "project-resources", run_id: String(scenario.run_id || ""), checks: checks };
    } finally {
      bridge.push = originalPush;
      bridge.onPreviewProgram = previousPreview;
    }
  }

  // Run independently of scored iterations. Only the per-run disposable document
  // created by the Python harness is eligible for a real disk save.
  async function soakDaily(scenario, currentFrame) {
    const minutes = Number(scenario.soak_minutes);
    const path = scenario.document;
    requireWorkflow(Number.isFinite(minutes) && minutes > 0 && scenario.layout === "daily" &&
      path && path.replaceAll("\\", "/").endsWith("/fixture-" + scenario.run_id + "/project.json") &&
      bridge.uiProjection.document_path === path, "Unsafe soak fixture path");
    const pending = new Set();
    const previous = bridge._recordMessage;
    const counts = {};
    const checkpoints = [];
    let sent = 0, answered = 0, unmatched = 0, blocks = 0, saves = 0;
    bridge._recordMessage = function (direction, message, bytes) {
      if (direction === "out" && message.type === "command") {
        const key = message.payload?.request_id;
        if (!key || pending.has(key)) unmatched++;
        pending.add(key);
        counts[message.name] = (counts[message.name] || 0) + 1;
        sent++;
      } else if (direction === "in" && message.type === "command_result") {
        if (!pending.delete((message.result || message).request_id)) unmatched++;
        answered++;
      }
      return previous.call(this, direction, message, bytes);
    };
    const started = now();
    let nextSave = started + 60000;
    try {
      do {
        const p = blocks % 4;
        const page = "page_" + p;
        const id = "p" + p + "_btn_" + (1 + blocks % 43);
        const read = () => bridge.snapshot.pages[p].widgets.find(w => w.id === id).text;
        await command("set_page", {page});
        await selectWidgets([id]);
        requireWorkflow(currentPage() === page, "Soak page/selection drift");
        const old = read();
        const text = "持续编辑 " + blocks;
        const revision = bridge.revision;
        await command("apply_properties", {target_page: page, target_widget_id: id, target_ids: [id],
          property_sequence: blocks + 1, interaction_id: "soak-" + blocks, patch: {text}});
        await waitFor(() => read() === text, "soak edit");
        await command("undo", {});
        await waitFor(() => read() === old, "soak undo");
        await command("redo", {});
        await waitFor(() => read() === text && bridge.revision === revision + 3, "soak redo");
        blocks++;
        const finish = now() - started >= minutes * 60000;
        if (finish || now() >= nextSave) {
          requireWorkflow(bridge.uiProjection.document_path === path, "Soak project changed unexpectedly");
          const result = await command("save", {});
          requireWorkflow(result.path === path && result.dirty === false, "Soak save failed");
          await currentFrame("soak checkpoint");
          requireWorkflow(!browserErrors.length && !unmatched && !pending.size && sent === answered,
            "Soak command, browser or response error");
          saves++;
          const row = {elapsed_ms: Math.round(now() - started), blocks, revision: bridge.revision, sent, answered,
            painted_generation: global.CanvasApp.getPerformanceSnapshot().painted_generation};
          checkpoints.push(row);
          postAutomationProgress("soak_checkpoint", JSON.stringify(row));
          nextSave += 60000;
        }
        if (finish) break;
      } while (true);
      const exported = await command("export_download", {});
      await currentFrame("soak final saved revision");
      const state = global.CanvasApp.getPerformanceSnapshot();
      const telemetry = bridge.getTelemetry();
      return {
        ok: true, kind: "daily-soak", run_id: scenario.run_id, browser_errors: browserErrors.slice(),
        active_page: currentPage(), revision: bridge.revision, revision_continuous: telemetry.revision_discontinuities === 0,
        frontend: state, bridge: telemetry, fixture_page_widget_counts: bridge.snapshot.pages.map(p => p.widgets.length),
        soak: {elapsed_ms: now() - started, blocks, operations: blocks * 5, sent, answered, pending: pending.size,
          unmatched, counts, saves, checkpoints, exported_text: exported.text},
      };
    } finally {
      bridge._recordMessage = previous;
    }
  }

  async function run(scenario) {
    scenario = scenario || {};
    if (scenario.kind === "project-resources") return runProjectResources(scenario);
    if (!scenario.project || !Array.isArray(scenario.project.pages)) {
      throw new Error("Automation scenario must contain a project with pages");
    }
    if (scenario.kind === "editor-workflow") return runEditorWorkflow(scenario);
    const scaleMatrix = scenario.kind === "scale-matrix";
    const daily = scenario.layout === "daily";
    const interaction = scenario.interaction_checks ? { select: [], page_wasm: [] } : null;
    if (scenario.capture_trace === true) trace = startTrace();
    const started = now();
    const frameDurations = [];
    const framePhases = { startup: [], interaction: [], stress: [] };
    let phase = "startup";
    let monitorFrames = true;
    let previousFrame = 0;
    function monitorFrame(timestamp) {
      if (!monitorFrames) return;
      if (previousFrame) {
        frameDurations.push(timestamp - previousFrame);
        framePhases[phase].push(timestamp - previousFrame);
      }
      previousFrame = timestamp;
      global.requestAnimationFrame(monitorFrame);
    }
    global.requestAnimationFrame(monitorFrame);
    const timings = { property_feedback: [], property_commit: [], select: [], search: [], binding_preflight: [], source_explain: [], resize: [], page_overlay: [], page_wasm: [], navigation: [] };
    if (scaleMatrix) {
      delete timings.binding_preflight;
      delete timings.source_explain;
      timings.property_wasm = [];
      timings.resize_wasm = [];
    }
    const inputMetrics = ["input_local", "input_dispatch", "dispatch_ack", "input_ack"];
    for (const key of inputMetrics) timings[key] = [];
    performanceEvidence = { rounds: 0, stress_cycles: 0, timings };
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
    if (daily) await command("open_file", {path: scenario.document, discard: true});
    else await command("open_text", { text: JSON.stringify(scenario.project), discard: true });
    await waitFor(function () { return bridge.revision > initialRevision && currentPage(); }, "fixture load", 30000);
    postAutomationProgress("fixture_loaded", "revision=" + bridge.revision);
    const coldStart = now() - started;
    performanceEvidence.cold_start_to_editable_ms = coldStart;
    const fixturePageWidgetCounts = bridge.snapshot.pages.map((page) => page.widgets.length);
    const pageCount = scenario.project.pages.length;
    const firstPage = String(scenario.project.initial_page || scenario.project.pages[0].name);
    const firstIndex = scenario.project.pages.findIndex(function (entry) { return entry.name === firstPage; });
    if ((!scaleMatrix && pageCount < 2) || firstIndex < 0) throw new Error("Invalid page count or initial page");
    if (pageCount === 1) {
      delete timings.page_overlay;
      delete timings.page_wasm;
    }
    const firstId = "p0_btn_42";
    const release = scenario.project.lvgl_release;
    async function scaleFrame(label) {
      await waitFor(() => {
        const mode = document.getElementById("preview-mode");
        if (mode.dataset.severity === "error") throw new Error(mode.title || mode.textContent);
        const state = global.CanvasApp.getPerformanceSnapshot();
        return hasCurrentPreviewFrame(state) && state.painted_lvgl_release === release;
      }, label, 30000);
    }
    if (scenario.soak_minutes) {
      monitorFrames = false;
      await global.CanvasApp.startWasmPreview();
      await scaleFrame("initial soak frame");
      return soakDaily(scenario, scaleFrame);
    }
    await setSelectedPage(firstPage, firstId);
    // The dedicated cross-SDK workload uses identical unbound widgets: LVGL 8
    // cannot express a V3 data contract. The release gate still runs all checks.
    const dataArbitrationOk = scaleMatrix ? null : await runDataArbitration();
    let dailyEvidence;
    if (scaleMatrix) {
      await global.CanvasApp.startWasmPreview();
      await scaleFrame("first " + release + " frame");
      if (daily) {
        const ctx = document.getElementById("lvgl-canvas").getContext("2d");
        const pixel = (x, y) => Array.from(ctx.getImageData(x, y, 1, 1).data).join(",");
        const labels = (bridge.previewBase?.program?.ops || []).filter(op => op.op === "set_text").map(op => op.text);
        requireWorkflow(labels.includes("运行正常") && labels.includes("已连接"), "Nested or overridden daily labels missing");
        requireWorkflow(pixel(394, 304) === "255,0,255,255" && pixel(406, 304) === pixel(420, 304)
          && pixel(406, 304) !== pixel(394, 304), "Daily transparent PNG did not paint");
        const before = pixel(206, 270);
        await command("set_preview_state", {state: "pressed"});
        await waitFor(() => hasCurrentPreviewFrame(global.CanvasApp.getPerformanceSnapshot()) && pixel(206, 270) !== before,
          "daily button pressed state");
        await command("set_preview_state", {state: "default"});
        await waitFor(() => hasCurrentPreviewFrame(global.CanvasApp.getPerformanceSnapshot()) && pixel(206, 270) === before,
          "daily button restored state");
        dailyEvidence = {nested_override: true, png_alpha: true, pressed_restored: true};
      }
      const order = () => bridge.snapshot.pages[firstIndex].widgets.map(w => w.id);
      const original = order();
      const expected = original.filter(id => id !== firstId).concat(firstId);
      for (const [name, wanted] of [["reorder_widget", expected], ["undo", original], ["redo", expected], ["undo", original]]) {
        await command(name, name === "reorder_widget" ? {id: firstId, direction: "front"} : {});
        await waitFor(() => JSON.stringify(order()) === JSON.stringify(wanted), name + " widget order");
        await scaleFrame(name + " WASM");
      }
    } else {
      await startWasmAcceptance();
      postAutomationProgress("data_arbitration_complete");
    }
    await setSelectedPage(firstPage, firstId);

    const rounds = Math.max(1, Number(scenario.rounds || 1));
    phase = "interaction";
    for (let round = 0; round < rounds; round += 1) {
      postAutomationProgress("round_begin", String(round));
      if (scaleMatrix) await selectWidgets(["p0_btn_43"]);
      const measured = interaction && {};
      const restore = interaction && observeSelection(firstId, measured);
      let began = now();
      await selectWidgets([firstId]);
      const panel = interaction && now();
      await frame();
      timings.select.push(now() - began);
      if (interaction) {
        restore();
        interaction.select.push({ channel: measured.channel, ...selectionSegments(measured, began, panel, began + timings.select[round]) });
      }

      if (!scaleMatrix) {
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
      }

      began = now();
      const propertyResult = await propertyEdit(firstId, "自动化文本 " + round, round + 1);
      timings.property_feedback.push(propertyResult.feedback_ms);
      timings.property_commit.push(now() - began);
      for (const name of inputMetrics) {
        if (Number.isFinite(propertyResult[name])) timings[name].push(propertyResult[name]);
      }
      if (scaleMatrix) {
        await scaleFrame("property WASM");
        timings.property_wasm.push(now() - began);
      }
      await command("apply_properties", {
        target_page: firstPage, target_ids: [firstId], target_widget_id: firstId,
        property_sequence: 100 + round, interaction_id: "automation-colour-" + round,
        patch: { bg_color: round % 2 ? "#2276d2" : "#2f8fe8", width: 48 + (round % 4) },
      });
      if (round === 0 && !scaleMatrix) {
        // Export exercises the same serialisation and clean-state path as an
        // immediate save without opening a native file-picker in unattended CI.
        await command("export_download", {});
      }
      await command("undo", {});
      await command("redo", {});

      for (const direction of ["n", "ne", "e", "se", "s", "sw", "w", "nw"]) {
        began = now();
        await resizeSelected(direction, round);
        timings.resize.push(now() - began);
        if (scaleMatrix && direction === "nw") {
          await scaleFrame("resize WASM");
          timings.resize_wasm.push(now() - began);
        }
      }

      began = now();
      await canvasNavigation();
      timings.navigation.push(now() - began);

      began = now();
      const search = document.getElementById("widget-search");
      if (!search) throw new Error("Widget tree search is unavailable");
      search.value = firstId;
      search.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: firstId }));
      await frame();
      const matches = Array.from(document.querySelectorAll("#widget-tree .widget-tree-row"), (row) => row.dataset.widget);
      if (!matches.includes(firstId) || matches.some((id) => !id.includes(firstId))) {
        throw new Error("Widget tree search did not filter the visible rows for " + firstId);
      }
      search.value = "";
      search.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "deleteContentBackward", data: null }));
      timings.search.push(now() - began);

      const multi = Array.from({ length: 20 }, function (_unused, index) { return "p0_btn_" + index; });
      await selectWidgets(multi);
      await frame();
      await setSelectedPage(firstPage, firstId);

      if (pageCount > 1) {
        // The canvas is already back on firstPage. A no-op set_page correctly
        // keeps its current WASM generation, so it is not a page-paint sample.
        const nextIndex = (firstIndex + 1 + round % (pageCount - 1)) % pageCount;
        const page = String(scenario.project.pages[nextIndex].name);
        began = now();
        const wasmStarted = began;
        const priorPaint = Number((global.CanvasApp.getPerformanceSnapshot() || {}).painted_generation);
        await setSelectedPage(page, "p" + nextIndex + "_btn_42");
        timings.page_overlay.push(now() - began);
        await waitFor(function () {
          const state = global.CanvasApp.getPerformanceSnapshot();
          return hasCurrentPreviewFrame(state) && state.painted_generation !== priorPaint;
        }, "preview sync", 10000);
        timings.page_wasm.push(now() - wasmStarted);
        if (interaction) interaction.page_wasm.push({ round: round + 1, page, elapsed_ms: timings.page_wasm[round] });
        await setSelectedPage(firstPage, firstId);
      }
      performanceEvidence.rounds += 1;
      postAutomationProgress("round_complete", String(round));
    }

    // A rapidly superseded page request must not redirect the following edit
    // or allow an old async preview/diagnostic result to reclaim focus.
    if (pageCount > 1) {
      await command("set_page", { page: String(scenario.project.pages[1].name) });
      await command("set_page", { page: firstPage });
    } else {
      await selectWidgets(["p0_btn_43"]);
    }
    await setSelectedPage(firstPage, firstId);
    await propertyEdit(firstId, "最终状态", rounds + 100);
    const staleGuardOk = currentPage() === firstPage && (bridge.options.selected_ids || [])[0] === firstId;

    const stressCycles = Math.max(0, Number(scenario.stress_cycles || 0));
    phase = "stress";
    let rollbackChecks = 0;
    let originalText;
    for (let index = 0; index < stressCycles; index += 1) {
      // One five-operation block edits the page the block actually selected.
      const step = Math.floor(index / 5);
      const pageIndex = step % pageCount;
      const page = String(scenario.project.pages[pageIndex].name);
      const id = "p" + pageIndex + "_btn_" + (1 + step % (daily ? 43 : 99));
      if (index % 5 === 0 && pageCount === 1) await command("select", {ids: [firstId]});
      else if (index % 5 === 0) await command("set_page", { page: page });
      else if (index % 5 === 1) await command("select", { ids: [id] });
      else if (index % 5 === 2) await command("apply_properties", {
        target_page: page, target_ids: [id], target_widget_id: id,
        property_sequence: 1000 + index, interaction_id: "automation-stress-" + index,
        patch: { text: "压力 " + index },
      });
      else if (index % 5 === 3) await command("undo", {});
      else await command("redo", {});
      if (scaleMatrix) {
        const read = () => bridge.snapshot.pages[pageIndex].widgets.find(w => w.id === id)?.text;
        if (index % 5 === 1) originalText = read();
        if (index % 5 >= 2) {
          const expected = index % 5 === 3 ? originalText : "压力 " + (step * 5 + 2);
          await waitFor(() => read() === expected, "stress edit, undo and redo " + index);
          if (index % 5 === 4) rollbackChecks++;
        }
      }
      performanceEvidence.stress_cycles += 1;
    }
    const finalStarted = now();
    await frame();
    let snapshot;
    await waitFor(function () {
      snapshot = global.CanvasApp && global.CanvasApp.getPerformanceSnapshot
        ? global.CanvasApp.getPerformanceSnapshot() : {};
      return hasCurrentPreviewFrame(snapshot);
    }, "final WASM frame", 30000);
    monitorFrames = false;

    const bridgeTelemetry = bridge.getTelemetry ? bridge.getTelemetry() : {};
    const longFrames = frameDurations.filter(function (duration) { return duration > 33; }).length;
    const report = {
      ok: true,
      run_id: String(scenario.run_id || ""),
      elapsed_ms: Number((now() - started).toFixed(3)),
      cold_start_to_editable_ms: Number(coldStart.toFixed(3)),
      timings: Object.keys(timings).reduce(function (result, key) { result[key] = summarize(timings[key]); return result; }, {}),
      frontend: snapshot,
      bridge: bridgeTelemetry,
      backend: (bridge.uiProjection && bridge.uiProjection.runtime_metrics) || {},
      trace: await traceReport(),
      revision: bridge.revision,
      active_page: currentPage(),
      revision_continuous: Number(bridgeTelemetry.revision_discontinuities || 0) === 0,
      stale_guard_ok: staleGuardOk,
      data_arbitration_ok: dataArbitrationOk,
      ...(scaleMatrix ? { reorder_undo_ok: true, rollback_checks: rollbackChecks,
        final_frame_ms: now() - finalStarted, release, scale_matrix_version: 1 } : {}),
      browser_errors: browserErrors.slice(),
      rounds: performanceEvidence.rounds,
      stress_cycles: performanceEvidence.stress_cycles,
      fixture_page_widget_counts: fixturePageWidgetCounts,
      frame_count: frameDurations.length,
      daily: dailyEvidence,
      frame_phases: Object.fromEntries(Object.entries(framePhases).map(([name, samples]) => {
        const long = samples.filter(duration => duration > 33);
        return [name, {...summarize(samples), long_count: long.length, long_ratio: long.length / (samples.length || 1),
          excess_ms: Number(long.reduce((sum, duration) => sum + duration - 33, 0).toFixed(2))}];
      })),
      frame_p95_ms: Number(percentile(frameDurations, 0.95).toFixed(3)),
      long_frame_ratio: frameDurations.length ? Number((longFrames / frameDurations.length).toFixed(5)) : 1,
    };
    // Freeze the scored work and its frame history before additional input.
    if (interaction) report.interaction_checks = await runInteractionChecks(scenario, interaction);
    return report;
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
      }, async function (error) {
        const text = String((error && error.stack) || error);
        let diagnostics;
        try { diagnostics = failureDiagnostics(); }
        catch (diagnosticError) { diagnostics = { error: String(diagnosticError) }; }
        postAutomationProgress("failed", text);
        if (trace && diagnostics) diagnostics.trace = await traceReport();
        postAutomationResult({ ok: false, run_id: String(message.scenario.run_id || ""), error: text, diagnostics: diagnostics });
      });
    });
  }

  global.AgentGuiAutomation = Object.freeze({ run: run, version: 1 });
})(window);
