/* Inspector form rendering. The editor owns pending edits and their selection targets. */
"use strict";
window.createInspectorPanel = function ({
  $, LIVE_PROPERTY_FIELDS, CONTAINER_TYPES, WIDGET_ICONS, BINDING_LABELS,
  widgetCategory, widgetTypeLabel, syncColorSwatch, scrubValue, selectionContextKey,
  bindingUnavailable, commandAvailable, commandAsync, getFormState, summaryBusy, queueComponentProperty,
}) {
  const colorPalette = $("color-palette");
  const emptyOptions = [];
  const defaultParents = [{ id: "", label: "（页面）" }];
  const optionSources = new WeakMap();
  // The built-in form fields stay mounted across selections. Dynamic component
  // inputs are managed separately by renderComponentProps.
  const form = $("props");
  const fields = new Map();
  for (const name of [
    "id", "x", "y", "width", "height", "text", "samples", "min_value", "max_value", "value",
    "bg_color", "pressed_bg_color", "text_color", "border_color", "border_width", "radius", "opa", "font_size",
    "font_family", "font_id", "target", "asset", "image_align", "event_trigger", "event_action",
    "event_target", "event_property", "event_value", "event_callback", "event_transition", "event_duration", "checked", "visible", "locked",
  ]) {
    const input = form.elements[name];
    if (!input) continue;
    const label = input.closest(".color-field, label");
    fields.set(name, { input, label, color: label?.classList.contains("color-field") });
  }
  const dimensions = Array.from(form.querySelectorAll(".dimension"), label => ({
    label, input: label.control, prefix: label.querySelector(".scrub-prefix"),
  }));

  function syncText(node, text) {
    if (node.textContent !== text) node.textContent = text;
  }

  function syncAttribute(node, name, value) {
    if (node.getAttribute(name) !== value) node.setAttribute(name, value);
  }

  // Unchanged arrays retain their identity in a UI delta. Keep the option
  // elements, but always reconcile the selected value with the actual input.
  function syncOptions(select, source, createOptions) {
    if (optionSources.get(select) === source) return;
    select.replaceChildren(...createOptions(source));
    optionSources.set(select, source);
  }

  function syncValue(input, value) {
    const text = String(value ?? "");
    if (input.value !== text || input.validity?.badInput || (text === "" && input.selectedIndex === -1)) {
      input.value = text;
    }
  }

  const EVENT_LABELS = {
    clicked: "点击",
    pressed: "按下",
    released: "释放",
    value_changed: "值变化",
    ready: "就绪",
    cancel: "取消",
    focused: "获得焦点",
    defocused: "失去焦点",
    scroll: "滚动",
  };

  function parseTrackList(raw, fallback) {
    const text = String(raw || "").trim();
    if (!text) return fallback.slice();
    return text.split(",").map((part) => {
      const item = part.trim();
      if (!item) return null;
      if (/^\d+(\.\d+)?$/.test(item)) return Number(item);
      return item;
    }).filter((item) => item != null);
  }

  function renderLayoutPanel(widget, next) {
    const panel = $("layout-panel");
    if (!panel) return;
    const form = $("props");
    const multi = (next.selected_ids || []).length > 1;
    const type = widget && widget.type;
    const isContainer = !!(type && CONTAINER_TYPES.has(type)) && !multi;
    const managed = !!(widget && widget.managed_by_layout);
    const hidden = multi || (!isContainer && !managed);
    if (panel.hidden !== hidden) panel.hidden = hidden;
    if (hidden) return;
    panel.querySelector(".layout-hint").hidden = !isContainer;
    $("layout-child-hint").hidden = !managed;
    $("btn-apply-layout").hidden = !isContainer && widget?.parent_layout_type !== "grid";
    const flexBox = panel.querySelector('[data-role="flex-layout"]');
    const gridBox = panel.querySelector('[data-role="grid-layout"]');
    const gridChild = panel.querySelector('[data-role="grid-child"]');
    const containerBox = panel.querySelector('[data-role="container-layout"]');
    if (containerBox) containerBox.hidden = !isContainer;
    const layoutType = (widget && widget.layout_type) || "absolute";
    if (form.elements.layout_type) form.elements.layout_type.value = layoutType;
    if (flexBox) flexBox.hidden = !(isContainer && layoutType === "flex");
    if (gridBox) gridBox.hidden = !(isContainer && layoutType === "grid");
    if (gridChild) gridChild.hidden = !(widget && widget.parent_layout_type === "grid" && !multi);
    const layout = (widget && widget.layout) || {};
    if (form.elements.flex_flow) form.elements.flex_flow.value = layout.flow || "row_wrap";
    if (form.elements.flex_main_place) form.elements.flex_main_place.value = layout.main_place || "start";
    if (form.elements.flex_cross_place) form.elements.flex_cross_place.value = layout.cross_place || "start";
    if (form.elements.flex_track_place) form.elements.flex_track_place.value = layout.track_place || "start";
    if (form.elements.flex_row_gap) form.elements.flex_row_gap.value = layout.row_gap != null ? layout.row_gap : "";
    if (form.elements.flex_column_gap) form.elements.flex_column_gap.value = layout.column_gap != null ? layout.column_gap : "";
    if (form.elements.grid_columns) {
      form.elements.grid_columns.value = Array.isArray(layout.columns) ? layout.columns.join(",") : "1fr,1fr";
    }
    if (form.elements.grid_rows) {
      form.elements.grid_rows.value = Array.isArray(layout.rows) ? layout.rows.join(",") : "40,1fr";
    }
    const grid = (widget && widget.grid) || {};
    updateGridTrackActions();
    ["grid_column", "grid_row", "grid_column_span", "grid_row_span", "grid_x_align", "grid_y_align"].forEach((name) => {
      const key = name.replace(/^grid_/, "");
      if (!form.elements[name]) return;
      if (key === "column") form.elements[name].value = grid.column != null ? grid.column : 0;
      else if (key === "row") form.elements[name].value = grid.row != null ? grid.row : 0;
      else if (key === "column_span") form.elements[name].value = grid.column_span != null ? grid.column_span : 1;
      else if (key === "row_span") form.elements[name].value = grid.row_span != null ? grid.row_span : 1;
      else if (key === "x_align") form.elements[name].value = grid.x_align || "stretch";
      else if (key === "y_align") form.elements[name].value = grid.y_align || "stretch";
    });
  }

  function updateGridTrackActions() {
    const form = $("props");
    for (const [cmd, name] of [["del-col", "grid_columns"], ["del-row", "grid_rows"]]) {
      form.querySelector(`[data-layout-cmd="${cmd}"]`).hidden = parseTrackList(form.elements[name].value, []).length < 2;
    }
  }

  function commitLayoutPanel() {
    const form = $("props");
    if (!form) return;
    const layoutType = form.elements.layout_type ? form.elements.layout_type.value : "absolute";
    const payload = { interaction_id: "layout-" + Date.now() };
    if (form.elements.layout_type && !form.elements.layout_type.disabled && !$("layout-panel").querySelector('[data-role="container-layout"]').hidden) {
      if (layoutType === "absolute") {
        payload.layout = { type: "absolute" };
      } else if (layoutType === "flex") {
        payload.layout = {
          type: "flex",
          flow: form.elements.flex_flow.value,
          main_place: form.elements.flex_main_place.value,
          cross_place: form.elements.flex_cross_place.value,
          track_place: form.elements.flex_track_place.value,
        };
        if (form.elements.flex_row_gap.value !== "") payload.layout.row_gap = Number(form.elements.flex_row_gap.value);
        if (form.elements.flex_column_gap.value !== "") payload.layout.column_gap = Number(form.elements.flex_column_gap.value);
      } else if (layoutType === "grid") {
        payload.layout = {
          type: "grid",
          columns: parseTrackList(form.elements.grid_columns.value, ["1fr", "1fr"]),
          rows: parseTrackList(form.elements.grid_rows.value, [40, "1fr"]),
        };
      }
    }
    const gridChild = $("layout-panel").querySelector('[data-role="grid-child"]');
    if (gridChild && !gridChild.hidden) {
      payload.grid = {
        column: Number(form.elements.grid_column.value || 0),
        row: Number(form.elements.grid_row.value || 0),
        column_span: Number(form.elements.grid_column_span.value || 1),
        row_span: Number(form.elements.grid_row_span.value || 1),
        x_align: form.elements.grid_x_align.value || "stretch",
        y_align: form.elements.grid_y_align.value || "stretch",
      };
    }
    commandAsync("apply_layout", payload).then((result) => {
      if (result && result.error) $("status").textContent = result.error;
    });
  }

  // Keep the small-page datalist ready. On a large page, creating thousands
  // of options should only be part of editing an action that needs a target.
  const eagerEventTargetLimit = 200;
  let eventWidgets = emptyOptions;
  let listedWidgets = emptyOptions;
  function syncEventTargets(needed) {
    const rows = needed || eventWidgets.length <= eagerEventTargetLimit ? eventWidgets : emptyOptions;
    if (rows === listedWidgets) return;
    const list = $("event-target-options");
    if (!list) return;
    // Text and style edits change widget rows, but leave the target IDs intact.
    if (rows.length !== listedWidgets.length || rows.some((row, i) => row?.id !== listedWidgets[i]?.id)) {
      list.replaceChildren(...rows.filter(row => row?.id).map(row => new Option(String(row.id), String(row.id))));
    }
    listedWidgets = rows;
  }

  const eventTarget = form.elements.event_target;
  eventTarget?.addEventListener("focus", () => {
    if (!eventTarget.disabled) syncEventTargets(true);
  });

  function setEventDependentFields(form) {
    if (!form) return;
    const action = String((form.elements.event_action && form.elements.event_action.value) || "");
    const supported = form.dataset.eventsSupported === "true";
    const visibility = {
      event_page: action === "navigate",
      event_transition: action === "navigate",
      event_duration: action === "navigate" && !!form.elements.event_transition?.value,
      event_target: ["toggle", "show", "hide", "set"].includes(action),
      event_property: action === "set",
      event_value: action === "set",
      event_callback: action === "callback",
    };
    Object.entries(visibility).forEach(([name, shown]) => {
      setFieldEnabled(form, name, supported && shown);
    });
    syncEventTargets(supported && visibility.event_target);
    const valueInput = form.elements.event_value;
    const property = String((form.elements.event_property && form.elements.event_property.value) || "value");
    if (valueInput) {
      valueInput.placeholder = property === "visible" || property === "checked"
        ? "true 或 false"
        : property === "opa" ? "0–255" : property === "value" ? "数值" : "文字";
      valueInput.inputMode = property === "value" || property === "opa" ? "decimal" : "text";
    }
  }

  function renderExternalControl(widget, next) {
    const form = $("props");
    const group = $("external-control-group");
    if (!form || !group) return;
    const entries = externalControlEntries(widget, next);
    group.hidden = next.selected_ids.length !== 1 || !entries.length;
    if (group.hidden) return;
    const selected = new Set(widget.external_control && typeof widget.external_control === "object"
      && Array.isArray(widget.external_control.properties) ? widget.external_control.properties : []);
    const propertyHost = $("external-control-properties");
    const apiPreview = $("external-control-api-preview");
    const names = entries.map(([name]) => name);
    const fields = names.join(" ");
    if (propertyHost.dataset.fields !== fields) {
      const focused = propertyHost.contains(document.activeElement) ? document.activeElement.dataset.externalControlProperty : "";
      propertyHost.replaceChildren(...names.map((name) => {
        const row = document.createElement("label");
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.dataset.externalControlProperty = name;
        row.append(checkbox, BINDING_LABELS[name] || name);
        return row;
      }));
      propertyHost.dataset.fields = fields;
      if (focused) (propertyHost.querySelector(`[data-external-control-property="${focused}"]`) || propertyHost.querySelector("input"))?.focus();
    }
    propertyHost.querySelectorAll("input").forEach((input) => {
      const checked = selected.has(input.dataset.externalControlProperty);
      if (input.checked !== checked) input.checked = checked;
    });
    if (apiPreview) {
      const apis = entries.filter(([name, api]) => api && selected.has(name)).map(([, api]) => api + "(...)");
      syncText(apiPreview, next.generator === "v1"
        ? "旧稿使用生成 API v1；导出时选择具体的设备 SDK，以 v2 或更高版本生成属性接口。"
        : apis.join("\n"));
      apiPreview.hidden = !apiPreview.textContent;
    }
    const count = entries.filter(([name]) => selected.has(name)).length;
    $("btn-external-control-all").hidden = count === entries.length;
    $("btn-external-control-none").hidden = count === 0;
    const apiHint = $("external-control-hint");
    const hint = count ? `已选择 ${count} / ${entries.length} 项。` : "勾选需要从固件更新的属性。";
    syncText(apiHint, hint + (entries.length < Object.keys(widget.external_control_apis).length ? " 已接线的属性沿用数据绑定。" : ""));
  }

  function externalControlEntries(widget, next) {
    if (window.CanvasBridgeClient.snapshot?.framework !== "lvgl") return [];
    return Object.entries(widget?.external_control_apis || {}).filter(([, api]) => api || next.generator === "v1");
  }

  function updateOpacityPercent(input) {
    const value = input.valueAsNumber;
    syncText($("opacity-percent"), Number.isFinite(value) && input.validity.valid ? Math.round(value * 100 / 255) + "%" : "");
  }

  function setFieldEnabled(form, name, enabled) {
    const field = fields.get(name);
    const input = field ? field.input : form.elements[name];
    if (!input) return;
    if (input.disabled !== !enabled) input.disabled = !enabled;
    const label = field ? field.label : input.closest(".color-field, label");
    if (label && label.hidden !== !enabled) label.hidden = !enabled;
    if (!enabled && input.hasAttribute("aria-invalid")) {
      input.removeAttribute("aria-invalid");
      input.classList.remove("is-invalid");
    }
  }

  function renderComponentSummary(widget, next, mixed, hasSelection) {
    const summary = $("component-summary");
    if (!summary) return;
    summary.hidden = !hasSelection || !!next.run_mode;
    document.querySelector(".component-summary-actions").hidden = summary.hidden;
    if (summary.hidden) return;
    const ids = (next && next.selected_ids) || [];
    const multi = ids.length > 1;
    const type = $("component-summary-type");
    const name = $("component-summary-name");
    const context = $("component-summary-context");
    const count = $("component-summary-count");
    const visible = $("component-summary-visible");
    const lock = $("component-summary-lock");
    const copy = $("component-summary-copy");
    const remove = $("component-summary-delete");
    const readOnly = !!(next && next.run_mode) || summaryBusy();
    const arrange = $("selection-arrange");
    arrange.hidden = !multi;
    if (multi) {
      for (const button of arrange.children) {
        const needed = button.dataset.arrange.endsWith("space") ? 3 : 2;
        button.disabled = readOnly || next.arrange_count < needed;
        button.title = next.arrange_count < needed ? `需要 ${needed} 个独立、未锁定且可自由定位的控件` : button.getAttribute("aria-label");
      }
    }
    summary.classList.toggle("is-multi", multi);
    const category = multi ? "layout" : widgetCategory(widget);
    if (summary.dataset.category !== category) summary.dataset.category = category;
    const icon = multi ? "pages" : WIDGET_ICONS[widget?.native_mp4 ? "video" : widget?.type] || "widget";
    syncAttribute($("component-summary-icon"), "href", "#icon-" + icon);
    if (type) syncText(type, multi ? "多选" : (widgetTypeLabel(widget) || "控件"));
    if (context) {
      const scope = next && next.edit_scope;
      syncText(context, scope ? ("组件 / " + (scope.label || scope.name || "定义")) : ("页面 / " + ((next && next.current_page) || "")));
    }
    if (count) {
      count.hidden = !multi;
      syncText(count, multi ? (ids.length + " 个") : "");
    }
    if (name) {
      name.hidden = multi;
      name.disabled = multi || readOnly || !widget;
      if (multi) {
        name.value = "";
        name.placeholder = "已选择 " + ids.length + " 个控件";
        delete name.dataset.widgetId;
      } else if (name !== document.activeElement) {
        name.value = (widget && widget.id) || "";
        name.placeholder = "控件 ID";
        name.dataset.widgetId = (widget && widget.id) || "";
      }
    }
    const visibleMixed = mixed && mixed.has("visible");
    const lockedMixed = mixed && mixed.has("locked");
    if (visible) {
      visible.hidden = multi && visibleMixed;
      visible.disabled = readOnly || multi && visibleMixed || !widget;
      syncAttribute(visible.querySelector("use"), "href", widget?.visible === false ? "#icon-eye-off" : "#icon-eye");
      syncAttribute(visible, "title", visibleMixed ? "多选控件的可见性不一致" : (widget && widget.visible === false ? "显示所选控件" : "隐藏所选控件"));
      syncAttribute(visible, "aria-label", visible.title);
    }
    if (lock) {
      lock.hidden = multi && lockedMixed;
      lock.disabled = readOnly || multi && lockedMixed || !widget;
      syncAttribute(lock.querySelector("use"), "href", widget?.locked ? "#icon-lock" : "#icon-unlock");
      syncAttribute(lock, "title", lockedMixed ? "多选控件的锁定状态不一致" : (widget && widget.locked ? "解锁所选控件" : "锁定所选控件"));
      syncAttribute(lock, "aria-label", lock.title);
    }
    if (copy) copy.disabled = readOnly || !ids.length;
    if (remove) remove.disabled = readOnly || !ids.length;
  }

  function renderProps(widget, next) {
    const propsPane = $("props-pane");
    const pagePane = $("page-settings-pane");
    const heading = document.querySelector(".inspector-heading h2");
    const mixed = new Set((next && next.mixed_fields) || []);
    const sources = (next && next.property_sources) || {};
    const multiCount = (next && next.selected_ids && next.selected_ids.length) || 0;
    const hasSelection = !!widget || multiCount > 0;
    const multi = multiCount > 1;
    propsPane.hidden = !hasSelection && !next.run_mode;
    pagePane.hidden = hasSelection || next.run_mode;
    form.hidden = !hasSelection || next.run_mode;
    $("inspector-preview").hidden = !next.run_mode;
    pagePane.querySelector(".prop-grid").hidden = !!next.edit_scope;
    if ($("page-theme-section")) $("page-theme-section").hidden = !!next.edit_scope;
    syncText(pagePane.querySelector("h2"), next.edit_scope ? "组件定义" : "页面设置");
    syncText($("page-settings-hint"), next.edit_scope ? "点选组件内的控件即可编辑；修改会应用到所有实例。" : "点选画布或左侧树中的控件，即可编辑它的属性。");
    renderComponentSummary(widget, next, mixed, hasSelection);
    const selectionKey = JSON.stringify(next.selected_ids || []);
    if (colorPalette.open && colorPalette.dataset.selection !== selectionContextKey(next)) colorPalette.close();
    eventWidgets = form.hidden ? emptyOptions : next.widgets || emptyOptions;
    if (form.hidden) {
      syncEventTargets(false);
      form.dataset.selectionKey = selectionKey;
      delete form.dataset.contextKey;
      syncText(heading, "交互预览");
      return;
    }
    syncText(heading, multi ? "共同属性" : "控件属性");
    const type = widget?.type;
    const editable = new Set(next.editable_properties);
    const canBind = !bindingUnavailable();
    const eventsSupported = !!next.event_capability?.supported && commandAvailable("events");
    const hasParentChoice = (next.parent_options?.length || 0) > 1;
    const hasKeyboardTarget = type === "keyboard" && next.widgets.some((item) => item.type === "textarea");
    const contextKey = JSON.stringify([next.asset_context_token, next.current_page, next.edit_scope?.name, type,
      next.lvgl_release, next.generator, next.editable_properties, widget?.layout_type, widget?.parent_layout_type,
      widget?.component_prop_defaults, widget?.component_prop_bindings, widget?.external_control_apis, mixed.has("visible"), mixed.has("locked"),
      canBind, eventsSupported, hasParentChoice, hasKeyboardTarget]);
    const sameContext = form.dataset.contextKey === contextKey && form.dataset.selectionKey === selectionKey;
    const { pending, unfinished, desktopFileIo, knownPages } = getFormState();
    if (!sameContext || !pending) renderExternalControl(widget, next);
    if (sameContext && (pending || unfinished ||
        colorPalette.open ||
        (form.contains(document.activeElement) && !document.activeElement.matches(".color-swatch")) ||
        $("component-summary-name") === document.activeElement)) {
      // Keep suggestions current without overwriting a draft or an IME composition.
      syncEventTargets(eventTarget && !eventTarget.disabled);
      return;
    }
    if (form.dataset.contextKey !== contextKey) form.dataset.contextKey = contextKey;
    const hasVideo = !!widget?.native_mp4 && !multi;
    $("video-properties").hidden = !hasVideo;
    syncValue($("video-filename"), hasVideo ? widget.native_mp4 : "");
    $("btn-replace-video").hidden = !hasVideo || !desktopFileIo;
    const fontSelect = form.elements.font_id;
    if (fontSelect) {
      const registered = Array.isArray(next?.project_fonts) ? next.project_fonts : emptyOptions;
      syncOptions(fontSelect, registered, entries => [
        new Option("工程默认字体", ""),
        ...entries.map(entry => new Option(`${entry.label || entry.id} (${entry.id})`, entry.id)),
      ]);
    }
    const textLabel = { tabview: "页签名称（每行一个）", table: "单元格（换行分行，| 或制表符分列）",
      dropdown: "选项（每行一个）", roller: "选项（每行一个）" }[type];
    if ($("widget-text-label").textContent !== (textLabel || "文字")) $("widget-text-label").textContent = textLabel || "文字";
    if (form.elements.text.rows !== (textLabel ? 3 : 1)) form.elements.text.rows = textLabel ? 3 : 1;
    fields.forEach(({ input, label, color }, name) => {
      if (mixed.has(name)) {
        syncValue(input, "");
        if (input.placeholder !== "混合值") input.placeholder = "混合值";
      } else {
        if (input.placeholder === "混合值") input.placeholder = input.dataset.placeholder || "";
        if (["checked", "visible", "locked"].includes(name)) {
          syncValue(input, widget && widget[name] != null ? !!widget[name] : name === "visible");
        } else if (name !== "event_trigger") {
          syncValue(input, widget?.[name]);
        }
      }
      if (label) {
        label.classList.toggle("is-mixed", mixed.has(name));
        if (color) syncColorSwatch(input);
        const binding = !multi && widget?.binding?.[name];
        const source = sources[name] || (name === "pressed_bg_color" && widget?.pressed_bg_color ? "按下态 style" : "默认");
        if (label.dataset.valueSource !== source) label.dataset.valueSource = source;
        const mark = binding ? "bound" : source !== "默认" && !mixed.has(name) ? "set" : undefined;
        if (label.dataset.sourceMark !== mark) {
          if (mark) label.dataset.sourceMark = mark;
          else delete label.dataset.sourceMark;
        }
        const title = (binding ? "数据绑定 · " : "") + "值来源：" + (mixed.has(name) ? "混合值" : source) + " · 预览：" + label.dataset.updateKind;
        if (label.title !== title) label.title = title;
      }
    });
    updateOpacityPercent(form.elements.opa);
    dimensions.forEach(({ label, input, prefix }) => {
      const allowed = editable.has(input.name) && !mixed.has(input.name) && scrubValue(input) !== null;
      label.classList.toggle("can-scrub", allowed);
      const title = allowed ? "左右拖动微调，Esc 取消" : "请直接输入尺寸或位置";
      if (prefix.title !== title) prefix.title = title;
    });
    const parentSelect = form.elements.parent;
    if (parentSelect) {
      syncOptions(parentSelect, next.parent_options || defaultParents, items =>
        items.map(item => new Option(item.label || item.id || "（页面）", item.id || "")));
      syncValue(parentSelect, mixed.has("parent") ? "" : widget?.parent);
      const parentLabel = parentSelect.closest("label");
      if (parentLabel) parentLabel.classList.toggle("is-mixed", mixed.has("parent"));
    }
    const pageSelect = form.elements.event_page;
    if (pageSelect) {
      syncOptions(pageSelect, next.pages || knownPages, pages => [
        new Option("选择页面", ""),
        ...pages.map(page => new Option(page.name + (page.initial ? " (初始)" : ""), page.name)),
      ]);
      syncValue(pageSelect, widget?.event_page);
    }
    const eventCapability = (next && next.event_capability) || null;
    const supportedEvents = eventCapability && Array.isArray(eventCapability.events)
      ? eventCapability.events
      : Array.from((form.elements.event_trigger && form.elements.event_trigger.options) || []).map((option) => option.value);
    const triggerSelect = form.elements.event_trigger;
    if (triggerSelect) {
      const fallback = ["switch", "checkbox", "slider"].includes(type) ? "value_changed" : "clicked";
      const requested = widget?.event_trigger || fallback;
      if (eventCapability) syncOptions(triggerSelect, supportedEvents, events =>
        events.map(eventName => new Option(EVENT_LABELS[eventName] || eventName, eventName)));
      syncValue(triggerSelect, !eventCapability || supportedEvents.includes(requested) ? requested : (supportedEvents[0] || ""));
    }
    for (const name of ["id", ...LIVE_PROPERTY_FIELDS, "asset", "image_align"]) {
      setFieldEnabled(form, name, editable.has(name));
    }
    // The summary already has single-click visibility and lock actions. For a
    // mixed selection, offer an explicit destination state rather than a toggle.
    for (const name of ["visible", "locked"]) setFieldEnabled(form, name, editable.has(name) && mixed.has(name));
    setFieldEnabled(form, "target", editable.has("target") && hasKeyboardTarget);
    const align = form.elements.image_align;
    const stretch = align.querySelector('[value="stretch"]');
    stretch.hidden = stretch.disabled = next.lvgl_release === "8.4.0";
    if (stretch.disabled && align.value === "stretch") align.selectedIndex = -1;
    setFieldEnabled(form, "parent", editable.has("parent") && hasParentChoice);
    setFieldEnabled(form, "pressed_bg_color", commandAvailable("pressed-style"));
    if (colorPalette.open && form.elements[colorPalette.dataset.field]?.disabled) colorPalette.close();
    form.querySelector('[data-group="identity"]').hidden = !form.querySelector('[data-group="identity"] label:not([hidden])');
    form.querySelector('[data-group="event"]').hidden = !eventsSupported;
    setFieldEnabled(form, "event_trigger", eventsSupported);
    setFieldEnabled(form, "event_action", eventsSupported);
    form.dataset.eventsSupported = eventsSupported ? "true" : "false";
    form.dataset.eventSourceTrigger = (widget && widget.event_trigger) || "";
    setEventDependentFields(form);
    $("btn-pick-image").disabled = !editable.has("asset");
    $("btn-binding-wizard").hidden = !canBind;
    $("binding-entry-hint").hidden = !canBind;
    form.querySelector('[data-group="data"]').hidden = !canBind && !editable.has("value");
    renderComponentProps(widget, next, sources);
    renderLayoutPanel(widget, next);
    if (form.dataset.selectionKey !== selectionKey) form.dataset.selectionKey = selectionKey;
  }

  function renderComponentProps(widget, next, sources) {
    const host = $("component-props");
    const grid = host.querySelector("[data-role='component-props']");
    const defaults = widget?.component_prop_defaults || {};
    host.hidden = widget?.type !== "component" || next.selected_ids.length !== 1 || !Object.keys(defaults).length;
    if (grid.firstChild) grid.replaceChildren();
    if (host.hidden) return;
    const props = widget.component_props || {};
    Object.entries(defaults).forEach(([key, defaultValue]) => {
      const label = document.createElement("label");
      label.className = "span-2";
      label.dataset.valueSource = sources["prop:" + key] || "组件默认";
      if (label.dataset.valueSource !== "组件默认") label.dataset.sourceMark = "set";
      label.title = "值来源：" + label.dataset.valueSource + " · 预览：重建 · 留空使用组件默认值";
      const input = document.createElement("input");
      input.name = "prop__" + key;
      input.value = props[key] != null ? props[key] : "";
      input.placeholder = String(defaultValue ?? "") || "使用组件默认值";
      label.appendChild(document.createTextNode(key + " "));
      label.appendChild(input);
      grid.appendChild(label);
      const binding = widget.component_prop_bindings?.[key];
      if (binding?.type === "color") {
        const picker = document.createElement("input");
        picker.type = "color";
        picker.value = props[key] || defaultValue;
        picker.setAttribute("aria-label", key + " 颜色");
        picker.onchange = () => { input.value = picker.value; queueComponentProperty(widget.id, key, picker.value); };
        label.appendChild(picker);
      }
      input.addEventListener(binding ? "change" : "input", () => queueComponentProperty(widget.id, key, input.value));
    });
  }

  return {
    parseTrackList, updateGridTrackActions, commitLayoutPanel, setEventDependentFields,
    renderExternalControl, externalControlEntries, renderComponentSummary, renderProps, updateOpacityPercent,
  };
};
