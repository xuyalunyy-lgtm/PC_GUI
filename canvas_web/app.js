/* Instant canvas application entry */
(function () {
  "use strict";

  const roots = {
    stageWrap: document.getElementById("stage-wrap"),
    stage: document.getElementById("stage"),
    screen: document.getElementById("screen"),
    assist: document.getElementById("assist"),
    selection: document.getElementById("selection"),
    banner: document.getElementById("banner"),
    canvas: document.getElementById("lvgl-canvas"),
    pageSnapshot: document.getElementById("page-snapshot"),
    previewMode: document.getElementById("preview-mode"),
    retryPreview: document.getElementById("retry-preview"),
    artboardRenderer: document.getElementById("artboard-renderer"),
    perfTelemetry: document.getElementById("perf-telemetry"),
    assetTelemetry: document.getElementById("asset-telemetry"),
    assetDialog: document.getElementById("asset-diag-dialog"),
    assetBody: document.getElementById("asset-diag-body"),
  };

  let lastAssetDiag = null;
  const perfStats = { overlay_ms: 0, wasm_ms: 0, compile_ms: 0, long_frames: 0, delta_count: 0 };
  const perfSamples = { overlay_ms: [], wasm_ms: [], compile_ms: [] };

  function recordPerformance(name, elapsed) {
    const value = Math.max(0, Number(elapsed) || 0);
    perfStats[name] = value;
    if (perfSamples[name]) {
      perfSamples[name].push(value);
      if (perfSamples[name].length > 120) perfSamples[name].shift();
    }
    if (value > 16.7) perfStats.long_frames += 1;
    if (!roots.perfTelemetry) return;
    const parts = [
      "编辑 " + (perfStats.overlay_ms || 0).toFixed(1) + "ms",
      "LVGL " + (perfStats.wasm_ms || 0).toFixed(1) + "ms",
    ];
    if (perfStats.compile_ms) parts.push("编译 " + perfStats.compile_ms.toFixed(0) + "ms");
    if (perfStats.delta_count) parts.push("Δ" + perfStats.delta_count);
    roots.perfTelemetry.textContent = parts.join(" · ");
    const diag = previewRuntime && previewRuntime.getDiagnostics && previewRuntime.getDiagnostics();
    roots.perfTelemetry.title = "最近耗时；长帧 " + perfStats.long_frames
      + (diag ? ("；全量 " + (diag.full_rebuild_count || 0)
        + " / 增量 " + (diag.incremental_apply_count || 0)
        + " / delta " + (diag.delta_apply_count || 0)
        + " / 丢弃 " + (diag.discarded_requests || 0)
        + " / host重建 " + (diag.host_recreate_count || 0)) : "");
  }

  function percentile(values, p) {
    if (!values || !values.length) return 0;
    const sorted = values.slice().sort(function (a, b) { return a - b; });
    const rank = (sorted.length - 1) * p;
    const lo = Math.floor(rank);
    const hi = Math.min(sorted.length - 1, lo + 1);
    return sorted[lo] + (sorted[hi] - sorted[lo]) * (rank - lo);
  }

  function getPerformanceSnapshot() {
    return {
      overlay_ms: {
        count: perfSamples.overlay_ms.length,
        last: perfStats.overlay_ms,
        p50: percentile(perfSamples.overlay_ms, 0.5),
        p95: percentile(perfSamples.overlay_ms, 0.95),
      },
      wasm_ms: { last: perfStats.wasm_ms, p50: percentile(perfSamples.wasm_ms, 0.5), p95: percentile(perfSamples.wasm_ms, 0.95) },
      compile_ms: { last: perfStats.compile_ms, p50: percentile(perfSamples.compile_ms, 0.5), p95: percentile(perfSamples.compile_ms, 0.95) },
      long_frames: perfStats.long_frames,
      delta_count: perfStats.delta_count,
      requested_generation: requestedFrame ? requestedFrame.generation : NaN,
      painted_generation: paintedFrame ? paintedFrame.generation : NaN,
      painted_document_revision: paintedFrame ? paintedFrame.target.documentRevision : NaN,
      painted_runtime_revision: paintedFrame ? paintedFrame.target.runtimeRevision : -1,
      painted_page: paintedFrame ? paintedFrame.target.page : null,
      painted_resource_scope: paintedFrame ? paintedFrame.target.resourceScope : null,
      painted_lvgl_release: paintedFrame ? previewRuntime?.lvglRelease : null,
      scene_document_revision: previewTarget.documentRevision,
      scene_runtime_revision: previewTarget.runtimeRevision,
      scene_page: previewTarget.page,
      scene_resource_scope: previewTarget.resourceScope,
      scene_lvgl_release: previewTarget.release,
      frame_current: hasCurrentWasmFrame(),
    };
  }

  /** True when the pixels on screen are the LVGL frame of the current document, page and resources. */
  function isPreviewFrameCurrent(state = getPerformanceSnapshot()) {
    const revision = window.CanvasBridgeClient.revision;
    return state.frame_current === true
      && Number.isFinite(state.requested_generation)
      && state.painted_generation === state.requested_generation
      && state.painted_document_revision === revision
      && state.scene_document_revision === revision
      && state.painted_runtime_revision === state.scene_runtime_revision
      && state.painted_page === state.scene_page
      && state.painted_lvgl_release === state.scene_lvgl_release
      && state.painted_resource_scope === state.scene_resource_scope;
  }

  function formatBytes(n) {
    const value = Number(n) || 0;
    if (value < 1024) return value + " B";
    if (value < 1024 * 1024) return (value / 1024).toFixed(1) + " KB";
    return (value / (1024 * 1024)).toFixed(2) + " MB";
  }

  function updateAssetTelemetry(diag) {
    lastAssetDiag = diag || null;
    const el = roots.assetTelemetry;
    if (!el) return;
    if (!diag) {
      el.textContent = "资源 —";
      el.dataset.state = "";
      el.title = "暂无资源遥测";
      return;
    }
    const hitPct = Math.round((diag.hit_rate || 0) * 100);
    el.textContent = "资源 " + (diag.count || 0)
      + " · 命中 " + hitPct + "%"
      + " · " + formatBytes(diag.host_asset_bytes || diag.bytes || 0)
      + " · " + Math.round(diag.last_load_ms || 0) + "ms"
      + " · heap " + formatBytes(diag.wasm_heap_bytes || 0);
    const hasError = (diag.errors || []).length > 0;
    el.dataset.state = hasError ? "error" : "ok";
    const errLine = hasError
      ? (diag.errors[diag.errors.length - 1].path || "") + " · " + (diag.errors[diag.errors.length - 1].stage || "") + " · " + (diag.errors[diag.errors.length - 1].message || "")
      : "无错误";
    el.title = "点击查看详情\n命中 " + (diag.hits || 0) + " / 未命中 " + (diag.misses || 0)
      + "\n缓存 " + formatBytes(diag.host_asset_bytes || 0)
      + "\nWASM heap " + formatBytes(diag.wasm_heap_bytes || 0)
      + "\n最近错误: " + errLine;
  }

  function showAssetDiagnostics() {
    if (!roots.assetDialog || !roots.assetBody) return;
    const diag = lastAssetDiag || (previewRuntime && previewRuntime.getAssetDiagnostics && previewRuntime.getAssetDiagnostics());
    if (!diag) {
      roots.assetBody.textContent = "暂无缓存数据。";
    } else {
      const lines = [];
      lines.push("条目: " + diag.count + "  命中率: " + Math.round((diag.hit_rate || 0) * 100) + "%  命中/未命中: " + diag.hits + "/" + diag.misses);
      lines.push("缓存字节: " + formatBytes(diag.host_asset_bytes || diag.bytes) + "  最近加载: " + Math.round(diag.last_load_ms || 0) + " ms  abort: " + (diag.abort_count || 0));
      lines.push("WASM heap: " + formatBytes(diag.wasm_heap_bytes || 0));
      lines.push("");
      lines.push("— 缓存表 —");
      (diag.entries || []).forEach(function (item) {
        lines.push("[" + item.type + "] " + item.path
          + "  " + formatBytes(item.size)
          + "  hits=" + item.hits
          + "  " + item.status
          + (item.load_ms ? ("  " + item.load_ms + "ms") : "")
          + (item.error ? ("  ! " + item.error) : ""));
      });
      if ((diag.errors || []).length) {
        lines.push("");
        lines.push("— 错误 —");
        diag.errors.forEach(function (err) {
          lines.push((err.path || "") + " · " + (err.stage || "") + " · " + (err.message || ""));
        });
      }
      roots.assetBody.textContent = lines.join("\n");
    }
    if (typeof roots.assetDialog.showModal === "function") roots.assetDialog.showModal();
    else roots.assetDialog.setAttribute("open", "open");
  }

  let scene = null;
  let sceneResourceScope = "";
  let domLayersDeferred = false;
  let previewRuntime = null;
  let previewBackend = "dom";
  let wasmStartPromise = null;
  let wasmReady = false;
  // Delay initial loading until the document declares its SDK. Automation starts
  // loading explicitly, after installing the fixture and measuring the overlay.
  let wasmEnabled = new URLSearchParams(window.location.search).get("defer_wasm") !== "1";
  const kernelScripts = new Map([
    ["8.4.0", "/preview_wasm/dist/lvgl8/lvgl_preview.js"],
    ["9.5.0", "/preview_wasm/dist/lvgl_preview.js"],
  ]);
  let previewTarget = { documentRevision: NaN, runtimeRevision: -1, page: "", scenePage: "", resourceScope: "", runMode: false, runEpoch: 0 };
  let requestedFrame = null;
  let paintedFrame = null;
  let fontRetryTimer = 0;
  // Pointer, keyboard and encoder state between a press and its release.
  const runInput = window.CanvasRunInput.create({
    runtime: () => previewRuntime,
    lvgl: () => window.LvglPreviewRuntime,
    paintedFrame: () => paintedFrame,
    canUseInput: () => canUseWasmInput(),
    resume: () => resumeWasmProgram(),
    bridge: () => window.CanvasBridgeClient,
    encoderToggle: document.getElementById("encoder-mode"),
    setFocusedWidget: (id, editing) => window.ProjectTools?.setFocusedWidget?.(id, editing),
    dialogOpen: () => !!document.querySelector("dialog[open]"),
  });

  function canvasPage(options, page) {
    const scope = options.edit_scope;
    return scope && scope.kind === "component" ? "component:" + scope.name : page;
  }

  function targetMatchesBridge(target) {
    const bridge = window.CanvasBridgeClient;
    const options = bridge.options || {};
    return options.wasm_preview !== false && target.documentRevision === bridge.revision
      && target.release === (options.lvgl_release || "9.5.0")
      && target.document === bridge.snapshot
      && (!options.page || target.page === String(options.page))
      && target.scenePage === canvasPage(options, target.page)
      && target.runMode === !!options.run_mode && target.runEpoch === (options.run_epoch ?? 0)
      && target.resourceScope === String(options.asset_context_token || "");
  }

  function isCurrentRequest(frame) {
    return frame === requestedFrame && frame.target === previewTarget && targetMatchesBridge(frame.target);
  }

  function hasCurrentWasmFrame() {
    return !!(paintedFrame && isCurrentRequest(paintedFrame) && paintedFrame.settled && !roots.canvas.hidden
      && runInput.valueSequence() <= paintedFrame.inputSequence);
  }

  function hasPaintedWasmFrame() {
    // Keep actual pixels during edits/migration, but never overlay a frame
    // from another document or page onto the active canvas.
    const bridge = window.CanvasBridgeClient;
    // Replacements sent as patches change both revision and scope; a
    // same-document migration changes only scope until its frame arrives.
    return !!(paintedFrame && bridge.snapshot === paintedFrame.target.document
      && paintedFrame.target.release === previewTarget.release
      && previewRuntime?.lvglRelease === previewTarget.release
      && canvasPage(bridge.options, previewTarget.page) === previewTarget.page
      && paintedFrame.target.scenePage === paintedFrame.target.page
       && (paintedFrame.target.page === String(bridge.options.page || previewTarget.page)
         || (bridge.options.run_mode && paintedFrame.target.runMode && bridge.snapshot.overlays?.some(o => o.kind === "bar")
           && paintedFrame.target.resourceScope === String(bridge.options.asset_context_token || "")))
      && (paintedFrame.target.resourceScope === String(bridge.options.asset_context_token || "")
        || paintedFrame.target.documentRevision === bridge.revision));
  }

  function canEditWasmFrame() {
    if (roots.pageSnapshot && !roots.pageSnapshot.hidden) {
      // An edit needs live DOM feedback while the real page is loading.
      snapshotPage = null;
      syncPreviewChrome();
    }
    return hasPaintedWasmFrame() && paintedFrame.target.resourceScope
      === String(window.CanvasBridgeClient.options.asset_context_token || "");
  }

  function canUseWasmInput() {
    return !!(wasmReady && previewTarget.runMode && paintedFrame && !roots.canvas.hidden
      && previewRuntime?.lvglRelease === previewTarget.release
      && targetMatchesBridge(paintedFrame.target) && previewRuntime?.canReceiveInput()
      && previewRuntime.generation === paintedFrame.generation);
  }

  function canApplyWasmFrame(frame) {
    // A program compiled from an intermediate echo may carry an older
    // absolute value than the one the user just committed in LVGL.
    return !runInput.busy() && !previewRuntime?.hasPressedInput()
      && runInput.valueSequence() <= frame.inputSequence;
  }

  let lastSelectionAt = -Infinity;
  let pageSelection = null;
  // Bound the combined wait for decoding and replay, including missing
  // projections and windows where animation frames have been suspended.
  // A new page can use 60 ms to install the first selection. Leave room for
  // a follow-up click and its paint without extending this cap per click.
  const pageSelectionBudget = 112;
  window.CanvasBridgeClient.onSelectionStart = message => {
    lastSelectionAt = performance.now();
    // On a newly installed page the tree and inspector may still be mounting.
    // The click is not ready to paint until its own projection has arrived.
    if (previewTarget.runMode || !paintedFrame || paintedFrame.target.page === previewTarget.page) return;
    const request = message.payload?.request_id;
    const interaction = message.intent?.interaction_id;
    if (request != null || interaction != null) {
      pageSelection = {
        request, interaction,
        deadline: pageSelection?.deadline ?? lastSelectionAt + pageSelectionBudget,
        decode: pageSelection?.decode,
      };
    }
  };
  // A direct canvas click competes with the incoming page transfer as well
  // as its JSON parsing. Commands can fetch concurrently. If a click starts
  // after the fetch, check again before decoding, using the same deadline.
  window.CanvasBridgeClient.beforePreviewFetch = () => {
    if (pageSelection?.interaction != null) return waitForInspectorPaint();
  };
  window.CanvasBridgeClient.beforePreviewDecode = waitForInspectorPaint;
  function waitForInspectorPaint() {
    const selection = pageSelection;
    if (!selection) return;
    const remaining = selection.deadline - performance.now();
    if (remaining <= 0) return;
    if (!selection.decode) {
      const decode = selection.decode = {};
      decode.ready = new Promise(resolve => {
        const timeout = setTimeout(resolve, Math.ceil(remaining));
        decode.release = () => {
          clearTimeout(timeout);
          resolve();
        };
      });
    }
    return selection.decode.ready;
  }
  window.CanvasBridgeClient.onSelectionProjection = changes => {
    const selection = pageSelection;
    if (!selection || (selection.request != null
      ? selection.request !== changes.command_result?.request_id
      : selection.interaction !== changes.selection_interaction_id)) return;
    // A frame callback runs before paint. Queue the release after the frame
    // so the next click can share this wait instead of racing JSON parsing.
    window.requestAnimationFrame(() => setTimeout(() => {
      if (selection !== pageSelection) return;
      pageSelection = null;
      selection.decode?.release();
      const frame = requestedFrame;
      if (frame?.waitingForSelection && isCurrentRequest(frame)) {
        clearTimeout(frame.waitingForSelection);
        frame.waitingForSelection = null;
        resumeWasmProgram();
      }
    }, 0));
  };

  function canApplyDelta(frame) {
    const delta = frame.delta;
    return delta && delta.generation === frame.generation
      && (delta.kind === "hot" || delta.kind === "resource")
      && paintedFrame && paintedFrame.target.page === frame.target.page
      && paintedFrame.target.runEpoch === frame.target.runEpoch
      && paintedFrame.target.runMode === frame.target.runMode
      && paintedFrame.target.release === frame.target.release
      && paintedFrame.target.resourceScope === frame.target.resourceScope
      && paintedFrame.target.document === frame.target.document
      && delta.base_generation === paintedFrame.generation && previewRuntime.generation === delta.base_generation;
  }

  // A burst of edits can advance the bridge past the last painted generation.
  // Indexed edits share the immutable handle table and unchanged op objects.
  // Recover just the final absolute values instead of rebuilding the page.
  function rebaseIndexedEdits(program, delta) {
    if (!delta?.indexed || delta.kind !== "hot" || !Number.isFinite(delta.base_generation)
        || previewTarget.runMode || !paintedFrame?.settled
        || delta.base_generation <= paintedFrame.generation || delta.base_generation >= program.generation
        || previewRuntime?.generation !== paintedFrame.generation) return delta;
    const previous = paintedFrame.program;
    if (!program.handles || program.handles !== previous.handles
        || program.ops.length !== previous.ops.length) return delta;
    const ops = [];
    for (let i = 0; i < program.ops.length; ++i) {
      const op = program.ops[i];
      const old = previous.ops[i];
      if (op === old) continue;
      if (op.op !== old.op || op.handle !== old.handle) return delta;
      if (op.op === "reset" || op.op === "begin_page") continue;
      if (op.op !== "set_geometry" && op.op !== "set_text") return delta;
      ops.push(op);
    }
    return { ...delta, base_generation: paintedFrame.generation, ops };
  }

  function waitForSelectionPaint(frame) {
    if (frame.target.runMode || (!frame.retryPending && canApplyDelta(frame))) return 0;
    const now = performance.now();
    if (pageSelection && paintedFrame?.target.page !== frame.target.page) {
      // A dropped acknowledgement, a hidden tab or repeated clicks must
      // never postpone a full rebuild indefinitely.
      frame.selectionDeadline ??= pageSelection.deadline;
      return Math.max(0, frame.selectionDeadline - now);
    }
    if (lastSelectionAt + 16 <= now) return 0;
    frame.selectionDeadline ??= lastSelectionAt + (paintedFrame?.target.page === frame.target.page ? 16 : 32);
    return Math.max(0, Math.min(lastSelectionAt + 16, frame.selectionDeadline) - now);
  }

  function resumeWasmProgram() {
    const frame = requestedFrame;
    if (!wasmReady || !frame || !isCurrentRequest(frame) || !canApplyWasmFrame(frame) || frame.applying) return;
    if (frame.waitingForSelection || (!frame.retryPending && (paintedFrame === frame || frame.failed))) return;
    const remaining = waitForSelectionPaint(frame);
    if (remaining > 0) {
      frame.waitingForSelection = setTimeout(() => {
        frame.waitingForSelection = null;
        if (requestedFrame === frame) resumeWasmProgram();
      }, Math.ceil(remaining));
      return;
    }
    applyWasmProgram(frame, !!frame.retryPending);
  }

  // One visual placeholder for dense design pages. It never owns events,
  // edits or a WASM generation. Every page switch increments BOTH counters
  // by one, so an intervening locale, state or runtime change invalidates it.
  let snapshotPage = null;
  function rememberPage(next) {
    const bitmap = roots.pageSnapshot, canvas = roots.canvas, old = previewTarget;
    if (!bitmap) return;
    const adjacent = old.page !== next.page && old.scenePage === old.page && next.scenePage === next.page
      && old.defaultState && next.defaultState && !old.runMode && !next.runMode
      && old.wasmPreview && next.wasmPreview && old.release === next.release
      && old.document === next.document && old.documentRevision === next.documentRevision
      && old.resourceScope === next.resourceScope && old.runEpoch + 1 === next.runEpoch
      && old.runtimeRevision >= 0 && old.runtimeRevision + 1 === next.runtimeRevision;
    if (adjacent && snapshotPage === next.page) return;
    snapshotPage = null;
    if (!adjacent || !paintedFrame?.settled || paintedFrame.target !== old || paintedFrame !== requestedFrame
        || canvas.hidden || window.CanvasInteract.drag || paintedFrame.edited || scene?.nodes?.length < 160
        || !canvas.width || !canvas.height || canvas.width * canvas.height > 262144) {
      if (bitmap.width) bitmap.width = 0;
      return;
    }
    // Limit the backing store to 1 MiB of RGBA. Never copy the active
    // canvas back into the runtime, which may already be drawing a new page.
    bitmap.width = canvas.width;
    bitmap.height = canvas.height;
    const context = bitmap.getContext("2d");
    if (!context) return;
    context.drawImage(canvas, 0, 0);
    snapshotPage = old.page;
  }

  function updatePreviewTarget(documentRevision, nextScene) {
    const bridge = window.CanvasBridgeClient;
    const options = bridge.options || {};
    const page = String(options.page || (nextScene && nextScene.page) || previewTarget.page);
    const scenePage = canvasPage(options, page);
    const resourceScope = String(options.asset_context_token || "");
    const runMode = !!options.run_mode;
    const runEpoch = options.run_epoch ?? 0;
    const wasmPreview = options.wasm_preview !== false;
    const release = options.lvgl_release || "9.5.0";
    const changeKernel = previewTarget.release !== release;
    const sameContext = !changeKernel && previewTarget.wasmPreview === wasmPreview && previewTarget.documentRevision === documentRevision
      && previewTarget.document === bridge.snapshot
      && previewTarget.page === page && previewTarget.scenePage === scenePage && previewTarget.resourceScope === resourceScope;
    const sameInputContext = sameContext && previewTarget.runMode === runMode && previewTarget.runEpoch === runEpoch;
    const previousRuntime = sameContext ? previewTarget.runtimeRevision : -1;
    const revision = nextScene && String(nextScene.page) === scenePage ? nextScene.runtime_revision : undefined;
    if (Number.isFinite(revision) && revision < previousRuntime) return false;
    const runtimeRevision = Number.isFinite(revision) ? revision : previousRuntime;
    if (sameInputContext && runtimeRevision === previousRuntime) return true;
    const next = { document: bridge.snapshot, documentRevision, runtimeRevision, page, scenePage, resourceScope,
      runMode, runEpoch, wasmPreview, release, defaultState: options.default_preview_state === true };
    rememberPage(next);
    requestedFrame = null;
    if (!sameInputContext) {
      pageSelection?.decode?.release();
      pageSelection = null;
      runInput.resetContext(options.run_input_sequence ?? 0);
    }
    previewTarget = next;
    if (changeKernel) {
      if (window.CanvasInteract.drag?.mode === "wasm_pointer") window.CanvasInteract.cancelDrag();
      retireKernel();
      if (wasmPreview && wasmEnabled) tryStartWasmPreview();
    }
    if (fontRetryTimer) {
      clearTimeout(fontRetryTimer);
      fontRetryTimer = 0;
    }
    if (!wasmPreview) {
      paintedFrame = null;
      if (wasmReady) previewRuntime.cancelPendingApply();
      setPreviewMode("DOM 布局预览；请用原生模拟器验证目标 LVGL", "dom");
    } else if (scenePage !== page) {
      if (wasmReady) previewRuntime.cancelPendingApply();
      setPreviewMode("DOM 近似预览（编辑组件）", "dom");
    } else if (wasmReady) {
      previewRuntime.cancelPendingApply();
      if (!(options.run_mode && hasPaintedWasmFrame())) {
        setPreviewMode("正在同步预览…", "syncing");
      } else {
        syncPreviewChrome();
      }
    } else {
      syncPreviewChrome();
    }
    return true;
  }

  function hasFontWarnings(warnings) {
    return (warnings || []).some(function (item) {
      return /字体/.test(String(item && item.message || ""));
    });
  }

  function scheduleFontRetry(frame) {
    clearTimeout(fontRetryTimer);
    fontRetryTimer = setTimeout(function () {
      fontRetryTimer = 0;
      if (!isCurrentRequest(frame)) return;
      frame.retryPending = true;
      resumeWasmProgram();
    }, 250);
  }

  /**
   * 只有已经 paint 过的 LVGL 帧才盖住 DOM。
   * candidate host 在 SYNCING/load_font 前就已创建；若仅看 host，首帧会只剩布局虚线（p1）。
   */
  function syncPreviewChrome() {
    const wantWasm = previewBackend === "wasm" || previewBackend === "syncing";
    const wasmLayer = wantWasm && hasPaintedWasmFrame();
    const showSnapshot = !wasmLayer && previewBackend === "syncing" && snapshotPage === previewTarget.page;
    if (roots.pageSnapshot) roots.pageSnapshot.hidden = !showSnapshot;
    const overlay = wasmLayer || showSnapshot;
    const renderer = wasmLayer ? "WASM" : showSnapshot ? "快照" : "DOM";
    if (roots.artboardRenderer && roots.artboardRenderer.textContent !== renderer) roots.artboardRenderer.textContent = renderer;
    if (roots.screen) {
      const fallback = overlay ? "overlay" : "dom";
      if (roots.screen.dataset.previewFallback !== fallback) {
        roots.screen.dataset.previewFallback = fallback;
        window.CanvasRenderer.updateScreenBackground(roots.screen, scene?.screen);
      }
      if (roots.screen.classList.contains("is-dom-approx") === overlay) {
        roots.screen.classList.toggle("is-dom-approx", !overlay);
      }
    }
    if (roots.canvas && roots.canvas.hidden === wasmLayer) {
      roots.canvas.hidden = !wasmLayer;
      // A quick return can reveal the previous frame without a new apply.
      if (wasmLayer) previewRuntime?.wake?.();
    }
    if (domLayersDeferred && scene && (!wasmLayer || !window.CanvasBridgeClient.options.run_mode)
        && scene.page === previewTarget.scenePage && sceneResourceScope === previewTarget.resourceScope) {
      window.CanvasRenderer.paintScene(scene, roots);
      domLayersDeferred = false;
    }
  }

  function setPreviewMode(label, kind, severity = "") {
    if (window.CanvasBridgeClient.options.wasm_preview === false) {
      label = "DOM 布局预览；请用原生模拟器验证目标 LVGL";
      kind = "dom";
      severity = "";
    }
    previewBackend = kind || "dom";
    if (roots.retryPreview) roots.retryPreview.hidden = !(severity && (kind === "dom" || severity === "error"));
    if (roots.previewMode) {
      roots.previewMode.textContent = label;
      roots.previewMode.dataset.kind = previewBackend;
      roots.previewMode.dataset.severity = severity;
      roots.previewMode.title = label;
    }
    syncPreviewChrome();
  }

  function paintSceneKeepingWasm(nextScene, leafEdits) {
    const started = performance.now();
    scene = nextScene;
    scene.document_revision = previewTarget.documentRevision;
    sceneResourceScope = previewTarget.resourceScope;
    window.CanvasInteract.setScene(scene);
    domLayersDeferred = !!(window.CanvasBridgeClient.options.run_mode && roots.canvas
      && !roots.canvas.hidden && hasPaintedWasmFrame());
    if (leafEdits && !domLayersDeferred) {
      window.CanvasRenderer.paintChangedNodes(scene, roots, leafEdits);
    } else {
      window.CanvasRenderer.paintScene(scene, roots, domLayersDeferred);
    }
    recordPerformance("overlay_ms", performance.now() - started);
  }

  /** Canvas messages alone own the authoritative scene and preview target. */
  function ingestScene(nextScene, options) {
    const opts = options || {};
    const bridge = window.CanvasBridgeClient;
    const revision = opts.documentRevision == null ? bridge.revision : Number(opts.documentRevision);
    if (revision !== bridge.revision || !updatePreviewTarget(revision, nextScene)) return;
    if (!nextScene || previewTarget.scenePage !== String(nextScene.page)) {
      refreshFromSnapshot();
      return;
    }
    paintSceneKeepingWasm(nextScene, opts.leafEdits);
    if (!opts.skipWasm && nextScene.preview_program) {
      requestWasmProgram(nextScene.preview_program, nextScene.preview_delta, nextScene.runtime_revision ?? -1,
        bridge.options.run_input_sequence ?? 0);
    }
    resumeWasmProgram();
  }

  function refreshFromSnapshot() {
    const bridge = window.CanvasBridgeClient;
    if (!bridge.snapshot) return;
    paintSceneKeepingWasm(
      window.CanvasRenderer.buildSceneFromSnapshot(bridge.snapshot, bridge.options)
    );
    if (!wasmEnabled && previewTarget.scenePage === previewTarget.page && previewBackend !== "wasm" && previewBackend !== "syncing") {
      setPreviewMode("DOM 近似预览（非真实 LVGL）", "dom");
    }
  }

  function retireKernel() {
    const previous = previewRuntime;
    previewRuntime = null;
    paintedFrame = null;
    wasmReady = false;
    wasmStartPromise = null;
    // A trapped module may also reject its own destructor.
    try { previous?.destroy(); } catch (error) { console.warn("LVGL cleanup", error); }
    updateAssetTelemetry(null);
  }

  function tryStartWasmPreview() {
    wasmEnabled = true;
    if (wasmStartPromise) return wasmStartPromise;
    const release = previewTarget.release;
    if (!release) return Promise.resolve();
    const scriptUrl = kernelScripts.get(release);
    const unavailable = () => setPreviewMode("LVGL " + release + " 内核不可用 · 近似布局", "dom", "warning");
    if (!window.LvglPreviewRuntime || !roots.canvas || !scriptUrl) {
      unavailable();
      return Promise.resolve();
    }
    setPreviewMode("正在加载 LVGL " + release + "…", "loading");
    const runtime = new window.LvglPreviewRuntime({
      canvas: roots.canvas,
      scriptUrl, lvglRelease: release,
      onFrameError(error) {
        if (previewRuntime !== runtime) return;
        const frame = requestedFrame;
        retireKernel();
        setPreviewMode("LVGL 帧异常 · 近似布局", "dom", "error");
        if (roots.previewMode) roots.previewMode.title = String(error?.message || error);
        if (!frame || !isCurrentRequest(frame)) return;
        // Only retry once per generation. A fresh instance needs the whole
        // program, never an incremental delta against the crashed instance.
        if (frame.restarted) {
          frame.failed = true;
          return;
        }
        requestedFrame = { target: frame.target, generation: frame.generation, program: frame.program,
          inputSequence: frame.inputSequence, restarted: true, settled: false, failed: false };
        tryStartWasmPreview();
      },
      // Don't run the old page's timers and blit behind the first selection.
      // Live previews and same-page edits keep their normal animation loop.
      shouldTick: () => previewTarget.runMode || !roots.canvas.hidden || !paintedFrame
        || paintedFrame.target.page === previewTarget.page,
      onEvents: function (events) {
        if (previewRuntime === runtime && canUseWasmInput()) runInput.dispatchEvents(events, paintedFrame);
      },
      onAssets: function (diag) {
        if (previewRuntime === runtime) updateAssetTelemetry(diag);
      },
    });
    previewRuntime = runtime;
    wasmStartPromise = runtime.load().catch(() => false).then(function (ok) {
      // Even an 8→9→8 round trip may complete its first load last.
      if (runtime !== previewRuntime) {
        runtime.destroy();
        return;
      }
      if (!ok || runtime.lvglRelease !== release) {
        retireKernel();
        unavailable();
      } else {
        wasmReady = true;
        if (requestedFrame && isCurrentRequest(requestedFrame)) resumeWasmProgram();
        else if (previewTarget.scenePage === previewTarget.page) setPreviewMode("LVGL " + release + " · 等待预览帧", "loading");
      }
    });
    return wasmStartPromise;
  }

  function requestWasmProgram(program, delta, runtimeRevision, inputSequence) {
    if (window.CanvasBridgeClient.options.wasm_preview === false || !program || previewTarget.scenePage !== previewTarget.page
        || (program.lvgl_release || "9.5.0") !== previewTarget.release
        || String(program.resource_scope || "") !== previewTarget.resourceScope
        || (program.initial_page && String(program.initial_page) !== previewTarget.page)
        || !targetMatchesBridge(previewTarget)) return;
    if (Number.isFinite(runtimeRevision) && runtimeRevision > previewTarget.runtimeRevision) {
      updatePreviewTarget(previewTarget.documentRevision, { page: previewTarget.page, runtime_revision: runtimeRevision });
    } else if (runtimeRevision !== previewTarget.runtimeRevision) {
      return;
    }
    const generation = Number(program.generation);
    if (!Number.isFinite(generation) || (requestedFrame && (generation < requestedFrame.generation
        || (generation === requestedFrame.generation && !requestedFrame.failed)))) return;
    if (fontRetryTimer) {
      clearTimeout(fontRetryTimer);
      fontRetryTimer = 0;
    }
    requestedFrame = { target: previewTarget, generation, program, delta: rebaseIndexedEdits(program, delta),
      inputSequence, settled: false, failed: false };
    if (!previewRuntime && wasmEnabled) tryStartWasmPreview();
    resumeWasmProgram();
  }

  async function applyWasmProgram(frame, fontRetry) {
    if (!isCurrentRequest(frame)) return;
    frame.applying = true;
    frame.retryPending = false;
    const delta = frame.delta;
    const applyStarted = performance.now();
    const resetInput = paintedFrame && (paintedFrame.target.runEpoch !== frame.target.runEpoch
      || paintedFrame.target.runMode !== frame.target.runMode || paintedFrame.target.page !== frame.target.page);
    let deferred = false;
    const quietHotSync = frame.target.runMode && !resetInput && !fontRetry && delta?.kind === "hot"
      && hasPaintedWasmFrame() && !roots.canvas.hidden;
    if (!quietHotSync) setPreviewMode("正在同步 LVGL " + frame.target.release + "…", "syncing");
    try {
      const options = {
        isCurrent: () => isCurrentRequest(frame),
        canStart: () => canApplyWasmFrame(frame) && !waitForSelectionPaint(frame),
        onPaint: () => { if (isCurrentRequest(frame)) paintedFrame = frame; },
        retryFonts: fontRetry,
        yieldToUi: !frame.target.runMode,
        interactive: frame.target.runMode,
        runEpoch: window.CanvasBridgeClient.options.presentation_session,
        entering: frame.target.runMode && (!paintedFrame || !!resetInput),
        transition: resetInput && frame.target.runMode && paintedFrame?.target.runMode
          && paintedFrame.target.resourceScope === frame.target.resourceScope
          ? window.CanvasBridgeClient.options.transition : null,
        resetInput,
        allowToggleEcho: quietHotSync && paintedFrame.settled
          && paintedFrame.target.documentRevision === frame.target.documentRevision,
      };
      let result;
      if (!fontRetry && canApplyDelta(frame)) {
        result = await previewRuntime.applyDelta(delta, frame.program, options);
      } else {
        result = await previewRuntime.applyProgram(frame.program, options);
      }
      if (!isCurrentRequest(frame)) return;
      if (result?.mode === "deferred") {
        deferred = true;
        frame.retryPending = fontRetry;
        return;
      }
      recordPerformance("wasm_ms", performance.now() - applyStarted);
      if (!result || result.mode !== "wasm" || !(result.painted || result.retained)) {
        frame.failed = true;
        if (!hasPaintedWasmFrame()) setPreviewMode("DOM 近似预览（等待 LVGL 帧）", "dom");
        return;
      }
      // LVGL already owns these pixels and the in-flight toggle animation.
      if (result.retained) paintedFrame = frame;
      runInput.syncEncoder(frame);
      if (result.delta) perfStats.delta_count += 1;
      const warnings = result.warnings || [];
      if (!fontRetry && hasFontWarnings(warnings)) scheduleFontRetry(frame);
      else frame.settled = true;
      if (warnings.length) {
        setPreviewMode("LVGL " + frame.target.release + " · WASM · 部分资源缺失", "wasm", "warning");
        if (roots.previewMode) {
          const last = warnings[warnings.length - 1] || {};
          roots.previewMode.title = (last.asset ? (last.asset + " · ") : "")
            + (last.message || warnings.map(function (item) { return item.message || ""; }).filter(Boolean).join("\n"));
        }
        if (previewRuntime && previewRuntime.getAssetDiagnostics) {
          updateAssetTelemetry(previewRuntime.getAssetDiagnostics());
        }
      } else {
        setPreviewMode("LVGL " + frame.target.release + " · WASM", "wasm");
        if (previewRuntime && previewRuntime.getAssetDiagnostics) {
          updateAssetTelemetry(previewRuntime.getAssetDiagnostics());
        }
      }
    } catch (err) {
      if (!isCurrentRequest(frame)) return;
      frame.failed = true;
      recordPerformance("wasm_ms", performance.now() - applyStarted);
      if (hasPaintedWasmFrame()) {
        setPreviewMode("LVGL 同步失败 · 保留上一帧", "wasm", "error");
      } else {
        setPreviewMode("LVGL " + frame.target.release + " 同步失败 · 近似布局", "dom", "error");
      }
      if (roots.previewMode) roots.previewMode.title = String(err && err.message || err);
      if (window.console) console.error("LVGL preview", err);
    } finally {
      frame.applying = false;
      if (deferred) resumeWasmProgram();
    }
  }

  window.CanvasApp = {
    setRunTheme: name => canUseWasmInput() && previewRuntime.setTheme(name),
    runTheme: () => previewRuntime?._theme,
    setRunOverlay: (name, visible) => canUseWasmInput() && previewRuntime.setOverlay(name, visible),
    // Replays entry animations on the WASM frame; 0 means the DOM layer is what the user sees.
    replayEntries: items => (wasmReady && previewBackend !== "dom" && paintedFrame && !roots.canvas.hidden
      && previewRuntime && previewRuntime.generation === paintedFrame.generation
      && typeof previewRuntime.replayEntries === "function") ? previewRuntime.replayEntries(items) : 0,
    startWasmPreview: function () {
      return tryStartWasmPreview();
    },
    // After WASM starts, an unavailable or rebuilding host must not route a
    // click through the DOM path just because a newer program is pending.
    useWasmInput: function () {
      return wasmReady && previewTarget.scenePage === previewTarget.page && previewBackend !== "dom";
    },
    forwardRunPointer: (ev, phase, pt) => runInput.forwardPointer(ev, phase, pt),
    cancelRunPointer: () => runInput.cancelPointer(),
    beginTransientEdit: function (id) {
      if (!previewRuntime || !canEditWasmFrame() || !previewRuntime.beginTransientEdit) return false;
      paintedFrame.edited = true;
      return previewRuntime.beginTransientEdit(id);
    },
    updateTransientGeometry: function (id, patch) {
      if (!previewRuntime || !canEditWasmFrame() || !previewRuntime.setTransientGeometry) return false;
      return previewRuntime.setTransientGeometry(id, patch || {});
    },
    updateTransientGeometryBatch: function (updates) {
      if (!previewRuntime || !canEditWasmFrame() || !updates || !updates.length) return false;
      if (typeof previewRuntime.setTransientGeometryBatch === "function") {
        return !!previewRuntime.setTransientGeometryBatch(updates);
      }
      let changed = false;
      updates.forEach(function (item) {
        changed = window.CanvasApp.updateTransientGeometry(item.id, item.patch) || changed;
      });
      return changed;
    },
    commitTransientEdit: function (id) {
      return !!(previewRuntime && canEditWasmFrame() && previewRuntime.commitTransientEdit && previewRuntime.commitTransientEdit(id));
    },
    rollbackTransientEdit: function (id) {
      return !!(previewRuntime && canEditWasmFrame() && previewRuntime.rollbackTransientEdit && previewRuntime.rollbackTransientEdit(id));
    },
    previewTransientProperty: function (id, name, value, meta) {
      if (!previewRuntime || !canEditWasmFrame() || !previewRuntime.setTransientProperty) return false;
      return previewRuntime.setTransientProperty(id, name, value, meta || {});
    },
    recordPerformance: recordPerformance,
    getPerformanceSnapshot: getPerformanceSnapshot,
    isPreviewFrameCurrent: isPreviewFrameCurrent,
    getSceneSnapshot: function () {
      return scene ? {
        page: scene.page,
        document_revision: previewTarget.documentRevision,
        runtime_revision: previewTarget.runtimeRevision,
        selected_ids: (scene.selected_ids || []).slice(),
        nodes: (scene.nodes || []).map(function (node) {
          return { id: node.id, x: node.x, y: node.y, w: node.w, h: node.h, text: node.text, asset_url: node.asset_url };
        }),
      } : null;
    },
    previewPropertyPatch: function (id, patch, startGeometry) {
      if (!id || !patch || !scene) return false;
      const nodeMap = scene.__nodeById || new Map((scene.nodes || []).map(function (item) { return [item.id, item]; }));
      scene.__nodeById = nodeMap;
      const node = nodeMap.get(id);
      if (!node) return false;
      const previousGeometry = { x: node.x, y: node.y, w: node.w, h: node.h };
      let refreshSpatialIndex = false;
      const runtime = canEditWasmFrame() ? previewRuntime : null;
      if (runtime) paintedFrame.edited = true;
      let changed = false;
      Object.keys(patch).forEach(function (name) {
        const value = patch[name];
        if (["x", "y", "width", "height"].includes(name)) {
          const numeric = Number(value);
          if (Number.isFinite(numeric)) {
            if (runtime && (!runtime._transientEdits || !runtime._transientEdits[id])) {
              runtime.beginTransientEdit(id);
            }
            const geometry = {};
            if (name === "x") geometry.dx = numeric - (startGeometry || node).x;
            else if (name === "y") geometry.dy = numeric - (startGeometry || node).y;
            else if (name === "width") geometry.width = numeric;
            else geometry.height = numeric;
            changed = !!(runtime && runtime.setTransientGeometry(id, geometry)) || changed;
            if (name === "width") node.w = numeric;
            else if (name === "height") node.h = numeric;
            else node[name] = numeric;
            refreshSpatialIndex = true;
          }
        } else if (["bg_color", "text_color", "border_color", "border_width", "radius", "opa", "font_size", "font_family"].includes(name)) {
          node.style = Object.assign({}, node.style || {});
          node.style[name] = value;
        } else if (["text", "value", "min_value", "max_value", "checked", "visible", "locked"].includes(name)) {
          node[name] = value;
          if (name === "visible") {
            node.hidden = !value;
            refreshSpatialIndex = true;
          }
        }
        const applied = !["x", "y", "width", "height", "locked"].includes(name)
          && runtime && runtime.setTransientProperty
          ? runtime.setTransientProperty(id, name, value, node)
          : false;
        changed = applied || changed;
      });
      if (refreshSpatialIndex && window.CanvasInteract && window.CanvasInteract.updateSpatialNode) {
        window.CanvasInteract.updateSpatialNode(node, previousGeometry);
      }
      window.CanvasRenderer.updateInteraction(scene, roots, node);
      return changed;
    },
    updateSelection: function (ids) {
      if (!scene) return;
      const selected = scene.selected_ids || [];
      if (!Array.isArray(ids)) ids = [];
      if (selected.length !== ids.length || !selected.every((id, index) => id === ids[index])) {
        scene.selected_ids = ids.slice();
      }
      window.CanvasRenderer.updateSelectionOnly(scene, roots.selection);
    },
    fitCanvas: function () {
      if (!scene || !scene.screen || !window.CanvasRenderer) return;
      window.CanvasRenderer.setZoom("fit");
      window.CanvasRenderer.fitStage(roots.stage, scene.screen.width, scene.screen.height);
    },
    focusSelection: function () {
      const id = scene && scene.selected_ids && scene.selected_ids[0];
      const element = id && roots.screen && roots.screen.__widgetElements && roots.screen.__widgetElements.get(id);
      if (element && typeof element.scrollIntoView === "function") {
        element.scrollIntoView({ block: "center", inline: "center" });
        return true;
      }
      if (roots.stage && typeof roots.stage.scrollIntoView === "function") roots.stage.scrollIntoView({ block: "center", inline: "center" });
      return false;
    },
  };

  if (new URLSearchParams(window.location.search).get("automation") === "1") {
    window.CanvasApp.inspectPreview = function (x, y, widgetId) {
      if (!previewRuntime || !roots.canvas) return null;
      const context = roots.canvas.getContext("2d");
      return {
        runtime: previewRuntime.getDiagnostics(),
        framebuffer: paintedFrame && context ? Array.from(context.getImageData(x, y, 1, 1).data) : null,
        value: widgetId && canUseWasmInput() ? previewRuntime.getValue(widgetId) : null,
        scope: paintedFrame && paintedFrame.target.resourceScope,
        images: paintedFrame && paintedFrame.program.ops.filter(op => op.op === "load_image").map(op => op.asset),
      };
    };
  }
  window.addEventListener("blur", function () {
    runInput.cancel();
    resumeWasmProgram();
  });

  runInput.bind(window);
  if (roots.stage) {
    roots.stage.addEventListener("wheel", function (ev) {
      if (!canUseWasmInput()) return;
      const diff = ev.deltaY > 0 ? 1 : ev.deltaY < 0 ? -1 : 0;
      if (!diff) return;
      previewRuntime.addWheel(diff);
      ev.preventDefault();
    }, { passive: false });
  }

  window.CanvasBridgeClient.onLoad = function (_snapshot, revision, maybeScene) {
    ingestScene(maybeScene, { documentRevision: revision });
  };
  window.CanvasBridgeClient.onPatch = function (_ops, revision, _snapshot, maybeScene, sceneDelta) {
    if (maybeScene) {
      ingestScene(maybeScene, { documentRevision: revision });
      return;
    }
    const options = window.CanvasBridgeClient.options || {};
    const page = canvasPage(options, String(options.page || previewTarget.page));
    if (!scene || !sceneDelta || sceneDelta.kind !== "incremental"
        || (options.page && previewTarget.page !== String(options.page))
        || sceneResourceScope !== String(options.asset_context_token || "") || scene.page !== page) {
      ingestScene(null, { documentRevision: revision });
      return;
    }
    const remove = sceneDelta.remove_ids || [];
    const upsert = sceneDelta.upsert_nodes || [];
    const leavesOnly = sceneDelta.leaf_only && !domLayersDeferred && !options.run_mode && !remove.length
      && window.CanvasInteract.replaceSceneLeaves?.(scene, upsert);
    if (!leavesOnly && (remove.length || upsert.length)) {
      const nodes = scene.__nodeById || new Map((scene.nodes || []).map((node) => [node.id, node]));
      for (const id of remove) nodes.delete(id);
      for (const node of upsert) nodes.set(node.id, node);
      scene.nodes = Array.from(nodes.values());
      scene.__nodeById = nodes;
    }
    if (sceneDelta.screen) scene.screen = sceneDelta.screen;
    if (Number.isFinite(sceneDelta.runtime_revision)) scene.runtime_revision = sceneDelta.runtime_revision;
    if (sceneDelta.selected_ids) scene.selected_ids = sceneDelta.selected_ids.slice();
    ingestScene(scene, { documentRevision: revision, skipWasm: true, leafEdits: leavesOnly ? upsert : null });
  };
  window.CanvasBridgeClient.onPreviewProgram = function (message) {
    if (!message || Number(message.document_revision) !== previewTarget.documentRevision
        || (message.lvgl_release && message.lvgl_release !== previewTarget.release)
        || String(message.page || "") !== previewTarget.page || !targetMatchesBridge(previewTarget)) return;
    const runtimeRevision = message.runtime_revision == null ? -1 : Number(message.runtime_revision);
    if (runtimeRevision < previewTarget.runtimeRevision
        || (message.program && String(message.program.resource_scope || "") !== previewTarget.resourceScope)) return;
    if (message.metrics && Number.isFinite(Number(message.metrics.preview_compile_ms))) {
      recordPerformance("compile_ms", Number(message.metrics.preview_compile_ms));
    }
    if (message.error && !message.program) {
      requestedFrame = null;
      previewRuntime?.cancelPendingApply();
      setPreviewMode("LVGL " + previewTarget.release + " 编译失败 · 近似布局", "dom", "error");
    }
    if (message.error && roots.previewMode) roots.previewMode.title = String(message.error);
    requestWasmProgram(message.program, message.preview_delta, runtimeRevision, message.run_input_sequence ?? 0);
  };
  window.CanvasBridgeClient.onOptions = function () {
    const options = window.CanvasBridgeClient.options || {};
    const previousTarget = previewTarget;
    updatePreviewTarget(window.CanvasBridgeClient.revision, null);
    resumeWasmProgram();
    if (!scene || previousTarget.page !== previewTarget.page || previousTarget.scenePage !== previewTarget.scenePage
        || previousTarget.resourceScope !== previewTarget.resourceScope) {
      refreshFromSnapshot();
      return;
    }
    if (domLayersDeferred && !options.run_mode) syncPreviewChrome();
    window.CanvasApp.updateSelection(options.selected_ids || scene.selected_ids);
  };

  window.CanvasInteract.bind(roots);
  if (roots.assetTelemetry) {
    roots.assetTelemetry.addEventListener("click", showAssetDiagnostics);
  }
  let stageFitRaf = 0;
  function scheduleStageFit() {
    if (stageFitRaf) return;
    stageFitRaf = window.requestAnimationFrame(function () {
      stageFitRaf = 0;
      if (scene) {
        window.CanvasRenderer.fitStage(roots.stage, scene.screen.width, scene.screen.height);
      }
    });
  }
  // Splitter dragging and responsive drawers resize the workspace without a window
  // resize. Observe the stable container, then coalesce all resize sources to a
  // single paint-frame fit calculation.
  if (typeof window.ResizeObserver === "function" && roots.stageWrap) {
    const stageResizeObserver = new window.ResizeObserver(scheduleStageFit);
    stageResizeObserver.observe(roots.stageWrap);
  }
  window.addEventListener("resize", scheduleStageFit);

  setPreviewMode("DOM 近似预览（非真实 LVGL）", "dom");
  roots.retryPreview?.addEventListener("click", function () {
    requestedFrame = null;
    runInput.resetContext(window.CanvasBridgeClient.options.run_input_sequence ?? 0);
    retireKernel();
    tryStartWasmPreview();
    window.CanvasBridgeClient.requestFullSync();
  });

  window.CanvasBridgeClient.pullLoop();
  window.CanvasBridgeClient.ready();
})();
