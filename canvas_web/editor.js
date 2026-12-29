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
    "event_property", "event_value", "event_callback", "event_transition", "event_duration",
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
  let capabilityCatalog = null;
  let issueFilter = { error: true, warning: true, info: true };
  let latestIssues = [];
  let compileFindings = [];
  let knownPages = [];
  let treeExpanded = {};
  let treeFilter = "";
  let treeSearchRaf = 0;
  let treeScopeKey = "page:main";
  let treeDocumentRevision = null;
  let pageFilter = "";
  let recentWidgetTypes = [];
  try { recentWidgetTypes = JSON.parse(window.localStorage.getItem("agent_gui_recent_widgets") || "[]"); } catch (_err) { recentWidgetTypes = []; }
  let propertyGroupState = {};
  try { propertyGroupState = JSON.parse(window.localStorage.getItem("agent_gui_property_groups") || "{}"); } catch (_err) { propertyGroupState = {}; }
  let lastTreeWidgets = [];
  let treeSelectedIds = [];
  let treeSelection = new Set();
  let lastTreeStructureKey = "";
  let lastTreeFilter = "";
  let treeExpandedVersion = 0;
  let lastTreeExpandedVersion = -1;
  let dslUserEdited = false;
  let dslSyncedRevision = -1;
  let codeRefreshTimer = 0;
  let valueSourcesRaf = 0;
  let latestRevision = -1;
  let lastUiState = null;
  let codeFiles = {};
  let codeRequest = null;
  let bindingWizardState = null;
  let lastScenarioDocument = null;
  let scenarioReplayTimer = 0;
  let scenarioReplayPaused = false;
  let scenarioReplayStartedAt = 0;
  const editSession = window.EditSession.create({
    needsFlush: () => !!(pendingPropertyPatch || propertyInflight.length || composingProperty || $("props").querySelector('[aria-invalid="true"]')),
    validate: () => composingProperty || $("props").querySelector('[aria-invalid="true"]')
      ? { ok: false, error: "请先完成输入并修正无效属性", property_error: true } : null,
    commit: commitPendingProperty,
    hasPending: () => !!pendingPropertyPatch,
    getInflight: () => propertyInflight.slice(),
    // Declared further down with the preview controller; resolve it when a failure happens.
    onFailure: (result) => reportEditFailure(result),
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
    sendIntent(intent) {
      const bridge = window.CanvasBridgeClient;
      bridge.sendIntent(intent);
      // Only prepare rows after any pending edit has cleared and the click
      // has actually been sent. The projection still owns selection/scroll.
      const context = intent.selection_context;
      if (intent.type === "select" && intent.ids?.length === 1 && context && !context.edit_scope
          && lastUiState?.current_page === context.page && !lastUiState.edit_scope
          && context.run_epoch === bridge.options.run_epoch && context.asset_context_token === bridge.options.asset_context_token) {
        safeRender("控件树", () => $("widget-tree")?.__virtualTree?.prepareSelection(intent.ids));
      }
    },
  });
  window.CanvasBridgeClient.intentDispatcher = (intent) => commandClient.intent(intent);

  // The kernel sends generated code one file at a time: the panel shows one, and
  // the whole set is often megabytes of image and font arrays.
  function requestCodeFile(name) {
    return commandAsync("request_code", { file: name || "" });
  }

  function refreshCode() {
    if ($("bottom-drawer").hidden || !$("bottom-drawer").querySelector('[data-panel="code"].is-open')) return;
    if (codeRequest || Number($("code").dataset.revision) === latestRevision) return;
    const requestedRevision = latestRevision;
    const view = $("code");
    const select = $("code-file");
    const wanted = select.value || "";
    // Generation takes a moment; say so instead of leaving the first view empty.
    const firstLoad = view.dataset.revision === undefined;
    if (firstLoad) {
      view.classList.add("is-placeholder");
      view.textContent = "正在生成代码…";
    }
    codeRequest = requestCodeFile(wanted).then(async (result) => {
      if (result && result.ok === false && firstLoad) {
        view.textContent = "暂时无法生成代码：" + (result.error || "请查看「问题」页签");
        return;
      }
      if (!result || result.ok === false || Number(result.revision) !== latestRevision) return;
      // Contents fetched for this revision; an older kernel sends every file at once.
      codeFiles = Object.assign({}, result.files || { "preview.c": result.code || "" });
      const names = Array.isArray(result.names) ? result.names : Object.keys(codeFiles);
      select.replaceChildren(...names.map((name) => new Option(name, name)));
      const chosen = names.includes(wanted)
        ? wanted
        : window.EditorExportDialog.preferredCodeFile(names, lastUiState && lastUiState.current_page);
      select.value = chosen;
      if (chosen && !Object.prototype.hasOwnProperty.call(codeFiles, chosen)) {
        const more = await requestCodeFile(chosen);
        if (!more || more.ok === false || Number(more.revision) !== Number(result.revision)) return;
        Object.assign(codeFiles, more.files || {});
      }
      view.classList.remove("is-placeholder");
      if (!$("bottom-drawer").hidden) view.textContent = codeFiles[chosen] || "";
      view.dataset.revision = String(result.revision);
    }).finally(() => {
      codeRequest = null;
      if (requestedRevision !== latestRevision) window.setTimeout(refreshCode, 300);
    });
  }
  const { CONTAINER_TYPES, WIDGET_TYPE_LABELS, WIDGET_ICONS, WIDGET_USES, widgetCategory, widgetTypeLabel, workbenchIcon } = window.EditorWidgetCatalog;

  function currentTreeScopeKey(next) {
    if (next && next.edit_scope && next.edit_scope.kind === "component") {
      return "component:" + (next.edit_scope.name || "");
    }
    return "page:" + ((next && next.current_page) || "main");
  }

  const { setHighlightedText, createTreeSearch, collectVisibleTreeIds,
    treeStructureKey, needsTreeReveal, updateTreeSelectionOnly, mountWidgetRows } = window.EditorWidgetTreeView;
  const treeSearch = createTreeSearch();

  function treeSelectionPayload(ids) {
    const bridge = window.CanvasBridgeClient;
    return { ids, selection_context: bridge.selectionContext(bridge.uiProjection?.options) };
  }

  function renderWidgetTree(next) {
    const host = $("widget-tree");
    if (!host) return;
    const scope = currentTreeScopeKey(next);
    const scopeChanged = scope !== treeScopeKey || (next.document_open_revision != null &&
      next.document_open_revision !== treeDocumentRevision);
    if (scopeChanged) {
      if (treeSearchRaf) window.cancelAnimationFrame(treeSearchRaf);
      treeSearchRaf = 0;
      treeDocumentRevision = next.document_open_revision ?? treeDocumentRevision;
      treeScopeKey = scope;
      treeSearch.reset();
      treeExpanded = {};
      treeFilter = "";
      lastTreeStructureKey = "";
      if ($("widget-search")) $("widget-search").value = "";
    }
    const nextWidgets = next.widgets || [];
    const ids = next.selected_ids || [];
    // Typing should not clear an unmatched query just because a widget was
    // already selected. A new canvas selection outside the results should.
    const reveal = treeFilter === lastTreeFilter && host.__treeRows?.length < nextWidgets.length &&
      needsTreeReveal(host.__treeRows, ids, treeSelection);
    if (treeFilter && reveal) {
      treeFilter = "";
      $("widget-search").value = "";
    }
    const filterChanged = treeFilter !== lastTreeFilter;
    if (!filterChanged && !reveal
        && treeExpandedVersion === lastTreeExpandedVersion
        && lastTreeStructureKey
        && host.__treeRows
        && (nextWidgets === lastTreeWidgets || (!treeFilter && host.__virtualTree?.refreshFlatRows(nextWidgets)))) {
      if (nextWidgets !== lastTreeWidgets) {
        // Invalidate the old serialized contents before a later structural rebuild.
        lastTreeStructureKey = "updated";
        lastTreeWidgets = nextWidgets;
        treeSearch.reset();
      }
      treeSelectedIds = Array.isArray(next.selected_ids) ? next.selected_ids.slice() : [];
      treeSelection = new Set(treeSelectedIds);
      updateTreeSelectionOnly(host, treeSelectedIds);
      return;
    }
    // Read the viewport before touching the DOM. Search results have their
    // own scroll position; leaving search restores the original list.
    const viewport = host.__virtualTree?.viewport ?? { height: host.clientHeight, top: host.scrollTop };
    const filter = String(treeFilter || "").trim().toLowerCase();
    const view = treeSearch.project(nextWidgets, filter, filterChanged, treeExpanded, scopeChanged ? 0 : viewport.top);
    const { forest, scrollTop } = view;
    treeExpanded = view.expanded;
    lastTreeWidgets = nextWidgets;
    lastTreeFilter = treeFilter;
    lastTreeExpandedVersion = treeExpandedVersion;
    if (view.rebuilt) {
      const count = String(lastTreeWidgets.length);
      if ($("tree-count").textContent !== count) $("tree-count").textContent = count;
      host.classList.toggle("has-branches", !forest.flat);
      $("widget-tree-expand").hidden = forest.flat;
      $("widget-tree-collapse").hidden = forest.flat;
    }
    const expanded = Object.assign({}, treeExpanded);
    const visibility = filter && !forest.flat ? collectVisibleTreeIds(forest, filter, expanded) : null;
    treeSelectedIds = ids;
    const selected = treeSelection = new Set(treeSelectedIds);
    // Expand ancestors of the selected item on a full rebuild.
    selected.forEach((id) => {
      let cur = forest.byId[id];
      while (cur && cur.parent && forest.byId[cur.parent]) {
        expanded[cur.parent] = true;
        treeExpanded[cur.parent] = true;
        cur = forest.byId[cur.parent];
      }
    });
    // A changed query always changes the projection. No need to serialize
    // every row just to compare two keys known to differ.
    const structKey = filterChanged ? "updated" : treeStructureKey(lastTreeWidgets, filter, expanded);
    if (!filterChanged && structKey === lastTreeStructureKey && host.querySelector(".widget-tree-row")) {
      updateTreeSelectionOnly(host, next.selected_ids || []);
      return;
    }
    lastTreeStructureKey = structKey;
    const flatList = forest.flat && !filter;
    function renderRow({ widget, depth }) {
      const kids = forest.children[widget.id] || [];
      const row = document.createElement("div");
      row.className = "widget-tree-row" + (treeSelection.has(widget.id) ? " active" : "");
      if (widget.visible === false) row.classList.add("is-hidden-node");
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
          treeExpandedVersion += 1;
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
      const identity = document.createElement("span");
      identity.className = "tree-identity";
      const detail = document.createElement("span");
      detail.className = "tree-detail";
      label.append(identity, detail);
      function bindWidget(item) {
        widget = item;
        row.dataset.widget = widget.id;
        const typeLabel = widgetTypeLabel(widget);
        const textBit = widget.text ? " · " + String(widget.text).slice(0, 24) : "";
        const description = " · " + typeLabel + textBit;
        if (!filter && identity.firstChild && detail.firstChild) {
          identity.firstChild.data = widget.id;
          if (detail.firstChild.data !== description) detail.firstChild.data = description;
        } else {
          setHighlightedText(identity, widget.id, filter);
          setHighlightedText(detail, description, filter);
        }
        label.title = (widget.id || "") + " · " + (widget.type || "") + (typeLabel ? " / " + typeLabel : "") + textBit;
      }
      bindWidget(widget);
      const actions = document.createElement("span");
      actions.className = "widget-tree-actions";
      function addAction(icon, title, patch) {
        const button = document.createElement("button");
        button.type = "button";
        button.append(workbenchIcon(icon));
        button.title = title + widget.id;
        button.setAttribute("aria-label", button.title);
        button.addEventListener("click", async (ev) => {
          ev.stopPropagation();
          const selection = treeSelectionPayload([widget.id]);
          const flushed = await flushPendingEdits();
          if (!flushed.ok) return;
          const result = await commandAsync("select", selection);
          if (result?.ok === false) return;
          await commandAsync("apply_properties", Object.assign(capturePropertyTarget(widget.id), {
            target_page: next.current_page, target_ids: [widget.id], patch,
          }));
        });
        actions.appendChild(button);
      }
      // Match the three ways a row's action strip becomes visible in CSS.
      // Most rows in a virtual window never need either SVG or its handlers.
      function showActions() {
        if (actions.firstChild) return;
        const hidden = widget.visible === false;
        addAction(hidden ? "eye-off" : "eye", hidden ? "显示 " : "隐藏 ", { visible: hidden });
        addAction(widget.locked ? "lock" : "unlock", widget.locked ? "解锁 " : "锁定 ", { locked: !widget.locked });
      }
      if (!host.__virtualTree || treeSelection.has(widget.id)) showActions();
      else {
        row.__showActions = showActions;
        row.addEventListener("pointerenter", showActions, { once: true });
        row.addEventListener("focusin", showActions, { once: true });
        if (flatList) {
          // No tree branches or search markup. Keep the icon and listeners
          // only while their semantics match, and never retarget a button.
          row.__canReuse = item => !actions.firstChild
            && !row.matches(":focus-within, :hover, .is-tree-dragging, .drop-before, .drop-after, .drop-inside")
            && item.type === widget.type && item.locked === widget.locked && item.visible === widget.visible
            && item.data_bound === widget.data_bound && item.native_mp4 === widget.native_mp4;
          row.__bindWidget = bindWidget;
        }
      }
      row.dataset.category = widgetCategory(widget);
      row.append(toggle, workbenchIcon(WIDGET_ICONS[widget.native_mp4 ? "video" : widget.type] || "widget"), label, actions);
      row.addEventListener("click", (ev) => {
        const ids = treeSelectedIds;
        if (ev.ctrlKey || ev.metaKey) {
          const set = new Set(ids);
          if (set.has(widget.id)) set.delete(widget.id);
          else set.add(widget.id);
          command("select", treeSelectionPayload(Array.from(set)));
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
            command("select", treeSelectionPayload(order.slice(lo, hi + 1)));
            return;
          }
        }
        void commandAsync("select", treeSelectionPayload([widget.id]));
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
      if (window.EditorWidgetTreeOps && typeof window.EditorWidgetTreeOps.attachTreeRowDragDrop === "function") {
        window.EditorWidgetTreeOps.attachTreeRowDragDrop(row, widget, {
          getWidget: () => widget,
          containerTypes: CONTAINER_TYPES,
          getWidgetsById: () => new Map(lastTreeWidgets.map((item) => [item.id, item])),
          isEditEnabled: () => !editUnavailable(),
          onReparent: (payload) => { void commandAsync("reparent_widget", payload); },
        });
      }
      return row;
    }
    const rows = view.rows || [];
    function appendRow(widget, depth) {
      if (visibility && !visibility.matched.has(widget.id) && !visibility.keepAncestors.has(widget.id)) return;
      rows.push({ widget, depth });
      const kids = forest.children[widget.id] || [];
      if (kids.length && expanded[widget.id] !== false) {
        kids.forEach((child) => appendRow(child, depth + 1));
      }
    }
    if (!forest.flat) forest.roots.forEach((root) => appendRow(root, 0));
    if (window.EditorWidgetTreeOps && typeof window.EditorWidgetTreeOps.attachTreeRootDrop === "function") {
      window.EditorWidgetTreeOps.attachTreeRootDrop(host, {
        isEditEnabled: () => !editUnavailable(),
        onReparent: (payload) => { void commandAsync("reparent_widget", payload); },
      });
    }
    mountWidgetRows(host, rows, renderRow, scrollTop, treeSelectedIds, viewport, flatList);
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
    if (name === "issues") refreshIssues(latestIssues);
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

  const commandDispatch = window.EditorCommandDispatch.createCommandDispatch({
    commandClient,
    getDesktopFileIo: () => desktopFileIo,
    getLastUiState: () => lastUiState,
    getAppElement: () => (typeof $ === "function" ? $("app") : null),
  });
  const isFileDialogCommand = commandDispatch.isFileDialogCommand;
  const commandAsync = commandDispatch.commandAsync;

  const fileDialogs = window.EditorFileDialogs.createFileDialogs({
    $,
    document,
    getDesktopFileIo: () => desktopFileIo,
    getLastUiState: () => lastUiState,
    flushPendingEdits: () => flushPendingEdits(),
    commandAsync,
    showToast: (msg, level) => showToast(msg, level),
    onDslSaved: () => {
      dslUserEdited = false;
      syncDslEditor();
    },
  });
  const askConfirm = fileDialogs.askConfirm;
  const handleExternalConflict = fileDialogs.handleExternalConflict;
  const saveProject = fileDialogs.saveProject;
  async function handleCloseRequest(requestId) {
    if (!requestId) return;
    // A close can arrive before the wheel's next frame or the settings debounce.
    flushWheelZoom();
    let result;
    do {
      result = await flushWorkspaceLayout();
    } while (layoutSaveTimer !== null);
    if (result && !result.ok) {
      const choice = await askConfirm("布局设置保存失败",
        (result.error ? result.error + "\n" : "") + "继续退出将丢失本次布局调整。工程修改仍会单独确认。",
        [
          { label: "返回编辑器", value: "cancel", primary: true },
          { label: "继续退出", value: "continue" },
        ]);
      if (choice !== "continue") {
        window.chrome?.webview?.postMessage({ type: "host_control", name: "close_cancelled", request_id: requestId });
        return;
      }
    }
    await fileDialogs.handleCloseRequest(requestId);
  }

  const issuesPanel = window.EditorIssuesPanel.createIssuesPanel({
    $,
    document,
    getLastUiState: () => lastUiState,
    isConfirmOpen: () => fileDialogs.isConfirmOpen(),
    askConfirm,
    commandAsync,
    normalizeIssueLevel: (item) => normalizeIssueLevel(item),
    getIssueFilter: () => issueFilter,
    openIssuesPanel: () => openIssuesPanel(),
    onLatestIssues: (list) => { latestIssues = list; },
  });
  const renderLegacyAssets = issuesPanel.renderLegacyAssets;
  const migrateLegacyAssets = issuesPanel.migrateLegacyAssets;
  const renderIssues = issuesPanel.renderIssues;
  const refreshIssues = issuesPanel.refreshIssues;

  const exportDialog = window.EditorExportDialog.createExportDialog({
    $,
    document,
    getLastUiState: () => lastUiState,
    getDslUserEdited: () => dslUserEdited,
    onDslSaved: () => {
      dslUserEdited = false;
      syncDslEditor();
    },
    flushPendingEdits: () => flushPendingEdits(),
    commandAsync,
    askConfirm,
    showToast: (msg, level) => showToast(msg, level),
    openIssuesPanel: () => openIssuesPanel(),
    renderIssues,
    getCompileFindings: () => compileFindings,
    setCompileFindings: (items) => { compileFindings = items; },
  });
  const sdkOptions = exportDialog.sdkOptions;
  const generateProject = exportDialog.generateProject;
  const regenerateLast = exportDialog.regenerateLast;

  async function openRecentProject(path) {
    if (!path) return { ok: false, cancelled: true };
    if (!(await ensureSavedOrDiscard("打开最近工程前请处理未保存修改。"))) return { ok: false, cancelled: true };
    return commandAsync("open_recent", { path, discard: true });
  }

  function showToast(message, level = "info") {
    const text = String(message || "").trim();
    const host = $("toast-host");
    if (!text || !host) return;
    const item = document.createElement("div");
    item.className = "toast-item is-" + level;
    const body = document.createElement("span");
    body.textContent = text;
    const close = document.createElement("button");
    close.type = "button";
    close.setAttribute("aria-label", "关闭提示");
    close.textContent = "×";
    const dismiss = () => { if (item.parentNode) item.remove(); };
    close.addEventListener("click", dismiss);
    item.append(body, close);
    host.appendChild(item);
    while (host.children.length > 4) host.firstElementChild.remove();
    window.setTimeout(dismiss, level === "error" ? 6500 : 3500);
  }

  function safeRender(label, fn) {
    try {
      fn();
    } catch (err) {
      const detail = err && err.message ? err.message : String(err);
      console.error("[panel:" + label + "]", err);
      if ($("status")) $("status").textContent = label + "刷新失败: " + detail;
    }
  }

  const guidance = window.WorkspaceGuidance.create({
    $, state: () => lastUiState, snapshot: () => window.CanvasBridgeClient.snapshot,
    send: commandAsync, execute: id => editorCommands.execute(id), flush: flushPendingEdits, notify: showToast,
  });
  let welcomeDismissed = false;
  function shouldShowWelcomeOnStart(state) {
    if (welcomeDismissed) return false;
    try {
      const params = new URLSearchParams(window.location.search || "");
      if (params.get("automation")) return false;
    } catch (_err) {}
    const pref = state && state.workspace_layout && typeof state.workspace_layout.show_welcome === "boolean"
      ? state.workspace_layout.show_welcome
      : workspaceLayout.show_welcome;
    return pref !== false;
  }
  function closeWelcome() {
    welcomeDismissed = true;
    const el = $("welcome-overlay");
    if (el) el.hidden = true;
  }
  function openWelcome(state) {
    const el = $("welcome-overlay");
    if (!el) return;
    renderWelcomeContent(state || lastUiState);
    el.hidden = false;
    ($("welcome-guide").disabled ? $("welcome-open") : $("welcome-guide")).focus();
  }
  function renderWelcomeContent(state) {
    guidance.welcome(state || {});
    const startersHost = $("welcome-starters");
    if (startersHost && state && Array.isArray(state.project_starters)) {
      startersHost.replaceChildren(...state.project_starters.map((starter) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.textContent = starter.label;
        btn.addEventListener("click", async () => {
          closeWelcome();
          if (!(await ensureSavedOrDiscard("新建前请处理未保存修改。"))) return;
          await commandAsync("new_project", { discard: true, starter: starter.id });
        });
        return btn;
      }));
    }
    const recentHost = $("welcome-recent-list");
    if (recentHost) {
      const items = (state && Array.isArray(state.recent_projects)) ? state.recent_projects : [];
      if (!items.length) {
        const empty = document.createElement("p");
        empty.className = "welcome-recent-empty";
        empty.textContent = "暂无最近打开的工程，可新建模板或打开已有 JSON 工程。";
        recentHost.replaceChildren(empty);
      } else {
        recentHost.replaceChildren(...items.slice(0, 8).map((item) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "welcome-recent-item";
          btn.title = item.path;
          const nameEl = document.createElement("span");
          nameEl.className = "welcome-recent-name";
          nameEl.textContent = item.name || item.path;
          const pathEl = document.createElement("span");
          pathEl.className = "welcome-recent-path";
          pathEl.textContent = item.path;
          btn.append(nameEl, pathEl);
          btn.addEventListener("click", async () => {
            closeWelcome();
            await openRecentProject(item.path);
          });
          return btn;
        }));
      }
    }
    const toggle = $("welcome-show-on-start");
    if (toggle) {
      const pref = state && state.workspace_layout && typeof state.workspace_layout.show_welcome === "boolean"
        ? state.workspace_layout.show_welcome
        : workspaceLayout.show_welcome;
      toggle.checked = pref !== false;
    }
  }
  if ($("welcome-dismiss")) $("welcome-dismiss").addEventListener("click", closeWelcome);
  if ($("welcome-open")) $("welcome-open").addEventListener("click", async () => { closeWelcome(); await openProject(); });
  if ($("welcome-example")) $("welcome-example").addEventListener("click", async () => { closeWelcome(); await loadExample(); });
  $("welcome-guide").addEventListener("click", () => { closeWelcome(); void editorCommands.execute("getting-started"); });
  $("welcome-sdk").addEventListener("click", () => { closeWelcome(); void editorCommands.execute("install-native-sdk"); });
  if ($("welcome-show-on-start")) {
    $("welcome-show-on-start").addEventListener("change", (ev) => {
      workspaceLayout.show_welcome = !!ev.target.checked;
      persistWorkspaceLayout(true);
    });
  }

  function renderRecentProjects(items) {
    const host = $("recent-projects-menu");
    if (!host) return;
    const list = Array.isArray(items) ? items : [];
    host.innerHTML = "";
    host.hidden = !list.length;
    if (!list.length) return;
    const label = document.createElement("span");
    label.className = "menu-label";
    label.textContent = "最近工程";
    host.appendChild(label);
    list.slice(0, 8).forEach((entry) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = entry.name || entry.path;
      btn.title = entry.path || "";
      btn.addEventListener("click", () => { void openRecentProject(entry.path); });
      host.appendChild(btn);
    });
  }

  function resolveCommandResult(result) {
    return commandClient.resolveCommandResult(result);
  }

  function updateFileTitle(next, previous) {
    if (!fieldsChanged(previous, next, "dirty", "desktop_file_io", "launch_mode", "debug_notice", "document_title", "document_path")) {
      $("file-title")?.classList.toggle("is-dirty", !!(editorDirty || dslUserEdited));
      return;
    }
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

  async function ensureSavedOrDiscard(reason, force = false) {
    if (!force && !hasUnsavedLocalEdits()) return true;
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

  async function openProject() {
    if (!(await ensureSavedOrDiscard("打开前请处理未保存修改。"))) return;
    if (desktopFileIo) {
      const openPayload = { discard: true };
      if (lastUiState && lastUiState.document_path) {
        const parts = String(lastUiState.document_path).replace(/\\/g, "/").split("/");
        parts.pop();
        openPayload.initial_dir = parts.join("/");
      }
      const result = await commandAsync("open_file", openPayload);
      if (result && result.ok === false && !result.cancelled) {
        const msg = result.error || result.message || "打开工程失败";
        $("status").textContent = msg;
        if (typeof showToast === "function") showToast(msg, "error");
      }
      return;
    }
    $("file-open").click();
  }

  async function newProject() {
    const dialog = $("project-starter-dialog");
    const wizard = window.EditorProjectWizard;
    let payload = null;
    if (wizard && typeof wizard.openNewProjectWizard === "function") {
      payload = await wizard.openNewProjectWizard({
        dialog,
        starters: lastUiState.project_starters || [],
        boardTargets: lastUiState.board_targets || [],
        lvglReleases: (lastUiState.lvgl_targets || []).map((t) => t.release || t).filter(Boolean).length
          ? (lastUiState.lvgl_targets || []).map((t) => t.release || t)
          : ["9.5.0", "8.4.0"],
        defaultRelease: lastUiState.lvgl_release || "9.5.0",
      });
    } else {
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
      if (dialog.returnValue !== "cancel") payload = { discard: true, starter: dialog.returnValue };
    }
    if (!payload) return;
    if (!(await ensureSavedOrDiscard("新建前请处理未保存修改。"))) return;
    await commandAsync("new_project", payload);
  }

  async function loadExample() {
    if (!(await ensureSavedOrDiscard("加载示例前请处理未保存修改。"))) return;
    await commandAsync("open_example", { discard: true });
  }

  async function startGuide() {
    if (!(await ensureSavedOrDiscard("打开引导示例前，请先处理未保存的修改。"))) return;
    const result = await commandAsync("open_example", { discard: true, guide: true });
    if (result?.guide) {
      guidance.start(result.guide);
      await editorCommands.execute("focus");
    } else if (result?.ok) {
      showToast("此示例没有可用的引导按钮，可以直接编辑。", "info");
    }
    return result;
  }

  function showRecoverySessions(sessions) {
    const modal = $("recovery-modal");
    const list = $("recovery-list");
    if (!modal || !list || recoveryShown) return;
    if (!sessions || !sessions.length) return;
    recoveryShown = true;
    list.innerHTML = "";
    let recoveryBusy = false;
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
        if (recoveryBusy) return;
        recoveryBusy = true;
        restore.disabled = discard.disabled = true;
        const restoring = commandName === "restore_recovery";
        try {
          const payload = { session_id: item.session_id };
          if (restoring && hasUnsavedLocalEdits()) {
            if (!(await ensureSavedOrDiscard("恢复前请处理当前工程的未保存修改。"))) return;
            payload.discard = true;
          }
          let result = await commandAsync(commandName, payload);
          if (restoring && result.needs_confirm === "dirty" && !payload.discard) {
            // The backend may already have a new draft before the UI catches up.
            if (!(await ensureSavedOrDiscard("恢复前请处理当前工程的未保存修改。", true))) return;
            result = await commandAsync(commandName, { ...payload, discard: true });
          }
          if (result.ok && result.recovery_persisted !== false) {
            li.remove();
            if (!list.children.length) modal.hidden = true;
          } else {
            meta.textContent = result.error || "新草稿未能写入，原恢复副本已保留。";
          }
        } finally {
          recoveryBusy = false;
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
      document_open_revision: lastUiState?.document_open_revision,
      target_page: String(options.page || currentPageName() || ""),
      target_scope: scope && scope.kind === "component" ? String(scope.name || "") : "",
      target_widget_id: String(widgetId || ""),
      target_ids: (options.selected_ids || []).slice(),
    };
  }

  const colorPalette = $("color-palette");
  const hexColor = /^#[0-9a-f]{6}$/i;
  const resolveEditorColor = value => window.EditorColorPalette.resolveColor(value, window.CanvasBridgeClient.snapshot);
  const colorLabel = value => hexColor.test(value) ? value.toUpperCase() : value;
  let recentProjectColors = [];

  function rememberProjectColor(history, value) {
    const color = colorLabel(value);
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
      current: colorLabel(state.page_background), color: state.page_background,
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
    if (value) return resolveEditorColor(value) ? colorLabel(value) : "色值无效";
    return input.closest(".is-mixed") ? "混合值" : "主题默认";
  }

  function syncColorSwatch(input) {
    const swatch = input.parentElement.querySelector(".color-swatch");
    const color = describeColor(input);
    if (resolveEditorColor(color)) swatch.style.setProperty("--swatch", resolveEditorColor(color));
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
      color: resolveEditorColor(current) ? current : null,
      project: window.CanvasBridgeClient.snapshot,
      recentColors: recentProjectColors,
    }, (color) => {
      if (input.disabled || input.form.hidden || selection !== selectionContextKey(window.CanvasBridgeClient.options)) return;
      if (!input.closest(".is-mixed") && input.getAttribute("aria-invalid") !== "true" && colorLabel(input.value) === color) {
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
    if (/_color$/.test(name)) return raw === "" || resolveEditorColor(raw) ? { ok: true, value: raw } : { ok: false };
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
    let rejected = false;
    const tracked = trackPropertyCommit(
      commandAsync("apply_properties", Object.assign({
        patch: patch,
        interaction_id: propertyInteraction,
        property_sequence: sequence,
      }, target)).catch(error => ({ ok: false, error: String(error?.message || error) })).then((result) => {
        // A reply from an abandoned project must never requeue its values
        // into the next inspector, even when page and widget IDs match.
        if (target.document_open_revision !== lastUiState?.document_open_revision) return result;
        if (!result || result.ok === false || result.error) {
          // Never retry a rejected patch on every subsequent save, page
          // change or close. Keep only edits typed while this request ran.
          rejected = true;
          const message = result?.error || "属性提交失败";
          $("status").textContent = message;
          showToast(message);
          window.CanvasBridgeClient.requestFullSync?.();
        } else {
          for (const [, color] of changedColors) rememberProjectColor(colorHistory, color);
        }
        return result;
      })
    );
    if (tracked) tracked.then(() => {
      if (target.document_open_revision !== lastUiState?.document_open_revision) return;
      if (pendingPropertyPatch) window.setTimeout(commitPendingProperty, 0);
      else if (lastUiState && !composingProperty) {
        // Force even a focused inspector to show the last accepted values.
        if (rejected) delete $("props").dataset.contextKey;
        renderProps(lastUiState.selected_widget, lastUiState);
      }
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
      const effect = form.elements.event_transition?.value;
      if (effect) {
        const duration = Number(form.elements.event_duration.value);
        if (!Number.isInteger(duration) || duration < 1 || duration > 10000) return fail("转场时长应为 1–10000 毫秒", "event_duration");
        event.transition = effect;
        event.duration_ms = duration;
      }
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
    assign("event_transition", event?.transition);
    assign("event_duration", event?.duration_ms ?? 250);
    assign("event_target", event && event.target);
    assign("event_property", event && event.property || "value");
    assign("event_value", event && event.value);
    assign("event_callback", event && event.name);
    setEventDependentFields(form);
  }

  const {
    BINDING_LABELS,
    BINDING_TYPES,
    dataBindingProperties,
    selectedBindingProperties,
    bindingModeCompatible,
  } = window.EditorValueSources;

  function queueComponentProperty(id, key, value) {
    pendingPropertyTarget = capturePropertyTarget(id);
    pendingPropertyPatch = Object.assign(pendingPropertyPatch || {}, {
      props: Object.assign({}, (pendingPropertyPatch && pendingPropertyPatch.props) || {}, { [key]: value }),
    });
    if (propertyCommitTimer) window.clearTimeout(propertyCommitTimer);
    propertyCommitTimer = window.setTimeout(commitPendingProperty, 150);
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

  const bindingWizard = window.EditorValueSources.createBindingWizard({
    $,
    document,
    getLastUiState: () => lastUiState,
    getLatestRevision: () => latestRevision,
    getBindingWizardState: () => bindingWizardState,
    getSnapshot: () => window.CanvasBridgeClient.snapshot,
    setBindingWizardState: (next) => { bindingWizardState = next; },
    flushPendingEdits: () => flushPendingEdits(),
    bindingUnavailable,
    capturePropertyTarget: (id) => capturePropertyTarget(id),
    commandAsync,
  });
  const closeBindingWizard = bindingWizard.closeBindingWizard;
  const openBindingWizard = bindingWizard.openBindingWizard;
  const bindingWizardRequest = bindingWizard.bindingWizardRequest;
  const refreshBindingPreflight = bindingWizard.refreshBindingPreflight;
  const makeBindingChoice = bindingWizard.makeBindingChoice;
  const updateTransformFields = bindingWizard.updateTransformFields;
  const renderBindingWizard = bindingWizard.renderBindingWizard;
  const renderBindingWizardReview = bindingWizard.renderBindingWizardReview;

  const valueSources = window.EditorValueSources.createValueSources({
    $,
    document,
    window,
    askConfirm,
    command: (name, payload) => command(name, payload),
  });
  const showValueSourceDetail = valueSources.showValueSourceDetail;
  const renderSelectedValueSources = valueSources.renderSelectedValueSources;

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

  function isSelectionConfirmation(previous, next) {
    if (dslUserEdited || !previous?.selected_widget || previous.selected_widget !== next.selected_widget ||
        previous.projection_sequence === next.projection_sequence) return false;
    const result = next.command_result;
    const confirmed = result
      ? result !== previous.command_result && result.command === "select" && result.ok === true
      : next.selection_interaction_id != null && next.selection_interaction_id !== previous.selection_interaction_id;
    // Deltas preserve references. A real selection, edit, status update or
    // full snapshot still needs to reach the normal renderers.
    return confirmed && Object.keys(next).every(key => next[key] === previous[key] ||
      key === "projection_sequence" || key === "command_result" || key === "selection_interaction_id");
  }

  function applyState(next) {
    if (!next || next.type !== "ui_state") return;
    const previous = lastUiState;
    lastUiState = next;
    if (fieldsChanged(previous, next, "revision", "document_open_revision")) compileFindings = [];
    if (previous?.document_open_revision !== next.document_open_revision) {
      recentProjectColors = [];
      if (propertyCommitTimer) window.clearTimeout(propertyCommitTimer);
      if (propertyPreviewRaf) window.cancelAnimationFrame(propertyPreviewRaf);
      propertyCommitTimer = propertyPreviewRaf = 0;
      pendingPropertyPatch = pendingPropertyTarget = pendingPreviewPatch = null;
      pendingPreviewId = propertyInteraction = "";
      composingProperty = false;
      propertyInflight = [];
    }
    if (previous && previous.document_open_revision !== next.document_open_revision && $("generate-target")?.open) {
      $("generate-target").close("cancel");
    }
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
      // A confirmed reselect can advance just the projection sequence and
      // request id. Keep the acknowledgement above, but leave the DOM alone.
      if (isSelectionConfirmation(previous, next)) return;
      // Selection reveal reads scrollTop/clientHeight. Do it before changing
      // the toolbar and inspector so those writes don't force a layout here.
      if (fieldsChanged(previous, next, "widgets", "selected_ids", "current_page", "edit_scope", "document_open_revision")) {
        safeRender("控件树", () => renderWidgetTree(next));
      }
      safeRender("设计校对", () => window.DesignReview.sync(next, previous));
      safeRender("标题栏", () => updateFileTitle(next, previous));
      safeRender("编辑引导", () => guidance.sync(next, previous));
      if (fieldsChanged(previous, next, "recent_projects")) {
        safeRender("最近工程", () => renderRecentProjects(next.recent_projects));
        if (!welcomeDismissed && !next.document_path && shouldShowWelcomeOnStart(next) && $("welcome-overlay")) {
          openWelcome(next);
        } else if ($("welcome-overlay") && !$("welcome-overlay").hidden) {
          renderWelcomeContent(next);
        }
      }
      if (!previous || next.legacy_assets !== previous.legacy_assets
          || next.desktop_file_io !== previous.desktop_file_io || next.asset_context_token !== previous.asset_context_token) {
        safeRender("旧版资源", () => renderLegacyAssets(next));
      }
      if (Array.isArray(next.recovery_sessions) && next.recovery_sessions.length) {
        showRecoverySessions(next.recovery_sessions);
      }
      if ($("status").textContent !== (next.status || "")) $("status").textContent = next.status || "";
      if ($("badge").textContent !== (next.badge || "")) $("badge").textContent = next.badge || "";
      // The document bridge owns DSL. Do not serialise it per page or
      // mark text as synced to a revision we never showed in the editor.
      syncDslEditor();
      if (typeof next.log === "string" && fieldsChanged(previous, next, "log")) $("log").textContent = next.log;
      if (next.screen) {
        const width = String(next.screen.width || 320);
        const height = String(next.screen.height || 240);
        for (const prefix of ["screen-", "page-screen-"]) {
          const w = $(prefix + "w"), h = $(prefix + "h");
          if (w && w.value !== width) w.value = width;
          if (h && h.value !== height) h.value = height;
        }
        if (next.page_background && fieldsChanged(previous, next, "page_background", "active_theme",
            "active_theme_tokens", "document_open_revision", "revision")) {
          $("page-background-value").textContent = colorLabel(next.page_background);
          $("page-background").style.setProperty("--swatch", resolveEditorColor(next.page_background));
        }
        const target = [next.lvgl_release && "LVGL " + next.lvgl_release, `${width} × ${height}`].filter(Boolean).join(" · ");
        if ($("status-target").textContent !== target) $("status-target").textContent = target;
      }
      const scopeBreadcrumb = $("scope-breadcrumb");
      if (scopeBreadcrumb && fieldsChanged(previous, next, "edit_scope", "current_page", "lvgl_release")) {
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
      safeRender("工程工具", () => projectTools.sync(next, previous));
      if ("run_mode" in next && fieldsChanged(previous, next, "run_mode", "edit_scope")) {
        $("btn-design").classList.toggle("on", !next.run_mode);
        $("btn-run").classList.toggle("on", !!next.run_mode);
        $("btn-design").setAttribute("aria-pressed", String(!next.run_mode));
        $("btn-run").setAttribute("aria-pressed", String(!!next.run_mode));
        document.body.classList.toggle("is-previewing", !!next.run_mode);
        $("display-library-open").hidden = !!next.run_mode;
        if ($("theme-presets-open")) $("theme-presets-open").hidden = !!next.run_mode || !!next.edit_scope;
        if (next.run_mode) closeAddWidget();
      }
      updatePreviewOperation(next);
      if (!$("command-palette").hidden) updateCommandContext();
      editorCommands.refresh();
      safeRender("列表与面板", () => renderLists(next, previous));
      if (fieldsChanged(previous, next, "selected_widget", "selected_ids", "mixed_fields", "property_sources",
          "editable_properties", "event_capability", "widgets", "pages", "parent_options", "current_page", "edit_scope",
          "lvgl_release", "generator", "desktop_file_io", "data_contract", "asset_context_token", "run_mode",
          "project_fonts", "arrange_count")) {
        safeRender("属性面板", () => renderProps(next.selected_widget, next));
      }
      if (fieldsChanged(previous, next, "scenario")) safeRender("场景状态", () => renderScenarioStatus(next.scenario));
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

  const { renderDataCenter } = window.createDataCenterPanel({
    $, command, commandAsync, getState: () => lastUiState, dataSdkReason, currentPageName, showContextMenu, askConfirm,
  });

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
      // A new revision alone does not rebuild rows that already show exactly this list.
      if (Array.isArray(next.issues) && fieldsChanged(previous, next, "issues", "revision", "document_open_revision"))
        safeRender("问题列表", () => refreshIssues(next.issues, compileFindings));
      if (fieldsChanged(previous, next, "data_contract", "runtime_data", "runtime_state", "runtime_commands", "lvgl_release", "run_mode")) safeRender("数据中心", () => renderDataCenter(next));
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
      if (fieldsChanged(previous, next, "composite_templates")) renderCompositeTemplates(next);
      if (fieldsChanged(previous, next, "theme_presets", "active_theme")) renderThemePresets(next);
      if (next.active_theme_tokens && fieldsChanged(previous, next, "active_theme_tokens", "active_theme",
          "current_page", "edit_scope", "document_open_revision")) themeEditorController.sync(next.active_theme_tokens);
      statePreviewController.sync(next);
      if (Array.isArray(next.page_animations) && fieldsChanged(previous, next, "page_animations",
          "current_page", "edit_scope", "document_open_revision")) timelineController.render(next);
      const addContext = $("add-widget-context");
      if (addContext) {
        const widget = next.selected_widget;
        const parent = CONTAINER_TYPES.has(widget?.type) ? widget.id : widget?.parent;
        const hint = parent ? "普通控件将添加到容器：" + parent
          : next.edit_scope ? "将添加到组件定义：" + next.edit_scope.name : "将添加到页面：" + next.current_page;
        if (addContext.textContent !== hint) addContext.textContent = hint;
      }
      document.body.classList.toggle("is-placing", !!placing);
    } catch (err) {
      const status = $("status");
      if (status) status.textContent = "列表刷新失败: " + (err && err.message ? err.message : err);
    }
  }

  const {
    parseTrackList, updateGridTrackActions, commitLayoutPanel, setEventDependentFields,
    renderExternalControl, externalControlEntries, renderComponentSummary, renderProps, updateOpacityPercent,
  } = window.createInspectorPanel({
    $, LIVE_PROPERTY_FIELDS, CONTAINER_TYPES, WIDGET_ICONS, BINDING_LABELS,
    widgetCategory, widgetTypeLabel, syncColorSwatch, scrubValue, selectionContextKey,
    bindingUnavailable, commandAvailable: id => !editorCommands.get(id).reason, commandAsync,
    summaryBusy: () => summaryCommandInflight,
    getFormState: () => ({
      pending: !!(pendingPropertyPatch || propertyInflight.length),
      unfinished: !!composingProperty, desktopFileIo, knownPages,
    }),
    queueComponentProperty,
  });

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

  const {
    renderThemePresets, renderCompositeTemplates, openThemePresetsDialog, applyLvglTheme, insertCompositeTemplate,
  } = window.createThemeTemplates({
    $, commandAsync, preparePreviewEdits: () => preparePreviewEdits(), closeAddWidget, workbenchIcon, WIDGET_ICONS,
    getState: () => lastUiState,
  });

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

  let imageTarget = null;
  function pickImage(replace) {
    const input = $("file-image");
    if (!input) return;
    input.dataset.replace = replace ? "1" : "0";
    imageTarget = { ...capturePropertyTarget(lastUiState?.selected_widget?.id),
      asset_context_token: lastUiState?.asset_context_token };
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
      ["width", "等宽（以首选控件为准）", "ruler", 45], ["height", "等高（以首选控件为准）", "ruler", 135],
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
        const layout = window.selectionLayout(mode, state, window.CanvasInteract.scene, window.CanvasBridgeClient.snapshot);
        if (!layout) { $("status").textContent = "请等待画布同步后再排版"; return; }
        void runSummaryCommand("arrange_selection", {
          mode, ...layout, revision: state.revision, target_ids: state.selected_ids.slice(), target_page: state.current_page,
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
    const selection_context = window.CanvasBridgeClient.selectionContext();
    const flushed = await flushPendingEdits();
    if (!flushed.ok) return null;
    const ids = contextTargetIds(widgetId, selectedIds);
    const result = await commandAsync("select", { ids, selection_context });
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
    const selection = command("select", { ids, selection_context: window.CanvasBridgeClient.selectionContext() });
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
    if (!multi) {
      items.push({ separator: true });
      items.push({ label: "置顶（最前）", run: () => commandAsync("reorder_widget", { id: widget.id, direction: "front" }) });
      items.push({ label: "上移一层", run: () => commandAsync("reorder_widget", { id: widget.id, direction: "forward" }) });
      items.push({ label: "下移一层", run: () => commandAsync("reorder_widget", { id: widget.id, direction: "backward" }) });
      items.push({ label: "置底（最后）", run: () => commandAsync("reorder_widget", { id: widget.id, direction: "back" }) });
      if (widget.parent) {
        items.push({ label: "移出到页面根", run: () => commandAsync("reparent_widget", { id: widget.id, parent: null }) });
      }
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
    const firstItem = $("ctx-menu")?.firstElementChild;
    selection.then(result => {
      if (!result.ok && firstItem && $("ctx-menu")?.firstElementChild === firstItem) hideContextMenu();
    });
    return selection;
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

  let commandPaletteController = null;
  const previewModeController = window.EditorPreviewMode.createPreviewModeController({
    $,
    flushPendingEdits: () => flushPendingEdits(),
    commandAsync,
    showToast: (msg, level) => showToast(msg, level),
    openBottomDrawer: (panel) => openBottomDrawer(panel),
    showProperties: () => showProperties(),
    askConfirm: (title, hint, buttons) => askConfirm(title, hint, buttons),
    onDslFlushed: () => {
      dslUserEdited = false;
      syncDslEditor();
    },
    onRefresh: () => {
      if (typeof editorCommands !== "undefined" && editorCommands) editorCommands.refresh();
    },
  });
  const reportEditFailure = previewModeController.reportEditFailure;
  const showPreviewFeedback = previewModeController.showPreviewFeedback;
  const updatePreviewOperation = previewModeController.updatePreviewOperation;
  const preparePreviewEdits = previewModeController.preparePreviewEdits;
  const performPreviewAction = previewModeController.performPreviewAction;
  const performNativePreviewAction = previewModeController.performNativePreviewAction;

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

  async function chooseWidgetTypeAt(type, x, y) {
    const flushed = await flushPendingEdits();
    if (!flushed.ok) return flushed;
    const reason = widgetUnavailable(type);
    if (reason) return { ok: false, error: reason };
    recentWidgetTypes = [type, ...recentWidgetTypes.filter((item) => item !== type)].slice(0, 8);
    try { window.localStorage.setItem("agent_gui_recent_widgets", JSON.stringify(recentWidgetTypes)); } catch (_err) { /* optional history */ }
    if (type === "video") return pickVideo();
    if (type === "image") return pickImage(false);
    return commandAsync("add_widget", { widget_type: type, x, y });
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

  function bindingUnavailable(simulatorOnly = false) {
    const reason = editUnavailable() || (!simulatorOnly && dataSdkReason(lastUiState));
    if (reason) return reason;
    if (!simulatorOnly && lastUiState.edit_scope) return "组件定义通过公开端口取值。请退出定义，选中页面上的实例接线。";
    if (!lastUiState.selected_ids?.length) return "先选中要显示数据的控件，例如进度条或圆弧。";
    if (simulatorOnly) {
      return window.EditorValueSources.selectedWidgets(lastUiState).some((widget) => widget.type === "component")
        ? "请进入组件定义，选中要设置模拟数据的控件。" : "";
    }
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
    const canSwitchMode = () => previewModeController.canSwitchMode();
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
        description: "在「外观」设置按住按钮时的背景色，松开恢复常态。在「交互预览」中按住按钮试色。",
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
        description: "连接设备数据点，或选择内置与自定义模拟数据，设置原生模拟器的轮播间隔。",
        unavailable: bindingUnavailable, run: openBindingWizard },
      { id: "simulate-data", label: "连接模拟数据", keywords: "内置 自定义 轮播 模拟器",
        description: "为控件设置多组模拟数据和轮播间隔，仅在原生验证时播放。",
        unavailable: () => bindingUnavailable(true), run: () => openBindingWizard(true) },
      { id: "display-target", label: "屏幕适配与设备 SDK", keywords: "分辨率 屏幕缩放 更换版本 切换版本 LVGL 8.4.0 9.5.0 display target",
        description: "保留设计尺寸，为目标屏幕等比缩放、居中留边，或切换工程使用的 LVGL 版本。",
        unavailable: editUnavailable, run: () => showDisplayLibrary("target-lvgl") },
      { id: "i18n", label: "多语言文案工作台", keywords: "翻译 语种 中文 英文 日文 CSV JSON i18n 国际化", run: () => openBottomDrawer("i18n") },
      { id: "budget", label: "MCU 资源预算体检", keywords: "Flash RAM 字库 阴影 GIF 内存 STM32 ESP32 性能", run: () => openBottomDrawer("budget") },
      { id: "focus-group", label: "旋钮焦点顺序 · Encoder / Keypad lv_group", keywords: "焦点 旋钮 编码器 按键 顺序 encoder keypad lv_group focus_order", run: () => openBottomDrawer("focus") },
      { id: "ai-design", label: "草图与快捷改稿（离线）", keywords: "空调 草图 设计稿 生成 页面 离线 对齐 色块 改稿", unavailable: () => editUnavailable() || (lastUiState.edit_scope ? "请先返回页面编辑。" : ""), run: () => projectTools.openAI() },
      { id: "state-style", label: "状态与部件样式", keywords: "聚焦描边 选中 阴影 禁用 按下缩放 Encoder Keypad",
        unavailable: () => editUnavailable() || (!lastUiState.selected_ids.length && "请先选择控件"), run: () => showProperties($("style-part")) },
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
      { id: "welcome", label: "欢迎页与新手引导", keywords: ["欢迎", "最近工程", "起始页", "welcome"], run: () => openWelcome(lastUiState) },
      { id: "getting-started", label: "新手引导：打开示例", keywords: "首次使用 新手入门 导出 C 自由布局 拖动按钮",
        description: "移动示例中的按钮，保存工程并导出 C。无需 Native SDK。", unavailable: desktopOnly, run: startGuide },
      { id: "pack-project", label: "导出离线工程包", keywords: "lvglproj.zip 图片 字体 翻译", unavailable: desktopOnly, run: async () => {
        const flushed = await flushPendingEdits();
        return flushed.ok ? commandAsync("pack_project", flushed.payload) : flushed;
      } },
      { id: "install-native-sdk", label: "安装 Native SDK 离线包", keywords: "原生验证 工具链 编译 SDK zip", unavailable: desktopOnly, run: () => previewModeController.installNativeSdk() },
      { id: "unpack-project", label: "导入离线工程包", keywords: "lvglproj.zip 迁移 解压", unavailable: desktopOnly, run: async () => {
        return await ensureSavedOrDiscard("导入工程包前请处理未保存修改。")
          ? commandAsync("unpack_project", {discard: true}) : {ok: false, cancelled: true};
      } },
      { id: "new", label: "新建工程", keywords: "模板 工业仪表 智能中控 便携设备 空白画布", shortcuts: ["Ctrl+N"], run: newProject },
      { id: "example", label: "加载示例", description: "打开自带的控件示例工程，查看控件组合和属性设置。", run: loadExample },
      { id: "undo", label: "撤销", shortcuts: ["Ctrl+Z"], run: () => { window.CanvasInteract?.cancelDrag(); return commandAsync("undo"); } },
      { id: "redo", label: "重做", shortcuts: ["Ctrl+Y", "Ctrl+Shift+Z"], run: () => { window.CanvasInteract?.cancelDrag(); return commandAsync("redo"); } },
      { id: "design", label: "返回编辑", shortcuts: ["Shift+F5"], allowInInput: true, repeatable: true, enabled: canSwitchMode, run: () => performPreviewAction("design") },
      { id: "run", label: "交互预览", shortcuts: ["F5"], allowInInput: true, repeatable: true, enabled: canSwitchMode,
        description: "在画布上操作控件，试验事件与页面跳转。", run: () => performPreviewAction("run") },
      { id: "native", label: () => ["idle", "failed"].includes(previewModeController.getSimulatorStage()) ? "原生验证" : "停止原生验证",
        keywords: "模拟器 运行原片 播放视频 simulator", description: "用当前 SDK 在 Windows 编译运行；MP4 原片在这里播放。",
        unavailable: desktopOnly, enabled: () => canSwitchMode() && !previewModeController.isPreviewModePending(), run: () => performPreviewAction("native") },
      { id: "revalidate", label: "重新验证", palette: false, description: "用当前稿件重新构建并运行原生模拟器",
        unavailable: desktopOnly, enabled: previewModeController.canRevalidate, run: () => performNativePreviewAction(true) },
      { id: "generate", label: "生成 LVGL 源文件", keywords: "导出 C代码 固件 移植 CMake", description: "选择目标 SDK，检查兼容性后导出可编译的 C 工程。",
        shortcuts: ["Ctrl+Shift+G"], allowInInput: true, unavailable: desktopOnly, run: generateProject },
      { id: "regenerate-last", label: "按上次设置重新生成", keywords: "快速重新生成 导出 上次目录 目标板", description: "复用上次的导出目录、LVGL 版本和目标板，一键重新生成。",
        shortcuts: ["Ctrl+Alt+G"], allowInInput: true, unavailable: desktopOnly, run: () => regenerateLast() },
      { id: "validate", label: "校验工程", run: validateProject },
      { id: "properties", label: "打开属性", run: showProperties },
      { id: "fit", label: "适应页面", shortcuts: ["Ctrl+0"], run: fitCanvas },
      { id: "duplicate", label: "偏移复制所选控件", shortcuts: ["Ctrl+D"], keywords: "克隆 副本",
        unavailable: () => editUnavailable() || (!lastUiState.selected_ids.length ? "请先选中控件。" : ""),
        run: () => commandAsync("duplicate") },
      { id: "z-forward", label: "上移一层（Z 轴）", shortcuts: ["Ctrl+]"], keywords: "层级 前移 置前 z-order",
        unavailable: () => editUnavailable() || (lastUiState.selected_ids?.length !== 1 ? "请单选一个控件。" : ""),
        run: () => commandAsync("reorder_widget", { id: lastUiState.selected_ids[0], direction: "forward" }) },
      { id: "z-backward", label: "下移一层（Z 轴）", shortcuts: ["Ctrl+["], keywords: "层级 后移 置后 z-order",
        unavailable: () => editUnavailable() || (lastUiState.selected_ids?.length !== 1 ? "请单选一个控件。" : ""),
        run: () => commandAsync("reorder_widget", { id: lastUiState.selected_ids[0], direction: "backward" }) },
      { id: "z-front", label: "置顶到最前（Z 轴）", shortcuts: ["Ctrl+Shift+]"], keywords: "置顶 最上层",
        unavailable: () => editUnavailable() || (lastUiState.selected_ids?.length !== 1 ? "请单选一个控件。" : ""),
        run: () => commandAsync("reorder_widget", { id: lastUiState.selected_ids[0], direction: "front" }) },
      { id: "z-back", label: "置底到最后（Z 轴）", shortcuts: ["Ctrl+Shift+["], keywords: "置底 最底层",
        unavailable: () => editUnavailable() || (lastUiState.selected_ids?.length !== 1 ? "请单选一个控件。" : ""),
        run: () => commandAsync("reorder_widget", { id: lastUiState.selected_ids[0], direction: "back" }) },
      { id: "duplicate-page", label: "复制当前页面", keywords: "克隆页面 复制页面 page",
        unavailable: editUnavailable,
        run: () => commandAsync("duplicate_page", {}) },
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

  const projectTools = window.ProjectTools = window.createProjectTools({ $, commandAsync, getState: () => lastUiState, capturePropertyTarget,
    preparePreviewEdits, askConfirm, selectionContextKey });
  relocateWorkspacePanels();
  const pagePanel = window.PagePanel && window.PagePanel.initialize(document, { onChange: (state) => {
    workspaceLayout.page_panel_collapsed = state.collapsed;
    workspaceLayout.page_panel_height = state.height;
    persistWorkspaceLayout();
  } });
  bindComponentSummary();
  bindLayerTabs($("left"));

  // Left rail: "layers" (pages above the widget tree) or the widget library.
  const LEFT_TAB_KEY = "agent_gui_left_tab";
  function showLeftTab(name, remember) {
    const tab = name === "palette" ? "palette" : "layers";
    $("left").dataset.tab = tab;
    document.querySelectorAll("#left > .side-tabs [data-left-tab]").forEach((button) => {
      const on = button.dataset.leftTab === tab;
      button.classList.toggle("on", on);
      button.setAttribute("aria-selected", String(on));
    });
    if (remember) {
      try { window.localStorage.setItem(LEFT_TAB_KEY, tab); } catch (_err) { /* optional */ }
    }
  }
  document.querySelector('#left > .side-tabs[data-group="left"]').addEventListener("click", (ev) => {
    const button = ev.target.closest("[data-left-tab]");
    if (button) showLeftTab(button.dataset.leftTab, true);
  });
  {
    let saved = "layers";
    try { saved = window.localStorage.getItem(LEFT_TAB_KEY) || "layers"; } catch (_err) { /* optional */ }
    showLeftTab(saved, false);
  }

  // The status line and the preview feedback often carry the same sentence. Show
  // it once, as the feedback (it carries the success/error colour), and drop a
  // finished feedback once a newer status line has replaced what it said.
  {
    const statusLine = $("status"), feedback = $("preview-operation-status");
    let feedbackSince = 0, statusIsNewer = false, recheck = 0;
    const sync = (records) => {
      const touched = (node) => (records || []).some((record) => node === record.target || node.contains(record.target));
      if (touched(feedback)) {
        feedbackSince = performance.now();
        statusIsNewer = false;
      } else if (touched(statusLine)) {
        statusIsNewer = true;
      }
      window.clearTimeout(recheck);
      const next = window.EditorPreviewMode.feedbackDisplay({
        hidden: feedback.hidden,
        state: feedback.dataset.state,
        sameText: feedback.textContent.trim() === statusLine.textContent.trim(),
        statusIsNewer,
        ageMs: performance.now() - feedbackSince,
      });
      if (next.hide) feedback.hidden = true;
      if (next.recheckInMs) recheck = window.setTimeout(sync, next.recheckInMs);
      $("status-bar").classList.toggle("has-duplicate-status", next.duplicate);
    };
    new MutationObserver(sync).observe($("status-bar"),
      { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ["hidden"] });
    sync();
  }
  bindLayerTabs($("bottom-drawer"));
  const bottomNav = document.querySelector('.side-tabs[data-group="bottom"]');
  if (bottomNav) bottomNav.addEventListener("click", (ev) => {
    const tab = ev.target.closest("[data-panel]");
    if (!tab) return;
    projectTools.refreshPanel(tab.dataset.panel);
    // Rows are not drawn while the drawer is hidden; catch up when the tab is shown.
    if (tab.dataset.panel === "issues") refreshIssues(latestIssues);
    if (window.__workspaceLayout) {
      window.__workspaceLayout.drawer_panel = tab.dataset.panel || "issues";
      if (typeof window.__persistWorkspaceLayout === "function") window.__persistWorkspaceLayout();
    }
    if (tab.dataset.panel !== "code") return;
    refreshCode();
  });
  $("code-file").addEventListener("change", () => {
    const name = $("code-file").value;
    if (Object.prototype.hasOwnProperty.call(codeFiles, name)) {
      $("code").textContent = codeFiles[name];
      return;
    }
    const revision = Number($("code").dataset.revision);
    $("code").textContent = "正在读取 " + name + "…";
    requestCodeFile(name).then((result) => {
      // A newer revision is refreshed by refreshCode; another pick wins over this one.
      if (!result || result.ok === false || Number(result.revision) !== revision || $("code-file").value !== name) return;
      Object.assign(codeFiles, result.files || {});
      $("code").textContent = codeFiles[name] || "";
    });
  });

  function relocateTypeBar() {
    const popover = $("add-widget-popover");
    const bar = $("type-bar");
    const hint = $("type-hint");
    if (popover && bar && bar.parentElement !== popover) popover.appendChild(bar);
    if (popover && hint && hint.parentElement !== popover) popover.appendChild(hint);
  }
  relocateTypeBar();
  const themeEditorController = (window.EditorThemeEditor && $("theme-token-editor"))
    ? window.EditorThemeEditor.mountThemeEditor({
        host: $("theme-token-editor"),
        getScope: () => {
          const active = document.querySelector("[data-theme-scope].on");
          return active ? active.dataset.themeScope : "project";
        },
        commandAsync,
        preparePreviewEdits,
        downloadJson: (filename, content) => {
          const a = $("file-save") || document.createElement("a");
          const blob = new Blob([content], { type: "application/json;charset=utf-8" });
          const url = URL.createObjectURL(blob);
          a.href = url;
          a.download = filename;
          a.click();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
        },
        onToast: showToast,
      })
    : { sync() {} };
  const statePreviewController = (window.EditorStateTimeline && $("chk-preview-style-state"))
    ? window.EditorStateTimeline.mountStatePreviewControls({
        stateButtonsHost: $("style-states"),
        previewToggle: $("chk-preview-style-state"),
        bannerPill: $("state-preview-pill"),
        commandAsync,
      })
    : { sync() {} };
  const timelineController = (window.EditorStateTimeline && $("tl-tracks"))
    ? window.EditorStateTimeline.mountAnimationTimeline({
        tracksHost: $("tl-tracks"),
        rulerHost: $("tl-ruler"),
        btnAddSelected: $("tl-add-selected"),
        btnReplay: $("tl-replay"),
        playheadEl: $("tl-playhead"),
        getState: () => lastUiState,
        commandAsync,
        onReplayCanvas: (tracks) => window.EditorStateTimeline.replayOnCanvas(
          tracks, { canvasApp: window.CanvasApp, screen: $("screen") }),
      })
    : { render() {} };
  if (window.EditorSymbolPicker && $("btn-insert-lvgl-symbol")) {
    window.EditorSymbolPicker.mountSymbolPicker({
      button: $("btn-insert-lvgl-symbol"),
      popover: $("lvgl-symbol-popover"),
      searchInput: $("lvgl-symbol-search"),
      grid: $("lvgl-symbol-grid"),
      textInput: $("props")?.elements?.text,
    });
  }
  const widgetPaletteController = (window.EditorWidgetPalette && $("widget-library-list"))
    ? window.EditorWidgetPalette.mountWidgetPalette({
        container: $("widget-library-list"),
        searchInput: $("widget-library-search"),
        contentEl: $("widget-library-content"),
        stageEl: $("stage"),
        screenEl: $("screen"),
        getScreenSize: () => ({
          width: Number(lastUiState?.screen?.width || lastUiState?.screen_width || 320),
          height: Number(lastUiState?.screen?.height || lastUiState?.screen_height || 240),
        }),
        getGridStep: () => (lastUiState?.grid_enabled ? Number(lastUiState?.grid_size || 8) : 0),
        isEditEnabled: () => !editUnavailable(),
        isTypeUnavailable: (type) => widgetUnavailable(type),
        onClickAdd: (type, place) => { void chooseWidgetType(type, place); },
        onDropAdd: (type, x, y) => { void chooseWidgetTypeAt(type, x, y); },
        catalog: window.EditorWidgetCatalog,
      })
    : { refresh() {} };

  $("btn-replace-video").addEventListener("click", () => { void pickVideo(lastUiState.selected_widget.id); });
  $("btn-pick-image").addEventListener("click", async (ev) => {
    ev.preventDefault();
    if ((await flushPendingEdits()).ok) pickImage(true);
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
    "btn-revalidate": "revalidate",
    "btn-add-widget": "add-widget", "btn-command-palette": "palette", "btn-properties": "properties",
    "btn-fit-canvas": "fit", "btn-focus-selection": "focus", "btn-binding-wizard": "bind-data",
    "btn-simulator-data": "simulate-data",
  };
  const boundActionButtons = new Set();
  const paletteTypes = window.EditorWidgetPalette?.PALETTE_GROUPS.flatMap(group => group.types) || [];
  let paletteReasons = null;
  function refreshWidgetPalette() {
    // A palette refresh replaces every draggable button. Search is handled
    // by the palette itself; ordinary selection leaves its availability intact.
    const reasons = paletteTypes.map(widgetUnavailable);
    if (paletteReasons && reasons.every((reason, i) => reason === paletteReasons[i])) return;
    widgetPaletteController.refresh();
    paletteReasons = reasons;
  }
  function refreshActionButtons() {
    boundActionButtons.forEach((button) => {
      const entry = editorCommands.get(button.dataset.editorCommand);
      if (!entry) return;
      if (button.disabled !== !entry.enabled) button.disabled = !entry.enabled;
      if ((entry.id === "add-widget" || entry.id === "focus") && button.hidden !== !!entry.reason) button.hidden = !!entry.reason;
      if (entry.id === "simulate-data") {
        const hidden = !!entry.reason || (!lastUiState.edit_scope && !dataSdkReason(lastUiState));
        if (button.hidden !== hidden) button.hidden = hidden;
      }
      const busy = String(entry.busy);
      if (button.getAttribute("aria-busy") !== busy) button.setAttribute("aria-busy", busy);
      if (entry.reason || entry.description || entry.shortcut) {
        const title = entry.reason || (entry.description || entry.label) + (entry.shortcut ? " (" + entry.shortcut + ")" : "");
        if (button.title !== title) button.title = title;
      }
      if (entry.id === "bind-data") {
        const hint = entry.reason || entry.description;
        if ($("binding-entry-hint").textContent !== hint) $("binding-entry-hint").textContent = hint;
      }
    });
    if (!$("add-widget-popover").hidden) filterWidgetTypes();
    refreshWidgetPalette();
  }
  function bindActionButton(button, id) {
    if (!button) return;
    boundActionButtons.add(button);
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
      else if (cmd === "duplicate-page") command("duplicate_page", {});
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
    const target = imageTarget;
    imageTarget = null;
    ev.target.value = "";
    if (!file) return;
    try {
      const data = await fileToBase64(file);
      const result = await commandAsync("import_image", { ...target, filename: file.name, data, replace });
      if (!result.ok) showPreviewFeedback("error", result.error || "图片导入失败");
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
      treeExpandedVersion += 1;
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
      treeExpandedVersion += 1;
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
    if (bindingWizardState.step === 2 && !bindingWizardState.mock && !bindingWizardState.point &&
        !(bindingWizardState.operation === "bind" && $("binding-new-id").value.trim())) {
      $("status").textContent = "请先选择数据点"; return;
    }
    bindingWizardState.step = bindingWizardState.operation === "unbind" ? 4 : Math.min(4, bindingWizardState.step + 1);
    renderBindingWizard();
  });
  if ($("binding-wizard-apply")) $("binding-wizard-apply").addEventListener("click", async () => {
    if (!bindingWizardState || !bindingWizardState.preflight || !bindingWizardState.preflight.can_apply) return;
    const result = await commandAsync("apply_data_binding_plan", { plan: bindingWizardState.preflight.plan });
    if (!result || result.ok === false) {
      $("binding-issues").textContent = $("status").textContent = result?.error || "应用绑定失败";
      if (result?.revision_conflict) refreshBindingPreflight();
      return;
    }
    closeBindingWizard();
  });
  if ($("binding-point-search")) $("binding-point-search").addEventListener("input", renderBindingWizard);
  $("binding-wizard").querySelector(".binding-transform").addEventListener("input", () => {
    updateTransformFields();
    refreshBindingPreflight();
  });
  if ($("binding-show-incompatible")) $("binding-show-incompatible").addEventListener("change", renderBindingWizard);
  if ($("binding-operation")) $("binding-operation").addEventListener("change", (ev) => bindingWizard.setOperation(ev.target.value));
  if ($("binding-ownership")) $("binding-ownership").addEventListener("change", (ev) => { if (bindingWizardState) bindingWizardState.ownership = ev.target.value; });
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
  let flushWheelZoom = () => {};
  const stageWrap = $("stage-wrap");
  if (stageWrap) {
    window.EditorStagePan.attachStagePan({ stageWrap, targetWindow: window });
    const ZOOM_STOPS = [25, 50, 75, 100, 125, 150, 200, 300, 400];
    function stepZoomStop(currentPct, steps) {
      if (!steps) return Math.max(25, Math.min(400, Math.round(currentPct)));
      let idx = 0;
      if (steps > 0) {
        idx = ZOOM_STOPS.findIndex((s) => s > currentPct + 0.5);
        if (idx < 0) return ZOOM_STOPS[ZOOM_STOPS.length - 1];
        idx = Math.min(ZOOM_STOPS.length - 1, idx + steps - 1);
      } else {
        let prev = -1;
        for (let i = ZOOM_STOPS.length - 1; i >= 0; i -= 1) {
          if (ZOOM_STOPS[i] < currentPct - 0.5) { prev = i; break; }
        }
        if (prev < 0) return ZOOM_STOPS[0];
        idx = Math.max(0, prev + steps + 1);
      }
      return ZOOM_STOPS[idx];
    }
    const WHEEL_STEP_PX = 100;
    let zoomWheelRaf = 0;
    let zoomWheelResetTimer = 0;
    let zoomWheelDelta = 0;
    let zoomWheelPending = null;
    stageWrap.addEventListener("wheel", (ev) => {
      if (!ev.ctrlKey || !window.CanvasRenderer) return;
      ev.preventDefault();
      ev.stopPropagation();
      const deltaPx = ev.deltaMode === 1 ? ev.deltaY * 33 : (ev.deltaMode === 2 ? ev.deltaY * 300 : ev.deltaY);
      if (zoomWheelDelta && Math.sign(deltaPx) !== Math.sign(zoomWheelDelta)) zoomWheelDelta = 0;
      zoomWheelDelta += deltaPx;
      if (zoomWheelResetTimer) window.clearTimeout(zoomWheelResetTimer);
      zoomWheelResetTimer = window.setTimeout(() => { zoomWheelResetTimer = 0; zoomWheelDelta = 0; }, 250);
      const rawSteps = Math.trunc(zoomWheelDelta / WHEEL_STEP_PX);
      if (!rawSteps) return;
      zoomWheelDelta -= rawSteps * WHEEL_STEP_PX;
      const step = -rawSteps;
      if (zoomWheelPending) {
        zoomWheelPending.steps += step;
        zoomWheelPending.clientX = ev.clientX;
        zoomWheelPending.clientY = ev.clientY;
      } else {
        zoomWheelPending = { steps: step, clientX: ev.clientX, clientY: ev.clientY };
      }
      if (zoomWheelRaf) return;
      zoomWheelRaf = window.requestAnimationFrame(applyWheelZoom);
    }, { passive: false, capture: true });
    flushWheelZoom = () => {
      if (!zoomWheelRaf) return;
      window.cancelAnimationFrame(zoomWheelRaf);
      applyWheelZoom();
    };
    function applyWheelZoom() {
      zoomWheelRaf = 0;
      const pending = zoomWheelPending;
      zoomWheelPending = null;
      if (!pending) return;
      const mode = $("zoom-mode");
      const input = $("zoom-pct");
      const manualZoom = $("manual-zoom");
      const stage = $("stage");
      const oldScale = Number(stage.dataset.scale) || 1;
      const oldPhysScale = Number(stage.dataset.physicalScale) || (oldScale * (Number(stage.dataset.dpr) || 1));
      const zoom = stepZoomStop(oldPhysScale * 100, pending.steps);
      if (workspaceLayout.zoom_mode === "manual" && workspaceLayout.zoom === zoom
          && Math.abs(oldPhysScale * 100 - zoom) < 0.5) {
        persistWorkspaceLayout(false, 350);
        return;
      }
      const oldRect = stage.getBoundingClientRect();
      const point = { x: (pending.clientX - oldRect.left) / oldScale, y: (pending.clientY - oldRect.top) / oldScale };
      if (mode) mode.value = "manual";
      if (input) {
        input.value = String(zoom);
        input.disabled = false;
      }
      if (manualZoom) manualZoom.hidden = false;
      workspaceLayout.zoom_mode = "manual";
      workspaceLayout.zoom = zoom;
      if (typeof window.CanvasRenderer.setZoom === "function") {
        window.CanvasRenderer.setZoom(zoom / 100);
      } else {
        applyWorkspaceLayout(workspaceLayout);
      }
      const newRect = stage.getBoundingClientRect();
      const newScale = Number(stage.dataset.scale) || 1;
      stageWrap.scrollLeft += newRect.left + point.x * newScale - pending.clientX;
      stageWrap.scrollTop += newRect.top + point.y * newScale - pending.clientY;
      if (window.CanvasInteract && typeof window.CanvasInteract.refreshStageMetrics === "function") {
        window.CanvasInteract.refreshStageMetrics();
      }
      persistWorkspaceLayout(false, 350);
    }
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
    if (commandDispatch.isFileDialogActive()) {
      ev.preventDefault();
      return;
    }
    if (ev.isComposing || ev.keyCode === 229) {
      if (ev.key === "F5") ev.preventDefault();
      return;
    }
    const welcome = $("welcome-overlay");
    if (welcome && !welcome.hidden && $("recovery-modal").hidden) {
      if (ev.key === "Escape") { ev.preventDefault(); closeWelcome(); }
      if (ev.key === "Tab") {
        const items = [...welcome.querySelectorAll("button:not(:disabled), input:not(:disabled)")].filter(el => el.getClientRects().length);
        const first = items[0], last = items.at(-1);
        if (!welcome.contains(document.activeElement) || document.activeElement === (ev.shiftKey ? first : last)) {
          ev.preventDefault();
          (ev.shiftKey ? last : first)?.focus();
        }
      }
      return;
    }
    const modal = $("app-modal");
    const confirmModal = $("confirm-modal");
    if ((modal && !modal.hidden) || (confirmModal && !confirmModal.hidden)) {
      if (ev.key === "F5") ev.preventDefault();
      if (ev.key === "Escape") {
        ev.preventDefault();
        if (confirmModal && !confirmModal.hidden) {
          fileDialogs.cancelConfirm();
        } else {
          closeModal(null);
        }
      }
      return;
    }
    if (!$("recovery-modal").hidden) {
      if (ev.key === "F5") ev.preventDefault();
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
      if ($("welcome-overlay") && !$("welcome-overlay").hidden) { closeWelcome(); ev.preventDefault(); return; }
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
      } else if (ev.key === "Enter") command("select", treeSelectionPayload([treeRow.dataset.widget]));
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
    show_welcome: true,
  };
  window.__workspaceLayout = workspaceLayout;
  let layoutSaveTimer = null;
  let layoutSavePending = false;
  let layoutWrite = null;
  let savedLayoutKey = null;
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
    const fromHost = layout !== workspaceLayout;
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
    if (fromHost && savedLayoutKey !== JSON.stringify(workspaceLayout)) savedLayoutKey = null;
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
    const welcomeToggle = $("welcome-show-on-start");
    if (welcomeToggle) welcomeToggle.checked = workspaceLayout.show_welcome !== false;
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

  function persistWorkspaceLayout(immediate = false, delay = 150) {
    clearTimeout(layoutSaveTimer);
    layoutSaveTimer = null;
    layoutSavePending = !!layoutWrite || savedLayoutKey !== JSON.stringify(workspaceLayout);
    if (!layoutSavePending) return;
    if (immediate) return flushWorkspaceLayout();
    layoutSaveTimer = setTimeout(flushWorkspaceLayout, delay);
  }

  function flushWorkspaceLayout() {
    clearTimeout(layoutSaveTimer);
    layoutSaveTimer = null;
    if (layoutSavePending && !layoutWrite) {
      layoutWrite = saveWorkspaceLayout().finally(() => { layoutWrite = null; });
    }
    return layoutWrite;
  }

  async function saveWorkspaceLayout() {
    // Serialize writes, including A → B → A while B is still awaiting its reply.
    while (layoutSavePending) {
      const snapshot = Object.assign({}, workspaceLayout);
      const key = JSON.stringify(snapshot);
      let result;
      try {
        result = await commandAsync("set_workspace_layout", { workspace_layout: snapshot });
      } catch (error) {
        result = { ok: false, error: String(error?.message || error) };
      }
      savedLayoutKey = result.ok ? key : null;
      if (key !== JSON.stringify(workspaceLayout)) {
        if (layoutSaveTimer !== null) return;
        continue;
      }
      clearTimeout(layoutSaveTimer);
      layoutSaveTimer = null;
      layoutSavePending = !result.ok;
      if (!result.ok) $("status").textContent = "布局设置保存失败：" + (result.error || "请重试");
      return result;
    }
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
