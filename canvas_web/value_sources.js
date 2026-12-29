(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.EditorValueSources = api;
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";

  const BINDING_LABELS = Object.freeze({
    text: "文字", options: "选项", value: "数值", checked: "选中状态",
    visible: "可见性", enabled: "可用状态", asset: "图片资源",
    bg_color: "背景色", text_color: "文字颜色", display: "展示内容",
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
    if (["slider", "bar", "arc", "spinbox"].includes(type)) entries.push("value");
    if (["switch", "checkbox"].includes(type)) entries.push("checked");
    entries.push("visible", "enabled");
    if (type === "image") entries.push("asset");
    entries.push("bg_color", "text_color");
    return entries.map((property) => [property, BINDING_LABELS[property]]);
  }

  function selectedWidgets(next) {
    const ids = new Set(next.selected_ids);
    return ids.size === 1 && next.selected_widget ? [next.selected_widget] : next.widgets.filter((row) => ids.has(row.id));
  }

  function selectedBindingProperties(next) {
    const widgets = selectedWidgets(next);
    const common = new Map();
    widgets.forEach((widget, index) => {
      let ports;
      if (widget.type === "component") {
        const definition = next.data_contract?.component_ports?.find((row) => row.component === widget.component);
        ports = definition?.ports || [];
      } else {
        ports = dataBindingProperties(widget.type).map(([id]) => {
          const writable = (id === "value" && ["slider", "bar", "arc", "spinbox"].includes(widget.type)) ||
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
    // A whole chart or collection is simulator-only, never a device point.
    const kind = widgets[0]?.type;
    if (["list", "table", "chart"].includes(kind) && widgets.every((w) => w.type === kind)) {
      return new Map([["display", { type: kind, simulatorOnly: true }], ...common]);
    }
    return common;
  }

  const MOCK_HINTS = {
    number: "每行一个整数，范围 −32767 至 32767",
    string: "每行一组文字",
    boolean: "每行一组，填开或关，也可填 true 或 false",
    color: "每行一个颜色，例如 #08786B",
    list: "组与组之间空一行。每行一项，可用 | 分隔名称和值",
    table: "组与组之间空一行。每行一条记录，用 | 分列",
    chart: "每行一组曲线，用逗号分隔 2 至 64 个整数",
    options: "组与组之间空一行。每行一个选项",
  };

  function mockPresets(kind) {
    if (kind === "boolean") return [
      ["switch", "开关状态", [true, false]],
      ["pulse", "间歇信号", [true, false, false, false]],
    ];
    if (kind === "color") return [
      ["status", "正常 / 预警 / 告警", ["#08786B", "#AD5800", "#C02F35"]],
      ["cool", "冷色渐变", ["#0284C7", "#0D9488", "#4F46E5"]],
    ];
    if (kind === "chart") return [
      ["load", "负载趋势", [[16, 25, 42, 30, 35], [45, 60, 56, 69, 75], [78, 82, 94, 86, 98]]],
      ["temperature", "温度趋势", [[20, 25, 31, 28, 32], [32, 35, 42, 51, 49], [49, 55, 58, 62, 75]]],
    ];
    if (kind === "list" || kind === "table") return [
      ["status", "设备状态", ["状态|平稳运行\n温度|34 °C\n转速|1200 rpm", "状态|高负载\n温度|57 °C\n转速|2450 rpm", "状态|异常告警\n温度|88 °C\n转速|3120 rpm"]],
      ["environment", "环境监测", ["温度|24 °C\n湿度|48 %", "温度|28 °C\n湿度|56 %", "温度|32 °C\n湿度|62 %"]],
    ];
    if (kind === "options") return [
      ["mode", "工作模式", ["自动\n手动", "节能\n标准\n强劲", "待机\n休眠"]],
      ["speed", "风速档位", ["低速\n中速", "中速\n高速", "自动\n静音"]],
    ];
    const readings = [
      ["temperature", "温度", [24, 38, 67], " °C"], ["humidity", "湿度", [35, 52, 78], " %"],
      ["battery", "电量", [96, 58, 12], " %"],
    ];
    // Use the normal 0–100 gauge range here. Raw RPM would pin all three frames at the maximum.
    if (kind === "number") return [...readings, ["speed", "转速（%）", [30, 61, 78]]];
    return [
      ...readings.map(([id, name, values, unit]) => [id, name, values.map((value) => value + unit)]),
      ["speed", "转速", ["1200 rpm", "2450 rpm", "3120 rpm"]],
      ["switch", "开关状态", ["开启", "关闭"]], ["status", "设备状态", ["平稳运行", "高负载", "异常告警"]],
    ];
  }

  function groupSeparator(kind) {
    return ["list", "table", "options"].includes(kind) ? "\n\n" : "\n";
  }

  function mockText(value) {
    if (typeof value === "boolean") return value ? "开" : "关";
    return Array.isArray(value) ? value.join(", ") : String(value);
  }

  function readMockSeries(kind, preset, input, seconds) {
    const interval = Math.round(Number(seconds) * 1000);
    if (!(interval >= 200 && interval <= 3600000) || interval / 1000 !== Number(seconds))
      throw new Error("轮播间隔应在 0.2 至 3600 秒之间，最多三位小数。");
    const groups = input.trim().split(groupSeparator(kind) === "\n" ? /\n/ : /\n[ \t]*\n+/);
    if (groups.length < 2 || groups.length > 64) throw new Error("请填写 2 至 64 组数据。");
    const values = groups.map((text, index) => {
      function fail(message) { throw new Error("第 " + (index + 1) + " 组" + message); }
      function integer(raw) {
        const [min, max] = kind === "chart" ? [-32768, 32766] : [-32767, 32767];
        if (!/^[+-]?\d+$/.test(raw.trim()) || Number(raw) < min || Number(raw) > max) fail("应填写 " + min + " 至 " + max + " 的整数。");
        return Number(raw);
      }
      const value = text.trim();
      if (!value || /[\u0000-\u0008\u000b-\u001f\ud800-\udfff]/u.test(value)) fail("不能为空或包含无效字符。");
      if (kind === "number") return integer(value);
      if (kind === "chart") {
        const points = value.split(/[,，]/);
        if (points.length < 2 || points.length > 64) fail("需要 2 至 64 个采样值。");
        return points.map(integer);
      }
      if (kind === "boolean") {
        if (/^(true|1|开|是)$/i.test(value)) return true;
        if (/^(false|0|关|否)$/i.test(value)) return false;
        fail("应填写开或关、true 或 false、1 或 0。");
      }
      if (kind === "color" && !/^#[0-9a-f]{6}$/i.test(value)) fail("应填写六位颜色，例如 #08786B。");
      if (Array.from(value).length > 256) fail("最多 256 个字符。");
      if (kind === "table" || kind === "list") {
        const rows = value.split("\n");
        const columns = kind === "table" ? 8 : 2;
        if (rows.length > 32 || rows.some((row) => row.split("|").length > columns)) fail("最多 32 行、" + columns + " 列。");
      }
      return value;
    });
    return { preset, interval_ms: interval, values };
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
    let playbackTimer = null;

    function stopPlayback() {
      clearInterval(playbackTimer);
      playbackTimer = null;
    }

    function resetSource() {
      const state = getState();
      const prop = state.properties.get(state.property);
      const selected = state.selection;
      const saved = selected.map((w) => w.simulator_data?.[state.property]);
      state.canMock = state.operation === "bind" && state.property !== "asset" && selected.every((w) => w.type !== "component");
      state.hasSeries = saved.some(Boolean);
      state.mock = state.canMock && (state.simulatorOnly || prop.simulatorOnly || state.hasSeries);
      state.mockKind = state.property === "options" ? "options" : prop.type;
      state.mockReady = false;
      state.removing = false;
      state.point = "";
      state.excluded.clear();
      $("binding-new-id").value = "";
      if (!state.canMock) return;
      const common = saved.every((item) => JSON.stringify(item) === JSON.stringify(saved[0]));
      state.saved = common ? saved[0] : null;
      state.mixed = !common;
    }

    function validateSeries() {
      const state = getState();
      if (state?.step !== 2 || !state.mock) return;
      try {
        state.series = state.removing ? null : readMockSeries(state.mockKind, $("binding-mock-preset").value,
          $("binding-mock-values").value, $("binding-mock-interval").value);
        $("binding-mock-count").textContent = state.removing ? "确认后恢复默认行为" : state.series.values.length + " 组 · 循环播放";
        $("binding-mock-error").textContent = "";
        $("binding-wizard-next").disabled = false;
      } catch (error) {
        state.series = undefined;
        $("binding-mock-count").textContent = "";
        $("binding-mock-error").textContent = error.message;
        $("binding-wizard-next").disabled = true;
      }
    }

    function renderSeries(state) {
      const preset = $("binding-mock-preset");
      const interval = $("binding-mock-interval");
      const values = $("binding-mock-values");
      const remove = $("binding-mock-remove");
      if (!state.mockReady) {
        const presets = mockPresets(state.mockKind);
        const encode = (items) => items.map(mockText).join(groupSeparator(state.mockKind));
        preset.replaceChildren();
        for (const [id, name] of [...presets, ["custom", "自定义"]]) {
          const option = doc.createElement("option");
          option.value = id;
          option.textContent = id === "custom" ? name : "内置 · " + name;
          preset.appendChild(option);
        }
        const saved = state.saved;
        preset.value = !saved ? presets[0][0] : presets.some(([key]) => key === saved.preset) ? saved.preset : "custom";
        interval.value = String((saved?.interval_ms || 3000) / 1000);
        values.value = encode(saved?.values || presets[0][2]);
        let custom = preset.value === "custom" ? values.value : null;
        preset.onchange = () => {
          const entry = presets.find(([key]) => key === preset.value);
          values.value = entry ? encode(entry[2]) : custom ?? values.value;
          validateSeries();
        };
        values.oninput = () => {
          preset.value = "custom";
          custom = values.value;
          validateSeries();
        };
        interval.oninput = validateSeries;
        remove.onclick = () => { state.removing = !state.removing; renderSeries(state); };
        state.mockReady = true;
      }
      $("binding-mock-hint").textContent = MOCK_HINTS[state.mockKind] + "。编辑即自定义。";
      remove.hidden = !state.hasSeries;
      remove.textContent = state.removing ? "取消移除" : "移除模拟数据";
      preset.disabled = values.disabled = interval.disabled = state.removing;
      validateSeries();
    }

    function renderDisplayFrame(host, kind, values, current) {
      if (kind === "chart") {
        // Use the native simulator's fixed Y range so peaks compare across groups.
        const low = Math.min(0, ...values.flat()), high = Math.max(100, ...values.flat());
        const svg = doc.createElementNS("http://www.w3.org/2000/svg", "svg");
        svg.setAttribute("viewBox", "0 0 480 100");
        svg.setAttribute("aria-hidden", "true");
        const line = doc.createElementNS(svg.namespaceURI, "polyline");
        line.setAttribute("points", current.map((v, i) =>
          (4 + i * 472 / (current.length - 1)) + "," + (96 - 92 * (v - low) / (high - low))).join(" "));
        svg.appendChild(line);
        const samples = doc.createElement("small");
        samples.textContent = mockText(current);
        host.replaceChildren(svg, samples);
      } else if (kind === "list" || kind === "table") {
        const grid = doc.createElement("table");
        grid.className = "playback-" + kind;
        for (const row of current.split("\n")) {
          const tr = doc.createElement("tr");
          for (const field of row.split("|")) {
            const cell = doc.createElement("td");
            cell.textContent = field;
            tr.appendChild(cell);
          }
          grid.appendChild(tr);
        }
        host.replaceChildren(grid);
      } else {
        host.textContent = mockText(current);
      }
    }

    function renderPlayback(state) {
      const series = state.series;
      const value = $("binding-playback-value");
      const toggle = $("binding-playback-toggle");
      const next = $("binding-playback-next");
      toggle.hidden = next.hidden = !series;
      $("binding-playback-title").textContent = BINDING_LABELS[state.property] + " · " + (series ? "数据预览" : "移除模拟数据");
      let index = 0;
      const render = () => {
        const current = series?.values[index];
        if (series) renderDisplayFrame(value, state.mockKind, series.values, current);
        else value.textContent = "移除后，此属性将恢复模拟器的默认行为。";
        value.style.borderLeftColor = state.mockKind === "color" && series ? current : "";
        value.style.borderLeftWidth = state.mockKind === "color" && series ? "24px" : "0";
        $("binding-playback-position").textContent = series
          ? "第 " + (index + 1) + " / " + series.values.length + " 组 · 每 " + series.interval_ms / 1000 + " 秒切换" : "";
      };
      const advance = () => { index = (index + 1) % series.values.length; render(); };
      const play = () => {
        playbackTimer = setInterval(advance, series.interval_ms);
        toggle.textContent = "暂停";
      };
      const pause = () => { stopPlayback(); toggle.textContent = "继续"; };
      toggle.onclick = () => playbackTimer === null ? play() : pause();
      next.onclick = () => { pause(); advance(); };
      render();
      if (series) play();
    }

    function closeBindingWizard() {
      stopPlayback();
      const state = getState();
      $("binding-wizard").hidden = true;
      $("app").inert = false;
      state?.opener?.focus();
      setState(null);
    }

    async function openBindingWizard(simulatorOnly = false) {
      const flushed = await flushPendingEdits();
      if (!flushed.ok) return flushed;
      const reason = bindingUnavailable(simulatorOnly);
      if (reason) return { ok: false, error: reason };
      const lastUiState = getLastUiState();
      const properties = selectedBindingProperties(lastUiState);
      if (simulatorOnly) properties.delete("asset");
      let selection = selectedWidgets(lastUiState);
      // Multi-selection rows stay compact. Resolve their saved series only when the wizard opens.
      if (selection.length > 1) {
        const project = deps.getSnapshot?.();
        const scope = lastUiState.edit_scope;
        const rows = scope ? project?.components?.find((row) => row.name === scope.name)?.widgets
          : project?.pages?.find((row) => row.name === lastUiState.current_page)?.widgets || project?.widgets;
        const byId = new Map((rows || []).map((row) => [row.id, row]));
        selection = selection.map((widget) => byId.get(widget.id) || widget);
      }
      const property = [...properties.keys()].find((key) => selection.some((w) => w.simulator_data?.[key])) || properties.keys().next().value;
      setState({
        step: 1, operation: "bind", simulatorOnly, properties, property, selection, point: "", mode: "read",
        ownership: "external", excluded: new Set(), preflight: null, opener: doc.activeElement,
      });
      const wizard = $("binding-wizard");
      wizard.querySelectorAll("input").forEach((input) => {
        input.value = input.defaultValue;
        input.checked = input.defaultChecked;
      });
      wizard.querySelectorAll("select").forEach((select) => { select.selectedIndex = 0; });
      wizard.querySelectorAll("details").forEach((details) => { details.open = false; });
      resetSource();
      $("app").inert = true;
      $("binding-wizard").hidden = false;
      renderBindingWizard();
      $("binding-property-options").querySelector(".selected")?.focus();
    }

    function bindingWizardRequest() {
      const state = getState();
      const lastUiState = getLastUiState();
      const target = capturePropertyTarget((lastUiState.selected_ids || [])[0]);
      if (state.mock) {
        return {
          operation: "simulate", base_revision: getLatestRevision(),
          target_page: target.target_page, target_ids: target.target_ids, excluded_ids: Array.from(state.excluded),
          target_scope: target.target_scope ? "component:" + target.target_scope : "",
          property: state.property, simulator_data: state.series,
        };
      }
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
      stopPlayback();
      const lastUiState = getLastUiState();
      $("binding-wizard-step-label").textContent = "步骤 " + state.step + " / 4";
      doc.querySelectorAll(".binding-wizard-steps li").forEach((row) => row.classList.toggle("active", Number(row.dataset.step) === state.step));
      doc.querySelectorAll(".binding-step").forEach((row) => { row.hidden = Number(row.dataset.step) !== state.step; });
      $("binding-wizard-back").hidden = state.step === 1;
      $("binding-wizard-next").disabled = false;
      $("binding-wizard-next").hidden = state.step === 4;
      $("binding-wizard-apply").hidden = state.step !== 4;
      $("binding-wizard-apply").textContent = state.mock ? (state.removing ? "确认移除" : "应用模拟数据") : "应用绑定";
      $("binding-mode-title").textContent = state.mock ? "轮播预览" : "同步方向";
      const note = $("binding-mock-note");
      note.hidden = !state.mock || state.step === 1;
      note.textContent = (state.mixed ? "所选控件的原配置不同，确认后将统一更改。 " : "") +
        "模拟数据随工程保存，仅在下次原生验证中生效。正式导出和设备绑定保持不变。" +
        ($("native-demo-data").checked === false ? " 当前已关闭轮播，请在「设计工具」中开启「原生模拟器数据轮播」。" : "");
      $("binding-target-summary").textContent = (lastUiState.selected_ids || []).length > 1
        ? "将预检查当前选中的 " + lastUiState.selected_ids.length + " 个控件；不兼容项不会被静默跳过。"
        : "为 " + (lastUiState.selected_ids || [""])[0] + " 连接数据。";
      if (state.step === 1) {
        $("binding-operation").value = state.operation;
        $("binding-operation-row").hidden = !!state.simulatorOnly;
        const host = $("binding-property-options"); host.replaceChildren();
        state.properties.forEach(({ type, simulatorOnly }, property) => {
          if (simulatorOnly && state.operation !== "bind") return;
          const saved = state.selection?.filter((widget) => widget.simulator_data?.[property]) || [];
          const hint = state.operation === "bind" && saved.length ? "已模拟 · " + (state.selection.length > 1 ?
            saved.length + " 个控件" : saved[0].simulator_data[property].values.length + " 组")
            : simulatorOnly || state.simulatorOnly ? "仅模拟数据" : "需要 " + type + " 数据";
          host.appendChild(makeBindingChoice(BINDING_LABELS[property] || property, hint, state.property === property, false, () => {
            if (state.property !== property) { state.property = property; resetSource(); }
            renderBindingWizard();
          }));
        });
      } else if (state.step === 2) {
        $("binding-sources").hidden = !state.canMock || !!state.simulatorOnly || !!state.properties.get(state.property).simulatorOnly;
        $("binding-device").hidden = !!state.mock;
        $("binding-mock").hidden = !state.mock;
        for (const [id, mock] of [["binding-source-device", false], ["binding-source-mock", true]]) {
          const button = $(id);
          button.setAttribute("aria-pressed", String(!!state.mock === mock));
          button.onclick = () => { state.mock = mock; renderBindingWizard(); };
        }
        if (state.mock) { renderSeries(state); return; }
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
        $("binding-playback").hidden = !state.mock;
        if (state.mock) { renderPlayback(state); return; }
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
        $("binding-transform-op").closest("details").hidden = state.mock || state.operation !== "bind";
        $("binding-preview").replaceChildren();
        $("binding-target-results").replaceChildren();
        $("binding-issues").textContent = "";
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
      const series = state.series;
      const fields = state.mock
        ? [["模拟属性", BINDING_LABELS[state.property]], ["播放设置", series ? series.values.length + " 组 · 每 " + series.interval_ms / 1000 + " 秒切换" : "移除模拟数据"]]
        : [["设计值", preview.design_value], ["模拟设备值", preview.device_value], ["用户输入", preview.user_value], ["最终优先级", preview.priority]];
      fields.forEach(([label, value]) => {
        const row = doc.createElement("div"); const strong = doc.createElement("strong"); strong.textContent = label + "："; row.append(strong, doc.createTextNode(value == null ? "—" : String(value))); host.appendChild(row);
      });
      const targets = $("binding-target-results"); targets.replaceChildren();
      const rows = [...(checked.targets || [])];
      for (const widget_id of state.excluded) {
        if (!rows.some((item) => item.widget_id === widget_id)) rows.push({ widget_id, status: "已排除" });
      }
      rows.forEach((item) => {
        const row = doc.createElement("div"); row.className = item.status === "incompatible" || item.status === "error" ? "error" : "";
        const box = doc.createElement("input"); box.type = "checkbox"; box.checked = !state.excluded.has(item.widget_id);
        box.addEventListener("change", () => { if (box.checked) state.excluded.delete(item.widget_id); else state.excluded.add(item.widget_id); refreshBindingPreflight(); });
        const status = { added: "新增", updated: "更新", removed: "移除", noop: "无变化", incompatible: "不兼容", error: "错误" }[item.status] || item.status;
        row.append(box, doc.createTextNode(" " + item.widget_id + " · " + status + (item.reason ? " · " + item.reason : ""))); targets.appendChild(row);
      });
      $("binding-issues").textContent = checked.error || (checked.errors || []).concat(checked.warnings || []).map((item) => item.message || String(item)).join("\n");
      $("binding-wizard-apply").disabled = !checked.can_apply;
    }

    return {
      setOperation(operation) {
        const state = getState();
        if (!state) return;
        state.operation = operation;
        if (operation !== "bind" && state.properties.get(state.property).simulatorOnly) {
          state.property = [...state.properties].find(([, prop]) => !prop.simulatorOnly)[0];
        }
        resetSource();
        renderBindingWizard();
      },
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
    selectedWidgets,
    selectedBindingProperties,
    bindingModeCompatible,
    mockPresets,
    readMockSeries,
    createValueSources,
    createBindingWizard,
  };
});
