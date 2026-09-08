/* WebView2 release-acceptance surface.  It is deliberately absent in normal
 * editing sessions so production pages do not acquire a test-only API. */
(function (global) {
  "use strict";

  if (new URLSearchParams(global.location.search).get("automation") !== "1") return;

  const bridge = global.CanvasBridgeClient;
  const chrome = global.EditorChrome;
  const now = function () { return global.performance.now(); };

  function sleep(ms) {
    return new Promise(function (resolve) { global.setTimeout(resolve, ms); });
  }

  function frame() {
    return new Promise(function (resolve) { global.requestAnimationFrame(resolve); });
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
    return chrome.commandAsync(name, payload || {}).then(function (result) {
      if (!result || result.ok === false) throw new Error((result && result.error) || (name + " failed"));
      return result;
    });
  }

  function currentPage() {
    return String((bridge.options && bridge.options.page) || "");
  }

  function nodePoint(id) {
    const node = global.CanvasInteract && global.CanvasInteract.getNode(id);
    const stage = document.getElementById("stage");
    if (!node || !stage) throw new Error("No canvas node for " + id);
    const rect = stage.getBoundingClientRect();
    const scale = Number(stage.dataset.scale || 1);
    return {
      x: rect.left + (Number(node.x) + Math.max(2, Number(node.w) / 2)) * scale,
      y: rect.top + (Number(node.y) + Math.max(2, Number(node.h) / 2)) * scale,
    };
  }

  function pointer(target, type, x, y, options) {
    const init = Object.assign({
      bubbles: true, cancelable: true, clientX: x, clientY: y,
      pointerId: 917, pointerType: "mouse", isPrimary: true,
      button: 0, buttons: type === "pointerup" ? 0 : 1,
    }, options || {});
    target.dispatchEvent(new PointerEvent(type, init));
  }

  async function dragSelected(dx, dy) {
    const stage = document.getElementById("stage");
    const id = (bridge.options.selected_ids || [])[0];
    const point = nodePoint(id);
    pointer(stage, "pointerdown", point.x, point.y);
    pointer(global, "pointermove", point.x + dx, point.y + dy);
    pointer(global, "pointerup", point.x + dx, point.y + dy);
    await frame();
    await sleep(40);
  }

  async function resizeSelected(direction) {
    const handle = document.querySelector('.sel-handle[data-direction="' + direction + '"]');
    if (!handle) throw new Error("Missing resize handle " + direction);
    const rect = handle.getBoundingClientRect();
    const x = rect.left + rect.width / 2;
    const y = rect.top + rect.height / 2;
    pointer(handle, "pointerdown", x, y);
    pointer(global, "pointermove", x + 4, y + 4);
    pointer(global, "pointerup", x + 4, y + 4);
    await frame();
    await sleep(35);
  }

  async function setSelectedPage(page, id) {
    await command("set_page", { page: page });
    await waitFor(function () { return currentPage() === page; }, "page " + page);
    if (id) {
      await command("select", { ids: [id] });
      await waitFor(function () { return (bridge.options.selected_ids || [])[0] === id; }, "selection " + id);
    }
    await frame();
  }

  async function propertyEdit(id, value, sequence) {
    const page = currentPage();
    const field = document.querySelector('#props [name="text"]');
    const feedbackStarted = now();
    if (field) {
      field.dispatchEvent(new CompositionEvent("compositionstart", { bubbles: true }));
      field.value = value;
      field.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: value }));
      field.dispatchEvent(new CompositionEvent("compositionend", { bubbles: true, data: value }));
      await frame();
      const feedbackMs = now() - feedbackStarted;
      await sleep(170);
      const flushed = await chrome.flushPendingEdits();
      if (!flushed.ok) throw new Error(flushed.error || "property flush failed");
      await waitFor(function () { return bridge.revision > 0; }, "property revision");
      return { feedback_ms: feedbackMs };
    } else {
      await command("apply_properties", {
        target_page: page, target_ids: [id], target_widget_id: id,
        property_sequence: sequence, interaction_id: "automation-property-" + sequence,
        patch: { text: value },
      });
      return { feedback_ms: now() - feedbackStarted };
    }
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

  async function run(scenario) {
    scenario = scenario || {};
    if (!scenario.project || !Array.isArray(scenario.project.pages)) {
      throw new Error("Automation scenario must contain a project with pages");
    }
    const started = now();
    const timings = { property_feedback: [], property_commit: [], select: [], search: [], drag: [], resize: [], page_overlay: [], page_wasm: [], navigation: [] };
    const initialRevision = bridge.revision;
    await command("open_text", { text: JSON.stringify(scenario.project), discard: true });
    await waitFor(function () { return bridge.revision > initialRevision && currentPage(); }, "fixture load", 30000);
    const coldStart = now() - started;
    const pageCount = scenario.project.pages.length;
    const firstPage = String(scenario.project.initial_page || scenario.project.pages[0].name);
    const firstId = "p0_btn_42";
    await setSelectedPage(firstPage, firstId);

    const rounds = Math.max(1, Number(scenario.rounds || 1));
    for (let round = 0; round < rounds; round += 1) {
      let began = now();
      await command("select", { ids: [firstId] });
      await frame();
      timings.select.push(now() - began);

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

      began = now();
      await dragSelected(4, 3);
      timings.drag.push(now() - began);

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
      await command("select", { ids: multi });
      await frame();
      await dragSelected(2, 2);
      await setSelectedPage(firstPage, firstId);

      const nextIndex = (round + 1) % pageCount;
      const page = String(scenario.project.pages[nextIndex].name);
      began = now();
      await setSelectedPage(page, "p" + nextIndex + "_btn_42");
      timings.page_overlay.push(now() - began);
      const wasmStarted = now();
      await waitFor(function () {
        const mode = document.getElementById("preview-mode");
        return !mode || !/同步中/.test(mode.textContent || "");
      }, "preview sync", 10000);
      timings.page_wasm.push(now() - wasmStarted);
      await setSelectedPage(firstPage, firstId);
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

    const operationCount = Object.keys(timings).reduce(function (total, key) { return total + timings[key].length; }, 0);
    const snapshot = global.CanvasApp && global.CanvasApp.getPerformanceSnapshot
      ? global.CanvasApp.getPerformanceSnapshot() : {};
    return {
      ok: true,
      elapsed_ms: Number((now() - started).toFixed(3)),
      cold_start_to_editable_ms: Number(coldStart.toFixed(3)),
      timings: Object.keys(timings).reduce(function (result, key) { result[key] = summarize(timings[key]); return result; }, {}),
      frontend: snapshot,
      bridge: bridge.getTelemetry ? bridge.getTelemetry() : {},
      backend: (bridge.uiProjection && bridge.uiProjection.runtime_metrics) || {},
      revision: bridge.revision,
      revision_continuous: bridge.revision >= initialRevision,
      stale_guard_ok: staleGuardOk,
      stress_cycles: stressCycles,
      long_frame_ratio: operationCount ? Number(((snapshot.long_frames || 0) / operationCount).toFixed(5)) : 0,
    };
  }

  global.AgentGuiAutomation = Object.freeze({ run: run, version: 1 });
})(window);
