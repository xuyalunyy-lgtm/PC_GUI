/* Instant canvas application entry */
(function () {
  "use strict";

  const roots = {
    stage: document.getElementById("stage"),
    screen: document.getElementById("screen"),
    assist: document.getElementById("assist"),
    selection: document.getElementById("selection"),
    banner: document.getElementById("banner"),
    canvas: document.getElementById("lvgl-canvas"),
    previewMode: document.getElementById("preview-mode"),
  };

  let scene = null;
  let previewRuntime = null;
  let previewBackend = "dom";
  let pendingProgram = null;
  let lastProgramGeneration = NaN;
  let lastPaintedGeneration = NaN;
  let fontRetryTimer = 0;
  let fontRetryGeneration = NaN;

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
    scene = nextScene;
    window.CanvasInteract.setScene(scene);
    window.CanvasRenderer.paintScene(scene, roots);
    // paintScene 会写入不透明 inline background；若已在 WASM 模式需立刻清掉。
    syncPreviewChrome();
  }

  /** ui_state / load / patch：有 PreviewProgram 才套 WASM；纯选中刷新只重画 DOM 辅助层。 */
  function ingestScene(nextScene, options) {
    const opts = options || {};
    if (!nextScene) {
      refreshFromSnapshot();
      return;
    }
    paintSceneKeepingWasm(nextScene);
    if (opts.skipWasm) return;
    applyWasmProgram(nextScene.preview_program);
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

  async function applyWasmProgram(program) {
    if (!program) return;
    pendingProgram = program;
    if (!previewRuntime || !previewRuntime.module) return;
    const generation = Number(program.generation);
    if (
      hasPaintedWasmFrame()
      && Number.isFinite(generation)
      && generation === lastProgramGeneration
      && generation === lastPaintedGeneration
    ) {
      // 同 generation 已画过：只校正叠层，必要时重刷一帧（防 hidden→visible 丢像素）。
      if (typeof previewRuntime._paint === "function") previewRuntime._paint();
      syncPreviewChrome();
      return;
    }
    try {
      const result = await previewRuntime.applyProgram(program);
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
          roots.previewMode.title = warnings.map(function (item) {
            return item.message || "";
          }).filter(Boolean).join("\n");
        }
      } else {
        setPreviewMode("LVGL WASM 实时预览", "wasm");
        if (roots.previewMode) roots.previewMode.title = "预览后端";
      }
      // 叠层/显示切换后再刷一次，避免首帧画在 hidden canvas 上。
      if (typeof previewRuntime._paint === "function") previewRuntime._paint();
    } catch (err) {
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

  window.CanvasBridgeClient.onLoad = function (_snapshot, _rev, maybeScene) {
    ingestScene(maybeScene);
  };
  window.CanvasBridgeClient.onPatch = function (_ops, _rev, _snapshot, maybeScene) {
    ingestScene(maybeScene);
  };
  window.CanvasBridgeClient.onOptions = function () {
    refreshFromSnapshot();
  };

  window.CanvasInteract.bind(roots);
  window.addEventListener("resize", function () {
    if (scene) {
      window.CanvasRenderer.paintScene(scene, roots);
      syncPreviewChrome();
    }
  });

  setPreviewMode("DOM 近似预览（非真实 LVGL）", "dom");
  tryStartWasmPreview();

  window.CanvasBridgeClient.ready();
  window.CanvasBridgeClient.pullLoop();
})();
