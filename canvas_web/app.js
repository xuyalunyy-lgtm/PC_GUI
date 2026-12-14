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
    previewMode: document.getElementById("preview-mode"),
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
      scene_document_revision: previewTarget.documentRevision,
      scene_runtime_revision: previewTarget.runtimeRevision,
      scene_page: previewTarget.page,
      scene_resource_scope: previewTarget.resourceScope,
      frame_current: hasCurrentWasmFrame(),
    };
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
  let previewTarget = { documentRevision: NaN, runtimeRevision: -1, page: "", scenePage: "", resourceScope: "", runMode: false, runEpoch: 0 };
  let requestedFrame = null;
  let paintedFrame = null;
  let fontRetryTimer = 0;
  let runPointer = null;
  let runInputSequence = 0;
  let runValueSequence = 0;
  let runKey = 0;
  let encoderHost = null, encoderId = "", encoderEdit = null;
  const encoderToggle = document.getElementById("encoder-mode");

  function highlightEncoder() {
    encoderId = previewRuntime?.focusedId() || "";
    window.ProjectTools?.setFocusedWidget?.(encoderId, encoderEdit !== null);
  }

  function syncEncoder(frame) {
    if (!encoderToggle?.checked || !frame?.target.runMode || !previewRuntime?.host) return;
    if (encoderHost !== previewRuntime.host) {
      previewRuntime.setFocusChain(frame.program, encoderId);
      encoderHost = previewRuntime.host;
    }
    highlightEncoder();
  }

  function finishEncoderEdit(commit) {
    if (!encoderEdit) return;
    const { id, value, host } = encoderEdit;
    encoderEdit = null;
    if (host !== previewRuntime?.host) return;
    const current = previewRuntime.getValue(id);
    previewRuntime.setEncoderEditing(false, commit ? null : value);
    if (commit && current !== value && canUseWasmInput()) {
      sendWasmBatch([{ id, event: "value_changed", value: current }], paintedFrame.target);
    }
    highlightEncoder();
    resumeWasmProgram();
  }
  if (encoderToggle) encoderToggle.onchange = () => {
    if (encoderToggle.checked) syncEncoder(paintedFrame);
    else {
      finishEncoderEdit(false);
      encoderHost = null;
      window.ProjectTools?.setFocusedWidget?.("", false);
    }
  };

  function canvasPage(options, page) {
    const scope = options.edit_scope;
    return scope && scope.kind === "component" ? "component:" + scope.name : page;
  }

  function targetMatchesBridge(target) {
    const bridge = window.CanvasBridgeClient;
    const options = bridge.options || {};
    return options.wasm_preview !== false && target.documentRevision === bridge.revision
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
      && runValueSequence <= paintedFrame.inputSequence);
  }

  function hasPaintedWasmFrame() {
    // Keep actual pixels during edits/migration, but never overlay a frame
    // from another document or page onto the active canvas.
    const bridge = window.CanvasBridgeClient;
    // Replacements sent as patches change both revision and scope; a
    // same-document migration changes only scope until its frame arrives.
    return !!(paintedFrame && bridge.snapshot === paintedFrame.target.document
      && canvasPage(bridge.options, previewTarget.page) === previewTarget.page
      && paintedFrame.target.scenePage === paintedFrame.target.page
       && (paintedFrame.target.page === String(bridge.options.page || previewTarget.page)
         || (bridge.options.run_mode && paintedFrame.target.runMode && bridge.snapshot.overlays?.some(o => o.kind === "bar")
           && paintedFrame.target.resourceScope === String(bridge.options.asset_context_token || "")))
      && (paintedFrame.target.resourceScope === String(bridge.options.asset_context_token || "")
        || paintedFrame.target.documentRevision === bridge.revision));
  }

  function canEditWasmFrame() {
    return hasPaintedWasmFrame() && paintedFrame.target.resourceScope
      === String(window.CanvasBridgeClient.options.asset_context_token || "");
  }

  function canUseWasmInput() {
    return !!(previewTarget.runMode && paintedFrame && !roots.canvas.hidden
      && targetMatchesBridge(paintedFrame.target) && previewRuntime?.canReceiveInput()
      && previewRuntime.generation === paintedFrame.generation);
  }

  function canApplyWasmFrame(frame) {
    // A program compiled from an intermediate echo may carry an older
    // absolute value than the one the user just committed in LVGL.
    return !runPointer && !encoderEdit && !previewRuntime?.hasPressedInput()
      && runValueSequence <= frame.inputSequence;
  }

  function resumeWasmProgram() {
    const frame = requestedFrame;
    if (!wasmReady || !frame || !isCurrentRequest(frame) || !canApplyWasmFrame(frame) || frame.applying) return;
    if (frame.retryPending || (paintedFrame !== frame && !frame.failed)) applyWasmProgram(frame, !!frame.retryPending);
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
    const sameContext = previewTarget.wasmPreview === wasmPreview && previewTarget.documentRevision === documentRevision
      && previewTarget.document === bridge.snapshot
      && previewTarget.page === page && previewTarget.scenePage === scenePage && previewTarget.resourceScope === resourceScope;
    const sameInputContext = sameContext && previewTarget.runMode === runMode && previewTarget.runEpoch === runEpoch;
    const previousRuntime = sameContext ? previewTarget.runtimeRevision : -1;
    const revision = nextScene && String(nextScene.page) === scenePage ? nextScene.runtime_revision : undefined;
    if (Number.isFinite(revision) && revision < previousRuntime) return false;
    const runtimeRevision = Number.isFinite(revision) ? revision : previousRuntime;
    if (sameInputContext && runtimeRevision === previousRuntime) return true;
    if (!sameInputContext) {
      cancelRunInput();
      encoderHost = null;
      encoderId = "";
      window.ProjectTools?.setFocusedWidget?.("", false);
      runInputSequence = options.run_input_sequence ?? 0;
      runValueSequence = 0;
    }
    previewTarget = { document: bridge.snapshot, documentRevision, runtimeRevision, page, scenePage, resourceScope, runMode, runEpoch, wasmPreview };
    requestedFrame = null;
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
    const renderer = wasmLayer ? "WASM" : "DOM";
    if (roots.artboardRenderer && roots.artboardRenderer.textContent !== renderer) roots.artboardRenderer.textContent = renderer;
    if (roots.screen) {
      const fallback = wasmLayer ? "overlay" : "dom";
      if (roots.screen.dataset.previewFallback !== fallback) {
        roots.screen.dataset.previewFallback = fallback;
        window.CanvasRenderer.updateScreenBackground(roots.screen, scene?.screen);
      }
      if (roots.screen.classList.contains("is-dom-approx") === wasmLayer) {
        roots.screen.classList.toggle("is-dom-approx", !wasmLayer);
      }
    }
    if (roots.canvas && roots.canvas.hidden === wasmLayer) {
      roots.canvas.hidden = !wasmLayer;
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
    if (roots.previewMode) {
      roots.previewMode.textContent = label;
      roots.previewMode.dataset.kind = previewBackend;
      roots.previewMode.dataset.severity = severity;
      roots.previewMode.title = label;
    }
    syncPreviewChrome();
  }

  function paintSceneKeepingWasm(nextScene) {
    const started = performance.now();
    scene = nextScene;
    scene.document_revision = previewTarget.documentRevision;
    sceneResourceScope = previewTarget.resourceScope;
    window.CanvasInteract.setScene(scene);
    domLayersDeferred = !!(window.CanvasBridgeClient.options.run_mode && roots.canvas
      && !roots.canvas.hidden && hasPaintedWasmFrame());
    window.CanvasRenderer.paintScene(scene, roots, domLayersDeferred);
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
    paintSceneKeepingWasm(nextScene);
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
    if (previewTarget.scenePage === previewTarget.page && previewBackend !== "wasm" && previewBackend !== "syncing") {
      setPreviewMode("DOM 近似预览（非真实 LVGL）", "dom");
    }
  }

  function tryStartWasmPreview() {
    if (wasmStartPromise) return wasmStartPromise;
    if (!window.LvglPreviewRuntime || !roots.canvas) {
      setPreviewMode("DOM 近似预览（非真实 LVGL）", "dom");
      return Promise.resolve();
    }
    previewRuntime = new window.LvglPreviewRuntime({
      canvas: roots.canvas,
      scriptUrl: "/preview_wasm/dist/lvgl_preview.js",
      onEvents: function (events) {
        if (canUseWasmInput()) dispatchWasmEvents(events, paintedFrame);
      },
      onAssets: updateAssetTelemetry,
      onStatus: function (status) {
        if (status === window.LvglPreviewRuntime.STATUS.LOADING) {
          setPreviewMode("正在加载预览内核…", "loading");
        }
      },
    });
    wasmStartPromise = previewRuntime.load().then(function (ok) {
      if (!ok) {
        wasmStartPromise = null;
        setPreviewMode("DOM 近似预览（WASM 未构建）", "dom", "warning");
      } else {
        wasmReady = true;
        if (requestedFrame && isCurrentRequest(requestedFrame)) resumeWasmProgram();
        else if (previewTarget.scenePage === previewTarget.page) setPreviewMode("LVGL WASM 就绪 · 等待预览帧", "loading");
      }
    });
    return wasmStartPromise;
  }

  function requestWasmProgram(program, delta, runtimeRevision, inputSequence) {
    if (window.CanvasBridgeClient.options.wasm_preview === false || !program || previewTarget.scenePage !== previewTarget.page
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
    requestedFrame = { target: previewTarget, generation, program, delta, inputSequence, settled: false, failed: false };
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
    if (!quietHotSync) setPreviewMode("正在同步预览…", "syncing");
    try {
      const options = {
        isCurrent: () => isCurrentRequest(frame),
        canStart: () => canApplyWasmFrame(frame),
        onPaint: () => { paintedFrame = frame; },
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
      if (!resetInput && !fontRetry && delta && delta.generation === frame.generation
          && (delta.kind === "hot" || delta.kind === "resource")
          && paintedFrame && paintedFrame.target.page === frame.target.page
          && paintedFrame.target.resourceScope === frame.target.resourceScope
          && paintedFrame.target.document === frame.target.document
          && delta.base_generation === paintedFrame.generation && previewRuntime.generation === delta.base_generation) {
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
      syncEncoder(frame);
      if (result.delta) perfStats.delta_count += 1;
      const warnings = result.warnings || [];
      if (!fontRetry && hasFontWarnings(warnings)) scheduleFontRetry(frame);
      else frame.settled = true;
      if (warnings.length) {
        setPreviewMode("LVGL WASM 预览 · 部分资源缺失", "wasm", "warning");
        if (roots.previewMode) {
          const last = warnings[warnings.length - 1] || {};
          roots.previewMode.title = (last.asset ? (last.asset + " · ") : "")
            + (last.message || warnings.map(function (item) { return item.message || ""; }).filter(Boolean).join("\n"));
        }
        if (previewRuntime && previewRuntime.getAssetDiagnostics) {
          updateAssetTelemetry(previewRuntime.getAssetDiagnostics());
        }
      } else {
        setPreviewMode("LVGL WASM 实时预览", "wasm");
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
        setPreviewMode("LVGL 同步失败 · DOM 降级", "dom", "error");
      }
      if (roots.previewMode) roots.previewMode.title = String(err && err.message || err);
      if (window.console) console.error("LVGL preview", err);
    } finally {
      frame.applying = false;
      if (deferred) resumeWasmProgram();
    }
  }

  function dispatchWasmEvents(events, frame) {
    const bridge = window.CanvasBridgeClient;
    // LVGL also emits focus/value events while constructing or updating its
    // preview objects. Design-mode rendering must not become a run intent.
    if (!bridge || !bridge.options || !bridge.options.run_mode) return;
    const LV = window.LvglPreviewRuntime && window.LvglPreviewRuntime.LV_EVENT;
    if (!LV || !events || !events.length) return;
    const eventNames = {
      [LV.PRESSED]: "pressed",
      [LV.CLICKED]: "clicked",
      [LV.RELEASED]: "released",
      [LV.FOCUSED]: "focused",
      [LV.DEFOCUSED]: "defocused",
      [LV.VALUE_CHANGED]: "value_changed",
    };
    const batch = [];
    for (const event of events) {
      if (event.generation !== frame.generation) continue;
      if (event.overlayRoute) { batch.push({event: "overlay_route", page: event.overlayRoute}); continue; }
      const id = String(event.id || "");
      if (!id) continue;
      const code = Number(event.code);
      const eventName = eventNames[code];
      if (!eventName) continue;
      // Numeric LVGL events carry their value directly. Textarea edits need
      // one bounded read from the active WASM object; otherwise the next
      // PreviewProgram refresh would restore the document's initial text.
      let value = Number(event.value) || 0;
      if (eventName === "value_changed" && previewRuntime && typeof previewRuntime.getText === "function") {
        const text = previewRuntime.getText(id);
        if (text != null) value = text;
      }
      const row = { id, event: eventName, value };
      if (encoderToggle?.checked && (eventName === "focused" || eventName === "defocused")) highlightEncoder();
      if (encoderEdit?.id === id && eventName === "value_changed") continue;
      if (runPointer && eventName === "value_changed" && typeof value === "number") {
        runPointer.pendingValues.set(id, row);
        continue;
      }
      if (runPointer && (eventName === "released" || eventName === "clicked")) {
        batch.push(...runPointer.pendingValues.values());
        runPointer.pendingValues.clear();
      }
      batch.push(row);
    }
    sendWasmBatch(batch, frame.target);
  }

  function sendWasmBatch(batch, target) {
    if (!batch.length) return;
    const bridge = window.CanvasBridgeClient;
    runInputSequence = Math.max(runInputSequence, bridge.options.run_input_sequence ?? 0) + 1;
    if (batch.some((event) => event.event === "value_changed")) runValueSequence = runInputSequence;
    bridge.intent({
      type: "event", source: "wasm", events: batch, sequence: runInputSequence,
      page: target.page, document_revision: target.documentRevision,
      resource_scope: target.resourceScope, run_epoch: target.runEpoch,
    });
  }

  function mapDomKeyToLvgl(ev) {
    const KEY = window.LvglPreviewRuntime && window.LvglPreviewRuntime.LV_KEY;
    if (!KEY) return 0;
    if (ev.key === "ArrowUp") return KEY.UP;
    if (ev.key === "ArrowDown") return KEY.DOWN;
    if (ev.key === "ArrowLeft") return KEY.LEFT;
    if (ev.key === "ArrowRight") return KEY.RIGHT;
    if (ev.key === "Enter") return KEY.ENTER;
    if (ev.key === "Backspace") return KEY.BACKSPACE;
    if (ev.key === "Escape") return KEY.ESC;
    if (ev.key === "Tab") return ev.shiftKey ? KEY.PREV : KEY.NEXT;
    if (ev.key === "Home") return KEY.HOME;
    if (ev.key === "End") return KEY.END;
    if (ev.key === "Delete") return KEY.DEL;
    if (ev.key && ev.key.length === 1) return ev.key.charCodeAt(0);
    return 0;
  }

  function cancelRunInput(pointerOnly = false) {
    runPointer = null;
    if (!pointerOnly && encoderEdit) finishEncoderEdit(false);
    if (!pointerOnly) runKey = 0;
    previewRuntime?.cancelInput(pointerOnly);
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
    forwardRunPointer: function (ev, phase, pt) {
      if (phase === "down") {
        if (runPointer || !canUseWasmInput()) return false;
        if (encoderEdit) finishEncoderEdit(false);
        runPointer = { id: ev.pointerId, host: previewRuntime.host, moved: false, pendingValues: new Map() };
      } else if (!runPointer || (ev && ev.pointerId !== runPointer.id)) {
        return false;
      }
      if (!canUseWasmInput() || previewRuntime.host !== runPointer.host) {
        window.CanvasApp.cancelRunPointer();
        return false;
      }
      // The frame loop samples moves. Read the last move before release even
      // when the browser delivers both between two animation frames.
      if (phase === "up" && runPointer.moved) previewRuntime.flushInput();
      previewRuntime.setPointer(Math.round(pt.x), Math.round(pt.y), phase !== "up");
      if (phase === "move") {
        runPointer.moved = true;
        return true;
      }
      previewRuntime.flushInput();
      if (phase === "up") {
        sendWasmBatch(Array.from(runPointer.pendingValues.values()), paintedFrame.target);
        runPointer = null;
        resumeWasmProgram();
      }
      return true;
    },
    cancelRunPointer: function () {
      cancelRunInput(true);
      resumeWasmProgram();
    },
    beginTransientEdit: function (id) {
      if (!previewRuntime || !canEditWasmFrame() || !previewRuntime.beginTransientEdit) return false;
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
    cancelRunInput();
    resumeWasmProgram();
  });

  window.addEventListener("keydown", function (ev) {
    if (!canUseWasmInput()) return;
    if (ev.isComposing || ev.ctrlKey || ev.altKey || ev.metaKey || document.querySelector("dialog[open]") ||
        (ev.target !== encoderToggle && (ev.target?.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(ev.target?.tagName)))) return;
    let key = mapDomKeyToLvgl(ev);
    if (encoderToggle?.checked) {
      const KEY = window.LvglPreviewRuntime.LV_KEY;
      syncEncoder(paintedFrame);
      const activate = ev.key === "Enter" || ev.key === " ";
      if (activate && ev.repeat) { ev.preventDefault(); return; }
      if (encoderEdit && (activate || ev.key === "Escape" || ev.key === "Tab")) {
        finishEncoderEdit(activate);
        if (ev.key !== "Tab") { ev.preventDefault(); return; }
      } else if (activate) {
        const kind = paintedFrame.program.ops.find(op => op.op === "create" && op.object_id === encoderId)?.kind;
        if (["slider", "arc", "spinbox", "dropdown", "roller"].includes(kind)) {
          encoderEdit = { id: encoderId, value: previewRuntime.getValue(encoderId), host: previewRuntime.host };
          previewRuntime.setEncoderEditing(true);
          highlightEncoder();
          ev.preventDefault();
          return;
        }
        key = KEY.ENTER;
      }
      if (!encoderEdit && (ev.key === "ArrowLeft" || ev.key === "ArrowRight")) {
        key = ev.key === "ArrowLeft" ? KEY.PREV : KEY.NEXT;
      }
    }
    if (!key) return;
    previewRuntime.setKey(key, true);
    runKey = key;
    previewRuntime.flushInput();
    if (encoderToggle?.checked) highlightEncoder();
    ev.preventDefault();
  });
  window.addEventListener("keyup", function (ev) {
    if (!canUseWasmInput()) return;
    let key = mapDomKeyToLvgl(ev);
    if (encoderToggle?.checked && [" ", "ArrowLeft", "ArrowRight"].includes(ev.key)) key = runKey;
    if (!key || key !== runKey) return;
    previewRuntime.setKey(key, false);
    runKey = 0;
    previewRuntime.flushInput();
    resumeWasmProgram();
  });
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
    if (remove.length || upsert.length) {
      const nodes = scene.__nodeById || new Map((scene.nodes || []).map((node) => [node.id, node]));
      for (const id of remove) nodes.delete(id);
      for (const node of upsert) nodes.set(node.id, node);
      scene.nodes = Array.from(nodes.values());
      scene.__nodeById = nodes;
    }
    if (sceneDelta.screen) scene.screen = sceneDelta.screen;
    if (Number.isFinite(sceneDelta.runtime_revision)) scene.runtime_revision = sceneDelta.runtime_revision;
    if (sceneDelta.selected_ids) scene.selected_ids = sceneDelta.selected_ids.slice();
    ingestScene(scene, { documentRevision: revision, skipWasm: true });
  };
  window.CanvasBridgeClient.onPreviewProgram = function (message) {
    if (!message || Number(message.document_revision) !== previewTarget.documentRevision
        || String(message.page || "") !== previewTarget.page || !targetMatchesBridge(previewTarget)) return;
    const runtimeRevision = message.runtime_revision == null ? -1 : Number(message.runtime_revision);
    if (runtimeRevision < previewTarget.runtimeRevision
        || (message.program && String(message.program.resource_scope || "") !== previewTarget.resourceScope)) return;
    if (message.metrics && Number.isFinite(Number(message.metrics.preview_compile_ms))) {
      recordPerformance("compile_ms", Number(message.metrics.preview_compile_ms));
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
  // Real WebView2 automation first installs its fixed fixture and exercises
  // the non-blocking overlay. It invokes CanvasApp.startWasmPreview() at the
  // explicit WASM acceptance step, so an obsolete default-project program
  // cannot delay the test handshake.
  if (new URLSearchParams(window.location.search).get("defer_wasm") !== "1") {
    tryStartWasmPreview();
  }

  window.CanvasBridgeClient.pullLoop();
  window.CanvasBridgeClient.ready();
})();
