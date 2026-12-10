/* New Project Wizard payload builder and modal controller. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.EditorProjectWizard = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const RESOLUTION_PRESETS = [
    { label: "320 × 240", width: 320, height: 240 },
    { label: "480 × 320", width: 480, height: 320 },
    { label: "800 × 480", width: 800, height: 480 },
    { label: "1024 × 600", width: 1024, height: 600 },
    { label: "480 × 480", width: 480, height: 480 },
  ];

  function clampDim(val, fallback) {
    const n = Math.round(Number(val));
    if (!Number.isFinite(n) || n <= 0) return fallback;
    return Math.max(64, Math.min(4096, n));
  }

  function buildNewProjectPayload(state) {
    const s = state || {};
    const starter = String(s.starter || "blank").trim() || "blank";
    const width = clampDim(s.width, 320);
    const height = clampDim(s.height, 240);
    const project_name = String(s.project_name || "").trim();
    const lvgl_release = String(s.lvgl_release || "9.5.0").trim() || "9.5.0";
    const board_target = String(s.board_target || "").trim();
    const payload = {
      discard: true,
      starter,
      width,
      height,
      lvgl_release,
    };
    if (project_name) payload.project_name = project_name;
    if (board_target) payload.board_target = board_target;
    return payload;
  }

  async function openNewProjectWizard(opts) {
    const {
      dialog,
      starters = [],
      boardTargets = [],
      lvglReleases = ["9.5.0", "8.4.0"],
      defaultRelease = "9.5.0",
    } = opts || {};
    if (!dialog) return null;

    const optionsEl = dialog.querySelector("#starter-options");
    const nameInput = dialog.querySelector("#wizard-project-name");
    const widthInput = dialog.querySelector("#wizard-width");
    const heightInput = dialog.querySelector("#wizard-height");
    const presetBar = dialog.querySelector("#wizard-resolution-presets");
    const sdkSelect = dialog.querySelector("#wizard-lvgl-release");
    const boardSelect = dialog.querySelector("#wizard-board-target");

    let selectedStarter = (starters[0] && starters[0].id) || "blank";

    const syncPresetHighlight = () => {
      if (!presetBar || !widthInput || !heightInput) return;
      const w = Number(widthInput.value);
      const h = Number(heightInput.value);
      presetBar.querySelectorAll("button[data-w]").forEach((btn) => {
        btn.classList.toggle("on", Number(btn.dataset.w) === w && Number(btn.dataset.h) === h);
      });
    };

    const selectStarter = (starter) => {
      selectedStarter = starter.id;
      if (optionsEl) {
        optionsEl.querySelectorAll("button[data-starter]").forEach((btn) => {
          btn.classList.toggle("on", btn.dataset.starter === selectedStarter);
        });
      }
      if (widthInput && starter.width) widthInput.value = String(starter.width);
      if (heightInput && starter.height) heightInput.value = String(starter.height);
      syncPresetHighlight();
    };

    if (optionsEl) {
      optionsEl.replaceChildren(...starters.map((starter) => {
        const button = document.createElement("button");
        button.type = "button";
        button.dataset.starter = starter.id;
        button.className = "wizard-starter-card";
        button.textContent = starter.label;
        button.addEventListener("click", () => selectStarter(starter));
        return button;
      }));
    }

    if (presetBar) {
      presetBar.replaceChildren(...RESOLUTION_PRESETS.map((preset) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.dataset.w = String(preset.width);
        btn.dataset.h = String(preset.height);
        btn.textContent = preset.label;
        btn.addEventListener("click", () => {
          if (widthInput) widthInput.value = String(preset.width);
          if (heightInput) heightInput.value = String(preset.height);
          syncPresetHighlight();
        });
        return btn;
      }));
    }

    if (sdkSelect) {
      sdkSelect.replaceChildren(...lvglReleases.map((rel) => {
        const opt = document.createElement("option");
        opt.value = rel;
        opt.textContent = `LVGL ${rel}` + (rel === "9.5.0" ? "（推荐）" : "（兼容旧设备）");
        return opt;
      }));
      sdkSelect.value = lvglReleases.includes(defaultRelease) ? defaultRelease : lvglReleases[0];
    }

    if (boardSelect) {
      const items = [{ id: "", label: "通用（仅导出 UI 源码）" }, ...boardTargets];
      boardSelect.replaceChildren(...items.map((item) => {
        const opt = document.createElement("option");
        opt.value = item.id || "";
        opt.textContent = item.label || item.name || item.id;
        return opt;
      }));
      boardSelect.value = "";
    }

    if (nameInput) nameInput.value = "";
    if (starters.length) selectStarter(starters[0]);
    if (widthInput) widthInput.oninput = syncPresetHighlight;
    if (heightInput) heightInput.oninput = syncPresetHighlight;

    dialog.returnValue = "cancel";
    const closed = new Promise((resolve) => dialog.addEventListener("close", resolve, { once: true }));
    dialog.showModal();
    await closed;
    if (dialog.returnValue !== "create") return null;

    return buildNewProjectPayload({
      starter: selectedStarter,
      project_name: nameInput ? nameInput.value : "",
      width: widthInput ? widthInput.value : 320,
      height: heightInput ? heightInput.value : 240,
      lvgl_release: sdkSelect ? sdkSelect.value : defaultRelease,
      board_target: boardSelect ? boardSelect.value : "",
    });
  }

  return {
    RESOLUTION_PRESETS,
    buildNewProjectPayload,
    openNewProjectWizard,
  };
});
