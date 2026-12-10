(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.EditorValueSources = api;
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";

  const BINDING_LABELS = Object.freeze({
    text: "文字", options: "选项", value: "数值", checked: "选中状态",
    visible: "可见性", enabled: "可用状态", asset: "图片资源",
    bg_color: "背景色", text_color: "文字颜色",
  });
  const BINDING_TYPES = Object.freeze({
    text: "string", options: "string", value: "number", checked: "boolean",
    visible: "boolean", enabled: "boolean", asset: "string",
    bg_color: "color", text_color: "color",
  });

  function dataBindingProperties(type) {
    const entries = [];
    if (["label", "button", "checkbox", "dropdown", "roller", "textarea"].includes(type)) entries.push("text");
    if (["dropdown", "roller"].includes(type)) entries.push("options");
    if (["slider", "bar", "arc"].includes(type)) entries.push("value");
    if (["switch", "checkbox"].includes(type)) entries.push("checked");
    entries.push("visible", "enabled");
    if (type === "image") entries.push("asset");
    entries.push("bg_color", "text_color");
    return entries.map((property) => [property, BINDING_LABELS[property]]);
  }

  function selectedBindingProperties(next) {
    const ids = new Set(next.selected_ids);
    const widgets = ids.size === 1 && next.selected_widget ? [next.selected_widget] : next.widgets.filter((row) => ids.has(row.id));
    const common = new Map();
    widgets.forEach((widget, index) => {
      let ports;
      if (widget.type === "component") {
        const definition = next.data_contract?.component_ports?.find((row) => row.component === widget.component);
        ports = definition?.ports || [];
      } else {
        ports = dataBindingProperties(widget.type).map(([id]) => {
          const writable = (id === "value" && ["slider", "bar", "arc"].includes(widget.type)) ||
            (id === "checked" && ["switch", "checkbox"].includes(widget.type)) || (id === "text" && widget.type === "textarea");
          return { id, type: BINDING_TYPES[id], direction: writable ? "inout" : "in" };
        });
      }
      if (index === 0) {
        for (const port of ports) common.set(port.id, { type: port.type, read: port.direction !== "out", write: port.direction !== "in" });
      } else {
        for (const [id, access] of common) {
          const port = ports.find((item) => item.id === id && item.type === access.type);
          if (!port) { common.delete(id); continue; }
          access.read &&= port.direction !== "out";
          access.write &&= port.direction !== "in";
          if (!access.read && !access.write) common.delete(id);
        }
      }
    });
    return common;
  }

  function bindingModeCompatible(point, mode, property) {
    const read = property.read && ["read", "read_write"].includes(point.access);
    const write = property.write && ["write", "read_write"].includes(point.access);
    return mode === "read" ? read : mode === "write" ? write : read && write;
  }

  function createValueSources(deps) {
    const $ = deps.$;
    const doc = deps.document || (typeof document !== "undefined" ? document : null);
    const win = deps.window || (typeof window !== "undefined" ? window : { innerWidth: 1200, innerHeight: 900 });
    const askConfirm = deps.askConfirm;
    const command = deps.command;

    function showValueSourceDetail(row, anchor) {
      const panel = $("value-source-popover");
      panel.replaceChildren();
      const title = doc.createElement("strong");
      title.textContent = row.property + " · " + row.source_label;
      const reason = doc.createElement("p");
      reason.textContent = row.reason;
      const dl = doc.createElement("dl");
      dl.className = "source-detail-grid";
      [
        ["数据点", row.point], ["方向", row.mode], ["设计值", row.design_value], ["页面值", row.page_value],
        ["设备值", row.device_value], ["用户值", row.user_value], ["等待写入", row.pending && row.pending.value],
        ["待办值", row.queued_value], ["失败输入", row.failed_value], ["最终显示", row.final_value],
      ].forEach(([key, value]) => {
        const dt = doc.createElement("dt");
        dt.textContent = key;
        const dd = doc.createElement("dd");
        dd.textContent = value == null ? "—" : String(value);
        dl.append(dt, dd);
      });
      const restore = doc.createElement("button");
      restore.type = "button";
      restore.textContent = "恢复数据控制（将显示 " + (row.restore_value == null ? "—" : row.restore_value) + "）";
      restore.addEventListener("click", async () => {
        const answer = await askConfirm(
          "恢复数据控制",
          "恢复后将采用设备值：" + (row.restore_value == null ? "—" : row.restore_value),
          [{ label: "取消", value: false }, { label: "恢复", value: true, primary: true }],
        );
        if (answer) command("release_data_override", { point: row.point });
        panel.hidden = true;
      });
      panel.append(title, reason, dl, restore);
      panel.hidden = false;
      const rect = anchor.getBoundingClientRect();
      panel.style.left = Math.min(win.innerWidth - 392, Math.max(12, rect.left)) + "px";
      panel.style.top = Math.min(win.innerHeight - 320, rect.bottom + 6) + "px";
    }

    function renderSelectedValueSources(next) {
      const rows = (next && next.selected_value_sources) || [];
      const host = $("selected-value-sources");
      if (host) host.replaceChildren();
      if (host) {
        rows.forEach((row) => {
          const line = doc.createElement("div");
          line.className = "value-source-row";
          const label = doc.createElement("span");
          label.textContent = (BINDING_LABELS[row.property] || row.property) + " · " + row.final_value;
          const button = doc.createElement("button");
          button.type = "button";
          button.textContent = row.source_label + " · 为什么？";
          button.addEventListener("click", () => showValueSourceDetail(row, button));
          line.append(label, button);
          host.appendChild(line);
        });
        host.dataset.selectionKey = JSON.stringify((next && next.selected_ids) || []);
      }
      doc.querySelectorAll(".canvas-value-source-badge").forEach((item) => item.remove());
      if (rows.length && (next.selected_ids || []).length === 1) {
        const box = Array.from(doc.querySelectorAll("#selection .sel-box")).find((item) => item.dataset.id === next.selected_ids[0]);
        if (box) {
          const badge = doc.createElement("button");
          badge.type = "button";
          badge.className = "canvas-value-source-badge";
          badge.textContent = rows[0].source_label;
          badge.addEventListener("click", () => showValueSourceDetail(rows[0], badge));
          box.appendChild(badge);
        }
      }
    }

    return { showValueSourceDetail, renderSelectedValueSources };
  }

  function createBindingWizard(deps) {
    const $ = deps.$;
    const doc = deps.document || (typeof document !== "undefined" ? document : null);
    const getLastUiState = deps.getLastUiState || (() => null);
    const getLatestRevision = deps.getLatestRevision || (() => 0);
    const getState = deps.getBindingWizardState;
    const setState = deps.setBindingWizardState;
    const flushPendingEdits = deps.flushPendingEdits || (async () => ({ ok: true, payload: {} }));
    const bindingUnavailable = deps.bindingUnavailable || (() => "");
    const capturePropertyTarget = deps.capturePropertyTarget || (() => ({ target_page: "", target_scope: "", target_ids: [] }));
    const commandAsync = deps.commandAsync;

    function closeBindingWizard() {
      const state = getState();
      $("binding-wizard").hidden = true;
      $("app").inert = false;
      state?.opener?.focus();
      setState(null);
    }

    async function openBindingWizard() {
      const flushed = await flushPendingEdits();
      if (!flushed.ok) return flushed;
      const reason = bindingUnavailable();
      if (reason) return { ok: false, error: reason };
      const lastUiState = getLastUiState();
      const properties = selectedBindingProperties(lastUiState);
      setState({
        step: 1, operation: "bind", properties, property: properties.keys().next().value, point: "", mode: "read",
        ownership: "external", excluded: new Set(), preflight: null, opener: doc.activeElement,
      });
      const wizard = $("binding-wizard");
      wizard.querySelectorAll("input").forEach((input) => {
        input.value = input.defaultValue;
        input.checked = input.defaultChecked;
      });
      wizard.querySelectorAll("select").forEach((select) => { select.selectedIndex = 0; });
      wizard.querySelectorAll("details").forEach((details) => { details.open = false; });
      $("app").inert = true;
      $("binding-wizard").hidden = false;
      renderBindingWizard();
      $("binding-property-options").querySelector(".selected")?.focus();
    }

    function bindingWizardRequest() {
      const state = getState();
      const lastUiState = getLastUiState();
      const target = capturePropertyTarget((lastUiState.selected_ids || [])[0]);
      const newId = state.operation === "bind" ? $("binding-new-id").value.trim() : "";
      let defaultValue = $("binding-new-default").value;
      const newType = $("binding-new-type").value;
      if (newType === "number" && defaultValue !== "") defaultValue = Number(defaultValue);
      if (newType === "boolean" && defaultValue !== "") defaultValue = /^(true|1|yes|是)$/i.test(defaultValue);
      const newPoint = newId ? { id: newId, type: newType, access: $("binding-new-access").value } : undefined;
      if (newPoint && defaultValue !== "") newPoint.default = defaultValue;
      const transformOp = state.operation === "bind" ? $("binding-transform-op").value : "identity";
      let transform = "identity";
      if (transformOp === "scale") transform = { read: [{ op: "scale", factor: Number($("binding-transform-factor").value || 1), offset: Number($("binding-transform-offset").value || 0) }] };
      else if (transformOp === "clamp") transform = { read: [{ op: "clamp", min: Number($("binding-transform-min").value), max: Number($("binding-transform-max").value) }] };
      else if (transformOp === "round") transform = { read: [{ op: "round", step: Number($("binding-transform-factor").value || 1) }] };
      else if (transformOp === "format") transform = { read: [{ op: "format", template: String($("binding-transform-template").value || "{value}"), decimals: 1 }] };
      if (transformOp !== "identity" && state.mode === "write") {
        transform = { read: [], write: (transform.read || []).slice() };
      } else if (transformOp !== "identity" && state.mode === "two_way" && transformOp !== "format") {
        transform.write = (transform.read || []).slice();
      }
      state.transform = transform;
      return {
        operation: state.operation, base_revision: getLatestRevision(),
        target_page: target.target_page, target_scope: target.target_scope,
        target_ids: target.target_ids, excluded_ids: Array.from(state.excluded),
        property: state.property, point: newId || state.point, mode: state.mode,
        ownership: state.ownership,
        transform: state.transform || "identity",
        new_point: state.operation === "bind" ? newPoint : undefined,
      };
    }

    async function refreshBindingPreflight() {
      const state = getState();
      if (state?.step !== 4) return;
      state.preflight = null;
      $("binding-wizard-apply").disabled = true;
      const request = bindingWizardRequest();
      state.latestRequest = request;
      const result = await commandAsync("preflight_data_binding", request);
      if (getState() !== state || state.step !== 4 || state.latestRequest !== request) return;
      state.preflight = result;
      renderBindingWizardReview();
    }

    function makeBindingChoice(label, description, checked, disabled, onChoose) {
      const button = doc.createElement("button");
      button.type = "button";
      button.className = "binding-choice" + (checked ? " selected" : "") + (disabled ? " incompatible" : "");
      button.disabled = !!disabled;
      const marker = doc.createElement("span"); marker.textContent = checked ? "●" : "○";
      const title = doc.createElement("strong"); title.textContent = label;
      const hint = doc.createElement("small"); hint.textContent = description || "";
      button.append(marker, title, hint);
      button.addEventListener("click", onChoose);
      return button;
    }

    function updateTransformFields() {
      const op = $("binding-transform-op").value;
      for (const [field, visible] of [
        ["factor", op === "scale" || op === "round"], ["offset", op === "scale"],
        ["min", op === "clamp"], ["max", op === "clamp"], ["template", op === "format"],
      ]) {
        const input = $("binding-transform-" + field);
        input.closest("label").hidden = input.disabled = !visible;
      }
    }

    function renderBindingWizard() {
      const state = getState();
      if (!state) return;
      const lastUiState = getLastUiState();
      $("binding-wizard-step-label").textContent = "步骤 " + state.step + " / 4";
      doc.querySelectorAll(".binding-wizard-steps li").forEach((row) => row.classList.toggle("active", Number(row.dataset.step) === state.step));
      doc.querySelectorAll(".binding-step").forEach((row) => { row.hidden = Number(row.dataset.step) !== state.step; });
      $("binding-wizard-back").hidden = state.step === 1;
      $("binding-wizard-next").hidden = state.step === 4;
      $("binding-wizard-apply").hidden = state.step !== 4;
      $("binding-target-summary").textContent = (lastUiState.selected_ids || []).length > 1
        ? "将预检查当前选中的 " + lastUiState.selected_ids.length + " 个控件；不兼容项不会被静默跳过。"
        : "为 " + (lastUiState.selected_ids || [""])[0] + " 连接数据。";
      if (state.step === 1) {
        $("binding-operation").value = state.operation;
        const host = $("binding-property-options"); host.replaceChildren();
        state.properties.forEach(({ type }, property) => {
          host.appendChild(makeBindingChoice(BINDING_LABELS[property] || property, "需要 " + type + " 数据", state.property === property, false, () => {
            state.property = property; state.point = ""; renderBindingWizard();
          }));
        });
      } else if (state.step === 2) {
        const host = $("binding-point-options"); host.replaceChildren();
        $("binding-create-point").hidden = state.operation !== "bind";
        const query = String($("binding-point-search").value || "").toLowerCase();
        const showBad = $("binding-show-incompatible").checked;
        const property = state.properties.get(state.property);
        const expectedType = property.type;
        ((lastUiState.data_contract || {}).points || []).forEach((point) => {
          const typeOk = state.operation === "set_ownership" || point.type === expectedType;
          const visible = String(point.id || "").toLowerCase().includes(query);
          const directionOk = state.operation !== "bind" || ["read", "write"].some((mode) => bindingModeCompatible(point, mode, property));
          const compatible = typeOk && directionOk;
          if (!visible || (!compatible && !showBad)) return;
          let reason = point.type + " · " + point.access;
          if (!typeOk) reason = "类型为 " + point.type + "，需要 " + expectedType;
          else if (!directionOk) reason += "（读写方向不兼容）";
          host.appendChild(makeBindingChoice(point.id, reason, state.point === point.id, !compatible, () => {
            state.point = point.id; $("binding-new-id").value = ""; renderBindingWizard();
          }));
        });
        $("binding-new-type").value = expectedType || "string";
      } else if (state.step === 3) {
        const host = $("binding-mode-options"); host.replaceChildren();
        const ownershipRow = $("binding-ownership-row"); ownershipRow.hidden = state.operation !== "set_ownership";
        $("binding-ownership").value = state.ownership;
        const point = ((lastUiState.data_contract || {}).points || []).find((row) => row.id === state.point) || { access: $("binding-new-access").value };
        if (state.operation === "unbind") host.textContent = "只移除所选属性的绑定。";
        else if (state.operation === "set_ownership") host.textContent = "预检查会列出该数据点的所有读写位置。";
        else {
          const modes = [["read", "只接收", "设备更新控件"], ["write", "只写出", "控件操作写入设备"], ["two_way", "双向", "设备与控件互相同步"]]
            .filter(([mode]) => bindingModeCompatible(point, mode, state.properties.get(state.property)));
          if (!modes.some(([mode]) => mode === state.mode)) state.mode = modes[0]?.[0] || "";
          modes.forEach(([mode, label, hint]) => {
            host.appendChild(makeBindingChoice(label, hint, state.mode === mode, false, () => { state.mode = mode; renderBindingWizard(); }));
          });
          if (!modes.length) {
            host.textContent = "这个数据点的读写权限不适合所选属性。请返回选择其他数据点。";
            $("binding-wizard-next").hidden = true;
          }
        }
      } else if (state.step === 4) {
        $("binding-transform-op").closest("details").hidden = state.operation !== "bind";
        updateTransformFields();
        refreshBindingPreflight();
      }
    }

    function renderBindingWizardReview() {
      const state = getState();
      const checked = state && state.preflight;
      if (!checked) return;
      const preview = checked.preview || {};
      const host = $("binding-preview"); host.replaceChildren();
      [["设计值", preview.design_value], ["模拟设备值", preview.device_value], ["用户输入", preview.user_value], ["最终优先级", preview.priority]].forEach(([label, value]) => {
        const row = doc.createElement("div"); const strong = doc.createElement("strong"); strong.textContent = label + "："; row.append(strong, doc.createTextNode(value == null ? "—" : String(value))); host.appendChild(row);
      });
      const targets = $("binding-target-results"); targets.replaceChildren();
      (checked.targets || []).forEach((item) => {
        const row = doc.createElement("div"); row.className = item.status === "incompatible" || item.status === "error" ? "error" : "";
        const box = doc.createElement("input"); box.type = "checkbox"; box.checked = !state.excluded.has(item.widget_id);
        box.addEventListener("change", () => { if (box.checked) state.excluded.delete(item.widget_id); else state.excluded.add(item.widget_id); refreshBindingPreflight(); });
        row.append(box, doc.createTextNode(" " + item.widget_id + " · " + item.status + (item.reason ? " · " + item.reason : ""))); targets.appendChild(row);
      });
      $("binding-issues").textContent = (checked.errors || []).concat(checked.warnings || []).map((item) => item.message || String(item)).join("\n");
      $("binding-wizard-apply").disabled = !checked.can_apply;
    }

    return {
      closeBindingWizard,
      openBindingWizard,
      bindingWizardRequest,
      refreshBindingPreflight,
      makeBindingChoice,
      updateTransformFields,
      renderBindingWizard,
      renderBindingWizardReview,
    };
  }

  return {
    BINDING_LABELS,
    BINDING_TYPES,
    dataBindingProperties,
    selectedBindingProperties,
    bindingModeCompatible,
    createValueSources,
    createBindingWizard,
  };
});
