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
      overlay_ms: { last: perfStats.overlay_ms, p50: percentile(perfSamples.overlay_ms, 0.5), p95: percentile(perfSamples.overlay_ms, 0.95) },
      wasm_ms: { last: perfStats.wasm_ms, p50: percentile(perfSamples.wasm_ms, 0.5), p95: percentile(perfSamples.wasm_ms, 0.95) },
      compile_ms: { last: perfStats.compile_ms, p50: percentile(perfSamples.compile_ms, 0.5), p95: percentile(perfSamples.compile_ms, 0.95) },
      long_frames: perfStats.long_frames,
      delta_count: perfStats.delta_count,
      requested_generation: lastProgramGeneration,
      painted_generation: lastPaintedGeneration,
      scene_document_revision: sceneDocumentRevision,
      scene_runtime_revision: sceneRuntimeRevision,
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
  let previewRuntime = null;
  let previewBackend = "dom";
  let pendingProgram = null;
  let lastProgramGeneration = NaN;
  let lastPaintedGeneration = NaN;
  let fontRetryTimer = 0;
  let fontRetryGeneration = NaN;
  // A Run-mode interaction does not alter the DSL revision. Keep a second
  // ordering token so a late compiler result cannot restore the old frame.
  let sceneDocumentRevision = NaN;
  let sceneRuntimeRevision = -1;

  function hasWasmHost() {
    return !!(previewRuntime && previewRuntime.host);
  }

  /** 已成功 paint 过的帧；SYNCING 时 candidate host 已存在但仍是空缓冲，不能当「有画面」。 */
  function hasPaintedWasmFrame() {
    return Number.isFinite(lastPaintedGeneration);
  }

  function hasFontWarnings(warnings) {
    return (warnings || []).some(function (item) {
      return /字体/.test(String(item && item.message || ""));
    });
  }

  function scheduleFontRetry(program) {
    const generation = Number(program && program.generation);
    if (!Number.isFinite(generation)) return;
    if (fontRetryTimer) clearTimeout(fontRetryTimer);
    fontRetryTimer = setTimeout(function () {
      fontRetryTimer = 0;
      // 标记为重试请求，避免与并发首帧 apply 抢「已重试」锁。
      const retryProgram = Object.assign({}, program, { __fontRetry: true });
      lastPaintedGeneration = NaN;
      applyWasmProgram(retryProgram);
    }, 250);
  }

  /**
   * 只有已经 paint 过的 LVGL 帧才盖住 DOM。
   * candidate host 在 SYNCING/load_font 前就已创建；若仅看 host，首帧会只剩布局虚线（p1）。
   */
  function syncPreviewChrome() {
    const wantWasm = previewBackend === "wasm" || previewBackend === "syncing";
    const wasmLayer = wantWasm && hasPaintedWasmFrame();
    if (roots.screen) {
      roots.screen.dataset.previewFallback = wasmLayer ? "overlay" : "dom";
      roots.screen.classList.toggle("is-dom-approx", !wasmLayer);
      if (wasmLayer) {
        roots.screen.style.background = "transparent";
      } else if (scene && scene.screen) {
        roots.screen.style.background = scene.screen.bg_color || "#f3f5f7";
      }
    }
    if (roots.canvas) {
      roots.canvas.hidden = !wasmLayer;
    }
  }

  function setPreviewMode(label, kind) {
    previewBackend = kind || "dom";
    if (roots.previewMode) {
      roots.previewMode.textContent = label;
      roots.previewMode.dataset.kind = previewBackend;
    }
    syncPreviewChrome();
  }

  function paintSceneKeepingWasm(nextScene) {
    const started = performance.now();
    scene = nextScene;
    window.CanvasInteract.setScene(scene);
    window.CanvasRenderer.paintScene(scene, roots);
    // paintScene 会写入不透明 inline background；若已在 WASM 模式需立刻清掉。
    syncPreviewChrome();
    recordPerformance("overlay_ms", performance.now() - started);
  }

  /** ui_state / load / patch：有 PreviewProgram 才套 WASM；纯选中刷新只重画 DOM 辅助层。 */
  function ingestScene(nextScene, options) {
    const opts = options || {};
    if (!nextScene) {
      refreshFromSnapshot();
      return;
    }
    const documentRevision = Number(opts.documentRevision);
    if (Number.isFinite(documentRevision)) {
      if (Number.isFinite(sceneDocumentRevision) && documentRevision < sceneDocumentRevision) return;
      if (documentRevision > sceneDocumentRevision || !Number.isFinite(sceneDocumentRevision)) {
        sceneDocumentRevision = documentRevision;
        sceneRuntimeRevision = -1;
      }
    }
    const runtimeRevision = Number(nextScene.runtime_revision);
    if (Number.isFinite(runtimeRevision)) {
      if (runtimeRevision < sceneRuntimeRevision) return;
      sceneRuntimeRevision = runtimeRevision;
    }
    paintSceneKeepingWasm(nextScene);
    if (opts.skipWasm) return;
    applyWasmProgram(nextScene.preview_program, nextScene.preview_delta);
  }
  window.__previewIngestScene = ingestScene;

  function refreshFromSnapshot() {
    const bridge = window.CanvasBridgeClient;
    if (!bridge.snapshot) return;
    paintSceneKeepingWasm(
      window.CanvasRenderer.buildSceneFromSnapshot(bridge.snapshot, bridge.options)
    );
    if (previewBackend !== "wasm" && previewBackend !== "syncing") {
      setPreviewMode("DOM 近似预览（非真实 LVGL）", "dom");
    }
  }

  async function tryStartWasmPreview() {
    if (!window.LvglPreviewRuntime || !roots.canvas) {
      setPreviewMode("DOM 近似预览（非真实 LVGL）", "dom");
      return;
    }
    previewRuntime = new window.LvglPreviewRuntime({
      canvas: roots.canvas,
      scriptUrl: "/preview_wasm/dist/lvgl_preview.js",
      onEvents: function (events) {
        dispatchWasmEvents(events);
      },
      onAssets: function (diag) {
        updateAssetTelemetry(diag);
      },
      onStatus: function (status) {
        if (status === window.LvglPreviewRuntime.STATUS.READY) {
          // load() 完成时尚无 paint；切 overlay 会只剩布局虚线。有帧后再标「实时预览」。
          if (hasPaintedWasmFrame()) {
            setPreviewMode("LVGL WASM 实时预览", "wasm");
          } else {
            setPreviewMode("LVGL WASM 就绪", "loading");
          }
        } else if (status === window.LvglPreviewRuntime.STATUS.LOADING) {
          setPreviewMode("正在加载预览内核…", "loading");
        } else if (status === window.LvglPreviewRuntime.STATUS.MISSING) {
          setPreviewMode("DOM 近似预览（WASM 未构建）", "dom");
        } else if (status === window.LvglPreviewRuntime.STATUS.FAILED) {
          setPreviewMode("LVGL 预览失败 · DOM 降级", "dom");
        } else if (status === window.LvglPreviewRuntime.STATUS.SYNCING) {
          // 已 paint 过：保留 WASM 叠层。首帧（含等字库）继续显示 DOM，避免空壳虚线。
          if (hasPaintedWasmFrame()) {
            setPreviewMode("正在同步预览…", "syncing");
          } else {
            setPreviewMode("正在同步预览…", "loading");
          }
        } else if (status === window.LvglPreviewRuntime.STATUS.DEGRADED) {
          if (hasPaintedWasmFrame()) {
            setPreviewMode("LVGL 预览降级 · 保留帧", "wasm");
          } else {
            setPreviewMode("LVGL 同步失败 · DOM 降级", "dom");
          }
        }
      },
    });
    const ok = await previewRuntime.load();
    if (!ok) {
      setPreviewMode("DOM 近似预览（WASM 未构建）", "dom");
    } else if (pendingProgram) {
      applyWasmProgram(pendingProgram);
    } else if (scene && scene.preview_program) {
      applyWasmProgram(scene.preview_program);
    }
  }

  async function applyWasmProgram(program, delta) {
    if (!program && !(delta && delta.ops)) return;
    pendingProgram = program || pendingProgram;
    if (!previewRuntime || !previewRuntime.module) return;
    const generation = Number((program && program.generation) || (delta && delta.generation));
    if (
      hasPaintedWasmFrame()
      && Number.isFinite(generation)
      && generation === lastProgramGeneration
      && generation === lastPaintedGeneration
      && !(delta && delta.ops && delta.ops.length)
    ) {
      if (typeof previewRuntime._paint === "function") previewRuntime._paint();
      syncPreviewChrome();
      return;
    }
    const applyStarted = performance.now();
    try {
      let result;
      if (delta && previewRuntime.applyDelta && (delta.kind === "hot" || delta.kind === "resource")) {
        result = await previewRuntime.applyDelta(delta, program);
        if (result && result.delta) perfStats.delta_count += 1;
      } else {
        result = await previewRuntime.applyProgram(program);
      }
      recordPerformance("wasm_ms", performance.now() - applyStarted);
      if (!result || result.mode === "stale" || result.mode === "none") {
        // 被更新的请求覆盖：无已 paint 帧时回 DOM，有帧则保留叠层状态。
        if (!hasPaintedWasmFrame()) {
          setPreviewMode("DOM 近似预览（等待 LVGL 帧）", "dom");
        } else {
          syncPreviewChrome();
        }
        return;
      }
      lastProgramGeneration = generation;
      const warnings = result.warnings || [];
      const fontMissing = hasFontWarnings(warnings);
      if (!fontMissing) {
        lastPaintedGeneration = generation;
        fontRetryGeneration = NaN;
      } else if (program && program.__fontRetry) {
        // 重试完成后仍缺字：锁住，避免 ui_state 风暴。
        lastPaintedGeneration = generation;
        fontRetryGeneration = generation;
      } else {
        lastPaintedGeneration = NaN;
        scheduleFontRetry(program);
      }
      if (warnings.length) {
        setPreviewMode("LVGL WASM 预览 · 部分资源缺失", "wasm");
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
        if (roots.previewMode) roots.previewMode.title = "预览后端";
        if (previewRuntime && previewRuntime.getAssetDiagnostics) {
          updateAssetTelemetry(previewRuntime.getAssetDiagnostics());
        }
      }
      // 叠层/显示切换后再刷一次，避免首帧画在 hidden canvas 上。
      if (typeof previewRuntime._paint === "function") previewRuntime._paint();
    } catch (err) {
      recordPerformance("wasm_ms", performance.now() - applyStarted);
      const message = String(err && err.message || err);
      if (/stale PreviewProgram/i.test(message)) {
        syncPreviewChrome();
        return;
      }
      if (hasPaintedWasmFrame() || hasWasmHost()) {
        setPreviewMode("LVGL 同步失败 · 保留上一帧", "wasm");
        if (roots.previewMode) roots.previewMode.title = message;
      } else {
        setPreviewMode("LVGL 同步失败 · DOM 降级", "dom");
        if (roots.previewMode) roots.previewMode.title = message;
      }
      if (window.console) console.error("LVGL preview", err);
    }
  }

  function dispatchWasmEvents(events) {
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
    for (const event of events) {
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
      bridge.intent({
        type: "event",
        id: id,
        event: eventName,
        value: value,
      });
    }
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

  function flushWasmPointer(phase) {
    if (!previewRuntime || !previewRuntime.module || !previewRuntime.host) return;
    /* 按下/抬起必须各经历一次 LVGL tick，否则同帧内 press+release 不会产生 CLICKED。 */
    try {
      previewRuntime.module._js_preview_host_tick(previewRuntime.host, 16);
      if (phase === "up" || phase === "down") {
        const events = previewRuntime.pollEvents();
        if (events && events.length) dispatchWasmEvents(events);
      }
    } catch (_err) { /* 输入刷新失败不阻断后续抬起 */ }
  }

  window.CanvasApp = {
    startWasmPreview: function () {
      return tryStartWasmPreview();
    },
    useWasmInput: function () {
      return !!(
        previewRuntime
        && previewRuntime.host
        && typeof previewRuntime.setPointer === "function"
        && typeof previewRuntime.module._js_preview_host_set_pointer === "function"
        && (previewBackend === "wasm" || previewBackend === "syncing")
      );
    },
    forwardRunPointer: function (_ev, phase, pt) {
      if (!window.CanvasApp.useWasmInput()) return;
      const x = Math.round(pt.x);
      const y = Math.round(pt.y);
      const pressed = phase !== "up";
      previewRuntime.setPointer(x, y, pressed);
      flushWasmPointer(phase);
    },
    beginTransientEdit: function (id) {
      if (!previewRuntime || !hasPaintedWasmFrame() || !previewRuntime.beginTransientEdit) return false;
      return previewRuntime.beginTransientEdit(id);
    },
    updateTransientGeometry: function (id, patch) {
      if (!previewRuntime || !previewRuntime.setTransientGeometry) return false;
      return previewRuntime.setTransientGeometry(id, patch || {});
    },
    updateTransientGeometryBatch: function (updates) {
      if (!previewRuntime || !updates || !updates.length) return false;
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
      return !!(previewRuntime && previewRuntime.commitTransientEdit && previewRuntime.commitTransientEdit(id));
    },
    rollbackTransientEdit: function (id) {
      return !!(previewRuntime && previewRuntime.rollbackTransientEdit && previewRuntime.rollbackTransientEdit(id));
    },
    previewTransientProperty: function (id, name, value, meta) {
      if (!previewRuntime || !previewRuntime.setTransientProperty) return false;
      return previewRuntime.setTransientProperty(id, name, value, meta || {});
    },
    recordPerformance: recordPerformance,
    getPerformanceSnapshot: getPerformanceSnapshot,
    getSceneSnapshot: function () {
      return scene ? {
        page: scene.page,
        document_revision: sceneDocumentRevision,
        runtime_revision: sceneRuntimeRevision,
        selected_ids: (scene.selected_ids || []).slice(),
        nodes: (scene.nodes || []).map(function (node) {
          return { id: node.id, x: node.x, y: node.y, w: node.w, h: node.h, text: node.text };
        }),
      } : null;
    },
    previewPropertyPatch: function (id, patch) {
      if (!id || !patch || !scene) return false;
      const nodeMap = scene.__nodeById || new Map((scene.nodes || []).map(function (item) { return [item.id, item]; }));
      scene.__nodeById = nodeMap;
      const node = nodeMap.get(id);
      if (!node) return false;
      const previousGeometry = { x: node.x, y: node.y, w: node.w, h: node.h };
      let refreshSpatialIndex = false;
      let changed = false;
      Object.keys(patch).forEach(function (name) {
        const value = patch[name];
        if (["x", "y", "width", "height"].includes(name)) {
          const numeric = Number(value);
          if (Number.isFinite(numeric)) {
            if (previewRuntime && (!previewRuntime._transientEdits || !previewRuntime._transientEdits[id])) {
              previewRuntime.beginTransientEdit(id);
            }
            const geometry = {};
            if (name === "x") geometry.dx = numeric - node.x;
            else if (name === "y") geometry.dy = numeric - node.y;
            else if (name === "width") geometry.width = numeric;
            else geometry.height = numeric;
            changed = !!(previewRuntime && previewRuntime.setTransientGeometry(id, geometry)) || changed;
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
        const applied = !["x", "y", "width", "height", "locked"].includes(name) && previewRuntime && previewRuntime.setTransientProperty
          ? previewRuntime.setTransientProperty(id, name, value, node)
          : false;
        changed = applied || changed;
      });
      if (refreshSpatialIndex && window.CanvasInteract && window.CanvasInteract.updateSpatialNode) {
        window.CanvasInteract.updateSpatialNode(node, previousGeometry);
      }
      if (window.CanvasRenderer && window.CanvasRenderer.updateInteraction) {
        window.CanvasRenderer.updatePreviewNode(node, roots);
        window.CanvasRenderer.updateInteraction(scene, roots, node);
      }
      return changed;
    },
    updateSelection: function (ids) {
      if (!scene) return;
      scene.selected_ids = Array.isArray(ids) ? ids.slice() : [];
      window.CanvasInteract.setScene(scene);
      window.CanvasRenderer.updateInteraction(scene, roots);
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

  window.addEventListener("keydown", function (ev) {
    const runMode = !!(window.CanvasBridgeClient.options && window.CanvasBridgeClient.options.run_mode);
    if (!runMode || !window.CanvasApp.useWasmInput()) return;
    const key = mapDomKeyToLvgl(ev);
    if (!key) return;
    previewRuntime.setKey(key, true);
    ev.preventDefault();
  });
  window.addEventListener("keyup", function (ev) {
    const runMode = !!(window.CanvasBridgeClient.options && window.CanvasBridgeClient.options.run_mode);
    if (!runMode || !window.CanvasApp.useWasmInput()) return;
    const key = mapDomKeyToLvgl(ev);
    if (!key) return;
    previewRuntime.setKey(key, false);
  });
  if (roots.stage) {
    roots.stage.addEventListener("wheel", function (ev) {
      const runMode = !!(window.CanvasBridgeClient.options && window.CanvasBridgeClient.options.run_mode);
      if (!runMode || !window.CanvasApp.useWasmInput()) return;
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
    if (!scene || !sceneDelta || sceneDelta.kind !== "incremental") return;
    const nodes = new Map((scene.nodes || []).map(function (node) { return [node.id, node]; }));
    (sceneDelta.remove_ids || []).forEach(function (id) { nodes.delete(id); });
    (sceneDelta.upsert_nodes || []).forEach(function (node) { nodes.set(node.id, node); });
    scene.nodes = Array.from(nodes.values());
    scene.__nodeById = nodes;
    if (sceneDelta.screen) scene.screen = sceneDelta.screen;
    if (sceneDelta.selected_ids) scene.selected_ids = sceneDelta.selected_ids.slice();
    ingestScene(scene, { skipWasm: true });
  };
  window.CanvasBridgeClient.onPreviewProgram = function (message) {
    if (!message) return;
    if (message.page && scene && String(message.page) !== String(scene.page)) return;
    const runtimeRevision = Number(message.runtime_revision);
    if (Number.isFinite(runtimeRevision) && runtimeRevision < sceneRuntimeRevision) return;
    if (message.metrics && Number.isFinite(Number(message.metrics.preview_compile_ms))) {
      recordPerformance("compile_ms", Number(message.metrics.preview_compile_ms));
    }
    if (message.error && roots.previewMode) roots.previewMode.title = String(message.error);
    if (!message.program && !(message.preview_delta && message.preview_delta.ops)) return;
    if (scene && message.program) scene.preview_program = message.program;
    if (scene && message.preview_delta) scene.preview_delta = message.preview_delta;
    applyWasmProgram(message.program, message.preview_delta);
  };
  window.CanvasBridgeClient.onOptions = function () {
    const options = window.CanvasBridgeClient.options || {};
    if (!scene) {
      refreshFromSnapshot();
      return;
    }
    if (Array.isArray(options.selected_ids)) {
      window.CanvasApp.updateSelection(options.selected_ids);
    }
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

  window.CanvasBridgeClient.ready();
  window.CanvasBridgeClient.pullLoop();
})();
