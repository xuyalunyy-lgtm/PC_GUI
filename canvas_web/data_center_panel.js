/* Data Center: project points, runtime diagnostics, commands, and component ports. */
"use strict";

/* Runtime capacities from the "运行时容量" form: blank means the generator default (null). */
window.dataRuntimeCapacities = function (values) {
  const fields = [
    ["string_capacity", "文本上限", 2, 65535],
    ["event_queue_capacity", "事件队列", 2, 4096],
    ["command_queue_capacity", "命令队列", 2, 4096],
  ];
  const runtime = {};
  for (const [key, label, min, max] of fields) {
    const raw = String((values && values[key]) == null ? "" : values[key]).trim();
    if (!raw) { runtime[key] = null; continue; }
    const value = Number(raw);
    if (!Number.isInteger(value) || value < min || value > max) {
      return { error: label + "必须是 " + min + "–" + max + " 的整数" };
    }
    runtime[key] = value;
  }
  return { runtime };
};

/* What a command's acknowledgement may carry back; "text" keeps a result text buffer on the device. */
window.dataCommandResultTypes = [["text", "文本"], ["none", "无"], ["number", "数值"], ["boolean", "布尔"]];

window.dataCommandResultSelect = function (doc, command, readOnly, onChange) {
  const select = doc.createElement("select");
  select.className = "data-command-result";
  select.setAttribute("aria-label", String(command.id || "") + " 结果类型");
  select.title = "设备确认时可返回的结果；只有“文本”在设备上保留结果文本缓冲区";
  window.dataCommandResultTypes.forEach(([value, label]) => {
    const option = doc.createElement("option");
    option.value = value;
    option.textContent = "结果 " + label;
    select.appendChild(option);
  });
  select.value = String(command.result_type || "text");
  select.disabled = !!readOnly;
  select.addEventListener("change", (ev) => {
    if (ev && ev.stopPropagation) ev.stopPropagation();
    onChange(select.value);
  });
  return select;
};

window.createDataCenterPanel = function ({
  $, command, commandAsync, getState, dataSdkReason, currentPageName, showContextMenu, askConfirm,
}) {

  let runtimeDataCache = null;
  let dataPointEditingId = "";
  let runtimeDataPointId = "";

  function resetDataPointForm() {
    const form = $("data-point-form");
    if (!form) return;
    dataPointEditingId = "";
    form.reset();
    form.elements.type.value = "number";
    form.elements.access.value = "read";
    form.elements.update.value = "push";
    form.elements.ownership.value = "external";
    if (form.elements.subscription) form.elements.subscription.value = "session";
    if (form.elements.interval_ms) form.elements.interval_ms.value = "1000";
    $("btn-data-delete").hidden = true;
  }

  function editDataPoint(point) {
    const form = $("data-point-form");
    if (!form || !point) return;
    dataPointEditingId = String(point.id || "");
    ["id", "type", "access", "update", "ownership", "subscription", "interval_ms", "unit", "description"].forEach((name) => {
      if (form.elements[name]) form.elements[name].value = point[name] == null ? "" : String(point[name]);
    });
    form.elements.default.value = point.default == null ? "" : String(point.default);
    $("btn-data-delete").hidden = false;
  }

  function renderRuntimeState(next) {
    const host = $("runtime-state-layers");
    const active = $("runtime-state-active");
    if (!host || !active) return;
    const state = (next && next.runtime_state) || {};
    const labels = { design: "设计态", page: "页面态", session: "会话态", data: "数据态" };
    const activeId = String(state.active_layer || "design");
    active.textContent = labels[activeId] || activeId;
    const snapshots = state.page_snapshots || {};
    host.replaceChildren(...(Array.isArray(state.layers) ? state.layers : []).map((layer) => {
      const item = document.createElement("div");
      item.className = "runtime-state-layer" + (String(layer.id) === activeId ? " is-active" : "");
      const title = document.createElement("strong");
      title.textContent = labels[layer.id] || layer.label || layer.id || "state";
      const detail = document.createElement("small");
      if (layer.id === "page") {
        const count = Object.values(snapshots).reduce((total, value) => total + Number(value || 0), 0);
        detail.textContent = count ? `${count} 个字段` : "无快照";
      } else if (layer.id === "session") {
        const session = state.session || {};
        detail.textContent = session.focus_id ? `聚焦 ${session.focus_id}` : `历史 ${Number(session.history_depth || 0)}`;
      } else if (layer.id === "data") {
        const counts = state.binding_priority_counts || {};
        detail.textContent = `${Number(counts.data || 0)} 个绑定`;
      } else {
        detail.textContent = `优先级 ${Number(layer.priority || 0)}`;
      }
      item.append(title, detail);
      return item;
    }));
    const hint = $("runtime-state-hint");
    if (hint) hint.textContent = "设计值只读；页面快照、当前会话和数据源按优先级叠加。数据绑定会显示最终仲裁策略。";
  }

  function renderRuntimeCapacities(projection, readOnly) {
    const runtimeForm = $("data-runtime-form");
    if (!runtimeForm) return;
    const hasContract = (projection.points || []).length > 0 || (projection.commands || []).length > 0;
    runtimeForm.hidden = readOnly || !hasContract;
    const runtime = projection.runtime || {};
    const defaults = runtime.defaults || {};
    // Leave the fields alone while the user is typing in them.
    if (runtimeForm.contains(document.activeElement)) return;
    ["string_capacity", "event_queue_capacity", "command_queue_capacity"].forEach((key) => {
      const input = runtimeForm.elements[key];
      if (!input) return;
      input.value = runtime[key] == null ? "" : String(runtime[key]);
      input.placeholder = defaults[key] == null ? "默认" : "默认 " + defaults[key];
    });
  }

  function renderDataCenter(next) {
    const list = $("data-point-list");
    const form = $("data-point-form");
    if (!list || !form) return;
    const dataPanel = document.querySelector('.side-panel[data-panel="data"]');
    const dataDrawer = $("bottom-drawer");
    // Keep the data-center DOM cold while its panel is hidden.  The next
    // explicit panel open renders from the latest cached ui_state.
    if ((dataDrawer && dataDrawer.hidden) || (dataPanel && !dataPanel.classList.contains("is-open"))) return;
    const sdkReason = dataSdkReason(next);
    $("data-sdk-hint").textContent = sdkReason || "设备接口与模拟数据共用一份契约。";
    $("btn-data-new").hidden = !!sdkReason || !!next.run_mode;
    form.hidden = !!sdkReason || !!next.run_mode;
    const projection = (next && next.data_contract) || { points: [], bindings: [] };
    renderRuntimeCapacities(projection, !!sdkReason || !!next.run_mode);
    const incomingRuntime = (next && next.runtime_data) || { points: [], log: [] };
    const incomingPoints = Array.isArray(incomingRuntime.points) ? incomingRuntime.points : [];
    const incomingCount = Number(incomingRuntime.point_count);
    if (!runtimeDataCache ||
        (incomingRuntime.session_id && runtimeDataCache.session_id !== incomingRuntime.session_id) ||
        (!Number.isFinite(incomingCount) || incomingCount <= incomingPoints.length)) {
      runtimeDataCache = Object.assign({}, incomingRuntime, { points: incomingPoints.slice() });
    } else {
      const merged = new Map((Array.isArray(runtimeDataCache.points) ? runtimeDataCache.points : []).map((point) => [String(point.id || ""), point]));
      incomingPoints.forEach((point) => merged.set(String(point.id || ""), point));
      runtimeDataCache = Object.assign({}, runtimeDataCache, incomingRuntime, { points: Array.from(merged.values()) });
    }
    const runtime = runtimeDataCache;
    if (next) next.runtime_data = runtime;
    const runtimeById = new Map((Array.isArray(runtime.points) ? runtime.points : []).map((point) => [String(point.id || ""), point]));
    renderRuntimeState(next);
    const points = Array.isArray(projection.points) ? projection.points : [];
    const routeRows = Array.isArray(projection.routes) ? projection.routes : (projection.bindings || []);
    const commands = Array.isArray((next && next.runtime_commands && next.runtime_commands.commands))
      ? next.runtime_commands.commands
      : (Array.isArray(projection.commands) ? projection.commands : []);
    const componentPorts = Array.isArray(projection.component_ports) ? projection.component_ports : [];
    const categoryNav = $("data-center-categories");
    if (categoryNav && categoryNav.dataset.bound !== "1") {
      categoryNav.dataset.bound = "1";
      categoryNav.dataset.active = categoryNav.dataset.active || "points";
      categoryNav.addEventListener("click", (ev) => {
        const button = ev.target.closest("[data-data-category]");
        if (!button || !categoryNav.contains(button)) return;
        const active = button.getAttribute("data-data-category") || "points";
        categoryNav.dataset.active = active;
        categoryNav.querySelectorAll("[data-data-category]").forEach((item) => item.classList.toggle("on", item === button));
        const pointList = $("data-point-list");
        if (pointList) pointList.hidden = active !== "points";
        document.querySelectorAll(".data-center-category").forEach((panel) => {
          panel.hidden = panel.getAttribute("data-category") !== active;
        });
        const current = getState();
        if (current) renderDataCenter(current);
      });
    }
    const activeCategory = (categoryNav && categoryNav.dataset.active) || "points";
    if (categoryNav) {
      categoryNav.querySelectorAll("[data-data-category]").forEach((item) => item.classList.toggle("on", item.getAttribute("data-data-category") === activeCategory));
    }
    const pointList = $("data-point-list");
    if (pointList) pointList.hidden = activeCategory !== "points";
    document.querySelectorAll(".data-center-category").forEach((panel) => {
      panel.hidden = panel.getAttribute("data-category") !== activeCategory;
    });
    if (categoryNav) {
      const countPoints = categoryNav.querySelector('[data-count="points"]');
      const countCommands = categoryNav.querySelector('[data-count="commands"]');
      const countPorts = categoryNav.querySelector('[data-count="ports"]');
      if (countPoints) countPoints.textContent = String(points.length);
      if (countCommands) countCommands.textContent = String(commands.length);
      if (countPorts) countPorts.textContent = String(componentPorts.reduce((total, item) => total + ((item && item.ports) || []).length, 0));
    }
    const commandList = $("data-command-list");
    if (commandList) {
      const pendingCommands = new Map(((next && next.runtime_commands && next.runtime_commands.pending) || []).map((item) => [String(item.command_request_id || ""), item]));
      commandList.replaceChildren(...commands.map((command) => {
        const row = document.createElement("div");
        row.className = "data-command-row";
        const title = document.createElement("strong");
        title.textContent = String(command.id || "");
        const detail = document.createElement("small");
        detail.textContent = [command.payload_type && ("参数 " + command.payload_type), command.requires_confirmation ? "需要确认" : "无需确认"].filter(Boolean).join(" · ");
        const controls = document.createElement("span");
        controls.className = "data-point-actions";
        let payloadInput = null;
        if (command.payload_type && command.payload_type !== "none") {
          payloadInput = document.createElement("input");
          payloadInput.className = "data-command-payload";
          payloadInput.placeholder = command.payload_type;
          payloadInput.setAttribute("aria-label", String(command.id || "") + " payload");
          controls.appendChild(payloadInput);
        }
        const contractCommand = (projection.commands || []).find((item) => item && item.id === command.id) || command;
        controls.appendChild(window.dataCommandResultSelect(document, contractCommand, !!sdkReason || !!next.run_mode, (resultType) => {
          commandAsync("set_data_command_result", { id: command.id, result_type: resultType }).then((result) => {
            if (!result || result.ok === false) $("status").textContent = (result && result.error) || "保存命令结果类型失败";
          });
        }));
        const invoke = document.createElement("button");
        invoke.type = "button";
        invoke.textContent = "调用";
        invoke.addEventListener("click", (ev) => {
          ev.stopPropagation();
          let payload;
          if (command.payload_type === "boolean") payload = payloadInput && /^(true|1|yes)$/i.test(payloadInput.value);
          else if (command.payload_type === "number") payload = Number(payloadInput && payloadInput.value);
          else if (command.payload_type === "color") payload = String((payloadInput && payloadInput.value) || "#000000");
          else if (command.payload_type === "string") payload = String((payloadInput && payloadInput.value) || "");
          commandAsync("invoke_command", { command: command.id, payload }).then((result) => {
            if (!result || result.ok === false) $("status").textContent = (result && result.error) || "命令调用失败";
          });
        });
        controls.appendChild(invoke);
        const pending = Array.from(pendingCommands.values()).find((item) => item.command === command.id);
        if (pending) {
          const confirm = document.createElement("button");
          confirm.type = "button";
          confirm.textContent = "确认";
          confirm.addEventListener("click", (ev) => {
            ev.stopPropagation();
            commandAsync("confirm_command", { command_request_id: pending.command_request_id, accepted: true, session_id: next.runtime_commands.session_id });
          });
          const reject = document.createElement("button");
          reject.type = "button";
          reject.textContent = "拒绝";
          reject.addEventListener("click", (ev) => {
            ev.stopPropagation();
            commandAsync("confirm_command", { command_request_id: pending.command_request_id, accepted: false, session_id: next.runtime_commands.session_id });
          });
          controls.append(confirm, reject);
          detail.textContent += " · 等待确认";
        }
        row.append(title, detail, controls);
        return row;
      }));
      if (!commands.length) {
        const empty = document.createElement("p");
        empty.className = "panel-hint";
        empty.textContent = "当前契约没有一次性设备命令。";
        commandList.appendChild(empty);
      }
    }
    const portList = $("data-component-port-list");
    if (portList) {
      portList.replaceChildren(...componentPorts.map((component) => {
        const group = document.createElement("details");
        group.className = "data-component-port-group";
        const summary = document.createElement("summary");
        summary.textContent = String(component.component || "组件");
        group.appendChild(summary);
        const ports = Array.isArray(component.ports) ? component.ports : [];
        ports.forEach((port) => {
          const row = document.createElement("div");
          row.className = "data-component-port-row";
          const routes = routeRows.filter((route) => route && route.component === component.component && route.port === port.id);
          const label = document.createElement("span");
          label.textContent = String(port.id || "") + " · " + String(port.type || "") + " · " + String(port.direction || "inout");
          const state = document.createElement("small");
          state.textContent = routes.length ? (routes.length + " 个实例已接线") : "未连接，使用默认值";
          row.append(label, state);
          routes.forEach((route) => {
            const locate = document.createElement("button");
            locate.type = "button";
            locate.className = "data-binding-location";
            locate.textContent = "定位 " + String(route.effective_widget_id || route.instance_path || route.widget_id || "实例");
            locate.addEventListener("click", async (ev) => {
              ev.stopPropagation();
              const page = String(route.page || "");
              if (page && page !== currentPageName()) await commandAsync("set_page", { page });
              await commandAsync("select", { ids: [route.effective_widget_id || route.instance_path || route.widget_id] });
            });
            row.appendChild(locate);
          });
          group.appendChild(row);
        });
        return group;
      }));
      if (!componentPorts.length) {
        const empty = document.createElement("p");
        empty.className = "panel-hint";
        empty.textContent = "当前工程没有公开组件端口。";
        portList.appendChild(empty);
      }
    }
    const expandedPoints = new Set(Array.from(list.querySelectorAll(".data-point-row > details[open]")).map((item) => String(item.closest(".data-point-row").dataset.point || "")));
    const previousScrollTop = list.scrollTop;
    list.replaceChildren(...points.map((point) => {
      const row = document.createElement("div");
      row.className = "data-point-row" + (String(point.id) === dataPointEditingId ? " active" : "");
      row.dataset.point = String(point.id || "");
      const info = document.createElement("span");
      const name = document.createElement("strong");
      name.textContent = point.id || "(未命名)";
      const detail = document.createElement("small");
      const live = runtimeById.get(String(point.id || ""));
      const sourceLabels = { design: "设计值", data: "设备值", session: "用户覆盖", pending: "等待确认" };
      const ownershipLabels = { external: "设备优先", ui: "用户覆盖优先", last_write_wins: "最新操作优先" };
      const liveDetail = live
        ? `${live.connected ? "在线" : "离线"} · ${sourceLabels[live.source] || live.source || "设计值"} · ${String(live.display_value == null ? "—" : live.display_value)}`
        : "未启动运行会话";
      detail.textContent = [ownershipLabels[point.ownership] || point.ownership, point.type, liveDetail].filter(Boolean).join(" · ");
      info.append(name, detail);
      const usage = document.createElement("em");
      const routeRows = Array.isArray(projection.routes) ? projection.routes : (projection.bindings || []);
      const count = routeRows.filter((binding) => binding && binding.point === point.id).length;
      usage.textContent = live && live.pending ? "写入中" : (live && live.failed_value != null ? "写入失败" : (count ? (count + " 个连接") : "未连接"));
      const actions = document.createElement("span");
      actions.className = "data-point-actions";
      const addAction = (label, name, payload) => {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = label;
        button.addEventListener("click", (ev) => {
          ev.stopPropagation();
          commandAsync(name, payload).then((result) => {
            if (!result || result.ok === false) $("status").textContent = (result && result.error) || "运行数据操作失败";
          });
        });
        actions.appendChild(button);
      };
      if (live && (live.has_ui_override || live.pending)) {
        const restoreValue = live.data_value == null ? live.default_value : live.data_value;
        addAction("恢复", "release_data_override", { point: point.id });
        actions.lastChild.title = "恢复后显示：" + String(restoreValue == null ? "—" : restoreValue);
      }
      if (live && live.failed_value != null) addAction("重试", "retry_data_write", { point: point.id });
      if (live && live.pending) {
        const writeRequestId = live.pending.write_request_id || live.pending.request_id;
        const sessionId = runtime.session_id || "";
        addAction("确认", "confirm_data_write", { point: point.id, write_request_id: writeRequestId, session_id: sessionId, accepted: true, value: live.pending.value });
        addAction("拒绝", "confirm_data_write", { point: point.id, write_request_id: writeRequestId, session_id: sessionId, accepted: false, reason: "Mock 拒绝写入" });
      }
      row.append(info, usage, actions);
      const pointBindings = routeRows.filter((binding) => binding && binding.point === point.id);
      if (pointBindings.length) {
        const byScope = new Map();
        pointBindings.forEach((binding) => {
          const scope = String(binding.page || binding.scope || "未分组");
          if (!byScope.has(scope)) byScope.set(scope, []);
          byScope.get(scope).push(binding);
        });
        const connections = document.createElement("details");
        connections.className = "data-point-connections";
        connections.open = expandedPoints.has(String(point.id || ""));
        const summary = document.createElement("summary");
        summary.textContent = "绑定位置 · " + pointBindings.length;
        connections.appendChild(summary);
        byScope.forEach((items, scope) => {
          const group = document.createElement("section");
          const heading = document.createElement("strong");
          heading.textContent = "页面 " + scope;
          group.appendChild(heading);
          items.forEach((binding) => {
            const button = document.createElement("button");
            button.type = "button";
            button.className = "data-binding-location";
            const path = binding.instance_path ? (binding.instance_path + " › ") : "";
            button.textContent = path + binding.widget_id + " › " + binding.property;
            button.addEventListener("click", async (ev) => {
              ev.stopPropagation();
              if (scope && scope !== currentPageName()) await commandAsync("set_page", { page: scope });
              const target = binding.effective_widget_id || binding.instance_path || binding.widget_id;
              await commandAsync("select", { ids: [target] });
            });
            group.appendChild(button);
          });
          connections.appendChild(group);
        });
        connections.addEventListener("click", (ev) => ev.stopPropagation());
        row.appendChild(connections);
      }
      row.addEventListener("click", () => {
        editDataPoint(point);
        runtimeDataPointId = String(point.id || "");
        renderDataCenter(getState());
      });
      row.addEventListener("contextmenu", (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        const firstBinding = pointBindings[0];
        showContextMenu(ev.clientX, ev.clientY, [
          {
            label: "定位第一个绑定",
            disabled: !firstBinding,
            run: async () => {
              const scope = firstBinding && String(firstBinding.page || firstBinding.scope || "");
              if (scope && scope !== currentPageName()) await commandAsync("set_page", { page: scope });
              if (firstBinding) await commandAsync("select", { ids: [firstBinding.effective_widget_id || firstBinding.instance_path || firstBinding.widget_id] });
            },
          },
          {
            label: "复制数据点 ID",
            run: () => navigator.clipboard.writeText(String(point.id || "")).catch(() => { $("status").textContent = "无法访问剪贴板"; }),
          },
          {
            label: "查看状态来源",
            run: () => { runtimeDataPointId = String(point.id || ""); renderDataCenter(getState()); },
          },
          {
            label: "恢复数据控制",
            disabled: !(live && (live.has_ui_override || live.pending)),
            run: () => command("release_data_override", { point: point.id }),
          },
        ]);
      });
      return row;
    }));
    list.scrollTop = previousScrollTop;
    if (!points.length) {
      const empty = document.createElement("p");
      empty.className = "panel-hint";
      empty.textContent = "还没有数据点。先创建一个可复用的设备数据点，再在组件属性中连接它。";
      list.appendChild(empty);
    }
    const selected = points.find((point) => String(point.id) === dataPointEditingId);
    if (selected && !form.contains(document.activeElement)) editDataPoint(selected);
    if (!selected && dataPointEditingId && !form.contains(document.activeElement)) resetDataPointForm();

    const selector = $("runtime-data-point");
    if (selector) {
      const previous = runtimeDataPointId || selector.value;
      selector.replaceChildren(...points.map((point) => new Option(String(point.id || ""), String(point.id || ""))));
      runtimeDataPointId = points.some((point) => String(point.id) === previous) ? previous : String((points[0] && points[0].id) || "");
      selector.value = runtimeDataPointId;
    }
    const activeRuntime = runtimeById.get(runtimeDataPointId);
    $("runtime-data-panel").hidden = !points.length || !!sdkReason;
    $("btn-runtime-data-connect").hidden = !activeRuntime || activeRuntime.connected;
    $("btn-runtime-data-disconnect").hidden = !activeRuntime?.connected;
    $("btn-runtime-data-release").hidden = !(activeRuntime?.has_ui_override || activeRuntime?.pending);
    $("btn-runtime-data-retry").hidden = activeRuntime?.failed_value == null;
    const valueInput = $("runtime-data-value");
    if (valueInput && document.activeElement !== valueInput && activeRuntime) {
      valueInput.value = activeRuntime.data_value == null ? "" : String(activeRuntime.data_value);
      valueInput.placeholder = activeRuntime.type === "boolean" ? "true / false" : "输入设备最新值";
    }
    const session = $("runtime-data-session");
    if (session) session.textContent = runtime.session_id ? `会话 ${String(runtime.session_id).slice(0, 8)}` : "未启动";
    const summary = $("runtime-data-summary");
    if (summary) {
      const pending = (runtime.points || []).filter((point) => point && point.pending).length;
      const offline = (runtime.points || []).filter((point) => point && !point.connected).length;
      summary.textContent = `运行态不写入 DSL；${runtime.points ? runtime.points.length : 0} 个数据点，${pending} 个写入等待，${offline} 个离线。`;
    }
    const log = $("runtime-data-log");
    if (log) {
      const rows = Array.isArray(runtime.log) ? runtime.log.slice(-8) : [];
      log.textContent = rows.map((item) => `${item.operation || item.sequence || ""} ${item.event || ""} ${item.point || ""}`).join("\n") || "暂无运行数据记录";
    }
  }

  if ($("btn-reset-page-state")) $("btn-reset-page-state").addEventListener("click", () => command("reset_runtime_state", { layer: "page" }));
  if ($("btn-reset-session-state")) $("btn-reset-session-state").addEventListener("click", () => command("reset_runtime_state", { layer: "session" }));
  if ($("btn-reset-all-state")) $("btn-reset-all-state").addEventListener("click", () => command("reset_runtime_state", { layer: "all" }));
  function runtimePointPayload() {
    const point = String(($("runtime-data-point") && $("runtime-data-point").value) || "").trim();
    const runtime = getState()?.runtime_data || { points: [] };
    const item = (runtime.points || []).find((candidate) => candidate && String(candidate.id) === point);
    const raw = String(($("runtime-data-value") && $("runtime-data-value").value) || "");
    if (!point || !item) return { error: "请先选择数据点" };
    if (item.type === "number") {
      const value = Number(raw);
      if (!Number.isFinite(value)) return { error: "数值数据点需要有效数字" };
      return { point, value };
    }
    if (item.type === "boolean") {
      if (!["true", "false", "1", "0"].includes(raw.trim().toLowerCase())) return { error: "布尔数据点仅接受 true、false、1 或 0" };
      return { point, value: ["true", "1"].includes(raw.trim().toLowerCase()) };
    }
    return { point, value: raw };
  }
  async function runRuntimeDataCommand(name, payload) {
    const result = await commandAsync(name, payload);
    if (!result || result.ok === false) $("status").textContent = (result && result.error) || "运行数据操作失败";
    return result;
  }
  if ($("runtime-data-point")) $("runtime-data-point").addEventListener("change", (ev) => {
    runtimeDataPointId = String(ev.target.value || "");
    renderDataCenter(getState());
  });
  if ($("btn-runtime-data-inject")) $("btn-runtime-data-inject").addEventListener("click", () => {
    const payload = runtimePointPayload();
    if (payload.error) { $("status").textContent = payload.error; return; }
    runRuntimeDataCommand("inject_data", payload);
  });
  if ($("btn-runtime-data-disconnect")) $("btn-runtime-data-disconnect").addEventListener("click", () => {
    const point = String(($("runtime-data-point") && $("runtime-data-point").value) || "");
    if (point) runRuntimeDataCommand("set_data_connection", { point, connected: false });
  });
  if ($("btn-runtime-data-connect")) $("btn-runtime-data-connect").addEventListener("click", () => {
    const point = String(($("runtime-data-point") && $("runtime-data-point").value) || "");
    if (point) runRuntimeDataCommand("set_data_connection", { point, connected: true });
  });
  if ($("btn-runtime-data-release")) $("btn-runtime-data-release").addEventListener("click", () => {
    const point = String(($("runtime-data-point") && $("runtime-data-point").value) || "");
    if (point) runRuntimeDataCommand("release_data_override", { point });
  });
  if ($("btn-runtime-data-retry")) $("btn-runtime-data-retry").addEventListener("click", () => {
    const point = String(($("runtime-data-point") && $("runtime-data-point").value) || "");
    if (point) runRuntimeDataCommand("retry_data_write", { point });
  });

  if ($("btn-data-new")) {
    $("btn-data-new").addEventListener("click", () => {
      resetDataPointForm();
      const input = $("data-point-form").elements.id;
      if (input) input.focus();
      renderDataCenter(getState());
    });
  }
  if ($("data-point-form")) {
    $("data-point-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const form = ev.target;
      const type = String(form.elements.type.value || "string");
      const rawDefault = String(form.elements.default.value || "").trim();
      let value;
      if (rawDefault) {
        if (type === "number") {
          value = Number(rawDefault);
          if (!Number.isFinite(value)) { $("status").textContent = "默认 Mock 值必须是有效数值"; return; }
        } else if (type === "boolean") {
          if (!["true", "false"].includes(rawDefault.toLowerCase())) { $("status").textContent = "布尔默认值只能是 true 或 false"; return; }
          value = rawDefault.toLowerCase() === "true";
        } else value = rawDefault;
      }
      const point = {
        id: String(form.elements.id.value || "").trim(),
        type: type,
        access: form.elements.access.value,
        update: form.elements.update.value,
        ownership: form.elements.ownership.value,
        subscription: form.elements.subscription ? form.elements.subscription.value : "session",
        interval_ms: form.elements.interval_ms ? Math.max(50, Number(form.elements.interval_ms.value || 1000)) : 1000,
        unit: String(form.elements.unit.value || "").trim(),
        description: String(form.elements.description.value || "").trim(),
      };
      if (!point.id) { $("status").textContent = "数据点 ID 不能为空"; form.elements.id.focus(); return; }
      if (rawDefault) point.default = value;
      const result = await commandAsync("upsert_data_point", { point: point, old_id: dataPointEditingId || point.id });
      if (!result || result.ok === false) $("status").textContent = (result && result.error) || "保存数据点失败";
      else dataPointEditingId = point.id;
    });
  }
  if ($("data-runtime-form")) {
    $("data-runtime-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const elements = ev.target.elements;
      const parsed = window.dataRuntimeCapacities({
        string_capacity: elements.string_capacity.value,
        event_queue_capacity: elements.event_queue_capacity.value,
        command_queue_capacity: elements.command_queue_capacity.value,
      });
      if (parsed.error) { $("status").textContent = parsed.error; return; }
      const result = await commandAsync("set_data_runtime", { runtime: parsed.runtime });
      if (!result || result.ok === false) $("status").textContent = (result && result.error) || "保存运行时容量失败";
    });
  }
  if ($("btn-data-delete")) {
    $("btn-data-delete").addEventListener("click", async () => {
      if (!dataPointEditingId) return;
      const confirmMsg = "删除数据点 '" + dataPointEditingId + "'？已连接的组件会阻止删除。";
      if (typeof askConfirm === "function") {
        const choice = await askConfirm("删除数据点", confirmMsg, [
          { label: "删除", value: "delete", primary: true },
          { label: "取消", value: "cancel" },
        ]);
        if (choice !== "delete") return;
      } else {
        return;
      }
      const result = await commandAsync("delete_data_point", { id: dataPointEditingId });
      if (!result || result.ok === false) { $("status").textContent = (result && result.error) || "删除数据点失败"; return; }
      resetDataPointForm();
    });
  }

  return { renderDataCenter };
};
