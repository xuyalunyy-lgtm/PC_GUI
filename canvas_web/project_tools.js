/* Project-wide panels read data on demand. Dialog drafts are bound to the revision they display. */
"use strict";
/* project_font as the font controls describe it; compression is stored only when on. */
function projectFontSettings(current, { bpp, characters, compress }) {
  const font = { ...current, bpp, characters };
  if (compress) font.compress = true;
  else delete font.compress;
  return font;
}
function offlineChangeRows(changes) {
  const labels = { x: "X 坐标", y: "Y 坐标", width: "宽度", height: "高度", bg_color: "背景色",
    text_color: "文字颜色", theme: "主题", page: "新增页面", widget: "新增控件" };
  return changes.map(row => [
    row.page ?? "所有页面", row.widget ?? (row.page == null ? "工程画布" : "页面"),
    labels[row.property] ?? row.property, String(row.before ?? "未设置"),
    row.property === "page" ? String(row.after) + " 个控件" : String(row.after),
  ]);
}
if (typeof module !== "undefined") module.exports = { projectFontSettings, offlineChangeRows };
if (typeof window !== "undefined") window.createProjectTools = function ({ $, commandAsync, getState, capturePropertyTarget, preparePreviewEdits, askConfirm, selectionContextKey }) {
  const bridge = window.CanvasBridgeClient;
  const parts = { main: "主体", indicator: "指示器", knob: "旋钮", items: "条目", selected: "选中项", cursor: "光标", scrollbar: "滚动条" };
  const properties = { bg_color: "背景色", text_color: "文字颜色", transform_scale: "等比缩放（256 = 原大）",
    outline_width: "描边宽度", outline_color: "描边颜色", outline_opa: "描边不透明度",
    shadow_width: "阴影宽度", shadow_color: "阴影颜色", shadow_opa: "阴影不透明度",
    border_width: "边框宽度", border_color: "边框颜色", radius: "圆角", opa: "不透明度" };
  const preferred = { default: "bg_color", pressed: "transform_scale", focused: "outline_width", checked: "bg_color",
    disabled: "opa", edited: "outline_color" };
  const prop = $("style-property"), part = $("style-part"), value = $("style-value");
  let styleState = "default", catalog, edit, budget, focusData, panelRequest = 0;
  let aiRequest = 0, aiDraft, reference;
  let focusedWidget = "", encoderEditing = false;
  function setFocusedWidget(id, editing) {
    if (focusedWidget === id && encoderEditing === editing) return;
    focusedWidget = id;
    encoderEditing = editing;
    for (const tr of $("focus-rows")?.children || []) {
      tr.setAttribute("aria-current", String(!!id && tr.dataset.widget === id));
      tr.dataset.editing = String(editing && tr.dataset.widget === id);
    }
  }
  const context = state => ({ revision: state.revision, asset_context_token: state.asset_context_token });
  const current = result => result && result.revision === getState()?.revision && result.asset_context_token === getState().asset_context_token;
  const status = (text, id = "status") => { $(id).textContent = text; };
  async function send(name, payload, errorId) {
    const result = await commandAsync(name, payload);
    if (!result.ok) status(result.error || "操作未完成", errorId);
    return result;
  }
  function options(select, values, label, initial) {
    select.replaceChildren(...values.map(key => new Option(label(key), key)));
    if (values.includes(initial)) select.value = initial;
  }
  options(prop, Object.keys(properties), key => properties[key]);

  function renderValue() {
    const state = getState(), widget = state?.selected_widget;
    if (!widget) return;
    const multi = state.selected_ids.length > 1, isColor = prop.value.endsWith("_color");
    const rules = (widget.styles || []).filter(r => (r.part || "main") === part.value && (r.state || "default") === styleState);
    const base = part.value === "main" && styleState === "default" ? widget.style : null;
    const stored = Object.assign({}, base, ...rules.map(r => r.props))[prop.value];
    value.type = isColor ? "text" : "number";
    value.value = multi ? "" : stored ?? "";
    value.placeholder = multi ? "批量设置" : isColor ? "继承 · #RRGGBB" : "继承";
    value.readOnly = multi && isColor;
    $("style-color").hidden = !isColor;
    $("style-apply").hidden = $("style-inherit").hidden = multi && isColor;
    $("default-appearance").hidden = styleState !== "default" || part.value !== "main";
    $("style-states").querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.state === styleState)));
  }
  $("style-states").onclick = e => {
    const state = e.target.closest("[data-state]")?.dataset.state;
    if (state) { styleState = state; prop.value = preferred[state]; renderValue(); }
  };
  prop.onchange = part.onchange = renderValue;
  function widgetTarget() {
    const target = capturePropertyTarget(getState().selected_widget.id);
    return { ...target, interaction_id: "" };
  }
  function styleEdit(newValue, target = widgetTarget()) {
    return send("apply_properties", { ...target, patch: { selector_style: { state: styleState, part: part.value, property: prop.value, value: newValue } } });
  }
  $("style-apply").onclick = () => {
    const color = prop.value.endsWith("_color");
    if (color ? !window.EditorColorPalette.resolveColor(value.value, bridge.snapshot) : !value.value || !Number.isInteger(value.valueAsNumber)) {
      status(color ? "请输入 #RRGGBB 或工程中的 $令牌" : "请输入整数"); value.focus(); return;
    }
    styleEdit(color ? value.value : value.valueAsNumber);
  };
  $("style-inherit").onclick = () => styleEdit(null);
  $("style-color").onclick = () => {
    const state = getState(), target = widgetTarget(), key = selectionContextKey(state);
    const color = window.EditorColorPalette.resolveColor(value.value, bridge.snapshot) ? value.value : null;
    const palette = $("color-palette");
    palette.dataset.field = "selector_style";
    palette.dataset.selection = key;
    window.EditorColorPalette.open({ title: properties[prop.value], context: `${state.selected_ids.length} 个控件 · ${parts[part.value]}`,
      current: color || (state.selected_ids.length > 1 ? "批量设置" : "主题默认"), color,
      project: bridge.snapshot, recentColors: [] }, chosen => {
      if (selectionContextKey(bridge.options) === key && current(context(state))) styleEdit(chosen || null, target);
    });
  };
  $("motion-apply").onclick = () => {
    const animation = {};
    if ($("entry-effect").value) Object.assign(animation, { entry: $("entry-effect").value, duration_ms: $("entry-ms").valueAsNumber });
    if (!$("value-ms").disabled && $("value-ms").value) animation.value_ms = $("value-ms").valueAsNumber;
    if ([animation.duration_ms, animation.value_ms].some(n => n !== undefined && !(Number.isInteger(n) && n >= 1 && n <= 10000))) {
      status("动效时长应为 1–10000 毫秒"); return;
    }
    send("apply_properties", { ...widgetTarget(), patch: { animation } });
  };

  function row(...values) {
    const tr = document.createElement("tr");
    for (const item of values) {
      const td = document.createElement("td");
      if (item instanceof Node) td.appendChild(item);
      else td.textContent = item;
      tr.appendChild(td);
    }
    return tr;
  }
  function renderStrings() {
    if (!catalog) return;
    const locale = $("i18n-locale").value, strings = catalog.translations[locale] || {};
    const locked = !!getState().run_mode;
    $("locale-add").disabled = $("locale-import").disabled = locked;
    $("locale-remove").disabled = locked || !locale;
    const rows = document.createDocumentFragment();
    for (const [key, source] of Object.entries(catalog.sources)) {
      const button = document.createElement("button");
      button.textContent = Object.hasOwn(strings, key) ? strings[key] || "（空译文）" : "（使用原文）";
      button.disabled = !locale || locked;
      button.onclick = () => {
        edit = { ...context(catalog), locale, key };
        $("translation-title").textContent = `${locale} · ${key}`;
        $("translation-source").textContent = source;
        $("translation-value").value = Object.hasOwn(strings, key) ? strings[key] : source;
        status("", "translation-status"); $("translation-edit").showModal(); $("translation-value").focus();
      };
      rows.appendChild(row(key, source, button));
    }
    $("translation-rows").replaceChildren(rows);
  }
  $("i18n-locale").onchange = renderStrings;
  async function saveString(newValue) {
    const result = await send("edit_translations", { ...edit, operation: "set", value: newValue }, "translation-status");
    if (result.ok) $("translation-edit").close();
  }
  $("translation-save").onclick = () => saveString($("translation-value").value);
  $("translation-clear").onclick = () => saveString(null);
  $("locale-add").onclick = async () => {
    if (!current(catalog)) return;
    const locale = $("locale-name").value.trim();
    const result = await send("edit_translations", { ...context(catalog), locale, operation: "add" });
    if (result.ok) { $("locale-name").value = ""; await refreshPanel("i18n", locale); }
  };
  $("locale-remove").onclick = async () => {
    if (!current(catalog)) return;
    const locale = $("i18n-locale").value, target = context(catalog);
    if (await askConfirm(`删除 ${locale} 译文？`, "删除后可撤销。", [{ label: "取消", value: false }, { label: "删除", value: true }])) {
      await send("edit_translations", { ...target, operation: "delete", locale });
    }
  };
  let importTarget;
  $("locale-import").onclick = () => {
    if (!current(catalog)) return;
    importTarget = context(catalog); $("locale-file").value = ""; $("locale-file").click();
  };
  $("locale-file").onchange = async e => {
    const file = e.target.files[0];
    if (!file) return;
    try {
      const text = await file.text(), format = file.name.split(".").pop().toLowerCase();
      if (await askConfirm("导入翻译表？", "替换当前工程的全部译文；可以一次撤销。",
        [{ label: "取消", value: false }, { label: "导入", value: true }])) await send("edit_translations", { ...importTarget, text, format, operation: "import" });
    } catch (error) { status(error.message); }
  };
  for (const format of ["csv", "json"]) $("locale-" + format).onclick = async () => {
    const result = await send("export_translations", { format });
    if (!result.ok) return;
    const url = URL.createObjectURL(new Blob([format === "csv" ? "\uFEFF" : "", result.text], { type: format === "csv" ? "text/csv;charset=utf-8" : "application/json" }));
    const link = document.createElement("a");
    link.href = url; link.download = "ui_strings." + format; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  $("canvas-locale").onchange = () => send("set_canvas_locale", { ...context(getState()), locale: $("canvas-locale").value });

  const formats = ["auto", "RGB565", "RGB565A8", "ARGB8888", "A8", "L8", "I4"];
  function formatChoices() {
    const asset = $("format-asset").value;
    options($("format-choice"), asset ? ["inherit", ...formats] : formats,
      key => key === "inherit" ? "使用工程默认" : key, asset ? budget.image_formats[asset] || "inherit" : budget.image_format);
  }
  $("format-asset").onchange = formatChoices;
  async function updateAssetSettings(settings) {
    if (!current(budget)) return;
    const result = await send("set_asset_settings", {...context(budget), ...settings});
    if (result.ok && current(result)) showBudget(result);
  }
  $("format-choice").onchange = () => updateAssetSettings({asset: $("format-asset").value, image_format: $("format-choice").value});
  function updateFont(importFont) {
    return updateAssetSettings({import_font: importFont, font: projectFontSettings(budget.project_font,
      {bpp: Number($("font-bpp").value), characters: $("font-chars").value, compress: $("font-compress").checked})});
  }
  $("font-save").onclick = () => updateFont(false);
  $("font-import").onclick = () => updateFont(true);
  $("font-reset").onclick = () => updateAssetSettings({font: {}});

  $("expose-save").onclick = () => {
    const state = getState();
    return send("expose_component_prop", {...context(state), component: state.edit_scope?.name,
      widget: state.selected_widget?.id, key: $("expose-name").value.trim(), field: $("expose-field").value,
      default: $("expose-default").value.trim()});
  };
  $("expose-field").onchange = () => {
    const w = getState().selected_widget;
    $("expose-default").value = w?.[$("expose-field").value] || ($("expose-field").value === "asset" ? "" : "#000000");
  };
  for (const operation of ["capture", "apply", "remove"]) $("preset-" + operation).onclick = async () => {
    const state = getState(), name = (operation === "capture" ? $("preset-name") : $("preset-list")).value.trim();
    if (!name) { status("请填写或选择数据快照名称"); return; }
    const replace = operation === "capture" && state.data_presets?.includes(name);
    if ((replace || operation === "remove") && !await askConfirm(replace ? "替换数据快照？" : "删除数据快照？", name,
      [{label: "取消", value: false}, {label: "确定", value: true}])) return;
    const result = await send("data_preset", {...context(state), run_epoch: state.run_epoch, operation, name, replace});
    if (result.ok && operation === "capture") $("preset-list").value = name;
  };

  function showBudget(report) {
    budget = report;
    const bytes = n => n == null ? "未知（未计入）" : `${(n / 1024).toFixed(1)} KiB`;
    // The two totals first, then the breakdown; each is its own item so the line can wrap.
    const peak = report.peak_ram ?? report.ram;
    const summary = [`Flash ${bytes(report.flash)}`, `RAM 峰值 ${bytes(peak)}`, `单页最大 ${bytes(report.ram)}`];
    if (report.static_ram) summary.push(`常驻（数据绑定与路由）${bytes(report.static_ram)}`);
    summary.push(`静态图片相对 ARGB8888 节省 ${report.image_saved_bytes} B`);
    const readOnly = !!getState().run_mode;
    $("image-formats").hidden = getState().lvgl_release !== "9.5.0";
    options($("format-asset"), ["", ...report.assets.filter(a => !a.name.toLowerCase().endsWith(".gif")).map(a => a.name)],
      key => key || "工程默认", $("format-asset").value);
    formatChoices();
    $("budget-font").textContent = report.project_font.source || "内置思源黑体";
    $("font-bpp").value = String(report.project_font.bpp || 4);
    $("font-chars").value = report.project_font.characters || "";
    $("font-compress").checked = report.project_font.compress === true;
    const nfList = $("named-fonts-list");
    if (nfList) {
      const items = Array.isArray(report.project_fonts) ? report.project_fonts : [];
      if (!items.length) {
        nfList.textContent = "尚未添加额外命名字体（所有控件使用工程默认字体）。";
      } else {
        nfList.replaceChildren(...items.map((entry) => {
          const row = document.createElement("div");
          row.className = "named-font-row";
          const info = document.createElement("span");
          info.textContent = `${entry.label || entry.id} [${entry.id}] · ${entry.source} · ${entry.bpp || 4}bpp`;
          const del = document.createElement("button");
          del.type = "button";
          del.textContent = "移除";
          del.addEventListener("click", () => send("remove_project_font", { id: entry.id }).then((result) => {
            if (result.ok && current(result)) showBudget(result);
          }));
          row.append(info, del);
          return row;
        }));
      }
    }
    for (const id of ["format-choice", "font-save", "font-reset", "font-bpp", "font-chars", "font-compress"]) $(id).disabled = readOnly;
    $("font-import").disabled = readOnly || !getState().desktop_file_io;
    if (report.styles) {
      const s = report.styles;
      summary.push(`${s.pool_count} 个常量样式池，${s.flash} B Flash（去重 ${s.flash_dedup_percent}%）`,
        `动态内联 ${s.dynamic_inline} 项`, `与逐项内联相比，峰值 RAM 节省 ${s.peak_ram_reduction} B`,
        `常量样式本体堆增量 ${s.const_heap} B`);
    }
    $("budget-total").replaceChildren(...summary.map((text, index) => {
      const item = document.createElement("span");
      item.textContent = text;
      if (index < 2) item.className = "is-total";
      return item;
    }));
    $("budget-flash").value = report.limits.flash_kb ?? "";
    $("budget-ram").value = report.limits.ram_kb ?? "";
    $("budget-save").disabled = !!getState().run_mode;
    $("budget-rows").replaceChildren(...report.fonts.map(f => row(`字库 ${f.size} px`, `${f.glyphs} 字形 · ${f.bpp} bpp`, bytes(f.bytes))),
      ...report.assets.map(a => row(a.name, a.format, a.bytes == null ? bytes(null) : `${a.bytes} B` +
        (a.saved_bytes != null ? `（节省 ${a.saved_bytes} B）` : ""))), ...report.pages.map(p => row(p.name, `${p.objects} 个 LVGL 对象`, bytes(p.ram))));
    $("budget-warnings").replaceChildren(...report.warnings.map(w => {
      const li = document.createElement("li"); li.textContent = w.message;
      if (w.page_id) {
        const btn = document.createElement("button"); btn.textContent = `定位 ${w.page_id}${w.widget_id ? "/" + w.widget_id : ""}`;
        btn.onclick = () => send("focus_issue", { page_id: w.page_id, widget_id: w.widget_id }); li.append(" ", btn);
      }
      return li;
    }));
  }
  $("budget-save").onclick = () => {
    if (!current(budget)) return;
    const limits = {};
    for (const key of ["flash", "ram"]) {
      const input = $("budget-" + key);
      if (input.value) limits[key + "_kb"] = input.valueAsNumber;
    }
    send("set_resource_budget", { ...context(budget), limits });
  };
  function showFocusGroup(data) {
    focusData = data;
    const rows = $("focus-rows");
    const summary = $("focus-summary");
    const autoBtn = $("focus-auto-sort");
    if (!rows) return;
    const items = Array.isArray(data.items) ? data.items : [];
    const readOnly = !!getState().run_mode;
    const focusableIds = items.filter(item => item.focusable).map(item => item.id);
    if (summary) summary.textContent = `${data.page || ""} · ${focusableIds.length} / ${items.length} 个控件加入 lv_group`;
    if (autoBtn) autoBtn.disabled = readOnly || focusableIds.length < 2;
    if ($("focus-fill-missing")) $("focus-fill-missing").disabled = readOnly || !items.some(item => item.focusable && item.focus_order == null);
    if ($("focus-ring")) $("focus-ring").disabled = readOnly || !focusableIds.length;
    rows.replaceChildren(...items.map(item => {
      const tr = document.createElement("tr");
      tr.dataset.widget = item.id;
      tr.setAttribute("aria-current", String(item.id === focusedWidget));
      tr.dataset.editing = String(item.id === focusedWidget && encoderEditing);
      const rankTd = document.createElement("td");
      rankTd.textContent = item.group_index != null ? `#${item.group_index}` : "—";
      const chkTd = document.createElement("td");
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.checked = !!item.focusable;
      chk.disabled = readOnly;
      chk.setAttribute("aria-label", `${item.id} 参与焦点`);
      chk.onchange = async () => {
        const res = await send("set_widget_focusable", { id: item.id, focusable: chk.checked });
        if (res.ok) showFocusGroup(res);
      };
      chkTd.append(chk);
      const nameTd = document.createElement("td");
      nameTd.textContent = `${item.id} (${item.type})` + (item.label ? ` · ${item.label}` : "");
      const actTd = document.createElement("td");
      const pos = focusableIds.indexOf(item.id);
      if (pos >= 0) {
        const up = document.createElement("button");
        up.type = "button"; up.textContent = "↑"; up.title = "上移焦点顺序";
        up.disabled = readOnly || pos === 0;
        up.onclick = async () => {
          const nextOrder = focusableIds.slice();
          [nextOrder[pos - 1], nextOrder[pos]] = [nextOrder[pos], nextOrder[pos - 1]];
          const res = await send("set_focus_order", { order: nextOrder });
          if (res.ok) showFocusGroup(res);
        };
        const down = document.createElement("button");
        down.type = "button"; down.textContent = "↓"; down.title = "下移焦点顺序";
        down.disabled = readOnly || pos === focusableIds.length - 1;
        down.onclick = async () => {
          const nextOrder = focusableIds.slice();
          [nextOrder[pos], nextOrder[pos + 1]] = [nextOrder[pos + 1], nextOrder[pos]];
          const res = await send("set_focus_order", { order: nextOrder });
          if (res.ok) showFocusGroup(res);
        };
        actTd.append(up, " ", down, " ");
      }
      const locate = document.createElement("button");
      locate.type = "button"; locate.textContent = "定位";
      locate.onclick = () => send("select", { ids: [item.id] });
      actTd.append(locate);
      tr.append(rankTd, chkTd, nameTd, actTd);
      return tr;
    }));
  }
  if ($("focus-auto-sort")) {
    $("focus-auto-sort").onclick = async () => {
      const res = await send("set_focus_order", { auto_layout: true });
      if (res.ok) showFocusGroup(res);
    };
  }
  if ($("focus-ring")) $("focus-ring").onclick = async () => {
    const result = await send("apply_focus_ring", {});
    if (result.ok) showFocusGroup(result);
  };
  if ($("focus-fill-missing")) $("focus-fill-missing").onclick = async () => {
    const result = await send("set_focus_order", { fill_missing: true });
    if (result.ok) showFocusGroup(result);
  };

  async function refreshPanel(name, locale) {
    const request = ++panelRequest;
    if (!getState() || !["budget", "i18n", "focus"].includes(name)) return;
    const cmd = name === "budget" ? "resource_report" : name === "focus" ? "get_focus_group" : "get_translations";
    const result = await send(cmd, {});
    if (!result.ok || request !== panelRequest || !current(result)) return;
    if (name === "budget") { showBudget(result); return; }
    if (name === "focus") { showFocusGroup(result); return; }
    catalog = result;
    options($("i18n-locale"), Object.keys(result.translations), key => key, locale || $("i18n-locale").value || getState().canvas_locale);
    renderStrings();
  }

  const dialog = $("ai-draft");
  function discardDraft(id) {
    if (id) void commandAsync("discard_offline_draft", { draft_id: id });
  }
  function resetDraft(message = "") {
    discardDraft(aiDraft);
    ++aiRequest; aiDraft = null;
    $("ai-apply").disabled = true; $("ai-preview").disabled = false;
    $("ai-layout").hidden = true;
    $("ai-review-changes").hidden = true;
    $("ai-change-rows").replaceChildren();
    window.CanvasRenderer.reconcileWidgets({ nodes: [] }, $("ai-board"));
    $("ai-changes").textContent = ""; status(message, "ai-status");
  }
  async function openAI() {
    const flushed = await preparePreviewEdits();
    if (!flushed.ok) { status(flushed.error); return; }
    resetDraft(); reference = null; $("ai-sketch").value = ""; $("ai-prompt").value = "";
    $("ai-reference").disabled = !window.DesignReview.referenceImage();
    dialog.showModal(); $("ai-prompt").focus();
  }
  $("ai-reference").onclick = () => {
    reference = window.DesignReview.referenceImage(); $("ai-sketch").value = "";
    resetDraft(reference ? "已选用当前页的设计校对参考图" : "当前页没有参考图");
  };
  $("ai-sketch").onchange = () => { reference = null; resetDraft(); };
  $("ai-prompt").oninput = () => resetDraft();
  $("ai-close").onclick = () => dialog.close();
  dialog.onclose = () => resetDraft();
  $("ai-review").onclick = () => { dialog.close(); window.DesignReview.open(); };
  $("ai-preview").onclick = async () => {
    resetDraft("正在生成并校验 DSL…");
    const state = getState(), request = aiRequest, target = { ...context(state), page: state.current_page, selected_ids: state.selected_ids };
    $("ai-preview").disabled = true;
    try {
      let image = "";
      const file = $("ai-sketch").files[0];
      if (file) {
        if (file.size > 6000000) throw new Error("草图请小于 6 MB");
        image = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result.split(",")[1]); reader.onerror = () => reject(reader.error);
          reader.readAsDataURL(file);
        });
      } else if (reference) {
        const canvas = document.createElement("canvas"); canvas.width = reference.naturalWidth; canvas.height = reference.naturalHeight;
        canvas.getContext("2d").drawImage(reference, 0, 0); image = canvas.toDataURL("image/png").split(",")[1];
      }
      if (request !== aiRequest) return;
      const result = await commandAsync("preview_offline_draft", { ...target, prompt: $("ai-prompt").value, image });
      if (request !== aiRequest || !dialog.open) { discardDraft(result.draft_id); return; }
      if (!result.ok) throw new Error(result.error);
      const { screen } = result.scene, board = $("ai-board");
      $("ai-layout").querySelector("svg").setAttribute("viewBox", `0 0 ${screen.width} ${screen.height}`);
      window.CanvasRenderer.updateScreenBackground(board, screen);
      window.CanvasRenderer.reconcileWidgets(result.scene, board);
      $("ai-layout").hidden = false;
      aiDraft = result.draft_id;
      const changes = result.changes || [];
      $("ai-change-rows").replaceChildren(...offlineChangeRows(changes).map(cells => {
        const row = document.createElement("tr");
        cells.forEach(text => { row.insertCell().textContent = text; });
        return row;
      }));
      $("ai-screen-warning").hidden = !changes.some(row => row.page == null);
      $("ai-review-changes").hidden = !changes.length;
      $("ai-changes").textContent = JSON.stringify(result.patch, null, 2);
      status(result.patch.length ? `${result.page} · ${changes.length} 项改动 · DSL 校验通过` : "没有需要应用的改动", "ai-status");
      $("ai-apply").disabled = !result.patch.length;
    } catch (error) { if (request === aiRequest) status(error.message, "ai-status"); }
    finally { if (request === aiRequest) $("ai-preview").disabled = false; }
  };
  $("ai-apply").onclick = async () => {
    $("ai-apply").disabled = true;
    const result = await send("apply_offline_draft", { draft_id: aiDraft }, "ai-status");
    if (result.ok) { aiDraft = null; dialog.close(); status(`已应用 ${result.applied} 项改动，可一次撤销`); }
  };

  function sync(next, previous) {
    const changed = !previous || next.revision !== previous.revision || next.asset_context_token !== previous.asset_context_token;
    const selection = !previous || selectionContextKey(next) !== selectionContextKey(previous);
    if (changed || previous?.run_mode !== next.run_mode) {
      const names = next.data_presets || [];
      options($("preset-list"), names, name => name, $("preset-list").value);
      $("preset-apply").disabled = !next.run_mode || !names.length;
      $("preset-remove").disabled = !names.length;
    }
    if (selection || changed || previous?.run_mode !== next.run_mode) {
      $("component-expose").hidden = !next.edit_scope || next.run_mode || next.selected_ids?.length !== 1;
      $("expose-field").querySelector('[value="asset"]').disabled = next.selected_widget?.type !== "image";
      if (selection && !$("component-expose").hidden) {
        $("expose-field").value = next.selected_widget.type === "image" ? "asset" : "bg_color";
        $("expose-default").value = next.selected_widget[$("expose-field").value] || "#000000";
        $("expose-name").value = "";
      }
    }
    if (changed || next.canvas_locale !== previous?.canvas_locale) {
      const locales = next.canvas_locales || [];
      options($("canvas-locale"), ["", ...locales], key => key || "原文", next.canvas_locale || "");
      $("canvas-locale-label").hidden = !locales.length;
    }
    if (changed || selection) {
      const w = next.selected_widget;
      if (selection) styleState = "default";
      if (w) {
        const available = Object.keys(parts).filter(p => w.style_parts?.includes(p));
        options(part, available, p => parts[p], selection ? "main" : part.value);
        if (selection) prop.value = preferred.default;
        renderValue();
        $("widget-motion").hidden = next.selected_ids.length !== 1;
        $("entry-effect").value = w.animation?.entry || ""; $("entry-ms").value = w.animation?.duration_ms ?? 250;
        $("value-ms").value = w.animation?.value_ms ?? ""; $("value-ms").disabled = !["bar", "slider"].includes(w.type);
      }
      if (dialog.open) resetDraft("选区或工程已改变，请重新生成");
    }
    if (changed || previous?.current_page !== next.current_page || previous?.run_mode !== next.run_mode || previous?.workspace_layout?.drawer_open !== next.workspace_layout?.drawer_open) {
      const layout = next.workspace_layout;
      if (layout?.drawer_open) refreshPanel(layout.drawer_panel);
    }
  }
  return { sync, refreshPanel, openAI, setFocusedWidget };
};
