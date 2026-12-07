/* Editor chrome: menus, inspector, DSL — talks to Python via command messages */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);

  function command(name, payload) {
    return commandClient.command(name, payload);
  }

  const LIVE_PROPERTY_FIELDS = new Set([
    "x", "y", "width", "height", "text", "samples", "min_value", "max_value", "value",
    "bg_color", "text_color", "border_color", "border_width", "radius", "opa",
    "font_size", "font_family", "checked", "visible", "locked",
  ]);
  const EVENT_BINDING_FIELDS = new Set([
    "event_trigger", "event_action", "event_page", "event_target",
    "event_property", "event_value", "event_callback",
  ]);
  // These fields update document structure or control bindings, so they do
  // not use the per-frame visual preview path.  They still follow the same
  // debounced, optimistic property commit as the rest of the Inspector.
  const DEFERRED_PROPERTY_FIELDS = new Set(["parent", "image_align", "target", "pressed_bg_color"]);
  // IDs are referential names.  Commit them on blur/Enter rather than for
  // every keystroke so partially typed IDs never rewrite references.
  const BLUR_COMMIT_FIELDS = new Set(["id"]);
  let propertyCommitTimer = 0;
  let propertyInteraction = "";
  let propertyInteractionCounter = 0;
  let propertySequence = 0;
  let summaryCommandInflight = false;
  let summaryNameComposing = false;
  let propertyFailure = null;
  let pendingPropertyTarget = null;
  let composingProperty = false;
  let pendingPropertyPatch = null;
  let propertyInflight = [];
  let pendingPreviewPatch = null;
  let pendingPreviewId = "";
  let propertyPreviewRaf = 0;
  let editorDirty = false;
  let desktopFileIo = true;
  let documentTitle = "未命名工程";
  let recoveryShown = false;
  let confirmResolver = null;
  let capabilityCatalog = null;
  let issueFilter = { error: true, warning: true, info: true };
  let latestIssues = [];
  let legacyAssetMigrationPending = false;
  let knownPages = [];
  let treeExpanded = {};
  let treeExpandedBackup = null;
  let treeFilter = "";
  let treeSearchRaf = 0;
  let treeScopeKey = "page:main";
  let pageFilter = "";
  let recentWidgetTypes = [];
  try { recentWidgetTypes = JSON.parse(window.localStorage.getItem("agent_gui_recent_widgets") || "[]"); } catch (_err) { recentWidgetTypes = []; }
  let propertyGroupState = {};
  try { propertyGroupState = JSON.parse(window.localStorage.getItem("agent_gui_property_groups") || "{}"); } catch (_err) { propertyGroupState = {}; }
  let lastTreeWidgets = [];
  let treeSelectedIds = [];
  let treeSelection = new Set();
  let lastTreeStructureKey = "";
  let dslUserEdited = false;
  let dslSyncedRevision = -1;
  let codeRefreshTimer = 0;
  let valueSourcesRaf = 0;
  let latestRevision = -1;
  let lastUiState = null;
  let runtimeDataCache = null;
  let codeFiles = {};
  let codeRequest = null;
  let dataPointEditingId = "";
  let runtimeDataPointId = "";
  let bindingWizardState = null;
  let lastScenarioDocument = null;
  let scenarioReplayTimer = 0;
  let scenarioReplayPaused = false;
  let scenarioReplayStartedAt = 0;
  const editSession = window.EditSession.create({
    needsFlush: () => !!(pendingPropertyPatch || propertyInflight.length || propertyFailure || composingProperty || $("props").querySelector('[aria-invalid="true"]')),
    validate: () => composingProperty || $("props").querySelector('[aria-invalid="true"]')
      ? { ok: false, error: "请先完成输入并修正无效属性", property_error: true } : null,
    commit: commitPendingProperty,
    hasPending: () => !!pendingPropertyPatch,
    getInflight: () => propertyInflight.slice(),
    onFailure: reportEditFailure,
    getPayload: () => {
      // A lean projection may omit DSL; only send text the user actually edited.
      const payload = { dsl_user_edited: !!dslUserEdited, dsl_base_revision: dslSyncedRevision };
      if (dslUserEdited && $("dsl")) payload.dsl_text = $("dsl").value;
      return payload;
    },
  });
  const commandClient = window.CommandClient.create({
    editSession: editSession,
    send: (message) => window.CanvasBridgeClient.push(message),
    sendIntent: (intent) => window.CanvasBridgeClient.sendIntent(intent),
  });
  window.CanvasBridgeClient.intentDispatcher = (intent) => commandClient.intent(intent);

  function refreshCode() {
    if ($("bottom-drawer").hidden || !$("bottom-drawer").querySelector('[data-panel="code"].is-open')) return;
    if (codeRequest || Number($("code").dataset.revision) === latestRevision) return;
    const requestedRevision = latestRevision;
    codeRequest = commandAsync("request_code", {}).then((result) => {
      if (!result || result.ok === false || Number(result.revision) !== latestRevision) return;
      codeFiles = result.files || { "preview.c": result.code || "" };
      const select = $("code-file");
      const previous = select.value;
      select.replaceChildren(...Object.keys(codeFiles).map((name) => new Option(name, name)));
      if (Object.prototype.hasOwnProperty.call(codeFiles, previous)) select.value = previous;
      if (!$("bottom-drawer").hidden) $("code").textContent = codeFiles[select.value] || "";
      $("code").dataset.revision = String(result.revision);
    }).finally(() => {
      codeRequest = null;
      if (requestedRevision !== latestRevision) window.setTimeout(refreshCode, 300);
    });
  }
  const CONTAINER_TYPES = new Set(["container", "custom_container", "list", "table", "tabview", "tileview"]);
  const WIDGET_TYPE_LABELS = {
    label: "文本", button: "按钮", slider: "滑块", image: "图片", container: "容器",
    custom_container: "自定义容器", component: "组件", switch: "开关", checkbox: "复选框",
    bar: "进度条", arc: "圆弧", dropdown: "下拉框", roller: "滚轮", textarea: "文本输入",
    keyboard: "键盘", list: "列表", table: "表格", tabview: "标签页", tileview: "平铺视图",
    chart: "图表", scale: "刻度", meter: "仪表", spinner: "旋转等待", led: "指示灯", video: "视频（MP4）",
  };
  const WIDGET_ICONS = {
    label: "text", textarea: "input", keyboard: "keyboard",
    button: "button", checkbox: "check", switch: "switch", dropdown: "dropdown", roller: "roller",
    bar: "range", slider: "slider", arc: "dial", scale: "ruler", meter: "dial", chart: "chart",
    led: "light", spinner: "spin", image: "media", video: "play", component: "pages",
    container: "frame", list: "list", table: "table", tabview: "pages", tileview: "widget",
  };
  const WIDGET_CATEGORIES = {
    label: "basic", button: "basic",
    slider: "input", switch: "input", checkbox: "input", dropdown: "input", roller: "input", textarea: "input", keyboard: "input",
    image: "media", video: "media",
    bar: "data", arc: "data", scale: "data", meter: "data", chart: "data", led: "data", spinner: "data",
    container: "layout", custom_container: "layout", list: "layout", table: "layout", tabview: "layout", tileview: "layout", component: "layout",
  };
  function widgetCategory(typeOrWidget) {
    if (typeOrWidget && typeof typeOrWidget === "object") {
      return WIDGET_CATEGORIES[typeOrWidget.native_mp4 ? "video" : typeOrWidget.type] || "basic";
    }
    return WIDGET_CATEGORIES[typeOrWidget] || "basic";
  }

  function workbenchIcon(name) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    const use = document.createElementNS(ns, "use");
    svg.setAttribute("class", "ui-icon");
    svg.setAttribute("aria-hidden", "true");
    use.setAttribute("href", "#icon-" + name);
    svg.append(use);
    return svg;
  }
  const WIDGET_USES = {
    label: "显示标题、单位或一行说明文字。",
    button: "响应点击；可以设置按钮按下变色，或用点击事件跳转页面。",
    container: "把子控件放在一起，用 Flex / Grid 自动排列。",
    custom_container: "为一组子控件建立可单独设置外观和布局的区域。",
    image: "显示图标、照片或 GIF；可选择资源和适配方式。",
    video: "选择本地 MP4 原片，每页一个；Windows 原生验证播放，设备端需自接解码器。",
    slider: "拖动调节亮度、音量等连续数值。",
    switch: "切换开关，例如启用或停用某项设置。",
    checkbox: "勾选或取消一个选项，适合多选设置。",
    dropdown: "从下拉列表中选择一项，节省屏幕空间。",
    roller: "用滚轮上下滚动选择档位或选项。",
    textarea: "输入或修改文字，可连接屏幕键盘。",
    keyboard: "用屏幕软键盘向文本输入框录入文字。",
    bar: "用进度条显示电量或任务完成比例；在 LVGL 9 工程中可绑定数据点显示传感器数值。",
    arc: "用圆弧显示或调节数值，适合环形仪表。",
    list: "把菜单项放在可滚动的列表中。",
    table: "编辑行列数据；每行一条记录，用 | 分列，也可从电子表格粘贴。",
    tabview: "用标签页组织不同内容区域。",
    tileview: "用可滑动的平铺页组织相邻视图。",
    chart: "输入采样点绘制趋势曲线，预览和设备共用相同序列。",
    scale: "在仪表上显示刻度尺，使用 LVGL 9 的 Scale 控件。",
    meter: "显示仪表刻度；LVGL 8 使用 Meter，LVGL 9 使用 Scale。",
    spinner: "显示旋转等待动画，适合没有确定进度的加载过程。",
    led: "用指示灯表示设备状态。",
    component: "插入已有公共组件的实例，复用同一套界面。",
  };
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

  function currentTreeScopeKey(next) {
    if (next && next.edit_scope && next.edit_scope.kind === "component") {
      return "component:" + (next.edit_scope.name || "");
    }
    return "page:" + ((next && next.current_page) || "main");
  }

  function widgetMatchesFilter(widget, query) {
    if (!query) return true;
    const type = String(widget.type || "");
    const hay = [widget.id, type, widgetTypeLabel(widget), widget.text, widget.native_mp4]
      .map((v) => String(v || "").toLowerCase())
      .join(" ");
    return hay.indexOf(query) >= 0;
  }

  function widgetTypeLabel(widget) {
    if (widget?.native_mp4) return "视频（MP4）";
    return WIDGET_TYPE_LABELS[widget?.type] || widget?.type || "";
  }

  function setHighlightedText(host, text, query) {
    host.textContent = "";
    const source = String(text || "");
    const needle = String(query || "").toLowerCase();
    if (!needle) { host.textContent = source; return; }
    let cursor = 0;
    let at = source.toLowerCase().indexOf(needle);
    while (at >= 0) {
      host.appendChild(document.createTextNode(source.slice(cursor, at)));
      const mark = document.createElement("mark");
      mark.textContent = source.slice(at, at + needle.length);
      host.appendChild(mark);
      cursor = at + needle.length;
      at = source.toLowerCase().indexOf(needle, cursor);
    }
    host.appendChild(document.createTextNode(source.slice(cursor)));
  }

  function buildWidgetForest(widgets) {
    const byId = {};
    const children = {};
    (widgets || []).forEach((widget) => {
      byId[widget.id] = widget;
      children[widget.id] = [];
    });
    const roots = [];
    (widgets || []).forEach((widget) => {
      const parent = widget.parent;
      if (parent && byId[parent]) children[parent].push(widget);
      else roots.push(widget);
    });
    return { byId: byId, children: children, roots: roots };
  }

  function collectVisibleTreeIds(forest, filter, expanded) {
    const matched = new Set();
    const keepAncestors = new Set();
    function mark(widget) {
      if (!widget || !widget.id) return false;
      const kids = forest.children[widget.id] || [];
      let childHit = false;
      kids.forEach((child) => { if (mark(child)) childHit = true; });
      const selfHit = widgetMatchesFilter(widget, filter);
      if (selfHit || childHit) {
        matched.add(widget.id);
        if (childHit && filter) expanded[widget.id] = true;
        return true;
      }
      return false;
    }
    forest.roots.forEach(mark);
    function walkUp(id) {
      let cur = forest.byId[id];
      while (cur && cur.parent && forest.byId[cur.parent]) {
        keepAncestors.add(cur.parent);
        expanded[cur.parent] = true;
        cur = forest.byId[cur.parent];
      }
    }
    matched.forEach(walkUp);
    return { matched: matched, keepAncestors: keepAncestors };
  }

  function treeStructureKey(widgets, filter, expanded) {
    const parts = (widgets || []).map((widget) => [
      widget.id || "",
      widget.type || "",
      widget.parent || "",
      widget.text || "",
      widget.native_mp4 || "",
      widget.visible === false ? "0" : "1",
      widget.locked ? "1" : "0",
      widget.data_bound ? "1" : "0",
      widget.layout_type || "",
      expanded[widget.id] === false ? "0" : "1",
    ].join("\x1f"));
    return parts.join("\n") + "\n#" + String(filter || "");
  }

  function updateTreeSelectionOnly(host, selectedIds) {
    const virtual = host.__virtualTree;
    if (virtual && selectedIds && selectedIds.length) {
      const index = virtual.rows.findIndex(({ widget }) => widget.id === selectedIds[0]);
      if (index >= 0) {
        const rowHeight = virtual.rowHeight;
        const top = index * rowHeight;
        const bottom = top + rowHeight;
        if (top < host.scrollTop || bottom > host.scrollTop + host.clientHeight) {
          host.scrollTop = Math.max(0, top - rowHeight * 2);
          virtual.mount();
        }
      }
    }
    const selected = new Set(selectedIds || []);
    host.querySelectorAll(".widget-tree-row").forEach((row) => {
      const active = selected.has(row.dataset.widget);
      row.classList.toggle("active", active);
      row.setAttribute("aria-selected", String(active));
    });
    const active = host.querySelector(".widget-tree-row.active");
    if (active && typeof active.scrollIntoView === "function") {
      active.scrollIntoView({ block: "nearest" });
    }
  }

  function mountWidgetRows(host, rows, renderRow, scrollTop) {
    if (host.__virtualTree) {
      host.removeEventListener("scroll", host.__virtualTree.onScroll);
      if (host.__virtualTree.raf) window.cancelAnimationFrame(host.__virtualTree.raf);
      host.__virtualTree = null;
    }
    if (rows.length <= 200) {
      host.replaceChildren(...rows.map(renderRow));
      host.scrollTop = scrollTop;
      return;
    }
    const rowHeight = 30;
    const top = document.createElement("div");
    const bottom = document.createElement("div");
    top.setAttribute("aria-hidden", "true");
    bottom.setAttribute("aria-hidden", "true");
    const state = {
      rows,
      rowHeight,
      top,
      bottom,
      raf: 0,
      start: -1,
      end: -1,
      mount() {
        const count = Math.max(1, Math.ceil(host.clientHeight / rowHeight) + 20);
        const start = Math.max(0, Math.floor(host.scrollTop / rowHeight) - 10);
        const end = Math.min(rows.length, start + count);
        if (start === state.start && end === state.end) return;
        state.start = start;
        state.end = end;
        top.style.height = (start * rowHeight) + "px";
        bottom.style.height = Math.max(0, (rows.length - end) * rowHeight) + "px";
        const frag = document.createDocumentFragment();
        for (let i = start; i < end; i += 1) frag.appendChild(renderRow(rows[i]));
        host.replaceChildren(top, frag, bottom);
      },
      onScroll() {
        if (state.raf) return;
        state.raf = window.requestAnimationFrame(() => {
          state.raf = 0;
          state.mount();
        });
      },
    };
    host.__virtualTree = state;
    bottom.style.height = (rows.length * rowHeight) + "px";
    host.replaceChildren(top, bottom);
    host.scrollTop = scrollTop;
    state.mount();
    host.addEventListener("scroll", state.onScroll, { passive: true });
  }

  function renderWidgetTree(next) {
    const host = $("widget-tree");
    if (!host) return;
    const scrollTop = host.scrollTop;
    const scope = currentTreeScopeKey(next);
    if (scope !== treeScopeKey) {
      treeScopeKey = scope;
      treeExpanded = {};
      treeExpandedBackup = null;
      treeFilter = "";
      lastTreeStructureKey = "";
      if ($("widget-search")) $("widget-search").value = "";
    }
    lastTreeWidgets = next.widgets || [];
    const forest = buildWidgetForest(lastTreeWidgets);
    $("tree-count").textContent = String(lastTreeWidgets.length);
    const hasBranches = lastTreeWidgets.some((item) => item.parent);
    host.classList.toggle("has-branches", hasBranches);
    $("widget-tree-expand").hidden = !hasBranches;
    $("widget-tree-collapse").hidden = !hasBranches;
    const filter = String(treeFilter || "").trim().toLowerCase();
    if (filter && treeExpandedBackup == null) treeExpandedBackup = Object.assign({}, treeExpanded);
    if (!filter && treeExpandedBackup) {
      treeExpanded = treeExpandedBackup;
      treeExpandedBackup = null;
    }
    const expanded = Object.assign({}, treeExpanded);
    const visibility = filter ? collectVisibleTreeIds(forest, filter, expanded) : null;
    treeSelectedIds = next.selected_ids || [];
    const selected = treeSelection = new Set(treeSelectedIds);
    // 画布选中时展开祖先并滚动；若筛选遮挡则清除筛选。
    selected.forEach((id) => {
      let cur = forest.byId[id];
      while (cur && cur.parent && forest.byId[cur.parent]) {
        expanded[cur.parent] = true;
        treeExpanded[cur.parent] = true;
        cur = forest.byId[cur.parent];
      }
    });
    if (filter) {
      let hiddenSelected = false;
      selected.forEach((id) => {
        if (id && !visibility.matched.has(id) && !visibility.keepAncestors.has(id)) hiddenSelected = true;
      });
      if (hiddenSelected) {
        treeFilter = "";
        if ($("widget-search")) $("widget-search").value = "";
        return renderWidgetTree(next);
      }
    }
    const structKey = treeStructureKey(lastTreeWidgets, filter, expanded);
    if (structKey === lastTreeStructureKey && host.querySelector(".widget-tree-row")) {
      updateTreeSelectionOnly(host, next.selected_ids || []);
      return;
    }
    lastTreeStructureKey = structKey;
    function renderRow({ widget, depth }) {
      const kids = forest.children[widget.id] || [];
      const row = document.createElement("div");
      row.className = "widget-tree-row" + (treeSelection.has(widget.id) ? " active" : "");
      if (widget.visible === false) row.classList.add("is-hidden-node");
      row.dataset.widget = widget.id;
      row.tabIndex = 0;
      row.style.paddingLeft = (8 + depth * 14) + "px";
      if (depth) row.style.setProperty("--tree-indent", depth * 14 + "px");
      row.setAttribute("role", "treeitem");
      row.setAttribute("aria-level", String(depth + 1));
      row.setAttribute("aria-selected", String(treeSelection.has(widget.id)));
      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = "widget-tree-toggle";
      if (kids.length) {
        const open = expanded[widget.id] !== false;
        toggle.textContent = open ? "▾" : "▸";
        row.setAttribute("aria-expanded", String(open));
        toggle.setAttribute("aria-label", (open ? "折叠 " : "展开 ") + widget.id);
        toggle.addEventListener("click", (ev) => {
          ev.stopPropagation();
          treeExpanded[widget.id] = !(expanded[widget.id] !== false);
          lastTreeStructureKey = "";
          renderWidgetTree(lastUiState || next);
        });
      } else {
        toggle.hidden = true;
        toggle.disabled = true;
      }
      const label = document.createElement("span");
      label.className = "widget-tree-label";
      if (widget.data_bound) label.dataset.dataBound = "true";
      const typeLabel = widgetTypeLabel(widget);
      const textBit = widget.text ? " · " + String(widget.text).slice(0, 24) : "";
      const identity = document.createElement("span");
      identity.className = "tree-identity";
      setHighlightedText(identity, widget.id, filter);
      const detail = document.createElement("span");
      detail.className = "tree-detail";
      setHighlightedText(detail, " · " + typeLabel + textBit, filter);
      label.append(identity, detail);
      label.title = (widget.id || "") + " · " + (widget.type || "") + (typeLabel ? " / " + typeLabel : "") + textBit;
      const actions = document.createElement("span");
      actions.className = "widget-tree-actions";
      const visBtn = document.createElement("button");
      visBtn.type = "button";
      visBtn.append(workbenchIcon(widget.visible === false ? "eye-off" : "eye"));
      visBtn.title = (widget.visible === false ? "显示 " : "隐藏 ") + widget.id;
      visBtn.setAttribute("aria-label", visBtn.title);
      visBtn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        const flushed = await flushPendingEdits();
        if (!flushed.ok) return;
        const selectedResult = await commandAsync("select", { ids: [widget.id] });
        if (selectedResult && selectedResult.ok === false) return;
        await commandAsync("apply_properties", Object.assign(capturePropertyTarget(widget.id), { target_page: next.current_page, target_ids: [widget.id], patch: { visible: widget.visible === false } }));
      });
      const lockBtn = document.createElement("button");
      lockBtn.type = "button";
      lockBtn.append(workbenchIcon(widget.locked ? "lock" : "unlock"));
      lockBtn.title = (widget.locked ? "解锁 " : "锁定 ") + widget.id;
      lockBtn.setAttribute("aria-label", lockBtn.title);
      lockBtn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        const flushed = await flushPendingEdits();
        if (!flushed.ok) return;
        const selectedResult = await commandAsync("select", { ids: [widget.id] });
        if (selectedResult && selectedResult.ok === false) return;
        await commandAsync("apply_properties", Object.assign(capturePropertyTarget(widget.id), { target_page: next.current_page, target_ids: [widget.id], patch: { locked: !widget.locked } }));
      });
      actions.appendChild(visBtn);
      actions.appendChild(lockBtn);
      row.dataset.category = widgetCategory(widget);
      row.append(toggle, workbenchIcon(WIDGET_ICONS[widget.native_mp4 ? "video" : widget.type] || "widget"), label, actions);
      row.addEventListener("click", (ev) => {
        const ids = treeSelectedIds;
        if (ev.ctrlKey || ev.metaKey) {
          const set = new Set(ids);
          if (set.has(widget.id)) set.delete(widget.id);
          else set.add(widget.id);
          command("select", { ids: Array.from(set) });
          return;
        }
        if (ev.shiftKey && ids.length) {
          const virtual = host.__virtualTree;
          const order = virtual ? virtual.rows.map(({ widget: item }) => item.id)
            : Array.from(host.querySelectorAll(".widget-tree-row"), (el) => el.dataset.widget);
          const anchor = ids[ids.length - 1];
          const a = order.indexOf(anchor);
          const b = order.indexOf(widget.id);
          if (a >= 0 && b >= 0) {
            const lo = Math.min(a, b);
            const hi = Math.max(a, b);
            command("select", { ids: order.slice(lo, hi + 1) });
            return;
          }
        }
        command("select", { ids: [widget.id] });
      });
      row.addEventListener("dblclick", (ev) => {
        ev.preventDefault();
        if (!lastUiState.run_mode) renameWidget(widget.id);
      });
      row.addEventListener("contextmenu", (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        showWidgetContextMenu(ev.clientX, ev.clientY, widget, treeSelectedIds);
      });
      return row;
    }
    const rows = [];
    function appendRow(widget, depth) {
      if (visibility && !visibility.matched.has(widget.id) && !visibility.keepAncestors.has(widget.id)) return;
      rows.push({ widget, depth });
      const kids = forest.children[widget.id] || [];
      if (kids.length && expanded[widget.id] !== false) {
        kids.forEach((child) => appendRow(child, depth + 1));
      }
    }
    forest.roots.forEach((root) => appendRow(root, 0));
    mountWidgetRows(host, rows, renderRow, scrollTop);
    if (!rows.length) {
      const empty = document.createElement("div");
      empty.className = "widget-tree-empty";
      empty.textContent = filter ? "无匹配控件（可搜 ID、类型中英文、文字）" : "当前页面暂无控件";
      if (filter) {
        const clear = document.createElement("button");
        clear.type = "button";
        clear.textContent = "清除搜索";
        clear.addEventListener("click", () => {
          treeFilter = "";
          if ($("widget-search")) $("widget-search").value = "";
          lastTreeStructureKey = "";
          renderWidgetTree(lastUiState || next);
        });
        empty.appendChild(document.createElement("br"));
        empty.appendChild(clear);
      }
      host.appendChild(empty);
    }
    updateTreeSelectionOnly(host, treeSelectedIds);
  }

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
    panel.hidden = multi || (!isContainer && !managed);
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

  function normalizeIssueLevel(item) {
    const raw = String((item && (item.level || item.level_zh)) || "info");
    if (raw === "错误" || raw === "error") return "error";
    if (raw === "警告" || raw === "warning") return "warning";
    if (raw === "通过") return "info";
    return "info";
  }

  function relocateWorkspacePanels() {
    const right = $("right");
    const props = $("props-pane");
    const drawer = $("bottom-drawer");
    if (right && props && props.parentElement !== right) right.insertBefore(props, right.firstChild);
    const rightNav = right && right.querySelector(':scope > .side-tabs[data-group="right"]');
    const head = drawer && drawer.querySelector(".bottom-drawer-head");
    if (rightNav) rightNav.remove();
    if (right && drawer) {
      Array.from(right.querySelectorAll(':scope > .side-panel')).forEach((panel) => drawer.appendChild(panel));
    }
  }

  async function openBottomDrawer(panel) {
    const drawer = $("bottom-drawer");
    if (!drawer) return;
    const name = panel || "issues";
    drawer.hidden = false;
    const tab = drawer.querySelector('.side-tabs[data-group="bottom"] [data-panel="' + name + '"]');
    if (tab) tab.click();
    if (name === "issues") renderIssues(latestIssues);
    if (name === "data") {
      // Lean deltas intentionally omit the complete point list.  Fetch the
      // bounded diagnostic snapshot only when the user explicitly opens the
      // data drawer, then render from the refreshed cache.
      const result = await commandAsync("get_runtime_data", {});
      if (result && result.ok && result.runtime_data) {
        if (lastUiState) lastUiState.runtime_data = result.runtime_data;
        renderDataCenter(lastUiState || { runtime_data: result.runtime_data });
      }
    }
    const layout = window.__workspaceLayout;
    if (layout) {
      layout.drawer_open = true;
      layout.drawer_panel = name;
      if (typeof window.__persistWorkspaceLayout === "function") window.__persistWorkspaceLayout();
    }
  }

  function closeBottomDrawer() {
    const drawer = $("bottom-drawer");
    if (!drawer) return;
    drawer.hidden = true;
    if (codeRefreshTimer) { window.clearTimeout(codeRefreshTimer); codeRefreshTimer = 0; }
    const layout = window.__workspaceLayout;
    if (layout) {
      layout.drawer_open = false;
      if (typeof window.__persistWorkspaceLayout === "function") window.__persistWorkspaceLayout();
    }
  }

  function openIssuesPanel() {
    openBottomDrawer("issues");
  }

  function renderLegacyAssets(state) {
    const panel = $("legacy-assets");
    const list = $("legacy-assets-list");
    const button = $("btn-migrate-legacy-assets");
    const assets = (state && state.legacy_assets) || [];
    panel.hidden = !assets.length;
    button.hidden = !state || state.desktop_file_io !== true || !state.asset_context_token;
    button.disabled = legacyAssetMigrationPending;
    list.replaceChildren(...assets.map(({ asset, source, locations }) => {
      const row = document.createElement("li");
      const name = document.createElement("strong");
      name.textContent = asset;
      const detail = document.createElement("div");
      detail.className = "issue-meta";
      const refs = (locations || []).map(({ scope, widget_id }) => `${scope} / ${widget_id}`);
      detail.textContent = source + (refs.length ? " · " + refs.join("、") : "");
      row.append(name, detail);
      return row;
    }));
  }

  async function migrateLegacyAssets() {
    const state = lastUiState;
    if (legacyAssetMigrationPending || confirmResolver || !state || state.desktop_file_io !== true
        || !state.asset_context_token || !state.legacy_assets?.length) return;
    const token = state.asset_context_token;
    const base_revision = state.revision;
    const confirmed = state.legacy_assets.map(({ asset, source, digest }) => ({ asset, source, digest }));
    legacyAssetMigrationPending = true;
    $("btn-migrate-legacy-assets").disabled = true;
    try {
      const choice = await askConfirm(
        "迁入共享资源",
        "将以下资源复制到当前工程，不会修改共享目录中的原文件：\n" + confirmed.map(({ asset, source }) => `${asset} ← ${source}`).join("\n"),
        [{ label: "取消", value: "cancel" }, { label: "确认迁入", value: "migrate", primary: true }]
      );
      if (choice !== "migrate") return;
      const result = await commandAsync("migrate_legacy_assets", { base_revision, token, confirmed });
      if (!result.ok) $("status").textContent = "资源迁入失败：" + (result.error || result.message || "请检查当前工程后重试");
    } finally {
      legacyAssetMigrationPending = false;
      $("btn-migrate-legacy-assets").disabled = false;
    }
  }

  function renderIssues(list) {
    latestIssues = Array.isArray(list) ? list : [];
    const host = $("issues");
    try {
      const counts = { error: 0, warning: 0, info: 0 };
      latestIssues.forEach((item) => {
        const level = normalizeIssueLevel(item);
        if (counts[level] != null) counts[level] += 1;
      });
      if ($("issue-count-error")) $("issue-count-error").textContent = String(counts.error);
      if ($("issue-count-warning")) $("issue-count-warning").textContent = String(counts.warning);
      if ($("issue-count-info")) $("issue-count-info").textContent = String(counts.info);
      const total = counts.error + counts.warning + counts.info;
      const severity = counts.error ? "error" : counts.warning ? "warning" : "info";
      const breakdown = `错误 ${counts.error}，警告 ${counts.warning}，信息 ${counts.info}`;
      for (const badge of document.querySelectorAll(".issue-count")) {
        badge.textContent = String(total);
        badge.dataset.severity = severity;
        badge.title = breakdown;
        badge.parentElement.setAttribute("aria-label", `问题 ${total}：${breakdown}`);
      }
      const drawer = $("bottom-drawer");
      if (!host || (drawer && drawer.hidden)) return;
      host.innerHTML = "";
      latestIssues.forEach((item) => {
        const level = normalizeIssueLevel(item);
        if (!issueFilter[level]) return;
        const li = document.createElement("li");
        li.className = "level-" + level;
        const title = document.createElement("div");
        title.textContent = (item.level_zh || level) + ": " + (item.message || "");
        li.appendChild(title);
        const meta = document.createElement("span");
        meta.className = "issue-meta";
        const bits = [];
        if (item.page_id) bits.push("页面 " + item.page_id);
        if (item.widget_id) bits.push("控件 " + item.widget_id);
        if (item.property) bits.push("属性 " + item.property);
        if (item.code) bits.push(item.code);
        meta.textContent = bits.join(" · ");
        li.appendChild(meta);
        li.addEventListener("click", () => {
          commandAsync("focus_issue", {
            page_id: item.page_id || "",
            widget_id: item.widget_id || "",
            property: item.property || "",
            dsl_path: item.dsl_path || "",
          }).then((result) => {
            openIssuesPanel();
            if (result && result.focus_property) {
              const input = $("props") && $("props").elements[result.focus_property];
              if (input) {
                input.focus();
                input.scrollIntoView({ block: "nearest" });
              }
            } else if (item.dsl_path && !(result && result.widget_id)) {
              const tab = document.querySelector('.side-tabs[data-group="bottom"] [data-panel="dsl"]');
              if (tab) tab.click();
            }
          });
        });
        host.appendChild(li);
      });
    } catch (err) {
      host.innerHTML = "";
      const li = document.createElement("li");
      li.textContent = "问题列表渲染失败: " + (err && err.message ? err.message : err);
      host.appendChild(li);
    }
  }

  function commandAsync(name, payload) {
    return commandClient.commandAsync(name, payload);
  }

  function sdkOptions() {
    return (lastUiState?.lvgl_targets || []).map(release => new Option(`LVGL ${release}`, release));
  }

  async function generateProject() {
    const dialog = $("generate-target");
    if (dialog.open) return;
    if (!lastUiState?.lvgl_targets?.length) {
      const error = "正在加载工程版本，请稍后再生成";
      $("status").textContent = error;
      return { ok: false, error };
    }
    const select = $("generate-lvgl");
    const current = dslUserEdited ? "沿用 DSL 草稿的版本" : `沿用工程版本（LVGL ${lastUiState.lvgl_release}）`;
    select.replaceChildren(new Option(current, ""), ...sdkOptions());
    dialog.returnValue = "";
    const closed = new Promise(resolve => dialog.addEventListener("close", resolve, { once: true }));
    const proceed = $("generate-continue");
    const summary = $("generate-check");
    const findings = $("generate-findings");
    let sequence = 0;
    let checkedChoice = null;
    async function checkTarget() {
      const request = ++sequence;
      const choice = select.value;
      checkedChoice = null;
      proceed.disabled = true;
      summary.textContent = "正在检查当前设计…";
      findings.replaceChildren();
      const flushed = await flushPendingEdits();
      if (request !== sequence || !dialog.open) return;
      const target = choice ? { lvgl_release: choice } : {};
      const result = flushed.ok ? await commandAsync("preflight_export", { ...flushed.payload, ...target }) : flushed;
      if (request !== sequence || !dialog.open) return;
      if (!result.ok) {
        summary.textContent = "暂不能生成：" + result.error;
        return;
      }
      const errors = result.issues.filter(item => item.level === "error");
      const warnings = result.issues.filter(item => item.level === "warning");
      summary.textContent = `LVGL ${result.lvgl_release}：${errors.length ? "不能生成" : "可以生成"}（${errors.length} 个错误，${warnings.length} 个提醒）`;
      for (const item of [...errors, ...warnings]) {
        const row = document.createElement("li");
        const location = [item.page_id, item.widget_id].filter(Boolean).join(" / ");
        row.textContent = `${item.level === "error" ? "错误" : "提醒"}：${location ? location + "： " : ""}${item.message} `;
        if (location) {
          const locate = document.createElement("button");
          locate.type = "button";
          locate.textContent = dslUserEdited ? "查看草稿" : "定位";
          locate.onclick = () => {
            dialog.close("locate");
            if (dslUserEdited) {
              document.querySelector('.side-tabs[data-group="bottom"] [data-panel="dsl"]')?.click();
              $("dsl").focus();
            } else {
              commandAsync("focus_issue", item);
            }
          };
          row.appendChild(locate);
        }
        findings.appendChild(row);
      }
      if (!errors.length) {
        checkedChoice = choice;
        proceed.disabled = false;
      }
    }
    select.addEventListener("change", checkTarget);
    dialog.showModal();
    checkTarget();
    await closed;
    sequence++;
    select.removeEventListener("change", checkTarget);
    if (dialog.returnValue !== "continue" || checkedChoice !== select.value) return { ok: false, cancelled: true };
    const target = select.value ? { lvgl_release: select.value } : {};
    const initialFolder = (lastUiState && lastUiState.last_generated_dir) || "";
    const picked = await commandAsync("pick_output_folder", { initial_folder: initialFolder });
    if (!picked || picked.cancelled) {
      if ($("status")) $("status").textContent = "已取消生成";
      return { ok: false, cancelled: true };
    }
    if (picked.ok === false || !picked.folder) {
      if ($("status")) $("status").textContent = picked.error || "无法选择生成目录";
      return picked;
    }
    const flushed = await flushPendingEdits();
    if (!flushed.ok) return flushed;
    if ($("status")) $("status").textContent = "正在生成到 " + picked.folder + "…";
    const result = await commandAsync("generate", { ...flushed.payload, ...target, folder: picked.folder });
    if (result && result.ok) {
      if (flushed.payload.dsl_text != null && $("dsl").value === flushed.payload.dsl_text) {
        dslUserEdited = false;
        syncDslEditor();
      }
      if ($("status")) $("status").textContent = `已生成 LVGL ${result.lvgl_release} 源文件到 ${result.path || picked.folder}`;
    } else if (result && result.error && $("status")) {
      $("status").textContent = "生成失败：" + result.error;
    }
    if (result && result.open_issues) openIssuesPanel();
    return result;
  }

  function resolveCommandResult(result) {
    return commandClient.resolveCommandResult(result);
  }

  function askConfirm(title, hint, buttons) {
    return new Promise((resolve) => {
      const modal = $("confirm-modal");
      const actions = $("confirm-modal-actions");
      if (!modal || !actions) {
        resolve(null);
        return;
      }
      confirmResolver = resolve;
      $("confirm-modal-title").textContent = title || "确认";
      $("confirm-modal-hint").textContent = hint || "";
      actions.innerHTML = "";
      (buttons || []).forEach((btn) => {
        const el = document.createElement("button");
        el.type = "button";
        el.textContent = btn.label;
        if (btn.primary) el.className = "primary";
        el.addEventListener("click", () => {
          modal.hidden = true;
          const resolver = confirmResolver;
          confirmResolver = null;
          if (resolver) resolver(btn.value);
        });
        actions.appendChild(el);
      });
      modal.hidden = false;
    });
  }

  function updateFileTitle(next) {
    editorDirty = !!(next && next.dirty);
    desktopFileIo = next && next.desktop_file_io !== false;
    const debugMode = next && next.launch_mode === "browser_debug";
    document.body.classList.toggle("browser-debug", !!debugMode);
    const notice = $("mode-notice");
    if (notice) {
      notice.textContent = (next && next.debug_notice) || "";
      notice.hidden = !notice.textContent;
    }
    document.querySelectorAll('[data-cmd="generate"]').forEach((button) => {
      button.disabled = !!debugMode;
      button.title = debugMode
        ? "浏览器调试模式不写入生成目录；请使用桌面编辑器或 CLI"
        : "选择设备 SDK 和目录，生成 LVGL 源文件";
    });
    document.querySelectorAll('[data-cmd="save-as"]').forEach((button) => {
      button.disabled = !!debugMode;
      button.title = debugMode ? "浏览器调试模式请使用“保存”下载 JSON" : "另存为";
    });
    document.querySelectorAll('[data-cmd="save"]').forEach((button) => {
      button.title = debugMode ? "下载 JSON（不会直接写入本地工程）" : "保存 DSL";
    });
    documentTitle = (next && (next.document_title || next.document_path)) || "未命名工程";
    let el = $("file-title");
    if (!el) {
      const cluster = document.querySelector("#toolbar .cluster.file");
      if (!cluster) return;
      el = document.createElement("span");
      el.id = "file-title";
      el.className = "file-title";
      cluster.appendChild(el);
    }
    el.textContent = documentTitle;
    el.title = (next && next.document_path) || documentTitle;
    el.classList.toggle("is-dirty", !!(editorDirty || dslUserEdited));
  }

  function hasUnsavedLocalEdits() {
    return !!(
      editorDirty
      || dslUserEdited
      || pendingPropertyPatch
      || propertyCommitTimer
      || propertyInflight.length
    );
  }

  async function ensureSavedOrDiscard(reason) {
    if (!hasUnsavedLocalEdits()) return true;
    const choice = await askConfirm(
      "有未保存的修改",
      reason || "当前工程有未保存修改，请选择操作。",
      [
        { label: "取消", value: "cancel" },
        { label: "放弃修改", value: "discard" },
        { label: "保存", value: "save", primary: true },
      ]
    );
    if (choice === "cancel" || choice == null) return false;
    if (choice === "discard") {
      dslUserEdited = false;
      pendingPropertyPatch = null;
      return true;
    }
    const saved = await saveProject(false);
    return !!(saved && saved.ok);
  }

  async function handleExternalConflict() {
    const choice = await askConfirm(
      "外部文件已变化",
      "磁盘上的文件自打开/上次保存后已被修改。",
      [
        { label: "取消", value: "cancel" },
        { label: "另存为", value: "save_as" },
        { label: "覆盖", value: "overwrite", primary: true },
      ]
    );
    if (choice === "overwrite") return saveProject(false, { force_overwrite: true });
    if (choice === "save_as") return saveProject(true);
    return { ok: false, cancelled: true };
  }

  async function saveProject(saveAs, extra) {
    const flushed = await flushPendingEdits();
    if (!flushed.ok) return flushed;
    const payload = Object.assign({}, flushed.payload, extra || {});
    if (!desktopFileIo) {
      const result = await commandAsync("export_download", payload);
      if (result && result.ok && result.text != null) {
        const blob = new Blob([result.text], { type: "application/json" });
        const url = URL.createObjectURL(blob);
        const a = $("file-save");
        a.href = url;
        a.download = result.filename || "project.json";
        a.click();
        URL.revokeObjectURL(url);
        $("status").textContent = "已导出（浏览器下载，未确认写盘）";
      }
      if (result && result.ok && payload.dsl_text != null && $("dsl").value === payload.dsl_text) {
        dslUserEdited = false;
        syncDslEditor();
      }
      return result;
    }
    const result = await commandAsync(saveAs ? "save_as" : "save", payload);
    if (result && result.conflict && !result.asset_conflict) {
      return handleExternalConflict();
    }
    if (result && result.ok === false && !result.cancelled) {
      $("status").textContent = result.error || result.message || (saveAs ? "另存为失败" : "保存失败");
    }
    if (result && result.ok && payload.dsl_text != null && $("dsl").value === payload.dsl_text) {
      dslUserEdited = false;
      syncDslEditor();
    }
    return result;
  }

  async function openProject() {
    if (!(await ensureSavedOrDiscard("打开前请处理未保存修改。"))) return;
    if (desktopFileIo) {
      await commandAsync("open_file", { discard: true });
      return;
    }
    $("file-open").click();
  }

  async function newProject() {
    const dialog = $("project-starter-dialog");
    $("starter-options").replaceChildren(...(lastUiState.project_starters || []).map(starter => {
      const button = document.createElement("button");
      button.value = starter.id;
      button.textContent = starter.label;
      return button;
    }));
    dialog.returnValue = "cancel";
    const closed = new Promise(resolve => dialog.addEventListener("close", resolve, { once: true }));
    dialog.showModal();
    await closed;
    if (dialog.returnValue === "cancel") return;
    if (!(await ensureSavedOrDiscard("新建前请处理未保存修改。"))) return;
    await commandAsync("new_project", { discard: true, starter: dialog.returnValue });
  }

  async function loadExample() {
    if (!(await ensureSavedOrDiscard("加载示例前请处理未保存修改。"))) return;
    await commandAsync("open_example", { discard: true });
  }

  function showRecoverySessions(sessions) {
    const modal = $("recovery-modal");
    const list = $("recovery-list");
    if (!modal || !list || recoveryShown) return;
    if (!sessions || !sessions.length) return;
    recoveryShown = true;
    list.innerHTML = "";
    sessions.forEach((item) => {
      const li = document.createElement("li");
      const meta = document.createElement("div");
      meta.className = "recovery-meta";
      const when = item.timestamp ? new Date(item.timestamp * 1000).toLocaleString() : "";
      meta.textContent = (item.document_path || "未命名工程") + (when ? " · " + when : "");
      const actions = document.createElement("div");
      actions.className = "recovery-actions";
      const restore = document.createElement("button");
      restore.type = "button";
      restore.className = "primary";
      restore.textContent = "恢复";
      restore.addEventListener("click", () => act("restore_recovery"));
      const discard = document.createElement("button");
      discard.type = "button";
      discard.textContent = "删除";
      discard.addEventListener("click", () => act("discard_recovery"));
      async function act(commandName) {
        restore.disabled = discard.disabled = true;
        const result = await commandAsync(commandName, { session_id: item.session_id });
        if (result.ok && result.recovery_persisted !== false) {
          li.remove();
          if (!list.children.length) modal.hidden = true;
        } else {
          meta.textContent = result.error || "新草稿未能写入，原恢复副本已保留。";
          restore.disabled = discard.disabled = false;
        }
      }
      actions.appendChild(restore);
      actions.appendChild(discard);
      li.appendChild(meta);
      li.appendChild(actions);
      list.appendChild(li);
    });
    modal.hidden = false;
  }

  async function handleCloseRequest(requestId) {
    if (!requestId) return;
    let allowed = false;
    try {
      const flushed = await flushPendingEdits();
      if (!flushed.ok) return;
      const close = { close_request_id: requestId };
      let result = await commandAsync("request_close", Object.assign({}, flushed.payload, close));
      if (result.needs_confirm === "dirty") {
        const choice = await askConfirm("退出前有未保存修改", "保存失败或取消将保持窗口打开。", [
          { label: "取消", value: "cancel" },
          { label: "放弃并退出", value: "discard" },
          { label: "保存并退出", value: "save", primary: true },
        ]);
        const action = choice || "cancel";
        const edits = action === "save" ? await flushPendingEdits() : { ok: true, payload: {} };
        if (!edits.ok) return;
        result = await commandAsync("confirm_close", Object.assign({}, edits.payload, close, { action }));
      }
      // Only the Python acknowledgement can authorize the native window to exit.
      allowed = result.allow === true && result.close_request_id === requestId;
      if (!allowed && result.error && $("status")) $("status").textContent = result.error;
    } finally {
      if (!allowed && window.chrome && window.chrome.webview) {
        window.chrome.webview.postMessage({ type: "host_control", name: "close_cancelled", request_id: requestId });
      }
    }
  }

  function flushPropertyPreview() {
    if (propertyPreviewRaf) window.cancelAnimationFrame(propertyPreviewRaf);
    propertyPreviewRaf = 0;
    const patch = pendingPreviewPatch;
    const id = pendingPreviewId;
    pendingPreviewPatch = null;
    pendingPreviewId = "";
    if (id && patch && window.CanvasApp && window.CanvasApp.previewPropertyPatch) {
      window.CanvasApp.previewPropertyPatch(id, patch);
    }
  }

  function queuePropertyPreview(id, patch) {
    if (pendingPreviewId && pendingPreviewId !== id) flushPropertyPreview();
    pendingPreviewId = id;
    pendingPreviewPatch = Object.assign(pendingPreviewPatch || {}, patch);
    if (!propertyPreviewRaf) {
      propertyPreviewRaf = window.requestAnimationFrame(flushPropertyPreview);
    }
  }

  function capturePropertyTarget(widgetId) {
    const options = window.CanvasBridgeClient && window.CanvasBridgeClient.options || {};
    const scope = options.edit_scope || {};
    return {
      interaction_id: propertyInteraction,
      target_page: String(options.page || currentPageName() || ""),
      target_scope: scope && scope.kind === "component" ? String(scope.name || "") : "",
      target_widget_id: String(widgetId || ""),
      target_ids: (options.selected_ids || []).slice(),
    };
  }

  const colorPalette = $("color-palette");
  const hexColor = /^#[0-9a-f]{6}$/i;
  let recentProjectColors = [];

  function rememberProjectColor(history, value) {
    const color = value.toUpperCase();
    const index = history.indexOf(color);
    if (index !== -1) history.splice(index, 1);
    history.unshift(color);
    if (history.length > 16) history.pop();
  }

  function selectionContextKey(state) {
    return JSON.stringify([state.asset_context_token, state.current_page || state.page, state.edit_scope?.name,
      state.selected_ids, !!state.run_mode]);
  }

  $("page-background").addEventListener("click", () => {
    const state = lastUiState;
    if (state.run_mode || state.edit_scope || state.selected_ids.length || colorPalette.open) return;
    const context = selectionContextKey(state);
    colorPalette.dataset.field = "page_background";
    colorPalette.dataset.selection = context;
    const history = recentProjectColors;
    window.EditorColorPalette.open({
      title: "页面背景色", context: "当前页 · " + state.current_page,
      current: state.page_background.toUpperCase(), color: state.page_background,
      project: window.CanvasBridgeClient.snapshot, recentColors: history,
    }, async color => {
      if (selectionContextKey(window.CanvasBridgeClient.options) !== context) return;
      const result = await commandAsync("set_page_background", { page: state.current_page, color,
        revision: state.revision, asset_context_token: state.asset_context_token });
      if (result.ok && color) rememberProjectColor(history, color);
      if (!result.ok) $("status").textContent = result.error;
    });
  });

  function describeColor(input) {
    const value = input.value.trim();
    if (value) return hexColor.test(value) ? value.toUpperCase() : "色值无效";
    return input.closest(".is-mixed") ? "混合值" : "主题默认";
  }

  function syncColorSwatch(input) {
    const swatch = input.parentElement.querySelector(".color-swatch");
    const color = describeColor(input);
    if (hexColor.test(color)) swatch.style.setProperty("--swatch", color);
    else swatch.style.removeProperty("--swatch");
    swatch.classList.toggle("is-mixed", color === "混合值");
    swatch.title = input.labels[0].textContent + "：" + color + " · 打开色盘";
    swatch.setAttribute("aria-label", swatch.title);
  }

  async function openColorPalette(input) {
    if (input.disabled || input.form.hidden || colorPalette.open) return;
    const selection = selectionContextKey(lastUiState);
    // A click can blur a manually typed color before its acknowledgement.
    if (pendingPropertyPatch || propertyInflight.length) {
      await flushPendingEdits();
      if (input.disabled || input.form.hidden || colorPalette.open || selection !== selectionContextKey(window.CanvasBridgeClient.options)) return;
    }
    const current = describeColor(input);
    const ids = lastUiState.selected_ids;
    colorPalette.dataset.field = input.name;
    colorPalette.dataset.selection = selection;
    window.EditorColorPalette.open({
      title: input.labels[0].textContent,
      context: ids.length === 1 ? ids[0] : `已选 ${ids.length} 个控件`,
      current,
      color: hexColor.test(current) ? current : null,
      project: window.CanvasBridgeClient.snapshot,
      recentColors: recentProjectColors,
    }, (color) => {
      if (input.disabled || input.form.hidden || selection !== selectionContextKey(window.CanvasBridgeClient.options)) return;
      if (!input.closest(".is-mixed") && input.getAttribute("aria-invalid") !== "true" && input.value.toUpperCase() === color) {
        if (color) rememberProjectColor(recentProjectColors, color);
        return;
      }
      input.closest(".color-field").classList.remove("is-mixed");
      input.placeholder = input.dataset.placeholder;
      input.value = color;
      propertyInteraction = "color-" + (++propertyInteractionCounter);
      pendingPropertyTarget = capturePropertyTarget(ids[0]);
      input.dispatchEvent(new Event("input", { bubbles: true }));
      commitPendingProperty();
    });
  }

  $("props").querySelectorAll(".color-entry").forEach((row) => {
    const input = row.querySelector("input");
    const button = row.querySelector("button");
    button.setAttribute("aria-controls", colorPalette.id);
    button.addEventListener("click", () => openColorPalette(input));
    input.addEventListener("input", () => syncColorSwatch(input));
  });

  function parseLiveProperty(input) {
    const name = input.name;
    const raw = String(input.value == null ? "" : input.value).trim();
    if (name === "samples") {
      const values = raw ? raw.split(/[\s,，]+/) : [];
      const ok = values.length !== 1 && values.length <= 65535 &&
        values.every(v => /^[+-]?\d+$/.test(v) && Number(v) >= -32768 && Number(v) <= 32766);
      return { ok, value: ok ? values.map(Number) : null };
    }
    if ((name === "x" || name === "y") && /^-?\d+(\.\d+)?%$/.test(raw)) return { ok: true, value: raw };
    if (["x", "y", "min_value", "max_value", "value", "border_width", "radius", "opa", "font_size"].includes(name)) {
      const value = Number(raw);
      return raw !== "" && Number.isFinite(value) && input.checkValidity()
        ? { ok: true, value: value }
        : { ok: false };
    }
    if (name === "width" || name === "height") {
      if (/^-?\d+(\.\d+)?$/.test(raw)) return { ok: true, value: Number(raw) };
      if (/^\d+(\.\d+)?%$/.test(raw) || raw === "content" || raw === "auto") return { ok: true, value: raw };
      return { ok: false };
    }
    if (/_color$/.test(name)) return raw === "" || hexColor.test(raw) ? { ok: true, value: raw } : { ok: false };
    if (["checked", "visible", "locked"].includes(name)) return { ok: true, value: raw === "true" };
    return { ok: true, value: input.value };
  }

  function trackPropertyCommit(promise) {
    if (!promise) return null;
    const tracked = Promise.resolve(promise).then(
      (result) => result,
      (err) => ({ ok: false, error: (err && err.message) ? err.message : String(err) })
    ).finally(() => {
      propertyInflight = propertyInflight.filter((item) => item !== tracked);
    });
    propertyInflight.push(tracked);
    return tracked;
  }

  function commitPendingProperty() {
    if (composingProperty) return null;
    flushPropertyPreview();
    if (propertyCommitTimer) window.clearTimeout(propertyCommitTimer);
    propertyCommitTimer = 0;
    if (propertyInflight.length) return null;
    const patch = pendingPropertyPatch;
    pendingPropertyPatch = null;
    if (!patch || !Object.keys(patch).length) return null;
    const target = pendingPropertyTarget || capturePropertyTarget($("props") && $("props").elements.id ? $("props").elements.id.value : "");
    // A full form submit also sends unedited values. Promote only the colors
    // actually changed, after the edit succeeds, in its original document.
    const colorHistory = recentProjectColors;
    const changedColors = Object.entries(patch).filter(([name, value]) =>
      name.endsWith("_color") && typeof value === "string" && hexColor.test(value) &&
      (lastUiState?.mixed_fields?.includes(name) || String(lastUiState?.selected_widget?.[name] || "").toUpperCase() !== value.toUpperCase()));
    const sequence = ++propertySequence;
    pendingPropertyTarget = null;
    const tracked = trackPropertyCommit(
      commandAsync("apply_properties", Object.assign({
        patch: patch,
        interaction_id: propertyInteraction,
        property_sequence: sequence,
      }, target)).then((result) => {
        if (!result || result.ok === false || result.error) {
          propertyFailure = result || { error: "属性提交失败" };
          pendingPropertyPatch = Object.assign({}, patch, pendingPropertyPatch || {});
          pendingPropertyTarget = target;
          $("status").textContent = propertyFailure.error || "属性提交失败";
        } else {
          propertyFailure = null;
          for (const [, color] of changedColors) rememberProjectColor(colorHistory, color);
        }
        return result;
      })
    );
    if (tracked) tracked.then(() => {
      if (pendingPropertyPatch && !propertyFailure) window.setTimeout(commitPendingProperty, 0);
      else if (!propertyFailure && lastUiState) renderProps(lastUiState.selected_widget, lastUiState);
    });
    return tracked;
  }

  function flushPendingEdits() {
    return editSession.flushPendingEdits();
  }

  function previewAndQueueProperty(input, preview = true) {
    if (!input || input.disabled || input.form?.hidden || !LIVE_PROPERTY_FIELDS.has(input.name)) return;
    if (composingProperty) return;
    if (input.placeholder === "混合值" && String(input.value || "").trim() === "") return;
    const parsed = parseLiveProperty(input);
    input.classList.toggle("is-invalid", !parsed.ok);
    input.setAttribute("aria-invalid", parsed.ok ? "false" : "true");
    if (!parsed.ok) {
      input.title = "当前输入不是有效的属性值；预览保留上一个有效状态";
      return;
    }
    input.title = "";
    const form = input.form;
    const id = form && form.elements.id ? form.elements.id.value : "";
    const patch = {};
    patch[input.name] = parsed.value;
    pendingPropertyPatch = Object.assign(pendingPropertyPatch || {}, patch);
    pendingPropertyTarget = pendingPropertyTarget || capturePropertyTarget(id);
    if (preview && id && !(input.name.endsWith("_color") && parsed.value === "")) queuePropertyPreview(id, patch);
    if (propertyCommitTimer) window.clearTimeout(propertyCommitTimer);
    propertyCommitTimer = window.setTimeout(() => { commitPendingProperty(); }, 150);
  }

  function currentEventBindings(form) {
    const selected = lastUiState && lastUiState.selected_widget;
    const raw = selected && selected.events;
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
    return Object.fromEntries(Object.entries(raw).filter((entry) => entry[1] && typeof entry[1] === "object")
      .map((entry) => [entry[0], Object.assign({}, entry[1])]));
  }

  function setEventDependentFields(form) {
    if (!form) return;
    const action = String((form.elements.event_action && form.elements.event_action.value) || "");
    const supported = form.dataset.eventsSupported === "true";
    const visibility = {
      event_page: action === "navigate",
      event_target: ["toggle", "show", "hide", "set"].includes(action),
      event_property: action === "set",
      event_value: action === "set",
      event_callback: action === "callback",
    };
    Object.entries(visibility).forEach(([name, shown]) => {
      setFieldEnabled(form, name, supported && shown);
    });
    const valueInput = form.elements.event_value;
    const property = String((form.elements.event_property && form.elements.event_property.value) || "value");
    if (valueInput) {
      valueInput.placeholder = property === "visible" || property === "checked"
        ? "true 或 false"
        : property === "opa" ? "0–255" : property === "value" ? "数值" : "文字";
      valueInput.inputMode = property === "value" || property === "opa" ? "decimal" : "text";
    }
  }

  function eventBindingPatch(form) {
    const actionInput = form && form.elements.event_action;
    const triggerInput = form && form.elements.event_trigger;
    if (!form || !actionInput || !triggerInput || actionInput.disabled || triggerInput.disabled) {
      return { ok: true, skip: true };
    }
    const action = String(actionInput.value || "");
    const trigger = String(triggerInput.value || "");
    const bindings = currentEventBindings(form);
    const sourceTrigger = String(form.dataset.eventSourceTrigger || "");
    const fail = (message, field) => ({ ok: false, message: message, field: field || null });
    if (action && !trigger) return fail("请选择事件类型", "event_trigger");
    const event = { action: action };
    if (action === "navigate") {
      const page = String((form.elements.event_page && form.elements.event_page.value) || "");
      if (!page) return fail("选择跳转页面后将自动保存事件", "event_page");
      event.page = page;
    }
    if (["toggle", "show", "hide", "set"].includes(action)) {
      const target = String((form.elements.event_target && form.elements.event_target.value) || "").trim();
      if (!target) return fail("选择目标控件后将自动保存事件", "event_target");
      event.target = target;
    }
    if (action === "set") {
      const property = String((form.elements.event_property && form.elements.event_property.value) || "");
      const raw = String((form.elements.event_value && form.elements.event_value.value) || "");
      if (!property || raw === "") return fail("选择字段并填写设置值后将自动保存事件", raw === "" ? "event_value" : "event_property");
      if (property === "visible" || property === "checked") {
        if (raw !== "true" && raw !== "false") return fail("显示和选中状态只能填写 true 或 false", "event_value");
        event.value = raw === "true";
      } else if (property === "value" || property === "opa") {
        const number = Number(raw);
        if (!Number.isFinite(number) || (property === "opa" && (number < 0 || number > 255))) {
          return fail(property === "opa" ? "透明度必须在 0–255 之间" : "数值必须有效", "event_value");
        }
        event.value = number;
      } else {
        event.value = raw;
      }
      event.property = property;
    }
    if (action === "callback") {
      const name = String((form.elements.event_callback && form.elements.event_callback.value) || "").trim();
      if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) return fail("回调函数名必须是有效的 C 标识符", "event_callback");
      event.name = name;
    }
    if (sourceTrigger && sourceTrigger !== trigger) delete bindings[sourceTrigger];
    if (action) bindings[trigger] = event;
    else if (sourceTrigger) delete bindings[sourceTrigger];
    return { ok: true, events: Object.keys(bindings).length ? bindings : null, sourceTrigger: action ? trigger : "" };
  }

  function queueEventBinding(form) {
    if (!form || form.hidden || composingProperty) return;
    setEventDependentFields(form);
    const result = eventBindingPatch(form);
    if (result.skip) return;
    const discardPendingEvent = () => {
      if (!pendingPropertyPatch || !Object.prototype.hasOwnProperty.call(pendingPropertyPatch, "events")) return;
      delete pendingPropertyPatch.events;
      if (Object.keys(pendingPropertyPatch).length) return;
      pendingPropertyPatch = null;
      pendingPropertyTarget = null;
      if (propertyCommitTimer) window.clearTimeout(propertyCommitTimer);
      propertyCommitTimer = 0;
    };
    if (!result.ok) {
      discardPendingEvent();
      if ($("status")) $("status").textContent = result.message;
      return;
    }
    propertyInteraction = "event-" + (++propertyInteractionCounter);
    const id = form.elements.id ? form.elements.id.value : "";
    form.dataset.eventSourceTrigger = result.sourceTrigger;
    pendingPropertyPatch = Object.assign(pendingPropertyPatch || {}, { events: result.events });
    pendingPropertyTarget = capturePropertyTarget((window.CanvasBridgeClient.options.selected_ids || [])[0] || id);
    if (propertyCommitTimer) window.clearTimeout(propertyCommitTimer);
    propertyCommitTimer = window.setTimeout(() => { commitPendingProperty(); }, 150);
  }

  function selectEventTrigger(form) {
    if (!form || !form.elements.event_trigger) return;
    const trigger = String(form.elements.event_trigger.value || "");
    const event = currentEventBindings(form)[trigger];
    form.dataset.eventSourceTrigger = event ? trigger : "";
    const assign = (name, value) => {
      const input = form.elements[name];
      if (input) input.value = value == null ? "" : String(value);
    };
    assign("event_action", event && event.action);
    assign("event_page", event && event.page);
    assign("event_target", event && event.target);
    assign("event_property", event && event.property || "value");
    assign("event_value", event && event.value);
    assign("event_callback", event && event.name);
    setEventDependentFields(form);
  }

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
    propertyHost.querySelectorAll("input").forEach((input) => { input.checked = selected.has(input.dataset.externalControlProperty); });
    if (apiPreview) {
      const apis = entries.filter(([name, api]) => api && selected.has(name)).map(([, api]) => api + "(...)");
      if (next.generator === "v1") {
        apiPreview.textContent = "旧稿使用生成 API v1；导出时选择具体的设备 SDK，以 v2 或更高版本生成属性接口。";
      } else {
        apiPreview.textContent = apis.join("\n");
      }
      apiPreview.hidden = !apiPreview.textContent;
    }
    const count = entries.filter(([name]) => selected.has(name)).length;
    $("btn-external-control-all").hidden = count === entries.length;
    $("btn-external-control-none").hidden = count === 0;
    const apiHint = $("external-control-hint");
    apiHint.textContent = count ? `已选择 ${count} / ${entries.length} 项。` : "勾选需要从固件更新的属性。";
    if (entries.length < Object.keys(widget.external_control_apis).length) apiHint.textContent += " 已接线的属性沿用数据绑定。";
  }

  function externalControlEntries(widget, next) {
    if (window.CanvasBridgeClient.snapshot?.framework !== "lvgl") return [];
    return Object.entries(widget?.external_control_apis || {}).filter(([, api]) => api || next.generator === "v1");
  }

  function queueExternalControlSelection(form) {
    if (!form || composingProperty) return;
    if ($("external-control-group").hidden || form.hidden) return;
    const widget = lastUiState.selected_widget;
    // Preserve flags from old drafts for properties currently supplied by a binding.
    const selected = new Set(widget.external_control?.properties || []);
    form.querySelectorAll("[data-external-control-property]").forEach((input) => {
      const name = input.dataset.externalControlProperty;
      if (input.checked) selected.add(name);
      else selected.delete(name);
    });
    const id = form.elements.id ? form.elements.id.value : "";
    propertyInteraction = "property-" + (++propertyInteractionCounter);
    pendingPropertyPatch = Object.assign(pendingPropertyPatch || {}, {
      external_control: selected.size ? { properties: Array.from(selected) } : false,
    });
    pendingPropertyTarget = capturePropertyTarget((window.CanvasBridgeClient.options.selected_ids || [])[0] || id);
    if (propertyCommitTimer) window.clearTimeout(propertyCommitTimer);
    propertyCommitTimer = window.setTimeout(() => { commitPendingProperty(); }, 150);
    renderExternalControl({ ...widget, external_control: pendingPropertyPatch.external_control }, lastUiState);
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

  function closeBindingWizard() {
    $("binding-wizard").hidden = true;
    $("app").inert = false;
    bindingWizardState?.opener?.focus();
    bindingWizardState = null;
  }

  async function openBindingWizard() {
    const flushed = await flushPendingEdits();
    if (!flushed.ok) return flushed;
    const reason = bindingUnavailable();
    if (reason) return { ok: false, error: reason };
    const properties = selectedBindingProperties(lastUiState);
    bindingWizardState = {
      step: 1, operation: "bind", properties, property: properties.keys().next().value, point: "", mode: "read",
      ownership: "external", excluded: new Set(), preflight: null, opener: document.activeElement,
    };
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
    const state = bindingWizardState;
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
      operation: state.operation, base_revision: latestRevision,
      target_page: target.target_page, target_scope: target.target_scope,
      target_ids: target.target_ids, excluded_ids: Array.from(state.excluded),
      property: state.property, point: newId || state.point, mode: state.mode,
      ownership: state.ownership,
      transform: state.transform || "identity",
      new_point: state.operation === "bind" ? newPoint : undefined,
    };
  }

  async function refreshBindingPreflight() {
    const state = bindingWizardState;
    if (state?.step !== 4) return;
    state.preflight = null;
    $("binding-wizard-apply").disabled = true;
    const request = bindingWizardRequest();
    state.latestRequest = request;
    const result = await commandAsync("preflight_data_binding", request);
    if (bindingWizardState !== state || state.step !== 4 || state.latestRequest !== request) return;
    state.preflight = result;
    renderBindingWizardReview();
  }

  function makeBindingChoice(label, description, checked, disabled, onChoose) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "binding-choice" + (checked ? " selected" : "") + (disabled ? " incompatible" : "");
    button.disabled = !!disabled;
    const marker = document.createElement("span"); marker.textContent = checked ? "●" : "○";
    const title = document.createElement("strong"); title.textContent = label;
    const hint = document.createElement("small"); hint.textContent = description || "";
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
    const state = bindingWizardState;
    if (!state) return;
    $("binding-wizard-step-label").textContent = "步骤 " + state.step + " / 4";
    document.querySelectorAll(".binding-wizard-steps li").forEach((row) => row.classList.toggle("active", Number(row.dataset.step) === state.step));
    document.querySelectorAll(".binding-step").forEach((row) => { row.hidden = Number(row.dataset.step) !== state.step; });
    $("binding-wizard-back").hidden = state.step === 1;
    $("binding-wizard-next").hidden = state.step === 4;
    $("binding-wizard-apply").hidden = state.step !== 4;
    $("binding-target-summary").textContent = (lastUiState.selected_ids || []).length > 1 ? "将预检查当前选中的 " + lastUiState.selected_ids.length + " 个控件；不兼容项不会被静默跳过。" : "为 " + (lastUiState.selected_ids || [""])[0] + " 连接数据。";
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
    const checked = bindingWizardState && bindingWizardState.preflight;
    if (!checked) return;
    const preview = checked.preview || {};
    const host = $("binding-preview"); host.replaceChildren();
    [["设计值", preview.design_value], ["模拟设备值", preview.device_value], ["用户输入", preview.user_value], ["最终优先级", preview.priority]].forEach(([label, value]) => {
      const row = document.createElement("div"); const strong = document.createElement("strong"); strong.textContent = label + "："; row.append(strong, document.createTextNode(value == null ? "—" : String(value))); host.appendChild(row);
    });
    const targets = $("binding-target-results"); targets.replaceChildren();
    (checked.targets || []).forEach((item) => {
      const row = document.createElement("div"); row.className = item.status === "incompatible" || item.status === "error" ? "error" : "";
      const box = document.createElement("input"); box.type = "checkbox"; box.checked = !bindingWizardState.excluded.has(item.widget_id);
      box.addEventListener("change", () => { if (box.checked) bindingWizardState.excluded.delete(item.widget_id); else bindingWizardState.excluded.add(item.widget_id); refreshBindingPreflight(); });
      row.append(box, document.createTextNode(" " + item.widget_id + " · " + item.status + (item.reason ? " · " + item.reason : ""))); targets.appendChild(row);
    });
    $("binding-issues").textContent = (checked.errors || []).concat(checked.warnings || []).map((item) => item.message || String(item)).join("\n");
    $("binding-wizard-apply").disabled = !checked.can_apply;
  }

  function showValueSourceDetail(row, anchor) {
    const panel = $("value-source-popover"); panel.replaceChildren();
    const title = document.createElement("strong"); title.textContent = row.property + " · " + row.source_label;
    const reason = document.createElement("p"); reason.textContent = row.reason;
    const dl = document.createElement("dl"); dl.className = "source-detail-grid";
    [["数据点", row.point], ["方向", row.mode], ["设计值", row.design_value], ["页面值", row.page_value], ["设备值", row.device_value], ["用户值", row.user_value], ["等待写入", row.pending && row.pending.value], ["待办值", row.queued_value], ["失败输入", row.failed_value], ["最终显示", row.final_value]].forEach(([key, value]) => { const dt = document.createElement("dt"); dt.textContent = key; const dd = document.createElement("dd"); dd.textContent = value == null ? "—" : String(value); dl.append(dt, dd); });
    const restore = document.createElement("button"); restore.type = "button"; restore.textContent = "恢复数据控制（将显示 " + (row.restore_value == null ? "—" : row.restore_value) + "）";
    restore.addEventListener("click", async () => { const answer = await askConfirm("恢复数据控制", "恢复后将采用设备值：" + (row.restore_value == null ? "—" : row.restore_value), [{ label: "取消", value: false }, { label: "恢复", value: true, primary: true }]); if (answer) command("release_data_override", { point: row.point }); panel.hidden = true; });
    panel.append(title, reason, dl, restore); panel.hidden = false;
    const rect = anchor.getBoundingClientRect(); panel.style.left = Math.min(window.innerWidth - 392, Math.max(12, rect.left)) + "px"; panel.style.top = Math.min(window.innerHeight - 320, rect.bottom + 6) + "px";
  }

  function renderSelectedValueSources(next) {
    const rows = (next && next.selected_value_sources) || [];
    const host = $("selected-value-sources"); if (host) host.replaceChildren();
    if (host) {
      rows.forEach((row) => { const line = document.createElement("div"); line.className = "value-source-row"; const label = document.createElement("span"); label.textContent = (BINDING_LABELS[row.property] || row.property) + " · " + row.final_value; const button = document.createElement("button"); button.type = "button"; button.textContent = row.source_label + " · 为什么？"; button.addEventListener("click", () => showValueSourceDetail(row, button)); line.append(label, button); host.appendChild(line); });
      host.dataset.selectionKey = JSON.stringify((next && next.selected_ids) || []);
    }
    document.querySelectorAll(".canvas-value-source-badge").forEach((item) => item.remove());
    if (rows.length && (next.selected_ids || []).length === 1) {
      const box = Array.from(document.querySelectorAll("#selection .sel-box")).find((item) => item.dataset.id === next.selected_ids[0]);
      if (box) { const badge = document.createElement("button"); badge.type = "button"; badge.className = "canvas-value-source-badge"; badge.textContent = rows[0].source_label; badge.addEventListener("click", () => showValueSourceDetail(rows[0], badge)); box.appendChild(badge); }
    }
  }

  function renderScenarioStatus(status) {
    if (!status || !$("scenario-status")) return;
    const label = status.replaying ? ("重放 " + status.replay_index + " / " + status.replay_total)
      : status.state === "recording" ? ("录制中 · " + status.action_count + " 个动作")
      : status.state === "paused" ? ("已暂停 · " + status.action_count + " 个动作")
      : status.loaded ? ("已载入 · " + (status.action_count || 0) + " 个动作") : "未录制";
    $("scenario-status").textContent = label;
    $("btn-scenario-pause").disabled = status.state !== "recording" && !status.replaying;
    $("btn-scenario-pause").textContent = status.replaying ? (scenarioReplayPaused ? "继续重放" : "暂停重放") : (status.state === "paused" ? "继续录制" : "暂停");
    $("btn-scenario-stop").disabled = !["recording", "paused"].includes(status.state);
    $("btn-scenario-step").disabled = !status.replaying;
    $("btn-scenario-replay-stop").disabled = !status.replaying;
    const difference = $("scenario-difference");
    if (status.difference) {
      difference.hidden = false;
      difference.textContent = "首个差异：动作 " + (Number(status.difference.index) + 1) + "，字段 " + status.difference.field + "；预期 " + JSON.stringify(status.difference.expected) + "，实际 " + JSON.stringify(status.difference.actual);
    } else difference.hidden = true;
  }

  function queueDeferredProperty(input, allowBlurCommit) {
    if (!input || input.disabled || input.form?.hidden ||
        (!DEFERRED_PROPERTY_FIELDS.has(input.name) && !(allowBlurCommit && BLUR_COMMIT_FIELDS.has(input.name))) ||
        composingProperty) return;
    if (input.name === "pressed_bg_color") {
      const valid = input.checkValidity();
      input.classList.toggle("is-invalid", !valid);
      input.setAttribute("aria-invalid", String(!valid));
      if (!valid) return;
      if (input.value === (lastUiState?.selected_widget?.pressed_bg_color || "") &&
          !pendingPropertyPatch && !propertyInflight.length) return;
    }
    const form = input.form;
    const id = form && form.elements.id ? form.elements.id.value : "";
    propertyInteraction = "property-" + (++propertyInteractionCounter);
    const value = input.name === "id" ? String(input.value || "").trim() : input.value;
    if (!value && input.name === "id") return;
    pendingPropertyPatch = Object.assign(pendingPropertyPatch || {}, { [input.name]: value });
    pendingPropertyTarget = capturePropertyTarget((window.CanvasBridgeClient.options.selected_ids || [])[0] || id);
    if (input.name === "image_align" && id) queuePropertyPreview(id, { image_align: input.value });
    if (propertyCommitTimer) window.clearTimeout(propertyCommitTimer);
    propertyCommitTimer = window.setTimeout(() => { commitPendingProperty(); }, 150);
  }

  function syncDslEditor() {
    const bridge = window.CanvasBridgeClient;
    const drawer = $("bottom-drawer");
    const canSync = !dslUserEdited && bridge.snapshot && bridge.revision !== dslSyncedRevision;
    if (!canSync || !drawer || drawer.hidden || !drawer.querySelector('.side-panel[data-panel="dsl"].is-open')) return;
    $("dsl").value = JSON.stringify(bridge.snapshot, null, 2) + "\n";
    dslSyncedRevision = bridge.revision;
  }

  function fieldsChanged(previous, next, ...keys) {
    return !previous || keys.some((key) => previous[key] !== next[key]);
  }

  function applyState(next) {
    if (!next || next.type !== "ui_state") return;
    const previous = lastUiState;
    lastUiState = next;
    if (previous?.document_open_revision !== next.document_open_revision) recentProjectColors = [];
    try {
      if (typeof next.revision === "number") latestRevision = next.revision;
      if (next.command_result) {
        if (next.command_result.capability_catalog) {
          capabilityCatalog = next.command_result.capability_catalog;
        }
        resolveCommandResult(next.command_result);
        if (next.command_result.command === "generate" && next.command_result.open_issues) {
          openIssuesPanel();
        }
      }
      if (next.capability_catalog) capabilityCatalog = next.capability_catalog;
      window.DesignReview.sync(next, previous);
      updateFileTitle(next);
      if (!previous || next.legacy_assets !== previous.legacy_assets
          || next.desktop_file_io !== previous.desktop_file_io || next.asset_context_token !== previous.asset_context_token) {
        renderLegacyAssets(next);
      }
      if (Array.isArray(next.recovery_sessions) && next.recovery_sessions.length) {
        showRecoverySessions(next.recovery_sessions);
      }
      $("status").textContent = next.status || "";
      $("badge").textContent = next.badge || "";
      // The document bridge owns DSL. Do not serialise it per page or
      // mark text as synced to a revision we never showed in the editor.
      syncDslEditor();
      if (typeof next.log === "string" && fieldsChanged(previous, next, "log")) $("log").textContent = next.log;
      if (next.screen) {
        const width = next.screen.width || 320;
        const height = next.screen.height || 240;
        $("screen-w").value = width;
        $("screen-h").value = height;
        if ($("page-screen-w")) $("page-screen-w").value = width;
        if ($("page-screen-h")) $("page-screen-h").value = height;
        if (next.page_background) {
          $("page-background-value").textContent = next.page_background.toUpperCase();
          $("page-background").style.setProperty("--swatch", next.page_background);
        }
        $("status-target").textContent = [next.lvgl_release && "LVGL " + next.lvgl_release, `${width} × ${height}`].filter(Boolean).join(" · ");
      }
      const scopeBreadcrumb = $("scope-breadcrumb");
      if (scopeBreadcrumb) {
        const scope = next.edit_scope;
        $("artboard-name").textContent = scope ? (scope.name || scope.label) : next.current_page;
        $("artboard-sdk").textContent = next.lvgl_release ? "LVGL " + next.lvgl_release : "";
        scopeBreadcrumb.textContent = scope ? (scope.label || ("组件 / " + (scope.name || ""))) : ("页面 / " + (next.current_page || "main"));
        scopeBreadcrumb.disabled = !scope;
        scopeBreadcrumb.title = scope ? scopeBreadcrumb.textContent + " · 返回页面" : scopeBreadcrumb.textContent;
        scopeBreadcrumb.classList.toggle("is-component", !!scope);
      }
      if ("layout_assist" in next) $("layout-assist").checked = !!next.layout_assist;
      if ("grid_enabled" in next) $("grid-enabled").checked = !!next.grid_enabled;
      if (next.language) $("language").value = next.language === "English" ? "English" : "中文";
      if ("run_mode" in next) {
        $("btn-design").classList.toggle("on", !next.run_mode);
        $("btn-run").classList.toggle("on", !!next.run_mode);
        $("btn-design").setAttribute("aria-pressed", String(!next.run_mode));
        $("btn-run").setAttribute("aria-pressed", String(!!next.run_mode));
        document.body.classList.toggle("is-previewing", !!next.run_mode);
        $("display-library-open").hidden = !!next.run_mode;
        if ($("theme-presets-open")) $("theme-presets-open").hidden = !!next.run_mode || !!next.edit_scope;
        if (next.run_mode) closeAddWidget();
      }
      if ("simulator_running" in next) {
        $("btn-sim").classList.toggle("on", !!next.simulator_running);
        $("btn-sim").dataset.running = next.simulator_running ? "1" : "0";
        $("btn-sim").textContent = next.simulator_running ? "停止原生验证" : "原生验证";
      }
      updatePreviewOperation(next);
      if (!$("command-palette").hidden) updateCommandContext();
      editorCommands.refresh();
      renderLists(next, previous);
      if (fieldsChanged(previous, next, "selected_widget", "selected_ids", "mixed_fields", "property_sources",
          "editable_properties", "event_capability", "widgets", "pages", "parent_options", "current_page", "edit_scope",
          "lvgl_release", "generator", "desktop_file_io", "data_contract", "asset_context_token", "run_mode")) {
        renderProps(next.selected_widget, next);
      }
      if (fieldsChanged(previous, next, "scenario")) renderScenarioStatus(next.scenario);
      const codePanel = $("bottom-drawer") && $("bottom-drawer").querySelector('.side-panel[data-panel="code"].is-open');
      if (codePanel && !$("bottom-drawer").hidden && Number($("code").dataset.revision) !== latestRevision && typeof next.revision === "number") {
        if (codeRefreshTimer) window.clearTimeout(codeRefreshTimer);
        codeRefreshTimer = window.setTimeout(() => {
          codeRefreshTimer = 0;
          refreshCode();
        }, 300);
      }
      if ("kernel" in next) {
        if (next.kernel === "unavailable") {
          $("kernel-error").hidden = false;
          $("kernel-error-detail").textContent = next.kernel_error || "";
        } else {
          $("kernel-error").hidden = true;
        }
      }
      if (!valueSourcesRaf && fieldsChanged(previous, next, "selected_value_sources", "selected_ids", "current_page", "edit_scope")) {
        valueSourcesRaf = window.requestAnimationFrame(() => {
          valueSourcesRaf = 0;
          renderSelectedValueSources(lastUiState);
        });
      }
    } catch (err) {
      $("status").textContent = "界面刷新失败: " + (err && err.message ? err.message : err);
    }
  }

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
        if (lastUiState) renderDataCenter(lastUiState);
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
        renderDataCenter(lastUiState);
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
            run: () => { runtimeDataPointId = String(point.id || ""); renderDataCenter(lastUiState); },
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

  function renderLists(next, previous) {
    try {
      if (Array.isArray(next.pages) && fieldsChanged(previous, next, "pages")) {
        knownPages = next.pages.slice();
        const pages = $("page-list");
        const focusedPage = document.activeElement.closest("#page-list li")?.dataset.page;
        pages.innerHTML = "";
        const pageSelect = $("page-current-select");
        if (pageSelect) {
          pageSelect.innerHTML = "";
          next.pages.forEach((page) => {
            const option = document.createElement("option");
            option.value = page.name;
            option.textContent = page.name + (page.initial ? " · 初始" : "");
            pageSelect.appendChild(option);
          });
          pageSelect.value = next.current_page || (next.pages[0] && next.pages[0].name) || "";
        }
         next.pages.forEach((page) => {
           const li = document.createElement("li");
          const active = page.name === next.current_page;
          li.className = active ? "active" : "";
          li.dataset.page = page.name;
          const link = document.createElement("button");
          link.type = "button";
          link.className = "page-link";
          link.title = page.name;
          link.setAttribute("aria-current", active ? "page" : "false");
          const name = document.createElement("span");
          name.textContent = page.name;
          link.append(workbenchIcon("page"), name);
          if (page.initial) {
            const badge = document.createElement("small");
            badge.textContent = "初始";
            link.appendChild(badge);
          }
          li.appendChild(link);
          li.addEventListener("click", () => command("set_page", { page: page.name }));
          li.addEventListener("dblclick", (ev) => {
            ev.preventDefault();
            renamePage(page.name);
          });
          li.addEventListener("contextmenu", (ev) => {
            ev.preventDefault();
            ev.stopPropagation();
            showContextMenu(ev.clientX, ev.clientY, [
              { label: "重命名", run: () => renamePage(page.name) },
              { label: "设为初始页", run: () => command("set_initial_page", { page: page.name }) },
              { label: "删除", run: () => command("delete_page", { page: page.name }), disabled: (next.pages || []).length <= 1 },
            ]);
          });
          li.hidden = !!pageFilter && String(page.name || "").toLowerCase().indexOf(pageFilter) < 0;
          pages.appendChild(li);
        });
        if (focusedPage) {
          const row = pages.querySelector(`[data-page="${CSS.escape(focusedPage)}"]:not([hidden])`) || pages.querySelector("li.active:not([hidden])");
          row?.firstElementChild.focus({ preventScroll: true });
        }
      } else if (next.current_page && fieldsChanged(previous, next, "current_page")) {
        const pages = $("page-list");
        if (pages) {
          pages.querySelectorAll("li").forEach((li) => {
            const active = li.dataset.page === next.current_page;
            li.classList.toggle("active", active);
            li.firstElementChild.setAttribute("aria-current", active ? "page" : "false");
          });
        }
        const pageSelect = $("page-current-select");
        if (pageSelect) pageSelect.value = next.current_page;
      }
      const widgets = $("widget-tree");
      if (widgets && fieldsChanged(previous, next, "widgets", "selected_ids", "current_page", "edit_scope")) renderWidgetTree(next);
      if (Array.isArray(next.issues) && fieldsChanged(previous, next, "issues")) renderIssues(next.issues);
      if (fieldsChanged(previous, next, "data_contract", "runtime_data", "runtime_state", "runtime_commands", "lvgl_release", "run_mode")) renderDataCenter(next);
      if (next.capability_catalog) capabilityCatalog = next.capability_catalog;
      const bar = $("type-bar");
      if (!bar.dataset.ready) {
        const groups = next.widget_type_groups;
        const addButton = (host, typeId, label) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.dataset.type = typeId;
          btn.dataset.category = widgetCategory(typeId);
          btn.append(workbenchIcon(WIDGET_ICONS[typeId] || "widget"), label || typeId);
          btn.title = WIDGET_USES[typeId] || label || typeId;
          btn.setAttribute("aria-description", btn.title);
          btn.addEventListener("click", (ev) => {
            if (ev.shiftKey && typeId !== "video") void chooseWidgetType(typeId, true);
            else void editorCommands.execute("add-" + typeId);
          });
          host.appendChild(btn);
        };
        if (groups && groups.length) {
          const recent = document.createElement("div");
          recent.className = "type-group recent-widget-types";
          const recentTitle = document.createElement("h3");
          recentTitle.textContent = "最近使用";
          recent.appendChild(recentTitle);
          const recentChips = document.createElement("div");
          recentChips.className = "chips";
          const catalog = new Map();
          groups.forEach((group) => (group.types || []).forEach((item) => catalog.set(item.id, item.label)));
          recentWidgetTypes.forEach((typeId) => { if (catalog.has(typeId)) addButton(recentChips, typeId, catalog.get(typeId)); });
          if (recentChips.children.length) { recent.appendChild(recentChips); bar.appendChild(recent); }
          groups.forEach((group) => {
            const wrap = document.createElement("div");
            wrap.className = "type-group";
            const title = document.createElement("h3");
            title.textContent = group.title;
            wrap.appendChild(title);
            const chips = document.createElement("div");
            chips.className = "chips";
            (group.types || []).forEach((item) => addButton(chips, item.id, item.label));
            wrap.appendChild(chips);
            bar.appendChild(wrap);
          });
          bar.dataset.ready = "1";
        } else if (next.widget_types && next.widget_types.length) {
          next.widget_types.forEach((type) => addButton(bar, type, type));
          bar.dataset.ready = "1";
        }
      }
      const placing = next.place_tool && next.place_tool.type;
      if (bar.dataset.ready && fieldsChanged(previous, next, "place_tool")) {
        bar.querySelectorAll("button[data-type]").forEach((btn) => {
          btn.classList.toggle("on", !!(placing && btn.dataset.type === placing));
        });
      }
      renderCompositeTemplates(next);
      renderThemePresets(next);
      const addContext = $("add-widget-context");
      if (addContext) {
        const widget = next.selected_widget;
        const parent = CONTAINER_TYPES.has(widget?.type) ? widget.id : widget?.parent;
        addContext.textContent = parent ? "普通控件将添加到容器：" + parent
          : next.edit_scope ? "将添加到组件定义：" + next.edit_scope.name : "将添加到页面：" + next.current_page;
      }
      document.body.classList.toggle("is-placing", !!placing);
    } catch (err) {
      const status = $("status");
      if (status) status.textContent = "列表刷新失败: " + (err && err.message ? err.message : err);
    }
  }

  function setFieldEnabled(form, name, enabled) {
    const input = form.elements[name];
    if (!input) return;
    input.disabled = !enabled;
    const label = input.closest(".color-field, label");
    if (label) label.hidden = !enabled;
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
    const readOnly = !!(next && next.run_mode) || summaryCommandInflight;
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
    summary.dataset.category = multi ? "layout" : widgetCategory(widget);
    const icon = multi ? "pages" : WIDGET_ICONS[widget?.native_mp4 ? "video" : widget?.type] || "widget";
    $("component-summary-icon").setAttribute("href", "#icon-" + icon);
    if (type) type.textContent = multi ? "多选" : (widgetTypeLabel(widget) || "控件");
    if (context) {
      const scope = next && next.edit_scope;
      context.textContent = scope ? ("组件 / " + (scope.label || scope.name || "定义")) : ("页面 / " + ((next && next.current_page) || ""));
    }
    if (count) {
      count.hidden = !multi;
      count.textContent = multi ? (ids.length + " 个") : "";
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
      visible.querySelector("use").setAttribute("href", widget?.visible === false ? "#icon-eye-off" : "#icon-eye");
      visible.title = visibleMixed ? "多选控件的可见性不一致" : (widget && widget.visible === false ? "显示所选控件" : "隐藏所选控件");
      visible.setAttribute("aria-label", visible.title);
    }
    if (lock) {
      lock.hidden = multi && lockedMixed;
      lock.disabled = readOnly || multi && lockedMixed || !widget;
      lock.querySelector("use").setAttribute("href", widget?.locked ? "#icon-lock" : "#icon-unlock");
      lock.title = lockedMixed ? "多选控件的锁定状态不一致" : (widget && widget.locked ? "解锁所选控件" : "锁定所选控件");
      lock.setAttribute("aria-label", lock.title);
    }
    if (copy) copy.disabled = readOnly || !ids.length;
    if (remove) remove.disabled = readOnly || !ids.length;
  }

  function renderProps(widget, next) {
    const form = $("props");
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
    pagePane.querySelector("h2").textContent = next.edit_scope ? "组件定义" : "页面设置";
    $("page-settings-hint").textContent = next.edit_scope ? "点选组件内的控件即可编辑；修改会应用到所有实例。" : "点选画布或左侧树中的控件，即可编辑它的属性。";
    renderComponentSummary(widget, next, mixed, hasSelection);
    const selectionKey = JSON.stringify(next.selected_ids || []);
    if (colorPalette.open && colorPalette.dataset.selection !== selectionContextKey(next)) colorPalette.close();
    if (form.hidden) {
      form.dataset.selectionKey = selectionKey;
      delete form.dataset.contextKey;
      heading.textContent = "交互预览";
      return;
    }
    heading.textContent = multi ? "共同属性" : "控件属性";
    const type = widget?.type;
    const editable = new Set(next.editable_properties);
    const canBind = !bindingUnavailable();
    const eventsSupported = !!next.event_capability?.supported && !editorCommands.get("events").reason;
    const hasParentChoice = (next.parent_options?.length || 0) > 1;
    const hasKeyboardTarget = type === "keyboard" && next.widgets.some((item) => item.type === "textarea");
    const contextKey = JSON.stringify([next.asset_context_token, next.current_page, next.edit_scope?.name, type,
      next.lvgl_release, next.generator, next.editable_properties, widget?.layout_type, widget?.parent_layout_type,
      widget?.component_prop_defaults, widget?.external_control_apis, mixed.has("visible"), mixed.has("locked"),
      canBind, eventsSupported, hasParentChoice, hasKeyboardTarget]);
    const sameContext = form.dataset.contextKey === contextKey && form.dataset.selectionKey === selectionKey;
    if (!sameContext || (!pendingPropertyPatch && !propertyInflight.length)) renderExternalControl(widget, next);
    if (sameContext && (pendingPropertyPatch || propertyInflight.length || propertyFailure || composingProperty ||
        colorPalette.open ||
        (form.contains(document.activeElement) && !document.activeElement.matches(".color-swatch")) ||
        $("component-summary-name") === document.activeElement)) return;
    form.dataset.contextKey = contextKey;
    const hasVideo = !!widget?.native_mp4 && !multi;
    $("video-properties").hidden = !hasVideo;
    $("video-filename").value = hasVideo ? widget.native_mp4 : "";
    $("btn-replace-video").hidden = !hasVideo || !desktopFileIo;
    const fields = [
      "id", "x", "y", "width", "height", "text", "samples", "min_value", "max_value", "value",
      "bg_color", "pressed_bg_color", "text_color", "border_color", "border_width", "radius", "opa", "font_size",
      "font_family", "target", "asset", "image_align", "event_trigger", "event_action",
      "event_target", "event_property", "event_value", "event_callback", "checked", "visible", "locked",
    ];
    const textLabel = { tabview: "页签名称（每行一个）", table: "单元格（换行分行，| 或制表符分列）",
      dropdown: "选项（每行一个）", roller: "选项（每行一个）" }[type];
    $("widget-text-label").textContent = textLabel || "文字";
    form.elements.text.rows = textLabel ? 3 : 1;
    fields.forEach((name) => {
      const input = form.elements[name];
      if (!input) return;
      const label = input.closest(".color-field, label");
      if (mixed.has(name)) {
        input.value = "";
        input.placeholder = "混合值";
        if (label) label.classList.add("is-mixed");
      } else {
        if (input.placeholder === "混合值") input.placeholder = input.dataset.placeholder || "";
        if (label) label.classList.remove("is-mixed");
        if (["checked", "visible", "locked"].includes(name)) {
          const fallback = name === "visible" ? true : false;
          input.value = String(widget && widget[name] != null ? !!widget[name] : fallback);
        } else {
          input.value = widget && widget[name] != null ? widget[name] : "";
        }
      }
      if (label) {
        if (label.classList.contains("color-field")) syncColorSwatch(input);
        const binding = !multi && widget?.binding?.[name];
        const source = sources[name] || (name === "pressed_bg_color" && widget?.pressed_bg_color ? "按下态 style" : "默认");
        label.dataset.valueSource = source;
        if (binding) label.dataset.sourceMark = "bound";
        else if (source !== "默认" && !mixed.has(name)) label.dataset.sourceMark = "set";
        else delete label.dataset.sourceMark;
        label.title = (binding ? "数据绑定 · " : "") + "值来源：" + (mixed.has(name) ? "混合值" : source) + " · 预览：" + label.dataset.updateKind;
      }
    });
    updateOpacityPercent(form.elements.opa);
    form.querySelectorAll(".dimension").forEach((label) => {
      const input = label.control;
      const allowed = editable.has(input.name) && !mixed.has(input.name) && scrubValue(input) !== null;
      label.classList.toggle("can-scrub", allowed);
      label.querySelector(".scrub-prefix").title = allowed ? "左右拖动微调，Esc 取消" : "请直接输入尺寸或位置";
    });
    const parentSelect = form.elements.parent;
    if (parentSelect) {
      const options = (next && next.parent_options) || [{ id: "", label: "（页面）" }];
      parentSelect.innerHTML = "";
      options.forEach((item) => {
        const option = document.createElement("option");
        option.value = item.id || "";
        option.textContent = item.label || item.id || "（页面）";
        parentSelect.appendChild(option);
      });
      parentSelect.value = mixed.has("parent") ? "" : ((widget && widget.parent) || "");
      const parentLabel = parentSelect.closest("label");
      if (parentLabel) parentLabel.classList.toggle("is-mixed", mixed.has("parent"));
    }
    const pageSelect = form.elements.event_page;
    if (pageSelect) {
      const current = (widget && widget.event_page) || "";
      pageSelect.innerHTML = "";
      const blank = document.createElement("option");
      blank.value = "";
      blank.textContent = "选择页面";
      pageSelect.appendChild(blank);
      ((next && next.pages) || knownPages).forEach((page) => {
        const option = document.createElement("option");
        option.value = page.name;
        option.textContent = page.name + (page.initial ? " (初始)" : "");
        pageSelect.appendChild(option);
      });
      pageSelect.value = current;
    }
    const targetList = $("event-target-options");
    if (targetList && targetList.__widgets !== next.widgets) {
      targetList.__widgets = next.widgets;
      targetList.replaceChildren(...(next.widgets || []).filter((item) => item && item.id)
        .map((item) => new Option(String(item.id), String(item.id))));
    }
    if (form.elements.event_trigger) {
      const fallback = ["switch", "checkbox", "slider"].includes(type) ? "value_changed" : "clicked";
      if (!(widget && widget.event_trigger)) form.elements.event_trigger.value = fallback;
    }
    const eventCapability = (next && next.event_capability) || null;
    const supportedEvents = eventCapability && Array.isArray(eventCapability.events)
      ? eventCapability.events
      : Array.from((form.elements.event_trigger && form.elements.event_trigger.options) || []).map((option) => option.value);
    const triggerSelect = form.elements.event_trigger;
    if (triggerSelect && eventCapability) {
      const requested = (widget && widget.event_trigger) || triggerSelect.value;
      triggerSelect.replaceChildren(...supportedEvents.map((eventName) => new Option(EVENT_LABELS[eventName] || eventName, eventName)));
      triggerSelect.value = supportedEvents.includes(requested) ? requested : (supportedEvents[0] || "");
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
    setFieldEnabled(form, "pressed_bg_color", !editorCommands.get("pressed-style").reason);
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
    form.dataset.selectionKey = selectionKey;
  }

  function renderComponentProps(widget, next, sources) {
    const host = $("component-props");
    const grid = host.querySelector("[data-role='component-props']");
    const defaults = widget?.component_prop_defaults || {};
    host.hidden = widget?.type !== "component" || next.selected_ids.length !== 1 || !Object.keys(defaults).length;
    grid.replaceChildren();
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
      input.addEventListener("input", () => {
        pendingPropertyTarget = capturePropertyTarget(widget.id);
        pendingPropertyPatch = Object.assign(pendingPropertyPatch || {}, {
          props: Object.assign({}, (pendingPropertyPatch && pendingPropertyPatch.props) || {}, { [key]: input.value }),
        });
        if (propertyCommitTimer) window.clearTimeout(propertyCommitTimer);
        propertyCommitTimer = window.setTimeout(commitPendingProperty, 150);
      });
    });
  }

  let settingsRevision = null;
  let settingsResourceToken = null;
  function openDisplayLibrary() {
    const project = window.CanvasBridgeClient.snapshot;
    if (!project || lastUiState.run_mode) return;
    const target = project.display_target || project.screen;
    settingsRevision = window.CanvasBridgeClient.revision;
    settingsResourceToken = lastUiState?.asset_context_token;
    $("target-lvgl").replaceChildren(...sdkOptions());
    $("target-lvgl").value = lastUiState?.lvgl_release || "";
    $("target-fit").checked = !!project.display_target;
    $("target-dimensions").hidden = !$("target-fit").checked;
    $("target-width").value = target.width;
    $("target-height").value = target.height;
    const widget = lastUiState.selected_ids.length === 1 ? lastUiState.selected_widget : null;
    const base = widget?.type === "image" ? widget.asset : "";
    const versions = project.image_variants?.[base] || {};
    $("image-variants").hidden = !base;
    $("variant-description").textContent = [base + " (1×)", ...Object.entries(versions).map(([d, file]) => `${file} (${d}×)`)].join(" · ");
    $("variant-file").value = "";
    updateVariantActions();
    const definitions = project.components || [];
    $("shared-definitions").replaceChildren(...definitions.map(c => new Option(c.name, c.name)));
    $("library-definitions").hidden = !definitions.length;
    $("shared-insert").hidden = !!lastUiState.edit_scope;
    $("shared-extract").hidden = !widget || widget.type === "component";
    $("display-library-feedback").textContent = "";
    $("display-library").showModal();
  }

  async function saveLibrarySetting(name, payload) {
    try {
      const result = await commandAsync(name, { ...payload, revision: settingsRevision, asset_context_token: settingsResourceToken });
      if (!result?.ok) throw new Error(result?.error || "设置未保存");
      $("display-library").close();
    } catch (err) {
      $("display-library-feedback").textContent = err.message;
    }
  }
  async function showDisplayLibrary(field) {
    const flushed = await flushPendingEdits();
    if (!flushed.ok) return flushed;
    openDisplayLibrary();
    if (field) $(field).focus();
  }
  $("display-library-open")?.addEventListener("click", () => showDisplayLibrary());
  $("display-library-close")?.addEventListener("click", () => $("display-library").close());

  let themeApplyScope = "page";
  let cachedThemePresets = [];
  let cachedCompositeTemplates = [];

  function setThemeApplyScope(scope) {
    themeApplyScope = scope === "project" ? "project" : "page";
    document.querySelectorAll("[data-theme-scope]").forEach((btn) => {
      const active = btn.dataset.themeScope === themeApplyScope;
      btn.classList.toggle("on", active);
      btn.setAttribute("aria-pressed", String(active));
    });
  }

  async function applyLvglTheme(themeId, scope) {
    const targetScope = scope || themeApplyScope;
    const prepared = await preparePreviewEdits();
    if (!prepared.ok) return prepared;
    return commandAsync("apply_theme", { theme_id: themeId, scope: targetScope });
  }

  async function insertCompositeTemplate(templateId) {
    const prepared = await preparePreviewEdits();
    if (!prepared.ok) return prepared;
    closeAddWidget(false);
    return commandAsync("insert_template", { template_id: templateId });
  }

  function renderThemePresets(next) {
    if (Array.isArray(next.theme_presets) && next.theme_presets.length) {
      cachedThemePresets = next.theme_presets;
    }
    const activeId = String(next.active_theme || "");
    const hosts = [$("page-theme-list"), $("theme-presets-dialog-list")].filter(Boolean);
    hosts.forEach((host) => {
      if (!host.dataset.ready && cachedThemePresets.length) {
        host.textContent = "";
        cachedThemePresets.forEach((preset) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "theme-card";
          btn.dataset.themeId = preset.id;
          const swatches = document.createElement("span");
          swatches.className = "theme-swatches";
          swatches.setAttribute("aria-hidden", "true");
          (preset.swatches || []).forEach((hex) => {
            const dot = document.createElement("i");
            dot.style.background = hex;
            swatches.appendChild(dot);
          });
          const body = document.createElement("span");
          body.className = "theme-card-body";
          const title = document.createElement("strong");
          title.textContent = preset.name;
          const desc = document.createElement("small");
          desc.textContent = preset.summary;
          body.append(title, desc);
          btn.append(swatches, body);
          btn.addEventListener("click", () => { void applyLvglTheme(preset.id); });
          host.appendChild(btn);
        });
        host.dataset.ready = "1";
      }
      host.querySelectorAll("button.theme-card").forEach((btn) => {
        const isActive = !!activeId && btn.dataset.themeId === activeId;
        btn.classList.toggle("is-active", isActive);
        btn.setAttribute("aria-pressed", String(isActive));
      });
    });
  }

  function renderCompositeTemplates(next) {
    if (Array.isArray(next.composite_templates) && next.composite_templates.length) {
      cachedCompositeTemplates = next.composite_templates;
    }
    const host = $("template-bar");
    if (!host || host.dataset.ready || !cachedCompositeTemplates.length) return;
    host.textContent = "";
    const group = document.createElement("div");
    group.className = "type-group template-group";
    const heading = document.createElement("h3");
    heading.textContent = "组合模板";
    group.appendChild(heading);
    const chips = document.createElement("div");
    chips.className = "template-chips";
    cachedCompositeTemplates.forEach((item) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.dataset.template = item.id;
      btn.dataset.category = item.category || "layout";
      btn.title = item.summary || item.name;
      btn.append(workbenchIcon(WIDGET_ICONS[item.icon] || "container"));
      const textWrap = document.createElement("span");
      textWrap.className = "template-chip-text";
      const label = document.createElement("strong");
      label.textContent = item.name;
      const summary = document.createElement("small");
      summary.textContent = item.summary;
      textWrap.append(label, summary);
      btn.appendChild(textWrap);
      btn.addEventListener("click", () => { void insertCompositeTemplate(item.id); });
      chips.appendChild(btn);
    });
    group.appendChild(chips);
    host.appendChild(group);
    host.dataset.ready = "1";
  }

  function openThemePresetsDialog() {
    const dialog = $("theme-presets-dialog");
    if (!dialog) return;
    renderThemePresets(lastUiState || {});
    if (!dialog.open) dialog.showModal();
  }

  document.querySelectorAll("[data-theme-scope]").forEach((btn) => {
    btn.addEventListener("click", () => setThemeApplyScope(btn.dataset.themeScope));
  });
  $("theme-presets-open")?.addEventListener("click", () => openThemePresetsDialog());
  $("theme-presets-close")?.addEventListener("click", () => $("theme-presets-dialog")?.close());
  $("theme-presets-done")?.addEventListener("click", () => $("theme-presets-dialog")?.close());
  $("target-fit").addEventListener("change", () => { $("target-dimensions").hidden = !$("target-fit").checked; });
  function updateVariantActions() {
    const base = lastUiState.selected_widget?.asset;
    const versions = window.CanvasBridgeClient.snapshot.image_variants?.[base];
    $("variant-remove").hidden = !versions?.[$("variant-density").value];
    $("variant-save").hidden = !$("variant-file").files.length;
  }
  $("variant-density").addEventListener("change", updateVariantActions);
  $("variant-file").addEventListener("change", updateVariantActions);
  $("target-save")?.addEventListener("click", () => saveLibrarySetting("set_display_target", {
    lvgl_release: $("target-lvgl").value,
    target: $("target-fit").checked ? { width: Number($("target-width").value), height: Number($("target-height").value) } : null,
  }));
  async function updateImageVariant(remove) {
    const file = $("variant-file").files[0];
    if (!remove && !file) { $("display-library-feedback").textContent = "请选择图片文件"; return; }
    try {
      await saveLibrarySetting("import_image", {
        density: $("variant-density").value, base_asset: lastUiState?.selected_widget?.asset,
        remove, filename: file?.name, data: remove ? null : await fileToBase64(file),
      });
    } catch (err) { $("display-library-feedback").textContent = err.message; }
  }
  $("variant-save")?.addEventListener("click", () => updateImageVariant(false));
  $("variant-remove")?.addEventListener("click", () => updateImageVariant(true));
  $("shared-insert")?.addEventListener("click", () => saveLibrarySetting("insert_component", { component: $("shared-definitions").value }));
  $("shared-extract")?.addEventListener("click", () => saveLibrarySetting("save_component_definition", {
    from_selection: true, definition: { name: $("shared-name").value.trim() },
  }));
  $("shared-export")?.addEventListener("click", () => {
    const definition = window.CanvasBridgeClient.snapshot.components?.find(c => c.name === $("shared-definitions").value);
    if (!definition) return;
    const box = $("shared-json");
    box.closest("details").open = true;
    box.value = JSON.stringify(definition, null, 2);
    box.select();
  });
  $("shared-import")?.addEventListener("click", () => {
    try {
      const definition = JSON.parse($("shared-json").value);
      if ($("shared-name").value.trim()) definition.name = $("shared-name").value.trim();
      saveLibrarySetting("save_component_definition", { definition });
    } catch (err) { $("display-library-feedback").textContent = err.message; }
  });

  async function pickVideo(replaceId) {
    closeAddWidget();
    const prepared = await preparePreviewEdits();
    if (!prepared.ok) { reportEditFailure(prepared); return; }
    const payload = { page: lastUiState.current_page, revision: lastUiState.revision,
      asset_context_token: lastUiState.asset_context_token, replace_id: replaceId };
    const result = await commandAsync("import_video", payload);
    if (result.cancelled) return;
    if (!result.ok) { showPreviewFeedback("error", result.error || "未能添加视频"); return; }
    showProperties();
    showPreviewFeedback("success", "视频已就绪 · 点「原生验证」播放");
  }

  function pickImage(replace) {
    const input = $("file-image");
    if (!input) return;
    input.dataset.replace = replace ? "1" : "0";
    input.click();
  }

  function fileToBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const result = String(reader.result || "");
        const comma = result.indexOf(",");
        resolve(comma >= 0 ? result.slice(comma + 1) : result);
      };
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(file);
    });
  }

  function bindLayerTabs(root) {
    if (!root) return;
    const nav = root.querySelector(":scope > .side-tabs") || root.querySelector(".bottom-drawer-head > .side-tabs");
    if (!nav) return;
    nav.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-panel]");
      if (!btn || !nav.contains(btn)) return;
      const name = btn.getAttribute("data-panel");
      nav.querySelectorAll("[data-panel]").forEach((item) => item.classList.toggle("on", item === btn));
      root.querySelectorAll(":scope > .side-panel").forEach((panel) => {
        panel.classList.toggle("is-open", panel.getAttribute("data-panel") === name);
      });
      if (name === "data" && lastUiState) renderDataCenter(lastUiState);
      if (name === "dsl") syncDslEditor();
    });
  }

  function currentPageName() {
    const active = document.querySelector("#page-list li.active");
    return (active && active.dataset.page) || "";
  }

  let modalResolver = null;

  function closeModal(result) {
    const modal = $("app-modal");
    if (!modal) return;
    modal.hidden = true;
    const resolve = modalResolver;
    modalResolver = null;
    if (resolve) resolve(result);
  }

  function askText(title, hint, initial) {
    return new Promise((resolve) => {
      hideContextMenu();
      const modal = $("app-modal");
      const input = $("app-modal-input");
      if (!modal || !input) {
        resolve(null);
        return;
      }
      modalResolver = resolve;
      $("app-modal-title").textContent = title || "输入";
      $("app-modal-hint").textContent = hint || "";
      input.value = initial || "";
      modal.hidden = false;
      input.focus();
      input.select();
    });
  }

  function renamePage(name) {
    const oldName = name || currentPageName();
    if (!oldName) return;
    askText("重命名页面", "字母或下划线开头，例如 home 或 page_2", oldName).then((next) => {
      if (next == null) return;
      command("rename_page", { page: oldName, name: next });
    });
  }

  function renameWidget(widgetId) {
    if (!widgetId) return;
    askText("重命名控件", "字母或下划线开头，例如 title 或 ok_btn", widgetId).then((next) => {
      if (next == null) return;
      command("rename_widget", { id: widgetId, name: next });
    });
  }

  async function runSummaryCommand(name, payload, successText) {
    if (summaryCommandInflight) return { ok: false, skipped: true };
    const flushed = await flushPendingEdits();
    if (!flushed.ok) return flushed;
    if (summaryCommandInflight) return { ok: false, skipped: true };
    summaryCommandInflight = true;
    if (lastUiState) {
      renderComponentSummary(
        lastUiState.selected_widget,
        lastUiState,
        new Set(lastUiState.mixed_fields || []),
        !!(lastUiState.selected_widget || (lastUiState.selected_ids || []).length)
      );
    }
    try {
      const result = await commandAsync(name, payload || {});
      if (!result || result.ok === false || result.error) {
        const message = (result && (result.error || result.message)) || "操作失败";
        if ($("status")) $("status").textContent = message;
        return result || { ok: false, error: message };
      }
      if (successText && $("status")) $("status").textContent = successText;
      return result;
    } finally {
      summaryCommandInflight = false;
      if (lastUiState) {
        renderComponentSummary(
          lastUiState.selected_widget,
          lastUiState,
          new Set(lastUiState.mixed_fields || []),
          !!(lastUiState.selected_widget || (lastUiState.selected_ids || []).length)
        );
      }
    }
  }

  function selectedSummaryWidget() {
    const state = lastUiState || {};
    const ids = state.selected_ids || [];
    return { state: state, ids: ids, widget: state.selected_widget || null };
  }

  async function toggleSummaryProperty(name) {
    const selected = selectedSummaryWidget();
    if (!selected.widget || !selected.ids.length) return;
    const current = name === "visible" ? selected.widget[name] !== false : !!selected.widget[name];
    propertyInteraction = "summary-" + (++propertyInteractionCounter);
    const payload = Object.assign({
      patch: { [name]: !current },
      interaction_id: propertyInteraction,
      property_sequence: ++propertySequence,
    }, capturePropertyTarget(selected.widget.id));
    const label = name === "visible"
      ? (!current ? "已显示所选控件" : "已隐藏所选控件")
      : (!current ? "已锁定所选控件" : "已解锁所选控件");
    await runSummaryCommand("apply_properties", payload, label);
  }

  function bindComponentSummary() {
    for (const [mode, label, icon, angle] of [
      ["left", "左对齐", "align-start", 0], ["hcenter", "水平居中", "align-center", 0], ["right", "右对齐", "align-start", 180],
      ["top", "顶对齐", "align-start", 90], ["vcenter", "垂直居中", "align-center", 90], ["bottom", "底对齐", "align-start", 270],
      ["hspace", "水平等距分布", "distribute", 0], ["vspace", "垂直等距分布", "distribute", 90],
    ]) {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.arrange = mode;
      button.setAttribute("aria-label", label);
      const glyph = workbenchIcon(icon);
      glyph.style.transform = `rotate(${angle}deg)`;
      button.append(glyph);
      button.addEventListener("click", () => {
        const state = lastUiState;
        void runSummaryCommand("arrange_selection", {
          mode, target_ids: state.selected_ids.slice(), target_page: state.current_page,
          target_scope: state.edit_scope?.name || "", asset_context_token: state.asset_context_token,
        }, "已" + label);
      });
      $("selection-arrange").append(button);
    }
    const name = $("component-summary-name");
    const visible = $("component-summary-visible");
    const lock = $("component-summary-lock");
    const copy = $("component-summary-copy");
    const remove = $("component-summary-delete");
    if (name) {
      const commitRename = async () => {
        if (summaryNameComposing || name.disabled) return;
        const oldId = name.dataset.widgetId || "";
        const nextId = String(name.value || "").trim();
        if (!oldId || !nextId || nextId === oldId) {
          name.value = oldId;
          return;
        }
        const result = await runSummaryCommand("rename_widget", { id: oldId, name: nextId }, "控件已重命名为 " + nextId);
        if (result && result.ok !== false && !result.error) name.dataset.widgetId = nextId;
        else if (!result || !result.skipped) name.value = oldId;
      };
      name.addEventListener("compositionstart", () => { summaryNameComposing = true; });
      name.addEventListener("compositionend", () => { summaryNameComposing = false; });
      name.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" && !ev.isComposing) {
          ev.preventDefault();
          void commitRename().then(() => name.blur());
        } else if (ev.key === "Escape") {
          ev.preventDefault();
          name.value = name.dataset.widgetId || "";
          name.blur();
        }
      });
      name.addEventListener("focusout", () => { void commitRename(); });
    }
    if (visible) visible.addEventListener("click", () => { void toggleSummaryProperty("visible"); });
    if (lock) lock.addEventListener("click", () => { void toggleSummaryProperty("locked"); });
    if (copy) copy.addEventListener("click", () => { void runSummaryCommand("copy", {}, "已复制所选控件；可用 Ctrl+V 粘贴"); });
    if (remove) remove.addEventListener("click", async () => {
      const selected = selectedSummaryWidget();
      if (!selected.ids.length) return;
      const count = selected.ids.length;
      const choice = await askConfirm(
        "删除控件",
        count > 1 ? ("将删除所选的 " + count + " 个控件，操作可撤销。") : "将删除当前控件，操作可撤销。",
        [{ label: "取消", value: "cancel" }, { label: "删除", value: "delete", primary: true }]
      );
      if (choice === "delete") await runSummaryCommand("delete", {}, "已删除所选控件");
    });
  }

  function hideContextMenu() {
    const menu = $("ctx-menu");
    if (!menu) return;
    menu.hidden = true;
    menu.innerHTML = "";
  }

  function openContextInspector() {
    const button = $("btn-properties");
    if (button) button.click();
    const pane = $("props-pane");
    if (pane && typeof pane.scrollTo === "function") pane.scrollTo({ top: 0, behavior: "smooth" });
  }

  function contextTargetIds(widgetId, selectedIds) {
    const current = Array.isArray(selectedIds) ? selectedIds.filter(Boolean) : [];
    return current.includes(widgetId) ? current : [widgetId];
  }

  async function prepareContextSelection(widgetId, selectedIds) {
    const flushed = await flushPendingEdits();
    if (!flushed.ok) return null;
    const ids = contextTargetIds(widgetId, selectedIds);
    const result = await commandAsync("select", { ids: ids });
    if (result && (result.ok === false || result.error)) return null;
    return ids;
  }

  async function runWidgetContextCommand(widget, selectedIds, name, payload, successText) {
    const ids = await prepareContextSelection(widget.id, selectedIds);
    if (!ids) return null;
    const result = await commandAsync(name, payload || {});
    if (result && (result.ok === false || result.error)) {
      if ($("status")) $("status").textContent = result.error || result.message || "操作失败";
      return result;
    }
    if (successText && $("status")) $("status").textContent = successText;
    return result;
  }

  async function patchWidgetFromContext(widget, selectedIds, patch, successText) {
    const ids = await prepareContextSelection(widget.id, selectedIds);
    if (!ids) return null;
    propertyInteraction = "context-" + (++propertyInteractionCounter);
    const payload = Object.assign(capturePropertyTarget(widget.id), {
      target_ids: ids,
      target_widget_id: widget.id,
      patch: patch,
      interaction_id: propertyInteraction,
      property_sequence: ++propertySequence,
    });
    const result = await commandAsync("apply_properties", payload);
    if (result && (result.ok === false || result.error)) {
      if ($("status")) $("status").textContent = result.error || result.message || "操作失败";
      return result;
    }
    if (successText && $("status")) $("status").textContent = successText;
    return result;
  }

  function showWidgetContextMenu(x, y, widget, selectedIds) {
    if (!widget || lastUiState?.run_mode) return;
    const ids = contextTargetIds(widget.id, selectedIds);
    // Give immediate visual feedback, while each action still awaits selection
    // and pending Inspector input before modifying the document.
    command("select", { ids: ids });
    const multi = ids.length > 1;
    const isVisible = widget.visible !== false;
    const isLocked = !!widget.locked;
    const items = [];
    if (!multi && widget.type === "component") {
      items.push({ label: "进入组件定义", run: () => command("enter_component", { id: widget.id }) });
    }
    items.push({ label: "在属性面板编辑", run: openContextInspector });
    items.push({ separator: true });
    items.push({ label: "重命名", disabled: multi, run: async () => {
      const prepared = await prepareContextSelection(widget.id, ids);
      if (prepared) renameWidget(widget.id);
    } });
    items.push({ label: "复制", run: () => runWidgetContextCommand(widget, ids, "copy", {}, "已复制所选控件；右键可粘贴") });
    items.push({ label: "粘贴为新控件", disabled: !lastUiState.can_paste, run: () => runWidgetContextCommand(widget, ids, "paste") });
    items.push({ separator: true });
    items.push({
      label: isVisible ? (multi ? "隐藏所选控件" : "隐藏控件") : (multi ? "显示所选控件" : "显示控件"),
      run: () => patchWidgetFromContext(widget, ids, { visible: !isVisible }, !isVisible ? "已显示所选控件" : "已隐藏所选控件"),
    });
    items.push({
      label: isLocked ? (multi ? "解锁所选控件" : "解锁控件") : (multi ? "锁定所选控件" : "锁定控件"),
      run: () => patchWidgetFromContext(widget, ids, { locked: !isLocked }, !isLocked ? "已解锁所选控件" : "已锁定所选控件"),
    });
    if (multi) {
      const byId = new Map(lastUiState.widgets.map((row) => [row.id, row]));
      const selected = new Set(ids);
      const rows = ids.map((id) => byId.get(id)).filter(Boolean);
      const rootParents = new Set();
      for (const row of rows) {
        let parent = row.parent;
        while (parent && !selected.has(parent)) parent = byId.get(parent)?.parent;
        if (!parent) rootParents.add(row.parent);
      }
      const canGroup = rootParents.size === 1;
      const canAlign = rows.every((row) => !["flex", "grid"].includes(byId.get(row.parent)?.layout_type));
      if (canAlign || canGroup) items.push({ separator: true });
      if (canGroup) items.push({ label: "组合为容器", run: () => runWidgetContextCommand(widget, ids, "group", {}, "已组合所选控件") });
      if (canAlign) {
        for (const [label, mode] of [["左对齐", "left"], ["水平居中", "hcenter"], ["顶对齐", "top"], ["垂直居中", "vcenter"]]) {
          items.push({ label, run: () => runWidgetContextCommand(widget, ids, "align", { mode }, "已" + label + "所选控件") });
        }
      }
    } else if (widget.type === "container" && lastUiState.widgets.some((item) => item.parent === widget.id)) {
      items.push({ separator: true });
      items.push({ label: "解散容器", run: () => runWidgetContextCommand(widget, ids, "ungroup", {}, "已解散容器") });
    }
    items.push({ separator: true });
    items.push({ label: multi ? "删除所选控件…" : "删除控件…", danger: true, run: async () => {
      const prepared = await prepareContextSelection(widget.id, ids);
      if (!prepared) return;
      const choice = await askConfirm(
        "删除控件",
        prepared.length > 1 ? ("将删除所选的 " + prepared.length + " 个控件，操作可撤销。") : "将删除当前控件，操作可撤销。",
        [{ label: "取消", value: "cancel" }, { label: "删除", value: "delete", primary: true }]
      );
      if (choice === "delete") await commandAsync("delete", {});
    } });
    showContextMenu(x, y, items);
  }

  function showContextMenu(x, y, items) {
    const menu = $("ctx-menu");
    if (!menu) return;
    menu.innerHTML = "";
    items.forEach((item) => {
      if (item.separator) {
        const divider = document.createElement("hr");
        divider.className = "ctx-menu-separator";
        menu.appendChild(divider);
        return;
      }
      if (item.disabled) return;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = item.label;
      btn.classList.toggle("danger", !!item.danger);
      btn.addEventListener("click", () => {
        hideContextMenu();
        if (item.run) item.run();
      });
      menu.appendChild(btn);
    });
    menu.hidden = false;
    const pad = 8;
    const left = Math.min(x, window.innerWidth - menu.offsetWidth - pad);
    const top = Math.min(y, window.innerHeight - menu.offsetHeight - pad);
    menu.style.left = Math.max(pad, left) + "px";
    menu.style.top = Math.max(pad, top) + "px";
  }

  let desiredPreviewMode = null;
  let previewModeAction = null;
  let nativePreviewActionPending = false;
  let nativeValidationPending = false;
  let simulatorStage = "idle";
  let commandPaletteController = null;

  function reportEditFailure(result) {
    if ($("status")) $("status").textContent = result.error || "属性提交失败";
    if (result.dsl_error) {
      void openBottomDrawer("dsl");
      $("dsl").focus();
      return;
    }
    const invalid = $("props").querySelector('[aria-invalid="true"]');
    if (invalid) {
      showProperties();
      for (let parent = invalid.parentElement; parent; parent = parent.parentElement) {
        if (parent.tagName === "DETAILS") parent.open = true;
      }
      invalid.focus();
      invalid.scrollIntoView({ block: "nearest" });
    }
  }

  function showPreviewFeedback(state, message) {
    const label = $("preview-operation-status");
    if (label) {
      label.hidden = false;
      label.dataset.state = state;
      label.textContent = message;
      label.title = message;
    }
  }

  function updatePreviewOperation(next) {
    if (!("simulator_stage" in next)) return;
    simulatorStage = next.simulator_stage || "idle";
    const active = !["idle", "failed"].includes(simulatorStage);
    $("btn-sim").textContent = simulatorStage === "running" ? "停止原生验证" : active ? "取消原生验证" : "原生验证";
    if (!nativeValidationPending) return;
    if (simulatorStage === "failed") {
      nativeValidationPending = false;
      showPreviewFeedback("error", "原生验证失败，请查看日志");
    } else if (simulatorStage === "running") {
      nativeValidationPending = false;
      showPreviewFeedback("success", "原生验证窗口已启动");
    } else if (active) {
      showPreviewFeedback("pending", simulatorStage === "building" ? "正在编译原生验证…" : "正在准备原生验证…");
    }
  }

  async function preparePreviewEdits() {
    const flushed = await flushPendingEdits();
    if (!flushed.ok) return flushed;
    if (!flushed.payload.dsl_user_edited) return flushed;
    const text = flushed.payload.dsl_text;
    if (!String(text || "").trim()) return { ok: false, dsl_error: true, error: "DSL 不能为空" };
    const result = await commandAsync("flush_edits", flushed.payload);
    if (result.ok) {
      if ($("dsl").value !== text) return { ok: false, dsl_error: true, error: "DSL 已继续修改，请重新预览" };
      dslUserEdited = false;
      syncDslEditor();
    }
    return result;
  }

  function performPreviewAction(kind) {
    if (kind === "native") return performNativePreviewAction();
    if (nativePreviewActionPending) return { ok: false, blocked: true };
    desiredPreviewMode = kind;
    if (!previewModeAction) {
      previewModeAction = applyPreviewMode().finally(() => {
        previewModeAction = null;
        editorCommands.refresh();
      });
      editorCommands.refresh();
    }
    return previewModeAction;
  }

  async function applyPreviewMode() {
    showPreviewFeedback("pending", "正在应用编辑…");
    try {
      let result;
      while (true) {
        const prepared = await preparePreviewEdits();
        if (!prepared.ok) {
          reportEditFailure(prepared);
          showPreviewFeedback("error", prepared.error || "请先修正输入");
          return prepared;
        }
        const kind = desiredPreviewMode;
        result = await commandAsync("set_run_mode", { run: kind === "run" });
        // Do not display completion for a mode the user has already left.
        if (kind !== desiredPreviewMode) continue;
        if (!result.ok) {
          reportEditFailure(result);
          showPreviewFeedback("error", result.error || "操作失败，请重试");
        } else {
          showPreviewFeedback("success", kind === "run" ? "交互预览已开启，可操作画布控件" : "已返回编辑，可选择和调整控件");
        }
        return result;
      }
    } catch (error) {
      const result = { ok: false, error: String(error && error.message || error) };
      showPreviewFeedback("error", result.error);
      return result;
    }
  }

  async function performNativePreviewAction() {
    if (previewModeAction || nativePreviewActionPending) return { ok: false, blocked: true };
    nativePreviewActionPending = true;
    editorCommands.refresh();
    const stopping = !["idle", "failed"].includes(simulatorStage);
    showPreviewFeedback("pending", stopping ? "正在停止原生验证…" : "正在应用编辑…");
    try {
      // Stopping a build must remain possible even with an invalid edit.
      const prepared = stopping ? { ok: true } : await preparePreviewEdits();
      if (!prepared.ok) {
        reportEditFailure(prepared);
        showPreviewFeedback("error", prepared.error || "请先修正输入");
        return prepared;
      }
      if (!stopping) nativeValidationPending = true;
      const result = await commandAsync(stopping ? "stop_simulator" : "start_simulator", {});
      if (!result.ok) {
        nativeValidationPending = false;
        reportEditFailure(result);
        showPreviewFeedback("error", result.error || "操作失败，请重试");
      } else if (stopping) {
        nativeValidationPending = false;
        showPreviewFeedback("success", "原生验证已停止");
      }
      return result;
    } catch (error) {
      nativeValidationPending = false;
      const result = { ok: false, error: String(error && error.message || error) };
      showPreviewFeedback("error", result.error);
      return result;
    } finally {
      nativePreviewActionPending = false;
      editorCommands.refresh();
    }
  }

  function positionWidgetPicker() {
    const picker = $("add-widget-popover");
    if (picker.hidden) return;
    const anchor = $("btn-add-widget").getBoundingClientRect();
    const left = Math.min(anchor.left, window.innerWidth - picker.offsetWidth - 8);
    picker.style.left = Math.max(8, left) + "px";
    picker.style.setProperty("--popover-top", anchor.bottom + 6 + "px");
  }

  function closeAddWidget(restoreFocus = false) {
    const picker = $("add-widget-popover");
    if (picker.hidden) return;
    picker.hidden = true;
    const trigger = $("btn-add-widget");
    trigger.setAttribute("aria-expanded", "false");
    if (restoreFocus) trigger.focus();
  }

  function openAddWidget() {
    $("btn-add-widget").setAttribute("aria-expanded", "true");
    $("add-widget-popover").hidden = false;
    positionWidgetPicker();
    const input = $("widget-type-search");
    input.value = "";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.focus();
  }

  function editUnavailable() {
    if (!lastUiState) return "正在载入工程。";
    return lastUiState.run_mode ? "请先点「编辑」退出交互预览。" : "";
  }

  function widgetUnavailable(type) {
    const reason = editUnavailable();
    if (reason) return reason;
    if (type === "scale" && lastUiState.lvgl_release === "8.4.0") return "LVGL 8.4.0 没有 Scale，请搜索「添加仪表」。";
    if (type === "component" && lastUiState.edit_scope) return "请退出组件定义，再向页面插入实例。";
    if (type === "component" && !window.CanvasBridgeClient.snapshot?.components?.length) {
      return "工程还没有公共组件，请先通过「复用公共组件」创建或导入定义。";
    }
    if (type === "video") {
      if (!desktopFileIo || lastUiState.edit_scope) return "请在桌面编辑器的页面编辑模式下添加视频。";
      if (lastUiState.widgets?.some((widget) => widget.native_mp4)) return "每页限一个视频；选中已有视频，在属性中点「更换视频」。";
    }
    return "";
  }

  async function chooseWidgetType(type, place = false) {
    const flushed = await flushPendingEdits();
    if (!flushed.ok) return flushed;
    const reason = widgetUnavailable(type);
    if (reason) return { ok: false, error: reason };
    recentWidgetTypes = [type, ...recentWidgetTypes.filter((item) => item !== type)].slice(0, 8);
    try { window.localStorage.setItem("agent_gui_recent_widgets", JSON.stringify(recentWidgetTypes)); } catch (_err) { /* optional history */ }
    if (type === "video") return pickVideo();
    if (type === "image" && !place) return pickImage(false);
    return commandAsync(place ? "arm_place" : "add_widget", { widget_type: type });
  }

  function singleWidgetUnavailable(matches, hint) {
    const reason = editUnavailable();
    if (reason) return reason;
    const widget = lastUiState.selected_widget;
    return lastUiState.selected_ids?.length === 1 && widget && matches(widget) ? "" : hint;
  }

  function dataSdkReason(state) {
    return state?.lvgl_release === "8.4.0" ? "设备数据契约需要 LVGL 9.5.0（生成 API v3/v4）。可在「屏幕适配与设备 SDK」查看目标。" : "";
  }

  function bindingUnavailable() {
    const reason = editUnavailable() || dataSdkReason(lastUiState);
    if (reason) return reason;
    if (lastUiState.edit_scope) return "组件定义通过公开端口取值。请退出定义，选中页面上的实例接线。";
    if (!lastUiState.selected_ids?.length) return "先选中要显示数据的控件，例如进度条或圆弧。";
    return selectedBindingProperties(lastUiState).size ? "" : "所选控件没有可连接的共同属性或公开端口。";
  }

  async function validateProject() {
    const prepared = await preparePreviewEdits();
    if (!prepared.ok) { reportEditFailure(prepared); return prepared; }
    const result = await commandAsync("validate", {});
    if (!result.ok) reportEditFailure(result);
    return result;
  }

  function createEditorCommands() {
    const canSwitchMode = () => !nativePreviewActionPending;
    const desktopOnly = () => desktopFileIo ? "" : "此操作需要桌面编辑器。";
    const definitions = [
      { id: "add-widget", label: "添加控件", shortcuts: ["Ctrl+Shift+A"],
        description: "按用途挑选文本、输入控件或仪表。先选容器，再添加的普通控件会放入其中。", unavailable: editUnavailable, run: openAddWidget },
      { id: "layout", label: "自动排列子控件 · Flex / Grid", keywords: "自动布局 弹性布局 自动换行 横排 竖排 网格布局 对齐 间距",
        description: "在容器的「位置与尺寸」中，用 Flex 按行列排布，或用 Grid 指定网格位置。",
        unavailable: () => singleWidgetUnavailable((w) => CONTAINER_TYPES.has(w.type), "请单选要排列子项的父容器；也可以搜索「添加容器」。"),
        run: () => showProperties("layout_type") },
      { id: "color-palette", label: "背景色 · 打开色盘", keywords: "本工程用色 复用颜色 最近颜色 调色板 配色 选颜色 自定义颜色 自选颜色 拾色器 color picker",
        description: "复用其他页面或组件的颜色，也可从常用色和色谱中选择。文字、边框和按钮按下色也可在「外观」中点色块设置。",
        unavailable: () => editUnavailable() || (lastUiState.editable_properties?.includes("bg_color") ? "" : "请先选中要配色的控件。"),
        run: () => {
          const swatch = $("props").querySelector('[data-field="bg_color"] .color-swatch');
          showProperties(swatch);
          return openColorPalette($("props").elements.bg_color);
        } },
      { id: "pressed-style", label: "按钮按下变色 · 状态样式", keywords: "按钮按下后变色 按下反馈 按钮按压颜色 按钮反馈 pressed state style",
        description: () => "在「外观」设置按住按钮时的背景色，松开恢复常态。" +
          (lastUiState?.lvgl_release === "8.4.0" ? "用「原生验证」查看 LVGL 8 的效果。" : "在「交互预览」中按住按钮试色。"),
        unavailable: () => singleWidgetUnavailable((w) => w.type === "button" && window.CanvasBridgeClient.snapshot?.framework === "lvgl",
          "请在 LVGL 工程中单选一个按钮；也可以搜索「添加按钮」。"),
        run: () => showProperties("pressed_bg_color") },
      { id: "events", label: "跳转页面与控件联动 · 事件", keywords: "点击跳转 点击按钮切换页面 返回上一页 点击事件 显示隐藏 用户回调 callback navigate",
        description: "在「事件」选择触发条件和动作，例如点击后打开设置页、隐藏控件或调用 C 回调。",
        unavailable: () => singleWidgetUnavailable(() => lastUiState.event_capability?.events?.length,
          "请单选一个支持事件的控件，例如按钮或开关。") ||
          (lastUiState.edit_scope && lastUiState.lvgl_release === "8.4.0" ? "LVGL 8 设备目标不生成组件内部事件，请在页面中配置。" : ""),
        run: () => showProperties("event_trigger") },
      { id: "bind-data", label: "显示传感器数值 · 设备数据绑定", keywords: "数据接线 显示温度 设备数据点 读写 同步 双向绑定 传感器数据 sensor binding",
        description: "把进度条的数值等属性连接到设备数据点，可先用模拟值验证，再接入设备。",
        unavailable: bindingUnavailable, run: openBindingWizard },
      { id: "display-target", label: "屏幕适配与设备 SDK", keywords: "分辨率 屏幕缩放 更换版本 切换版本 LVGL 8.4.0 9.5.0 display target",
        description: "保留设计尺寸，为目标屏幕等比缩放、居中留边，或切换工程使用的 LVGL 版本。",
        unavailable: editUnavailable, run: () => showDisplayLibrary("target-lvgl") },
      { id: "design-review", label: "设计校对 · 参考图与局部改稿", keywords: "设计图 还原 叠图 对照 取色 测距 像素差异 复用外观 第二版 改稿 冲突",
        description: "叠加本页参考 PNG、比较渲染像素，或按控件 ID 审阅两版工程的外观变化。",
        unavailable: editUnavailable, run: async () => {
          const prepared = await preparePreviewEdits();
          if (!prepared.ok) return prepared;
          window.DesignReview.open();
        } },
      { id: "theme-presets", label: "LVGL 主题预设 · 一键换肤", keywords: "主题 皮肤 配色 深色 浅色 工业 车载 极简 theme preset",
        description: "选择 LVGL 9 默认浅色、工业深色仪表、极简浅灰或车载深蓝，一键套用当前页或全工程。",
        unavailable: () => editUnavailable() || (lastUiState.edit_scope ? "请在页面编辑模式下套用主题预设。" : ""),
        run: () => openThemePresetsDialog() },
      ...[
        ["lvgl9_light", "LVGL 9 默认浅色", "浅色 明亮 蓝白 官方 light"],
        ["industrial_dark", "工业深色仪表", "深色 工业 仪表 工控 dark"],
        ["minimal_gray", "极简浅灰", "极简 浅灰 医疗 白电 minimal"],
        ["automotive_navy", "车载深蓝", "车载 座舱 深蓝 中控 navy"],
      ].map(([id, name, keywords]) => ({
        id: "theme-" + id, label: "套用主题 · " + name, keywords: "主题 换肤 theme " + keywords,
        description: "将「" + name + "」套用到当前页，WASM 预览与生成的 C 代码视觉一致。",
        unavailable: () => editUnavailable() || (lastUiState.edit_scope ? "请在页面编辑模式下套用主题预设。" : ""),
        run: () => applyLvglTheme(id, "page"),
      })),
      ...[
        ["top_nav", "顶部导航栏", "返回按钮 + 页面标题 + 操作按钮", "导航 标题栏 header navbar"],
        ["data_card", "数据卡片", "指标标题 + 大字读数 + 进度条 + 状态灯", "卡片 数值 传感器 监控 kpi card"],
        ["slider_row", "参数滑块行", "参数名称 + 数值读数 + 滑动条", "滑块 亮度 音量 参数 调节 slider"],
        ["switch_row", "开关设置行", "设置标题 + 说明副标题 + 开关", "开关 设置 选项 switch toggle"],
      ].map(([id, name, description, keywords]) => ({
        id: "template-" + id, label: "插入模板 · " + name, description, keywords: "组合模板 模板 " + keywords,
        unavailable: editUnavailable,
        run: () => insertCompositeTemplate(id),
      })),
      { id: "shared-components", label: "复用公共组件", keywords: "组件库 重复使用 控件模板 复用卡片 跨页面复用 component",
        description: "把控件树存为定义，再插入多个实例；修改定义会一起更新。含事件的公共组件需要 LVGL 9 / API v4。",
        unavailable: editUnavailable, run: () => showDisplayLibrary("shared-name") },
      { id: "range", label: "设置数值范围与初始值", keywords: "上限 下限 最大值 最小值 进度 百分比 range",
        description: "在「数据」设置滑块、进度条或圆弧的范围和当前值。",
        unavailable: () => singleWidgetUnavailable((w) => ["slider", "bar", "arc"].includes(w.type), "请单选一个滑块、进度条或圆弧。"),
        run: () => showProperties("min_value") },
      { id: "external-api", label: "用 C 更新控件 · 外部控制", keywords: "固件刷新 设备代码 设置属性 setter API",
        description: "在「外部控制」勾选要从固件更新的属性，生成 C 接口，无需建立数据点。需要生成 API v2 或更高版本。",
        unavailable: () => singleWidgetUnavailable((w) => externalControlEntries(w, lastUiState).length, "请单选有独立 C 属性接口的 LVGL 控件；已接线的属性沿用数据绑定。"),
        run: () => showProperties($("external-control-properties").querySelector("input")) },
      { id: "save", label: "保存工程", shortcuts: ["Ctrl+S"], allowInInput: true, run: () => saveProject(false) },
      { id: "save-as", label: "另存为", shortcuts: ["Ctrl+Shift+S"], allowInInput: true, unavailable: desktopOnly, run: () => saveProject(true) },
      { id: "open", label: "打开工程", shortcuts: ["Ctrl+O"], allowInInput: true, run: openProject },
      { id: "new", label: "新建工程", keywords: "模板 工业仪表 智能中控 便携设备 空白画布", shortcuts: ["Ctrl+N"], run: newProject },
      { id: "example", label: "加载示例", description: "打开自带的控件示例工程，查看控件组合和属性设置。", run: loadExample },
      { id: "undo", label: "撤销", shortcuts: ["Ctrl+Z"], run: () => commandAsync("undo") },
      { id: "redo", label: "重做", shortcuts: ["Ctrl+Y", "Ctrl+Shift+Z"], run: () => commandAsync("redo") },
      { id: "design", label: "返回编辑", shortcuts: ["Shift+F5"], allowInInput: true, repeatable: true, enabled: canSwitchMode, run: () => performPreviewAction("design") },
      { id: "run", label: "交互预览", shortcuts: ["F5"], allowInInput: true, repeatable: true, enabled: canSwitchMode,
        description: () => lastUiState?.lvgl_release === "8.4.0" ? "LVGL 8 使用近似画布预览；精确外观请用「原生验证」。" : "在画布上操作控件，试验事件与页面跳转。", run: () => performPreviewAction("run") },
      { id: "native", label: () => ["idle", "failed"].includes(simulatorStage) ? "原生验证" : "停止原生验证",
        keywords: "模拟器 运行原片 播放视频 simulator", description: "用当前 SDK 在 Windows 编译运行；MP4 原片在这里播放。",
        unavailable: desktopOnly, enabled: () => canSwitchMode() && !previewModeAction, run: () => performPreviewAction("native") },
      { id: "generate", label: "生成 LVGL 源文件", keywords: "导出 C代码 固件 移植 CMake", description: "选择目标 SDK，检查兼容性后导出可编译的 C 工程。",
        shortcuts: ["Ctrl+Shift+G"], allowInInput: true, unavailable: desktopOnly, run: generateProject },
      { id: "validate", label: "校验工程", run: validateProject },
      { id: "properties", label: "打开属性", run: showProperties },
      { id: "fit", label: "适应页面", shortcuts: ["Ctrl+0"], run: fitCanvas },
      { id: "duplicate", label: "偏移复制所选控件", shortcuts: ["Ctrl+D"], keywords: "克隆 副本",
        unavailable: () => editUnavailable() || (!lastUiState.selected_ids.length ? "请先选中控件。" : ""),
        run: () => commandAsync("duplicate") },
      { id: "shortcuts", label: "快捷键速查", shortcuts: ["?"], run: () => showShortcutHelp() },
      { id: "focus", label: "定位选中", unavailable: () => lastUiState?.selected_ids?.length ? "" : "请先选中控件。", run: () => window.CanvasApp && window.CanvasApp.focusSelection() },
      ...[["issues", "问题", "定位工程校验发现的错误和警告。"], ["code", "代码", "查看当前工程生成的 C 源文件。"],
        ["data", "数据", "在数据中心管理数据点，注入模拟值、查看读写状态或重放调试场景。"],
        ["dsl", "DSL", "编辑工程的 JSON 描述，校验后应用到画布。"], ["log", "日志", "查看编辑器和原生验证的运行日志。"]]
        .map(([id, label, description]) => ({ id, label: "打开" + label, description, run: () => openBottomDrawer(id) })),
      { id: "reset-page", label: "重置当前页运行态", run: () => commandAsync("reset_runtime_state", { layer: "page" }) },
      { id: "reset-all", label: "重置全部运行态", run: () => commandAsync("reset_runtime_state", { layer: "all" }) },
      { id: "repair", label: "修复 WebView2", unavailable: desktopOnly, run: () => command("repair_webview2") },
      ...Object.entries(WIDGET_USES).map(([type, description]) => ({
        id: "add-" + type, label: "添加" + WIDGET_TYPE_LABELS[type], description,
        unavailable: () => widgetUnavailable(type), run: () => chooseWidgetType(type),
      })),
      { id: "palette", label: "功能搜索", shortcuts: ["Ctrl+K"], allowInInput: true, palette: false, run: openCommandPalette },
    ];
    return window.CommandRegistry.create(definitions, { onResult: (result) => {
      if (result && result.ok === false && result.error && !result.cancelled) reportEditFailure(result);
    } });
  }

  const editorCommands = createEditorCommands();
  window.EditorChrome = {
    commands: editorCommands,
    flushPendingEdits: flushPendingEdits,
    commandAsync: commandAsync,
    showContextMenu: showContextMenu,
    hideContextMenu: hideContextMenu,
    renameWidget: renameWidget,
    showWidgetContextMenu: showWidgetContextMenu,
    setStatus: function (text) {
      const el = $("status");
      if (el) el.textContent = String(text || "");
    },
  };

  $("app-modal-ok").addEventListener("click", () => closeModal($("app-modal-input").value));
  $("app-modal-cancel").addEventListener("click", () => closeModal(null));
  $("app-modal").addEventListener("click", (ev) => {
    if (ev.target === $("app-modal")) closeModal(null);
  });
  $("app-modal-input").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      closeModal($("app-modal-input").value);
    } else if (ev.key === "Escape") {
      ev.preventDefault();
      closeModal(null);
    }
  });

  document.addEventListener("contextmenu", (ev) => {
    if (ev.target.closest && ev.target.closest("input, textarea, #dsl, #code")) return;
    ev.preventDefault();
  });
  document.addEventListener("click", (ev) => {
    document.querySelectorAll('.toolbar-more[open]').forEach((menu) => {
      if (!menu.contains(ev.target) || ev.target.closest('.toolbar-menu button')) menu.open = false;
    });
    const menu = $("ctx-menu");
    if (menu && !menu.hidden && !menu.contains(ev.target)) hideContextMenu();
    const popover = $("add-widget-popover");
    if (!popover.hidden && !popover.contains(ev.target) && !$("btn-add-widget").contains(ev.target)) closeAddWidget();
    const diagnostic = $("status-diagnostics-popover");
    if (diagnostic && !diagnostic.hidden && !diagnostic.contains(ev.target) && ev.target !== $("status-diagnostics")) diagnostic.hidden = true;
  });
  document.addEventListener("pointerdown", (ev) => {
    const palette = $("command-palette");
    if (!palette.hidden && !palette.contains(ev.target) && !$("btn-command-palette").contains(ev.target)) commandPaletteController.close();
  });
  window.addEventListener("blur", hideContextMenu);
  window.addEventListener("resize", hideContextMenu);

  relocateWorkspacePanels();
  const pagePanel = window.PagePanel && window.PagePanel.initialize(document, { onChange: (state) => {
    workspaceLayout.page_panel_collapsed = state.collapsed;
    workspaceLayout.page_panel_height = state.height;
    persistWorkspaceLayout();
  } });
  bindComponentSummary();
  bindLayerTabs($("left"));
  bindLayerTabs($("bottom-drawer"));
  const bottomNav = document.querySelector('.side-tabs[data-group="bottom"]');
  if (bottomNav) bottomNav.addEventListener("click", (ev) => {
    const tab = ev.target.closest("[data-panel]");
    if (!tab) return;
    if (window.__workspaceLayout) {
      window.__workspaceLayout.drawer_panel = tab.dataset.panel || "issues";
      if (typeof window.__persistWorkspaceLayout === "function") window.__persistWorkspaceLayout();
    }
    if (tab.dataset.panel !== "code") return;
    refreshCode();
  });
  $("code-file").addEventListener("change", () => { $("code").textContent = codeFiles[$("code-file").value] || ""; });

  function relocateTypeBar() {
    const popover = $("add-widget-popover");
    const bar = $("type-bar");
    const hint = $("type-hint");
    if (popover && bar && bar.parentElement !== popover) popover.appendChild(bar);
    if (popover && hint && hint.parentElement !== popover) popover.appendChild(hint);
  }
  relocateTypeBar();

  $("btn-replace-video").addEventListener("click", () => { void pickVideo(lastUiState.selected_widget.id); });
  $("btn-pick-image").addEventListener("click", (ev) => {
    ev.preventDefault();
    pickImage(true);
  });
  function setAllExternalControlProperties(checked) {
    const form = $("props");
    if (!form) return;
    form.querySelectorAll("[data-external-control-property]").forEach((input) => {
      if (!input.disabled) input.checked = checked;
    });
    queueExternalControlSelection(form);
  }
  if ($("btn-external-control-all")) $("btn-external-control-all").addEventListener("click", () => {
    setAllExternalControlProperties(true);
  });
  if ($("btn-external-control-none")) $("btn-external-control-none").addEventListener("click", () => {
    setAllExternalControlProperties(false);
  });
  const actionButtons = {
    "btn-design": "design", "inspector-edit": "design", "btn-run": "run", "btn-sim": "native", "btn-repair": "repair",
    "btn-add-widget": "add-widget", "btn-command-palette": "palette", "btn-properties": "properties",
    "btn-fit-canvas": "fit", "btn-focus-selection": "focus", "btn-binding-wizard": "bind-data",
  };
  function refreshActionButtons() {
    document.querySelectorAll("[data-editor-command]").forEach((button) => {
      const entry = editorCommands.get(button.dataset.editorCommand);
      if (!entry) return;
      button.disabled = !entry.enabled;
      if (entry.id === "add-widget" || entry.id === "focus") button.hidden = !!entry.reason;
      button.setAttribute("aria-busy", String(entry.busy));
      if (entry.reason || entry.description || entry.shortcut) {
        button.title = entry.reason || (entry.description || entry.label) + (entry.shortcut ? " (" + entry.shortcut + ")" : "");
      }
      if (entry.id === "bind-data") $("binding-entry-hint").textContent = entry.reason || entry.description;
    });
    if (!$("add-widget-popover").hidden) filterWidgetTypes();
  }
  function bindActionButton(button, id) {
    if (!button) return;
    button.dataset.editorCommand = id;
    button.addEventListener("click", () => { void editorCommands.execute(id); });
  }
  Object.entries(actionButtons).forEach(([id, action]) => bindActionButton($(id), action));
  editorCommands.subscribe(refreshActionButtons);
  refreshActionButtons();
  $("language").addEventListener("change", (ev) => command("set_language", { language: ev.target.value }));
  $("layout-assist").addEventListener("change", (ev) => command("set_layout_assist", { enabled: ev.target.checked }));
  $("grid-enabled").addEventListener("change", (ev) => command("set_grid", { enabled: ev.target.checked }));
  $("screen-w").addEventListener("change", () => command("set_screen", { width: Number($("screen-w").value), height: Number($("screen-h").value) }));
  $("screen-h").addEventListener("change", () => command("set_screen", { width: Number($("screen-w").value), height: Number($("screen-h").value) }));
  $("page-screen-w").addEventListener("change", () => {
    $("screen-w").value = $("page-screen-w").value;
    command("set_screen", { width: Number($("page-screen-w").value), height: Number($("page-screen-h").value) });
  });
  $("page-screen-h").addEventListener("change", () => {
    $("screen-h").value = $("page-screen-h").value;
    command("set_screen", { width: Number($("page-screen-w").value), height: Number($("page-screen-h").value) });
  });
  $("page-current-select").addEventListener("change", (ev) => command("set_page", { page: ev.target.value }));
  $("page-actions").addEventListener("beforetoggle", (ev) => {
    if (ev.newState !== "open") return;
    const rect = $("page-actions-open").getBoundingClientRect();
    $("page-actions").style.left = Math.max(4, rect.right - 144) + "px";
    $("page-actions").style.top = rect.bottom + 4 + "px";
  });
  $("page-actions").addEventListener("click", (ev) => {
    if (ev.target.closest("button")) $("page-actions").hidePopover();
  });
  $("page-search").addEventListener("input", (ev) => {
    pageFilter = String(ev.target.value || "").trim().toLowerCase();
    const list = $("page-list");
    if (list) list.querySelectorAll("li[data-page]").forEach((li) => {
      li.hidden = !!pageFilter && String(li.dataset.page || "").toLowerCase().indexOf(pageFilter) < 0;
    });
  });
  $("scope-breadcrumb").addEventListener("click", () => {
    const options = window.CanvasBridgeClient && window.CanvasBridgeClient.options;
    if (options && options.edit_scope) window.CanvasBridgeClient.intent({ type: "exit_scope" });
  });
  $("btn-open-drawer").addEventListener("click", () => openBottomDrawer($("btn-open-drawer").dataset.drawerPanel || "issues"));
  $("btn-close-drawer").addEventListener("click", closeBottomDrawer);
  $("btn-close-add").addEventListener("click", () => closeAddWidget(true));
  $("status-diagnostics").addEventListener("click", () => {
    let panel = $("status-diagnostics-popover");
    if (!panel) {
      panel = document.createElement("div");
      panel.id = "status-diagnostics-popover";
      panel.hidden = true;
      document.body.appendChild(panel);
    }
    const perf = window.CanvasApp && window.CanvasApp.getPerformanceSnapshot ? window.CanvasApp.getPerformanceSnapshot() : null;
    panel.textContent = perf
      ? "编辑 P95 " + Number(perf.overlay_ms.p95 || 0).toFixed(1) + "ms · LVGL P95 " + Number(perf.wasm_ms.p95 || 0).toFixed(1) + "ms · 长帧 " + perf.long_frames
      : "当前暂无性能采样";
    panel.hidden = !panel.hidden;
  });
  function filterWidgetTypes() {
    const results = new Map(editorCommands.search($("widget-type-search").value).map((entry) => [entry.id, entry]));
    let anyVisible = false;
    $("type-bar").querySelectorAll("button[data-type]").forEach((button) => {
      const entry = results.get("add-" + button.dataset.type);
      button.disabled = !entry?.enabled;
      button.hidden = !entry || !!entry.reason;
      if (!button.hidden) anyVisible = true;
    });
    $("type-bar").querySelectorAll(".type-group").forEach((group) => {
      group.hidden = !group.querySelector("button[data-type]:not([hidden])");
    });
    const templateBar = $("template-bar");
    if (templateBar) {
      templateBar.querySelectorAll("button[data-template]").forEach((button) => {
        const entry = results.get("template-" + button.dataset.template);
        button.disabled = !entry?.enabled;
        button.hidden = !entry || !!entry.reason;
        if (!button.hidden) anyVisible = true;
      });
      templateBar.hidden = !templateBar.querySelector("button[data-template]:not([hidden])");
    }
    $("widget-type-empty").hidden = anyVisible;
  }
  $("widget-type-search").addEventListener("input", filterWidgetTypes);

  document.querySelectorAll("[data-cmd]").forEach((btn) => {
    const action = btn.getAttribute("data-cmd");
    if (editorCommands.get(action)) {
      bindActionButton(btn, action);
      return;
    }
    btn.addEventListener("click", () => {
      const cmd = btn.getAttribute("data-cmd");
      if (cmd === "new-page") command("new_page");
      else if (cmd === "rename-page") renamePage();
      else if (cmd === "delete-page") command("delete_page", {});
      else if (cmd === "set-initial") command("set_initial_page");
      else if (cmd === "apply-dsl") preparePreviewEdits().then((result) => {
        if (!result.ok) reportEditFailure(result);
      });
    });
  });
  refreshActionButtons();

  if ($("dsl")) {
    $("dsl").addEventListener("input", () => {
      dslUserEdited = true;
    });
  }

  $("file-image").addEventListener("change", async (ev) => {
    const file = ev.target.files && ev.target.files[0];
    const replace = ev.target.dataset.replace === "1";
    ev.target.value = "";
    if (!file) return;
    try {
      const data = await fileToBase64(file);
      command("import_image", { filename: file.name, data: data, replace: replace });
    } catch (err) {
      $("status").textContent = "读取图片失败: " + (err && err.message ? err.message : err);
    }
  });

  $("file-open").addEventListener("change", async (ev) => {
    const file = ev.target.files && ev.target.files[0];
    if (!file) return;
    const text = await file.text();
    commandAsync("open_text", { text: text, discard: true });
    ev.target.value = "";
  });

  if ($("recovery-dismiss")) {
    $("recovery-dismiss").addEventListener("click", () => {
      command("dismiss_recovery");
      $("recovery-modal").hidden = true;
    });
  }

  $("btn-migrate-legacy-assets").addEventListener("click", migrateLegacyAssets);

  ["error", "warning", "info"].forEach((level) => {
    const el = $("issue-filter-" + level);
    if (!el) return;
    el.addEventListener("change", () => {
      issueFilter[level] = !!el.checked;
      renderIssues(latestIssues);
    });
  });

  if ($("widget-search")) {
    $("widget-search").addEventListener("input", (ev) => {
      treeFilter = String(ev.target.value || "");
      if (treeSearchRaf) return;
      treeSearchRaf = window.requestAnimationFrame(() => {
        treeSearchRaf = 0;
        renderWidgetTree({
          widgets: lastTreeWidgets,
          selected_ids: (window.CanvasBridgeClient && window.CanvasBridgeClient.options && window.CanvasBridgeClient.options.selected_ids) || [],
          current_page: treeScopeKey.indexOf("page:") === 0 ? treeScopeKey.slice(5) : "",
          edit_scope: treeScopeKey.indexOf("component:") === 0 ? { kind: "component", name: treeScopeKey.slice(10) } : null,
        });
      });
    });
  }
  if ($("widget-tree-expand")) {
    $("widget-tree-expand").addEventListener("click", () => {
      lastTreeWidgets.forEach((widget) => { treeExpanded[widget.id] = true; });
      renderWidgetTree({
        widgets: lastTreeWidgets,
        selected_ids: (window.CanvasBridgeClient && window.CanvasBridgeClient.options && window.CanvasBridgeClient.options.selected_ids) || [],
        current_page: treeScopeKey.indexOf("page:") === 0 ? treeScopeKey.slice(5) : "",
        edit_scope: treeScopeKey.indexOf("component:") === 0 ? { kind: "component", name: treeScopeKey.slice(10) } : null,
      });
    });
  }
  if ($("widget-tree-collapse")) {
    $("widget-tree-collapse").addEventListener("click", () => {
      treeExpanded = {};
      lastTreeWidgets.forEach((widget) => { treeExpanded[widget.id] = false; });
      renderWidgetTree({
        widgets: lastTreeWidgets,
        selected_ids: (window.CanvasBridgeClient && window.CanvasBridgeClient.options && window.CanvasBridgeClient.options.selected_ids) || [],
        current_page: treeScopeKey.indexOf("page:") === 0 ? treeScopeKey.slice(5) : "",
        edit_scope: treeScopeKey.indexOf("component:") === 0 ? { kind: "component", name: treeScopeKey.slice(10) } : null,
      });
    });
  }
  if ($("btn-apply-layout")) {
    $("btn-apply-layout").addEventListener("click", () => commitLayoutPanel());
  }
  document.querySelectorAll("[data-layout-cmd]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const form = $("props");
      if (!form) return;
      const cmd = btn.getAttribute("data-layout-cmd");
      let cols = parseTrackList(form.elements.grid_columns.value, ["1fr", "1fr"]);
      let rows = parseTrackList(form.elements.grid_rows.value, [40, "1fr"]);
      if (cmd === "add-col") cols.push("1fr");
      if (cmd === "del-col" && cols.length > 1) cols.pop();
      if (cmd === "add-row") rows.push("40");
      if (cmd === "del-row" && rows.length > 1) rows.pop();
      form.elements.grid_columns.value = cols.join(",");
      form.elements.grid_rows.value = rows.join(",");
      updateGridTrackActions();
    });
  });
  if ($("props") && $("props").elements.layout_type) {
    $("props").elements.layout_type.addEventListener("change", () => {
      const type = $("props").elements.layout_type.value;
      const panel = $("layout-panel");
      panel.querySelector('[data-role="flex-layout"]').hidden = type !== "flex";
      panel.querySelector('[data-role="grid-layout"]').hidden = type !== "grid";
    });
  }

  $("props").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const form = ev.target;
    if (form.hidden) return;
    if (propertyCommitTimer) window.clearTimeout(propertyCommitTimer);
    propertyCommitTimer = 0;
    const patch = { ...pendingPropertyPatch };
    const samples = form.elements.samples;
    if (!samples.disabled && !(samples.closest(".is-mixed") && !samples.value)) {
      const parsed = parseLiveProperty(samples);
      if (!parsed.ok) { samples.focus(); $("status").textContent = "请输入至少两个 -32768 至 32766 的整数，或留空"; return; }
      patch.samples = parsed.value;
    }
    ["x", "y", "min_value", "max_value", "value", "border_width", "radius", "opa", "font_size"].forEach((name) => {
      const input = form.elements[name];
      if (!input || input.disabled) return;
      if (input.value === "") return;
      if (name === "x" || name === "y") {
        const n = Number(input.value);
        if (!Number.isNaN(n)) patch[name] = n;
        return;
      }
      patch[name] = Number(input.value);
    });
    ["width", "height"].forEach((name) => {
      const input = form.elements[name];
      if (!input || input.disabled || input.value === "") return;
      const raw = String(input.value).trim();
      if (/^-?\d+(\.\d+)?$/.test(raw)) patch[name] = Number(raw);
      else patch[name] = raw;
    });
    ["text", "bg_color", "pressed_bg_color", "text_color", "border_color", "font_family", "target", "asset", "image_align", "parent"].forEach((name) => {
      const input = form.elements[name];
      if (!input || input.disabled || (!input.value && input.closest(".is-mixed"))) return;
      if (name === "image_align" && input.selectedIndex < 0) return;
      patch[name] = input.value;
    });
    ["checked", "visible", "locked"].forEach((name) => {
      const input = form.elements[name];
      if (!input || input.disabled || input.value === "") return;
      patch[name] = input.value === "true";
    });
    if (form.elements.event_action && !form.elements.event_action.disabled) {
      const eventPatch = eventBindingPatch(form);
      if (!eventPatch.ok) {
        $("status").textContent = eventPatch.message;
        if (eventPatch.field && form.elements[eventPatch.field]) form.elements[eventPatch.field].focus();
        return;
      }
      if (!eventPatch.skip) {
        patch.events = eventPatch.events;
        form.dataset.eventSourceTrigger = eventPatch.sourceTrigger;
      }
    }
    const targetId = form.elements.id ? form.elements.id.value : "";
    pendingPropertyPatch = patch;
    pendingPropertyTarget = capturePropertyTarget((window.CanvasBridgeClient.options.selected_ids || [])[0] || targetId);
    commitPendingProperty();
  });

  $("props").addEventListener("focusin", (ev) => {
    const input = ev.target;
    if (!input || (!LIVE_PROPERTY_FIELDS.has(input.name) && !EVENT_BINDING_FIELDS.has(input.name) && !DEFERRED_PROPERTY_FIELDS.has(input.name) && !BLUR_COMMIT_FIELDS.has(input.name))) return;
    propertyInteraction = "property-" + (++propertyInteractionCounter);
    const form = input.form;
    if (!pendingPropertyPatch) pendingPropertyTarget = capturePropertyTarget(form && form.elements.id ? form.elements.id.value : "");
  });
  $("props").addEventListener("compositionstart", () => { composingProperty = true; });
  $("props").addEventListener("compositionend", (ev) => {
    composingProperty = false;
    if (ev.target && ev.target.name === "event_trigger") selectEventTrigger(ev.target.form);
    else if (EVENT_BINDING_FIELDS.has(ev.target && ev.target.name)) queueEventBinding(ev.target.form);
    else if (DEFERRED_PROPERTY_FIELDS.has(ev.target && ev.target.name)) queueDeferredProperty(ev.target);
    else previewAndQueueProperty(ev.target);
  });
  function scrubValue(input) {
    if (!input.value && ["x", "y"].includes(input.name)) return 0;
    const parsed = parseLiveProperty(input);
    if (!parsed.ok || ["content", "auto"].includes(parsed.value)) return null;
    return parseFloat(parsed.value);
  }

  function bindDimensionScrub(form) {
    let drag = null;
    let frame = 0;
    function sameTarget() {
      return drag && !drag.input.disabled && drag.context === selectionContextKey(window.CanvasBridgeClient.options);
    }
    function paint() {
      frame = 0;
      if (!sameTarget() || !drag.box) return;
      const { input, box, initial, value, percent, extent } = drag;
      const position = input.name === "x" || input.name === "y";
      const currentPixels = percent ? Math.round(value * extent / 100) : value;
      const initialPixels = percent ? Math.round(initial * extent / 100) : initial;
      const pixels = position ? box[input.name] + currentPixels - initialPixels : currentPixels;
      window.CanvasApp.previewPropertyPatch(box.id, { [input.name]: pixels }, box);
    }
    function finish(commit) {
      if (!drag) return;
      if (frame) window.cancelAnimationFrame(frame);
      frame = 0;
      const { input, prefix, pointerId, original, box } = drag;
      if (sameTarget()) {
        if (commit && drag.value !== drag.initial) {
          paint();
          propertyInteraction = "scrub-" + (++propertyInteractionCounter);
          pendingPropertyTarget = capturePropertyTarget(lastUiState.selected_ids[0]);
          previewAndQueueProperty(input, false);
          commitPendingProperty();
        } else {
          input.value = original;
          if (box && drag.moved) {
            const axis = { width: "w", height: "h" }[input.name] || input.name;
            window.CanvasApp.previewPropertyPatch(box.id, { [input.name]: box[axis] }, box);
            window.CanvasApp.rollbackTransientEdit(box.id);
          }
        }
      }
      drag = null;
      if (prefix.hasPointerCapture(pointerId)) prefix.releasePointerCapture(pointerId);
    }
    form.addEventListener("pointerdown", (event) => {
      const prefix = event.target.closest(".can-scrub .scrub-prefix");
      if (!prefix || drag || event.button !== 0 || !event.isPrimary) return;
      const input = prefix.closest("label").control;
      const initial = scrubValue(input);
      if (initial === null || input.disabled) return;
      event.preventDefault();
      input.focus();
      const state = lastUiState;
      const nodes = state.selected_ids.length === 1 ? window.CanvasApp.getSceneSnapshot()?.nodes : null;
      const box = nodes?.find((node) => node.id === state.selected_ids[0]);
      const parent = box && nodes.find((node) => node.id === state.selected_widget.parent);
      const horizontal = input.name === "width" || input.name === "x";
      const extent = parent ? parent[horizontal ? "w" : "h"] : parseFloat($("screen").style[horizontal ? "width" : "height"]);
      drag = { input, prefix, box, extent, original: input.value, initial, value: initial, percent: input.value.endsWith("%"),
        pointerId: event.pointerId, start: event.clientX, moved: false, context: selectionContextKey(state) };
      if (event.isTrusted) prefix.setPointerCapture(event.pointerId);
    });
    form.addEventListener("pointermove", (event) => {
      if (!drag || event.pointerId !== drag.pointerId || !sameTarget()) return;
      const delta = Math.round(event.clientX - drag.start);
      const dimension = ["width", "height"].includes(drag.input.name);
      const next = dimension ? Math.max(0, drag.initial + delta) : drag.initial + delta;
      if (next === drag.value) return;
      drag.moved = true;
      drag.value = next;
      drag.input.value = String(next) + (drag.percent ? "%" : "");
      if (!frame) frame = window.requestAnimationFrame(paint);
    });
    for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) form.addEventListener(type, (event) => {
      if (drag && event.pointerId === drag.pointerId) finish(type === "pointerup");
    });
    form.addEventListener("keydown", (event) => {
      if (drag && event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        finish(false);
      }
    });
    window.addEventListener("blur", () => finish(false));
  }
  bindDimensionScrub($("props"));

  function updateOpacityPercent(input) {
    const value = input.valueAsNumber;
    $("opacity-percent").textContent = Number.isFinite(value) && input.validity.valid ? Math.round(value * 100 / 255) + "%" : "";
  }
  $("props").addEventListener("input", (ev) => {
    if (ev.target.name === "opa") updateOpacityPercent(ev.target);
    if (["grid_columns", "grid_rows"].includes(ev.target.name)) updateGridTrackActions();
    else if (ev.target && ev.target.name === "event_trigger") selectEventTrigger(ev.target.form);
    else if (EVENT_BINDING_FIELDS.has(ev.target && ev.target.name)) queueEventBinding(ev.target.form);
    else if (DEFERRED_PROPERTY_FIELDS.has(ev.target && ev.target.name)) queueDeferredProperty(ev.target);
    else previewAndQueueProperty(ev.target);
  });
  $("props").addEventListener("change", (ev) => {
    if (ev.target && ev.target.dataset && ev.target.dataset.externalControlProperty) {
      queueExternalControlSelection(ev.target.form);
      return;
    }
    if (ev.target && ev.target.name === "event_trigger") {
      selectEventTrigger(ev.target.form);
      return;
    }
    if (EVENT_BINDING_FIELDS.has(ev.target && ev.target.name)) {
      queueEventBinding(ev.target.form);
      return;
    }
    if (DEFERRED_PROPERTY_FIELDS.has(ev.target && ev.target.name)) {
      queueDeferredProperty(ev.target);
      return;
    }
    if (ev.target && ev.target.tagName === "SELECT") {
      previewAndQueueProperty(ev.target);
      commitPendingProperty();
    }
  });
  $("props").addEventListener("focusout", (ev) => {
    if (ev.target && ev.target.name === "event_trigger") {
      // Switching the event only changes which binding is being edited; it
      // must never rewrite the old binding until the action is changed.
    } else if (ev.target && EVENT_BINDING_FIELDS.has(ev.target.name)) {
      queueEventBinding(ev.target.form);
      commitPendingProperty();
    } else if (ev.target && DEFERRED_PROPERTY_FIELDS.has(ev.target.name)) {
      queueDeferredProperty(ev.target);
      commitPendingProperty();
    } else if (ev.target && BLUR_COMMIT_FIELDS.has(ev.target.name)) {
      queueDeferredProperty(ev.target, true);
      commitPendingProperty();
    } else if (ev.target && LIVE_PROPERTY_FIELDS.has(ev.target.name)) commitPendingProperty();
    window.setTimeout(() => { if (lastUiState) renderProps(lastUiState.selected_widget, lastUiState); }, 0);
  });
  if ($("btn-data-center")) {
    $("btn-data-center").addEventListener("click", () => openBottomDrawer("data"));
  }
  ["binding-wizard-close", "binding-wizard-cancel"].forEach((id) => { if ($(id)) $(id).addEventListener("click", closeBindingWizard); });
  if ($("binding-wizard-back")) $("binding-wizard-back").addEventListener("click", () => {
    if (!bindingWizardState) return;
    bindingWizardState.step = bindingWizardState.operation === "unbind" ? 1 : Math.max(1, bindingWizardState.step - 1);
    renderBindingWizard();
  });
  if ($("binding-wizard-next")) $("binding-wizard-next").addEventListener("click", () => {
    if (!bindingWizardState) return;
    if (bindingWizardState.step === 2 && !bindingWizardState.point &&
        !(bindingWizardState.operation === "bind" && $("binding-new-id").value.trim())) {
      $("status").textContent = "请先选择数据点"; return;
    }
    bindingWizardState.step = bindingWizardState.operation === "unbind" ? 4 : Math.min(4, bindingWizardState.step + 1);
    renderBindingWizard();
  });
  if ($("binding-wizard-apply")) $("binding-wizard-apply").addEventListener("click", async () => {
    if (!bindingWizardState || !bindingWizardState.preflight || !bindingWizardState.preflight.can_apply) return;
    const result = await commandAsync("apply_data_binding_plan", { plan: bindingWizardState.preflight.plan });
    if (!result || result.ok === false) { $("status").textContent = (result && result.error) || "应用绑定失败"; if (result && result.revision_conflict) refreshBindingPreflight(); return; }
    closeBindingWizard();
  });
  if ($("binding-point-search")) $("binding-point-search").addEventListener("input", renderBindingWizard);
  $("binding-wizard").querySelector(".binding-transform").addEventListener("input", () => {
    updateTransformFields();
    refreshBindingPreflight();
  });
  if ($("binding-show-incompatible")) $("binding-show-incompatible").addEventListener("change", renderBindingWizard);
  if ($("binding-operation")) $("binding-operation").addEventListener("change", (ev) => { if (!bindingWizardState) return; bindingWizardState.operation = ev.target.value; bindingWizardState.point = ""; renderBindingWizard(); });
  if ($("binding-ownership")) $("binding-ownership").addEventListener("change", (ev) => { if (bindingWizardState) bindingWizardState.ownership = ev.target.value; });
  if ($("btn-reset-page-state")) $("btn-reset-page-state").addEventListener("click", () => command("reset_runtime_state", { layer: "page" }));
  if ($("btn-reset-session-state")) $("btn-reset-session-state").addEventListener("click", () => command("reset_runtime_state", { layer: "session" }));
  if ($("btn-reset-all-state")) $("btn-reset-all-state").addEventListener("click", () => command("reset_runtime_state", { layer: "all" }));
  function runtimePointPayload() {
    const point = String(($("runtime-data-point") && $("runtime-data-point").value) || "").trim();
    const runtime = (lastUiState && lastUiState.runtime_data) || { points: [] };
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
    renderDataCenter(lastUiState);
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
  async function runScenarioCommand(name, payload) {
    const result = await commandAsync(name, payload || {});
    if (!result || result.ok === false) $("status").textContent = (result && (result.error || ((result.errors || [])[0]))) || "调试场景操作失败";
    if (result && result.scenario) lastScenarioDocument = result.scenario;
    if (result && lastUiState && Object.prototype.hasOwnProperty.call(result, "replaying")) {
      lastUiState.scenario = Object.assign({}, lastUiState.scenario || {}, result);
    }
    if (result) renderScenarioStatus(result);
    return result;
  }
  if ($("btn-scenario-record")) $("btn-scenario-record").addEventListener("click", () => runScenarioCommand("scenario_record_start"));
  if ($("btn-scenario-pause")) $("btn-scenario-pause").addEventListener("click", async () => {
    if (lastUiState && lastUiState.scenario && lastUiState.scenario.replaying) {
      scenarioReplayPaused = !scenarioReplayPaused;
      if (scenarioReplayTimer) { window.clearTimeout(scenarioReplayTimer); scenarioReplayTimer = 0; }
      renderScenarioStatus(lastUiState.scenario);
      if (!scenarioReplayPaused) scheduleScenarioReplayStep();
      return;
    }
    const paused = lastUiState && lastUiState.scenario && lastUiState.scenario.state === "paused";
    await runScenarioCommand(paused ? "scenario_record_resume" : "scenario_record_pause");
  });
  if ($("btn-scenario-stop")) $("btn-scenario-stop").addEventListener("click", () => runScenarioCommand("scenario_record_stop"));
  if ($("btn-scenario-save")) $("btn-scenario-save").addEventListener("click", async () => {
    const result = await runScenarioCommand("scenario_export");
    if (!result || !result.text) return;
    const blob = new Blob([result.text], { type: "application/json;charset=utf-8" });
    const href = URL.createObjectURL(blob); const link = document.createElement("a"); link.href = href; link.download = result.filename || "debug-session.agscenario.json"; link.click(); window.setTimeout(() => URL.revokeObjectURL(href), 1000);
  });
  if ($("btn-scenario-open")) $("btn-scenario-open").addEventListener("click", () => $("file-scenario").click());
  if ($("file-scenario")) $("file-scenario").addEventListener("change", async (ev) => {
    const file = ev.target.files && ev.target.files[0]; if (!file) return;
    await runScenarioCommand("scenario_import", { text: await file.text() }); ev.target.value = "";
  });
  async function scheduleScenarioReplayStep() {
    if (scenarioReplayPaused) return;
    const status = lastUiState && lastUiState.scenario;
    const index = status && Number(status.replay_index || 0);
    const actions = (lastScenarioDocument && lastScenarioDocument.actions) || [];
    if (!status || !status.replaying || index >= actions.length) return;
    const previousAt = index > 0 ? Number(actions[index - 1].at_ms || 0) : 0;
    const currentAt = Number(actions[index].at_ms || 0);
    const delay = Math.max(0, Math.min(10000, currentAt - previousAt));
    scenarioReplayTimer = window.setTimeout(async () => {
      scenarioReplayTimer = 0;
      const result = await runScenarioCommand("scenario_replay_step");
      if (result && result.ok !== false && !result.complete) scheduleScenarioReplayStep();
    }, delay);
  }
  if ($("btn-scenario-replay")) $("btn-scenario-replay").addEventListener("click", async (ev) => {
    const started = await runScenarioCommand("scenario_replay_start");
    if (!started || !started.ok) return;
    scenarioReplayPaused = false; scenarioReplayStartedAt = performance.now();
    if (ev.shiftKey) runScenarioCommand("scenario_replay_continue", { max_actions: 10000 });
    else scheduleScenarioReplayStep();
  });
  if ($("btn-scenario-step")) $("btn-scenario-step").addEventListener("click", () => runScenarioCommand("scenario_replay_step"));
  if ($("btn-scenario-replay-stop")) $("btn-scenario-replay-stop").addEventListener("click", () => { if (scenarioReplayTimer) window.clearTimeout(scenarioReplayTimer); scenarioReplayTimer = 0; scenarioReplayPaused = false; runScenarioCommand("scenario_replay_stop"); });
  if ($("btn-data-new")) {
    $("btn-data-new").addEventListener("click", () => {
      resetDataPointForm();
      const input = $("data-point-form").elements.id;
      if (input) input.focus();
      renderDataCenter(lastUiState);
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
  if ($("btn-data-delete")) {
    $("btn-data-delete").addEventListener("click", async () => {
      if (!dataPointEditingId) return;
      if (!window.confirm("删除数据点 '" + dataPointEditingId + "'？已连接的组件会阻止删除。")) return;
      const result = await commandAsync("delete_data_point", { id: dataPointEditingId });
      if (!result || result.ok === false) { $("status").textContent = (result && result.error) || "删除数据点失败"; return; }
      resetDataPointForm();
    });
  }
  function fitCanvas() {
    workspaceLayout.zoom_mode = "fit";
    applyWorkspaceLayout(workspaceLayout);
    persistWorkspaceLayout();
    if (window.CanvasApp && window.CanvasApp.fitCanvas) window.CanvasApp.fitCanvas();
  }
  function showShortcutHelp() {
    const rows = [
      ["Ctrl + 滚轮", "以鼠标位置为中心缩放画布"],
      ["空格 + 拖动 / 中键", "平移画布"],
      ["方向键", "微调选中控件"],
      ["Alt", "测距 / 点击切换重叠控件"],
      ["Ctrl+C / Ctrl+V", "复制 / 粘贴控件"],
      ["Ctrl+K", "按用途搜索功能"],
      ...editorCommands.list().filter(entry => entry.shortcut).map(entry => [entry.shortcut, entry.label]),
    ];
    $("shortcut-list").replaceChildren(...rows.flatMap(([key, description]) => {
      const term = document.createElement("dt");
      const detail = document.createElement("dd");
      term.textContent = key;
      detail.textContent = description;
      return [term, detail];
    }));
    $("shortcut-dialog").showModal();
  }
  let spaceHeld = false;
  let canvasPan = null;
  window.addEventListener("keydown", (ev) => { if (ev.code === "Space" && !ev.repeat) spaceHeld = true; });
  window.addEventListener("keyup", (ev) => { if (ev.code === "Space") spaceHeld = false; });
  const stageWrap = $("stage-wrap");
  if (stageWrap) {
    stageWrap.addEventListener("pointerdown", (ev) => {
      if (ev.button !== 1 && !(ev.button === 0 && spaceHeld)) return;
      // Synthetic events have no active browser pointer to capture. Real
      // input still uses capture, and capture failures remain observable.
      if (ev.isTrusted) stageWrap.setPointerCapture(ev.pointerId);
      canvasPan = { x: ev.clientX, y: ev.clientY, left: stageWrap.scrollLeft, top: stageWrap.scrollTop };
      stageWrap.classList.add("is-panning");
      ev.preventDefault();
      ev.stopPropagation();
    }, true);
    stageWrap.addEventListener("pointermove", (ev) => {
      if (!canvasPan) return;
      stageWrap.scrollLeft = canvasPan.left - (ev.clientX - canvasPan.x);
      stageWrap.scrollTop = canvasPan.top - (ev.clientY - canvasPan.y);
      ev.preventDefault();
    });
    stageWrap.addEventListener("pointerup", () => {
      canvasPan = null;
      stageWrap.classList.remove("is-panning");
    });
    stageWrap.addEventListener("wheel", (ev) => {
      if (!ev.ctrlKey || !window.CanvasRenderer) return;
      ev.preventDefault();
      const mode = $("zoom-mode");
      const input = $("zoom-pct");
      const stage = $("stage");
      const oldRect = stage.getBoundingClientRect();
      const oldScale = Number(stage.dataset.scale) || 1;
      const point = { x: (ev.clientX - oldRect.left) / oldScale, y: (ev.clientY - oldRect.top) / oldScale };
      let zoom = oldScale * 100;
      zoom = Math.max(25, Math.min(400, zoom * (ev.deltaY > 0 ? 0.9 : 1.1)));
      if (mode) mode.value = "manual";
      if (input) input.value = String(Math.round(zoom));
      workspaceLayout.zoom_mode = "manual";
      workspaceLayout.zoom = Math.round(zoom);
      applyWorkspaceLayout(workspaceLayout);
      const newRect = stage.getBoundingClientRect();
      const newScale = Number(stage.dataset.scale) || 1;
      stageWrap.scrollLeft += newRect.left + point.x * newScale - ev.clientX;
      stageWrap.scrollTop += newRect.top + point.y * newScale - ev.clientY;
      persistWorkspaceLayout();
      ev.stopPropagation();
    }, { passive: false, capture: true });
  }
  $("props").querySelectorAll("[name]").forEach((input) => {
    const label = input.closest(".color-field, label");
    if (!label) return;
    input.dataset.placeholder = input.placeholder || "";
    let kind = "重建";
    if (LIVE_PROPERTY_FIELDS.has(input.name)) kind = ["width", "height"].includes(input.name) ? "布局" : "热更新";
    if (["asset", "font_family"].includes(input.name)) kind = "资源";
    if (["event_trigger", "event_action", "event_page", "event_target"].includes(input.name)) kind = "逻辑";
    label.dataset.updateKind = kind;
    label.title = "预览更新类型：" + kind;
  });
  $("props").querySelectorAll("details.prop-group").forEach((details, index) => {
    const key = details.dataset.group || (details.querySelector("summary") ? details.querySelector("summary").textContent.trim() : String(index));
    const legacyKeys = { identity: "基础", geometry: "布局", appearance: "外观", data: "数据", event: "事件" };
    const legacyKey = legacyKeys[key];
    if (Object.prototype.hasOwnProperty.call(propertyGroupState, key)) details.open = !!propertyGroupState[key];
    else if (legacyKey && Object.prototype.hasOwnProperty.call(propertyGroupState, legacyKey)) {
      details.open = !!propertyGroupState[legacyKey];
      propertyGroupState[key] = details.open;
    }
    details.addEventListener("toggle", () => {
      propertyGroupState[key] = details.open;
      try { window.localStorage.setItem("agent_gui_property_groups", JSON.stringify(propertyGroupState)); } catch (_err) { /* ignore */ }
    });
  });

  window.addEventListener("keydown", (ev) => {
    if (ev.defaultPrevented) return;
    if (ev.isComposing || ev.keyCode === 229) {
      if (ev.key === "F5") ev.preventDefault();
      return;
    }
    const modal = $("app-modal");
    const confirmModal = $("confirm-modal");
    if ((modal && !modal.hidden) || (confirmModal && !confirmModal.hidden)) {
      if (ev.key === "F5") ev.preventDefault();
      if (ev.key === "Escape") {
        ev.preventDefault();
        if (confirmModal && !confirmModal.hidden) {
          confirmModal.hidden = true;
          const resolver = confirmResolver;
          confirmResolver = null;
          if (resolver) resolver(null);
        } else {
          closeModal(null);
        }
      }
      return;
    }
    if (bindingWizardState || document.querySelector("dialog[open]")) {
      if (ev.key === "Escape" && bindingWizardState) { ev.preventDefault(); closeBindingWizard(); }
      if (ev.key === "F5" || (ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") ev.preventDefault();
      return;
    }
    if (!$("command-palette").hidden) {
      if (ev.key === "Escape") { ev.preventDefault(); commandPaletteController.close(); }
      if (ev.key === "F5") ev.preventDefault();
      return;
    }
    const shortcut = editorCommands.matchKey(ev);
    if (shortcut) {
      ev.preventDefault();
      void editorCommands.execute(shortcut.id);
      return;
    }
    if (ev.key === "Escape") {
      hideContextMenu();
      const openMenu = document.querySelector('.toolbar-more[open]');
      if (openMenu) { openMenu.open = false; openMenu.querySelector('summary').focus(); ev.preventDefault(); return; }
      const overlays = ["binding-wizard", "value-source-popover", "command-palette", "status-diagnostics-popover", "add-widget-popover", "bottom-drawer"];
      for (const id of overlays) {
        const overlay = $(id);
        if (overlay && !overlay.hidden) {
          if (id === "bottom-drawer") closeBottomDrawer();
          else if (id === "binding-wizard") closeBindingWizard();
          else if (id === "add-widget-popover") closeAddWidget(true);
          else if (id === "command-palette" && commandPaletteController) commandPaletteController.close();
          else overlay.hidden = true;
          ev.preventDefault(); return;
        }
      }
    }
    if (ev.target && (ev.target.isContentEditable || /INPUT|TEXTAREA|SELECT/.test(ev.target.tagName))) return;
    if (ev.key === "F2" && !(ev.target.closest && ev.target.closest('.widget-tree-row'))) {
      ev.preventDefault();
      const form = $("props");
      const selected = form && form.elements.id ? form.elements.id.value : "";
      if (selected) renameWidget(selected);
      else renamePage();
    }
    if (ev.key === "Escape") {
      hideContextMenu();
      if ($("command-palette") && !$("command-palette").hidden) { $("command-palette").hidden = true; ev.preventDefault(); return; }
      if ($("status-diagnostics-popover") && !$("status-diagnostics-popover").hidden) { $("status-diagnostics-popover").hidden = true; ev.preventDefault(); return; }
      if ($("value-source-popover") && !$("value-source-popover").hidden) { $("value-source-popover").hidden = true; ev.preventDefault(); return; }
      if ($("binding-wizard") && !$("binding-wizard").hidden) { closeBindingWizard(); ev.preventDefault(); return; }
      if ($("bottom-drawer") && !$("bottom-drawer").hidden) { closeBottomDrawer(); ev.preventDefault(); return; }
      if (!(window.CanvasInteract && window.CanvasInteract.selectParent && window.CanvasInteract.selectParent())) {
        command("cancel_place");
      }
      ev.preventDefault();
    }
    const treeRow = ev.target && ev.target.closest && ev.target.closest(".widget-tree-row");
    if (treeRow && ["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Enter", "F2"].includes(ev.key)) {
      if (ev.key === "Enter" && ev.target.closest("button")) return;
      const virtual = $("widget-tree").__virtualTree;
      const rows = virtual ? virtual.rows : Array.from($("widget-tree").querySelectorAll(".widget-tree-row"));
      if (ev.key === "ArrowUp" || ev.key === "ArrowDown") {
        const index = virtual ? rows.findIndex(({widget}) => widget.id === treeRow.dataset.widget) : rows.indexOf(treeRow);
        const nextIndex = Math.max(0, Math.min(rows.length - 1, index + (ev.key === "ArrowUp" ? -1 : 1)));
        if (virtual) {
          const tree = $("widget-tree");
          const selector = `[data-widget="${CSS.escape(rows[nextIndex].widget.id)}"]`;
          if (!tree.querySelector(selector)) {
            tree.scrollTop = nextIndex * virtual.rowHeight;
            virtual.mount();
          }
          tree.querySelector(selector)?.focus();
        } else {
          rows[nextIndex].focus();
        }
      } else if (ev.key === "ArrowLeft" || ev.key === "ArrowRight") {
        const toggle = treeRow.querySelector(".widget-tree-toggle:not(:disabled)");
        if (toggle && ((ev.key === "ArrowLeft" && toggle.textContent === "▾") || (ev.key === "ArrowRight" && toggle.textContent === "▸"))) toggle.click();
      } else if (ev.key === "Enter") command("select", { ids: [treeRow.dataset.widget] });
      else if (ev.key === "F2") renameWidget(treeRow.dataset.widget);
      ev.preventDefault();
      return;
    }
    if (ev.key === "Delete") command("delete");
    if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(ev.key)) {
      ev.preventDefault();
      command("nudge", { keysym: ev.key.replace("Arrow", ""), state: ev.shiftKey ? 1 : 0 });
    }
  });

  // --- Workspace layout: splitters, collapse, zoom, persistence ---
  const workspace = $("workspace");
  let workspaceLayout = {
    layout_version: 2,
    theme: "dark",
    left_width: 240,
    right_width: 300,
    left_collapsed: false,
    right_collapsed: false,
    zoom: 100,
    zoom_mode: "fit",
    drawer_open: false,
    drawer_panel: "issues",
    drawer_height: 240,
    page_panel_collapsed: false,
    page_panel_height: 260,
  };
  window.__workspaceLayout = workspaceLayout;
  let layoutSaveTimer = null;
  let layoutSavePending = false;
  let layoutSaveSequence = 0;
  let pagePanelApplied = false;

  function applyWorkspaceLayout(layout) {
    if (!layout || !workspace) return;
    // Background preview/build updates may still contain the previous layout.
    // Keep the user's local gesture until its settings write is acknowledged.
    if (layout !== workspaceLayout && layoutSavePending) return;
    let incomingVersion = Number(layout.layout_version || 1);
    if (!Number.isFinite(incomingVersion)) incomingVersion = 1;
    if (incomingVersion < 2) {
      // A pre-v2 host may still send the old 480px/hidden-inspector layout.
      // Migrate it in the browser as well, so the panel is usable even before
      // the desktop host has persisted its normalized settings.
      layout = Object.assign({}, layout, {
        layout_version: 2,
        left_width: 240,
        right_width: 300,
        left_collapsed: false,
        right_collapsed: false,
        drawer_open: false,
        drawer_panel: "issues",
        drawer_height: 240,
      });
    }
    const pagePanelChanged = !pagePanelApplied || workspaceLayout.page_panel_height !== layout.page_panel_height ||
      workspaceLayout.page_panel_collapsed !== layout.page_panel_collapsed;
    workspaceLayout = Object.assign(workspaceLayout, layout);
    const theme = workspaceLayout.theme === "light" ? "light" : "dark";
    if (document.documentElement.dataset.theme !== theme) {
      document.documentElement.dataset.theme = theme;
      $("workspace-theme").value = theme;
      window.chrome?.webview?.postMessage({ type: "host_control", name: "workspace_theme", theme });
    }
    workspaceLayout.layout_version = 2;
    workspaceLayout.left_width = Math.max(200, Math.min(360, Number(workspaceLayout.left_width) || 240));
    workspaceLayout.right_width = Math.max(280, Math.min(440, Number(workspaceLayout.right_width) || 300));
    if (pagePanel && pagePanelChanged) {
      pagePanel.applyState({ collapsed: !!workspaceLayout.page_panel_collapsed, height: Number(workspaceLayout.page_panel_height) || 260 });
      pagePanelApplied = true;
    }
    const left = $("left");
    const right = $("right");
    if (left) left.style.width = Math.max(200, Math.min(360, Number(workspaceLayout.left_width) || 240)) + "px";
    if (right) right.style.width = Math.max(280, Math.min(440, Number(workspaceLayout.right_width) || 300)) + "px";
    workspace.classList.toggle("left-collapsed", !!workspaceLayout.left_collapsed);
    workspace.classList.toggle("right-collapsed", !!workspaceLayout.right_collapsed);
    const zoomMode = $("zoom-mode");
    const zoomPct = $("zoom-pct");
    if (zoomMode) zoomMode.value = workspaceLayout.zoom_mode || "fit";
    if (zoomPct) {
      zoomPct.value = String(workspaceLayout.zoom || 100);
      zoomPct.disabled = (workspaceLayout.zoom_mode || "fit") === "fit";
      $("manual-zoom").hidden = zoomPct.disabled;
    }
    if (incomingVersion < 2) persistWorkspaceLayout();
    if (window.CanvasRenderer && typeof window.CanvasRenderer.setZoom === "function") {
      window.CanvasRenderer.setZoom(workspaceLayout.zoom_mode === "fit" ? "fit" : (Number(workspaceLayout.zoom) || 100) / 100);
    }
    const drawer = $("bottom-drawer");
    if (drawer) {
      const maxHeight = Math.max(160, Math.floor(window.innerHeight * 0.5));
      const height = Math.max(160, Math.min(maxHeight, Number(workspaceLayout.drawer_height) || 240));
      drawer.style.height = height + "px";
      drawer.hidden = !workspaceLayout.drawer_open;
      const tab = drawer.querySelector('.side-tabs[data-group="bottom"] [data-panel="' + (workspaceLayout.drawer_panel || "issues") + '"]');
      if (tab) {
        drawer.querySelectorAll('[data-panel]').forEach((item) => {
          const active = item.dataset.panel === workspaceLayout.drawer_panel;
          if (item.matches('button')) item.classList.toggle('on', active);
          else item.classList.toggle('is-open', active);
        });
      }
    }
  }

  function persistWorkspaceLayout() {
    clearTimeout(layoutSaveTimer);
    const sequence = ++layoutSaveSequence;
    layoutSavePending = true;
    layoutSaveTimer = setTimeout(async () => {
      layoutSaveTimer = null;
      const result = await commandAsync("set_workspace_layout", { workspace_layout: Object.assign({}, workspaceLayout) });
      if (sequence !== layoutSaveSequence) return;
      layoutSavePending = false;
      if (!result.ok) $("status").textContent = "布局设置保存失败：" + (result.error || "请重试");
    }, 150);
  }
  window.__persistWorkspaceLayout = persistWorkspaceLayout;
  $("workspace-theme").addEventListener("change", (event) => {
    workspaceLayout.theme = event.target.value;
    applyWorkspaceLayout(workspaceLayout);
    persistWorkspaceLayout();
  });

  function bindSplitter(el, side) {
    if (!el) return;
    el.addEventListener("pointerdown", (ev) => {
      ev.preventDefault();
      const startX = ev.clientX;
      const startW = side === "left"
        ? ($("left") ? $("left").getBoundingClientRect().width : 280)
        : ($("right") ? $("right").getBoundingClientRect().width : 300);
      let raf = 0;
      const onMove = (moveEv) => {
        const dx = moveEv.clientX - startX;
        if (side === "left") {
          workspaceLayout.left_width = Math.max(200, Math.min(360, Math.round(startW + dx)));
        } else {
          workspaceLayout.right_width = Math.max(280, Math.min(440, Math.round(startW - dx)));
        }
        if (!raf) raf = window.requestAnimationFrame(() => { raf = 0; applyWorkspaceLayout(workspaceLayout); });
      };
      const onUp = () => {
        if (raf) { window.cancelAnimationFrame(raf); raf = 0; applyWorkspaceLayout(workspaceLayout); }
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        persistWorkspaceLayout();
      };
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    });
  }
  bindSplitter($("splitter-left"), "left");
  bindSplitter($("splitter-right"), "right");
  if ($("bottom-drawer-resizer")) {
    $("bottom-drawer-resizer").addEventListener("pointerdown", (ev) => {
      ev.preventDefault();
      const startY = ev.clientY;
      const startH = Number(workspaceLayout.drawer_height) || 240;
      let raf = 0;
      const onMove = (moveEv) => {
        const maxHeight = Math.max(160, Math.floor(window.innerHeight * 0.5));
        workspaceLayout.drawer_height = Math.max(160, Math.min(maxHeight, Math.round(startH - (moveEv.clientY - startY))));
        if (!raf) raf = window.requestAnimationFrame(() => { raf = 0; applyWorkspaceLayout(workspaceLayout); });
      };
      const onUp = () => {
        if (raf) { window.cancelAnimationFrame(raf); raf = 0; applyWorkspaceLayout(workspaceLayout); }
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        persistWorkspaceLayout();
      };
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    });
  }

  function updateNarrowMode() {
    if (!workspace) return;
    const narrow = window.innerWidth <= 1199;
    const veryNarrow = window.innerWidth <= 959;
    workspace.classList.toggle("auto-narrow", narrow);
    workspace.classList.toggle("auto-narrow-right", veryNarrow);
    $("drawer-left").hidden = !narrow;
    $("drawer-right").hidden = !veryNarrow;
    $("btn-properties").hidden = veryNarrow;
    $("btn-toggle-left").hidden = narrow;
    $("btn-toggle-right").hidden = veryNarrow;
    if (!narrow) workspace.classList.remove("drawer-left-open");
    if (!veryNarrow) workspace.classList.remove("drawer-right-open");
    syncDrawerButtons();
    positionWidgetPicker();
  }
  function syncDrawerButtons() {
    for (const side of ["left", "right"]) {
      $("drawer-" + side).setAttribute("aria-expanded", String(workspace.classList.contains("drawer-" + side + "-open")));
    }
  }
  window.addEventListener("resize", updateNarrowMode);
  updateNarrowMode();
  applyWorkspaceLayout(workspaceLayout);

  if ($("btn-toggle-left")) {
    $("btn-toggle-left").addEventListener("click", () => {
      workspaceLayout.left_collapsed = !workspaceLayout.left_collapsed;
      applyWorkspaceLayout(workspaceLayout);
      persistWorkspaceLayout();
    });
  }
  if ($("btn-toggle-right")) {
    $("btn-toggle-right").addEventListener("click", () => {
      workspaceLayout.right_collapsed = !workspaceLayout.right_collapsed;
      applyWorkspaceLayout(workspaceLayout);
      persistWorkspaceLayout();
    });
  }
  function showProperties(field) {
      workspaceLayout.right_collapsed = false;
      applyWorkspaceLayout(workspaceLayout);
      // On narrow screens the inspector is a mutually-exclusive drawer.
      if (workspace.classList.contains("auto-narrow-right")) {
        workspace.classList.remove("drawer-left-open");
        workspace.classList.add("drawer-right-open");
        syncDrawerButtons();
      }
      persistWorkspaceLayout();
      const props = $("props-pane");
      if (props && !props.hidden) {
        const defaultFocus = lastUiState?.run_mode ? "inspector-edit" :
          $("component-summary-name").hidden ? "component-summary-copy" : "component-summary-name";
        const target = typeof field === "string" ? $("props").elements[field] : field || $(defaultFocus);
        if (field && target) {
          target.closest("details").open = true;
          target.scrollIntoView({ block: "nearest" });
        }
        target?.focus();
      }
  }
  if ($("drawer-left")) {
    $("drawer-left").addEventListener("click", () => {
      const open = !workspace.classList.contains("drawer-left-open");
      workspace.classList.toggle("drawer-left-open", open);
      if (open) workspace.classList.remove("drawer-right-open");
      syncDrawerButtons();
    });
  }
  if ($("drawer-right")) {
    $("drawer-right").addEventListener("click", () => {
      const open = !workspace.classList.contains("drawer-right-open");
      workspace.classList.toggle("drawer-right-open", open);
      if (open) workspace.classList.remove("drawer-left-open");
      syncDrawerButtons();
    });
  }
  if ($("zoom-mode")) {
    $("zoom-mode").addEventListener("change", () => {
      workspaceLayout.zoom_mode = $("zoom-mode").value;
      applyWorkspaceLayout(workspaceLayout);
      persistWorkspaceLayout();
    });
  }
  if ($("zoom-pct")) {
    $("zoom-pct").addEventListener("change", () => {
      let z = Number($("zoom-pct").value) || 100;
      z = Math.max(25, Math.min(400, z));
      workspaceLayout.zoom = z;
      workspaceLayout.zoom_mode = "manual";
      applyWorkspaceLayout(workspaceLayout);
      persistWorkspaceLayout();
    });
  }

  function updateCommandContext() {
    const state = lastUiState;
    const count = state?.selected_ids?.length || 0;
    const selection = count > 1 ? "已选 " + count + " 个控件" : count ? widgetTypeLabel(state.selected_widget) + " · " + state.selected_ids[0] : "未选中控件";
    $("command-context").textContent = state ? `LVGL ${state.lvgl_release}　/　${state.run_mode ? "交互预览" : "编辑"}　/　${selection}` : "正在载入工程…";
  }

  function openCommandPalette() {
    const palette = $("command-palette");
    if (!commandPaletteController) commandPaletteController = window.CommandRegistry.bindPalette(palette, editorCommands);
    updateCommandContext();
    commandPaletteController.open();
  }
  $("command-close").addEventListener("click", () => commandPaletteController.close());
  $("command-palette").querySelectorAll("[data-query]").forEach((example) => {
    example.addEventListener("click", () => {
      const input = $("command-palette").querySelector("input");
      input.value = example.dataset.query;
      input.dispatchEvent(new Event("input"));
      input.focus();
    });
  });

  window.CanvasBridgeClient.onUiState = function (next) {
    if (next && next.workspace_layout && fieldsChanged(lastUiState, next, "workspace_layout")) {
      applyWorkspaceLayout(next.workspace_layout);
    }
    applyState(next);
  };

  // v2 command responses are independent of UI projection updates.  Keep the
  // legacy command_result field in ui_state as a fallback for older hosts.
  window.CanvasBridgeClient.onCommandResult = function (result) {
    if (result && result.capability_catalog) capabilityCatalog = result.capability_catalog;
    resolveCommandResult(result);
  };

  window.CanvasBridgeClient.onHostEvent = function (message) {
    if (!message) return;
    if (message.name === "close_request") {
      handleCloseRequest(String(message.request_id || ""));
    }
  };
})();
