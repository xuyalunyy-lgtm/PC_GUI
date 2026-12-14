/* Visual LVGL Theme / Token Editor + .lvgltheme.json serializer & controller. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.EditorThemeEditor = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const TOKEN_FIELDS = [
    { key: "screen_bg", label: "屏幕背景", type: "color" },
    { key: "surface", label: "卡片表面", type: "color" },
    { key: "primary", label: "主色 Primary", type: "color" },
    { key: "accent", label: "强调色 Accent", type: "color" },
    { key: "text", label: "正文文字", type: "color" },
    { key: "text_muted", label: "次要文字", type: "color" },
    { key: "border", label: "边框色", type: "color" },
    { key: "track", label: "滑轨背景", type: "color" },
    { key: "card_radius", label: "卡片圆角", type: "number", min: 0, max: 32 },
    { key: "button_radius", label: "按钮圆角", type: "number", min: 0, max: 32 },
  ];

  function normalizeHex(val, fallback) {
    const raw = String(val || "").trim();
    return /^#[0-9a-fA-F]{6}$/.test(raw) ? raw.toUpperCase() : fallback;
  }

  function buildCustomThemePayload(formValues, scope) {
    const v = formValues || {};
    const tokens = {
      name: String(v.name || "自定义品牌主题").trim() || "自定义品牌主题",
      mode: v.mode === "dark" ? "dark" : "light",
      screen_bg: normalizeHex(v.screen_bg, "#F4F6F9"),
      surface: normalizeHex(v.surface, "#FFFFFF"),
      primary: normalizeHex(v.primary, "#2196F3"),
      accent: normalizeHex(v.accent, "#0D9488"),
      text: normalizeHex(v.text, "#1F2937"),
      text_muted: normalizeHex(v.text_muted, "#5B6778"),
      border: normalizeHex(v.border, "#D8E0EA"),
      track: normalizeHex(v.track, "#DCE4EE"),
      card_radius: Math.max(0, Math.min(32, Math.round(Number(v.card_radius) || 0))),
      button_radius: Math.max(0, Math.min(32, Math.round(Number(v.button_radius) || 0))),
    };
    return {
      scope: scope === "page" ? "page" : "project",
      tokens,
    };
  }

  function parseThemeJsonText(text) {
    const parsed = JSON.parse(String(text || ""));
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("主题文件必须是 JSON 对象");
    }
    if (parsed.format && parsed.format !== "lvgl-theme") {
      throw new Error("不支持的主题文件格式：" + parsed.format);
    }
    return parsed;
  }

  // One switch, shown in both theme dialogs: replace manual colours too, or keep them (default).
  function themeCommandPayload(payload, doc) {
    const source = doc || (typeof document !== "undefined" ? document : null);
    return { ...payload, overwrite_custom: !!(source && source.querySelector("[data-theme-overwrite]:checked")) };
  }

  function mountThemeEditor({
    host,
    getScope,
    commandAsync,
    preparePreviewEdits,
    downloadJson,
    onToast,
  }) {
    if (!host) return { sync() {} };

    let currentMode = "light";
    const inputs = {};

    const grid = document.createElement("div");
    grid.className = "theme-token-grid";

    const nameRow = document.createElement("label");
    nameRow.className = "theme-token-name";
    nameRow.textContent = "主题名称 ";
    const nameInput = document.createElement("input");
    nameInput.type = "text";
    nameInput.id = "theme-editor-name";
    nameInput.placeholder = "自定义品牌主题";
    nameRow.appendChild(nameInput);
    inputs.name = nameInput;

    TOKEN_FIELDS.forEach((field) => {
      const label = document.createElement("label");
      label.className = "theme-token-field";
      const caption = document.createElement("span");
      caption.textContent = field.label;
      const input = document.createElement("input");
      input.type = field.type;
      input.dataset.tokenKey = field.key;
      if (field.type === "number") {
        input.min = String(field.min);
        input.max = String(field.max);
      }
      label.append(caption, input);
      grid.appendChild(label);
      inputs[field.key] = input;
    });

    const actions = document.createElement("div");
    actions.className = "theme-editor-actions";

    const btnApply = document.createElement("button");
    btnApply.type = "button";
    btnApply.className = "primary";
    btnApply.textContent = "应用自定义色板";
    btnApply.addEventListener("click", async () => {
      if (preparePreviewEdits) {
        const prep = await preparePreviewEdits();
        if (!prep.ok) return;
      }
      const values = { mode: currentMode, name: inputs.name.value };
      TOKEN_FIELDS.forEach((f) => { values[f.key] = inputs[f.key].value; });
      const payload = buildCustomThemePayload(values, typeof getScope === "function" ? getScope() : "project");
      await commandAsync("apply_custom_theme", themeCommandPayload(payload));
    });

    const btnPolarity = document.createElement("button");
    btnPolarity.type = "button";
    btnPolarity.id = "btn-theme-toggle-polarity";
    btnPolarity.textContent = "一键日/夜间换肤";
    btnPolarity.addEventListener("click", async () => {
      if (preparePreviewEdits) {
        const prep = await preparePreviewEdits();
        if (!prep.ok) return;
      }
      await commandAsync("toggle_theme_polarity", themeCommandPayload({
        scope: typeof getScope === "function" ? getScope() : "project",
      }));
    });

    const btnExport = document.createElement("button");
    btnExport.type = "button";
    btnExport.textContent = "导出 .lvgltheme.json";
    btnExport.addEventListener("click", async () => {
      const res = await commandAsync("export_theme_json", {});
      const doc = (res && res.result && res.result.document) || (res && res.document);
      if (doc && typeof downloadJson === "function") {
        const fname = (String(doc.name || "theme").replace(/[^\w\u4e00-\u9fff-]+/g, "_") || "theme") + ".lvgltheme.json";
        downloadJson(fname, JSON.stringify(doc, null, 2) + "\n");
        if (onToast) onToast("已导出主题文件：" + fname, "ok");
      }
    });

    const fileInput = document.createElement("input");
    fileInput.type = "file";
    fileInput.accept = ".json,.lvgltheme.json,application/json";
    fileInput.hidden = true;
    fileInput.addEventListener("change", async () => {
      const file = fileInput.files && fileInput.files[0];
      fileInput.value = "";
      if (!file) return;
      try {
        const text = await file.text();
        const doc = parseThemeJsonText(text);
        await commandAsync("import_theme_json", themeCommandPayload({
          document: doc,
          scope: typeof getScope === "function" ? getScope() : "project",
        }));
      } catch (err) {
        if (onToast) onToast("导入主题失败：" + (err && err.message ? err.message : String(err)), "error");
      }
    });

    const btnImport = document.createElement("button");
    btnImport.type = "button";
    btnImport.textContent = "导入主题…";
    btnImport.addEventListener("click", () => fileInput.click());

    actions.append(btnApply, btnPolarity, btnExport, btnImport, fileInput);
    host.replaceChildren(nameRow, grid, actions);

    return {
      sync(tokens) {
        if (!tokens || typeof tokens !== "object") return;
        currentMode = tokens.mode === "dark" ? "dark" : "light";
        if (inputs.name && tokens.name) inputs.name.value = String(tokens.name);
        TOKEN_FIELDS.forEach((f) => {
          const el = inputs[f.key];
          if (!el || tokens[f.key] == null) return;
          el.value = f.type === "color" ? normalizeHex(tokens[f.key], "#2196F3").toLowerCase() : String(tokens[f.key]);
        });
      },
    };
  }

  return {
    TOKEN_FIELDS,
    buildCustomThemePayload,
    parseThemeJsonText,
    themeCommandPayload,
    mountThemeEditor,
  };
});
