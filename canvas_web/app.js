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

  /** WASM 帧在 canvas（z-index 1）；#screen 必须清掉内联背景，否则会盖住 LVGL。 */
  function syncPreviewChrome() {
    const wasmLayer = previewBackend === "wasm" || previewBackend === "syncing";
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
          // load() 完成或 apply 完成都会 READY；有 host 时保持 WASM 叠层，避免闪回 DOM。
          if (previewRuntime && previewRuntime.host) {
            setPreviewMode("LVGL WASM 实时预览", "wasm");
          } else {
            setPreviewMode("LVGL WASM 预览", "wasm");
          }
        } else if (status === window.LvglPreviewRuntime.STATUS.LOADING) {
          setPreviewMode("正在加载预览内核…", "loading");
        } else if (status === window.LvglPreviewRuntime.STATUS.MISSING) {
          setPreviewMode("DOM 近似预览（WASM 未构建）", "dom");
        } else if (status === window.LvglPreviewRuntime.STATUS.FAILED) {
          setPreviewMode("LVGL 预览失败 · DOM 降级", "dom");
        } else if (status === window.LvglPreviewRuntime.STATUS.SYNCING) {
          // 同步时保留上一帧 canvas，不要切回 DOM 盖住画面。
          setPreviewMode("正在同步预览…", "syncing");
        } else if (status === window.LvglPreviewRuntime.STATUS.DEGRADED) {
          if (previewRuntime && previewRuntime.host) {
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
    }
  }

  async function applyWasmProgram(program) {
    if (!program) return;
    pendingProgram = program;
    if (!previewRuntime || !previewRuntime.module) return;
    const generation = Number(program.generation);
    if (
      previewBackend === "wasm"
      && Number.isFinite(generation)
      && generation === lastProgramGeneration
    ) {
      syncPreviewChrome();
      return;
    }
    try {
      await previewRuntime.applyProgram(program);
      lastProgramGeneration = generation;
      setPreviewMode("LVGL WASM 实时预览", "wasm");
    } catch (err) {
      if (previewRuntime && previewRuntime.host) {
        setPreviewMode("LVGL 同步失败 · 保留上一帧", "wasm");
      } else {
        setPreviewMode("LVGL 同步失败 · DOM 降级", "dom");
      }
      if (window.console) console.error("LVGL preview", err);
    }
  }

  window.CanvasBridgeClient.onLoad = function (_snapshot, _rev, maybeScene) {
    if (maybeScene) {
      paintSceneKeepingWasm(maybeScene);
      applyWasmProgram(scene.preview_program);
    } else {
      refreshFromSnapshot();
    }
  };
  window.CanvasBridgeClient.onPatch = function (_ops, _rev, _snapshot, maybeScene) {
    if (maybeScene) {
      paintSceneKeepingWasm(maybeScene);
      applyWasmProgram(scene.preview_program);
    } else {
      refreshFromSnapshot();
    }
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
