/* Editor chrome: menus, inspector, DSL — talks to Python via command messages */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);

  function command(name, payload) {
    window.CanvasBridgeClient.push({ type: "command", name: name, payload: payload || {} });
  }

  const LIVE_PROPERTY_FIELDS = new Set([
    "x", "y", "width", "height", "text", "min_value", "max_value", "value",
    "bg_color", "text_color", "border_color", "border_width", "radius", "opa",
    "font_size", "font_family", "checked", "visible", "locked",
  ]);
  let propertyCommitTimer = 0;
  let propertyInteraction = "";
  let propertyInteractionCounter = 0;
  let pendingPropertyPatch = null;
  let pendingPreviewPatch = null;
  let pendingPreviewId = "";
  let propertyPreviewRaf = 0;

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

  function parseLiveProperty(input) {
    const name = input.name;
    const raw = String(input.value == null ? "" : input.value).trim();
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
    if (/_color$/.test(name)) return /^#[0-9a-fA-F]{6}$/.test(raw) ? { ok: true, value: raw } : { ok: false };
    if (["checked", "visible", "locked"].includes(name)) return { ok: true, value: raw === "true" };
    return { ok: true, value: input.value };
  }

  function commitPendingProperty() {
    flushPropertyPreview();
    if (propertyCommitTimer) window.clearTimeout(propertyCommitTimer);
    propertyCommitTimer = 0;
    const patch = pendingPropertyPatch;
    pendingPropertyPatch = null;
    if (!patch || !Object.keys(patch).length) return;
    command("apply_properties", { patch: patch, interaction_id: propertyInteraction });
  }

  function previewAndQueueProperty(input) {
    if (!input || input.disabled || !LIVE_PROPERTY_FIELDS.has(input.name)) return;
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
    if (id) queuePropertyPreview(id, patch);
    if (propertyCommitTimer) window.clearTimeout(propertyCommitTimer);
    propertyCommitTimer = window.setTimeout(commitPendingProperty, 150);
  }

  function applyState(next) {
    if (!next || next.type !== "ui_state") return;
    try {
      $("status").textContent = next.status || "";
      $("badge").textContent = next.badge || "";
      $("dsl").value = next.dsl || "";
      $("code").textContent = next.code || "";
      $("log").textContent = next.log || "";
      $("screen-w").value = (next.screen && next.screen.width) || 320;
      $("screen-h").value = (next.screen && next.screen.height) || 240;
      $("layout-assist").checked = !!next.layout_assist;
      $("grid-enabled").checked = !!next.grid_enabled;
      $("language").value = next.language === "English" ? "English" : "中文";
      $("btn-design").classList.toggle("on", !next.run_mode);
      $("btn-run").classList.toggle("on", !!next.run_mode);
      $("btn-sim").classList.toggle("on", !!next.simulator_running);
      $("btn-sim").dataset.running = next.simulator_running ? "1" : "0";
      $("btn-sim").textContent = next.simulator_running ? "停止模拟器" : "验证 LVGL / 运行模拟器";
      if (window.CanvasBridgeClient) {
        window.CanvasBridgeClient.options = Object.assign(window.CanvasBridgeClient.options || {}, next.options || {}, {
          run_mode: !!next.run_mode,
          selected_ids: next.selected_ids || [],
          page: next.current_page,
          layout_assist: !!next.layout_assist,
          grid_enabled: !!next.grid_enabled,
          place_tool: next.place_tool || (next.options && next.options.place_tool) || null,
          edit_scope: next.edit_scope || (next.options && next.options.edit_scope) || null,
        });
      }
      renderLists(next);
      renderProps(next.selected_widget, next);
      if (next.kernel === "unavailable") {
        $("kernel-error").hidden = false;
        $("kernel-error-detail").textContent = next.kernel_error || "";
      } else {
        $("kernel-error").hidden = true;
      }
      if (next.scene && window.CanvasRenderer && window.CanvasInteract) {
        if (typeof window.__previewIngestScene === "function") {
          window.__previewIngestScene(next.scene);
        } else {
          window.CanvasInteract.setScene(next.scene);
          window.CanvasRenderer.paintScene(next.scene, {
            stage: $("stage"),
            screen: $("screen"),
            assist: $("assist"),
            selection: $("selection"),
            banner: $("kernel-error"),
            canvas: $("lvgl-canvas"),
            previewMode: $("preview-mode"),
          });
        }
      } else if (window.CanvasApp && window.CanvasApp.updateSelection) {
        window.CanvasApp.updateSelection(next.selected_ids || []);
      }
    } catch (err) {
      $("status").textContent = "界面刷新失败: " + (err && err.message ? err.message : err);
    }
  }

  function renderLists(next) {
    const pages = $("page-list");
    pages.innerHTML = "";
    (next.pages || []).forEach((page) => {
      const li = document.createElement("li");
      li.textContent = page.name + (page.initial ? " (初始)" : "");
      li.className = page.name === next.current_page ? "active" : "";
      li.dataset.page = page.name;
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
      pages.appendChild(li);
    });
    const widgets = $("widget-list");
    widgets.innerHTML = "";
    const byId = {};
    (next.widgets || []).forEach((widget) => { byId[widget.id] = widget; });
    (next.widgets || []).forEach((widget) => {
      const li = document.createElement("li");
      li.textContent = (widget.id || "") + " · " + (widget.type || "");
      li.className = (next.selected_ids || []).includes(widget.id) ? "active" : "";
      li.dataset.widget = widget.id;
      let depth = 0;
      let parent = widget.parent;
      while (parent && byId[parent] && depth < 8) {
        depth += 1;
        parent = byId[parent].parent;
      }
      li.style.paddingLeft = (6 + depth * 14) + "px";
      li.addEventListener("click", () => command("select", { ids: [widget.id] }));
      li.addEventListener("dblclick", (ev) => {
        ev.preventDefault();
        renameWidget(widget.id);
      });
      li.addEventListener("contextmenu", (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        command("select", { ids: [widget.id] });
        showContextMenu(ev.clientX, ev.clientY, [
          { label: "重命名", run: () => renameWidget(widget.id) },
          { label: "删除", run: () => { command("select", { ids: [widget.id] }); command("delete"); } },
        ]);
      });
      widgets.appendChild(li);
    });
    const issues = $("issues");
    issues.innerHTML = "";
    (next.issues || []).forEach((item) => {
      const li = document.createElement("li");
      li.textContent = item.level + ": " + item.message;
      issues.appendChild(li);
    });
    const bar = $("type-bar");
    if (!bar.dataset.ready) {
      const groups = next.widget_type_groups;
      const addButton = (host, typeId, label) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.dataset.type = typeId;
        btn.textContent = label || typeId;
        btn.title = "点击添加；选中容器则为子控件；Shift+点击后在画布放置";
        btn.addEventListener("click", (ev) => {
          if (typeId === "image" && !ev.shiftKey) {
            pickImage(false);
            return;
          }
          if (ev.shiftKey) command("arm_place", { widget_type: typeId });
          else command("add_widget", { widget_type: typeId });
        });
        host.appendChild(btn);
      };
      if (groups && groups.length) {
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
      } else {
        (next.widget_types || []).forEach((type) => addButton(bar, type, type));
      }
      bar.dataset.ready = "1";
    }
    const placing = next.place_tool && next.place_tool.type;
    bar.querySelectorAll("button[data-type]").forEach((btn) => {
      btn.classList.toggle("on", !!(placing && btn.dataset.type === placing));
    });
    document.body.classList.toggle("is-placing", !!placing);
  }

  function setFieldEnabled(form, name, enabled) {
    const input = form.elements[name];
    if (!input) return;
    input.disabled = !enabled;
    const label = input.closest("label");
    if (label) label.classList.toggle("is-disabled", !enabled);
  }

  function renderProps(widget, next) {
    const form = $("props");
    const heading = document.querySelector("#props-pane > h2");
    const mixed = new Set((next && next.mixed_fields) || []);
    const sources = (next && next.property_sources) || {};
    const multiCount = (next && next.selected_ids && next.selected_ids.length) || 0;
    if (heading) {
      if (next && next.edit_scope) {
        heading.textContent = "属性 · " + (next.edit_scope.label || "组件定义");
      } else if (multiCount > 1) {
        heading.textContent = "属性 · 多选 " + multiCount;
      } else {
        heading.textContent = "属性";
      }
    }
    const type = widget && widget.type;
    const hasText = ["label", "button", "checkbox", "dropdown", "roller", "textarea", "tabview"].includes(type);
    const hasRange = ["slider", "bar", "arc"].includes(type);
    const hasTarget = type === "keyboard";
    const hasImage = type === "image";
    const fields = [
      "id", "type", "x", "y", "width", "height", "text", "min_value", "max_value", "value",
      "bg_color", "text_color", "border_color", "border_width", "radius", "opa", "font_size",
      "font_family", "target", "asset", "image_align", "event_trigger", "event_action",
      "event_target", "checked", "visible", "locked",
    ];
    fields.forEach((name) => {
      const input = form.elements[name];
      if (!input) return;
      const label = input.closest("label");
      if (mixed.has(name)) {
        input.value = "";
        input.placeholder = "混合值";
        if (label) label.classList.add("is-mixed");
      } else {
        input.placeholder = input.getAttribute("data-placeholder") || input.placeholder || "";
        if (label) label.classList.remove("is-mixed");
        if (["checked", "visible", "locked"].includes(name)) {
          const fallback = name === "visible" ? true : false;
          input.value = String(widget && widget[name] != null ? !!widget[name] : fallback);
        } else {
          input.value = widget && widget[name] != null ? widget[name] : "";
        }
      }
      if (label) {
        const source = sources[name];
        if (source) label.dataset.valueSource = source;
        else delete label.dataset.valueSource;
      }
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
      ((next && next.pages) || []).forEach((page) => {
        const option = document.createElement("option");
        option.value = page.name;
        option.textContent = page.name + (page.initial ? " (初始)" : "");
        pageSelect.appendChild(option);
      });
      pageSelect.value = current;
    }
    if (form.elements.event_trigger) {
      const fallback = ["switch", "checkbox", "slider"].includes(type) ? "value_changed" : "clicked";
      if (!(widget && widget.event_trigger)) form.elements.event_trigger.value = fallback;
    }
    const action = form.elements.event_action ? form.elements.event_action.value : "";
    const multi = multiCount > 1;
    setFieldEnabled(form, "id", !!widget && !multi);
    setFieldEnabled(form, "type", !!widget);
    setFieldEnabled(form, "text", !!hasText || (multi && !type));
    setFieldEnabled(form, "text_color", !!hasText || (multi && !type));
    setFieldEnabled(form, "font_size", !!hasText || (multi && !type));
    setFieldEnabled(form, "font_family", !!hasText || (multi && !type));
    setFieldEnabled(form, "min_value", !!hasRange || (multi && !type));
    setFieldEnabled(form, "max_value", !!hasRange || (multi && !type));
    setFieldEnabled(form, "value", !!hasRange || (multi && !type));
    setFieldEnabled(form, "target", !!hasTarget && !multi);
    setFieldEnabled(form, "asset", !!hasImage && !multi);
    setFieldEnabled(form, "image_align", !!hasImage && !multi);
    setFieldEnabled(form, "checked", ["switch", "checkbox", "led"].includes(type) || (multi && !type));
    setFieldEnabled(form, "visible", !!widget);
    setFieldEnabled(form, "locked", !!widget);
    setFieldEnabled(form, "parent", !!widget && !multi);
    setFieldEnabled(form, "event_trigger", !!widget && !multi);
    setFieldEnabled(form, "event_action", !!widget && !multi);
    setFieldEnabled(form, "event_page", !!widget && !multi && action === "navigate");
    setFieldEnabled(form, "event_target", !!widget && !multi && ["toggle", "show", "hide"].includes(action));
    const pick = $("btn-pick-image");
    if (pick) pick.disabled = !hasImage || multi;
    renderComponentProps(widget, next, sources);
  }

  function renderComponentProps(widget, next, sources) {
    let host = $("component-props");
    if (!host) {
      host = document.createElement("details");
      host.id = "component-props";
      host.className = "prop-group";
      host.innerHTML = "<summary>实例覆盖</summary><div class=\"prop-grid\" data-role=\"component-props\"></div>";
      const form = $("props");
      const submit = form && form.querySelector('button[type="submit"]');
      if (form && submit) form.insertBefore(host, submit);
      else if (form) form.appendChild(host);
    }
    const grid = host.querySelector("[data-role='component-props']");
    const isInstance = widget && widget.type === "component" && !(next && next.edit_scope);
    host.hidden = !isInstance;
    if (!isInstance || !grid) {
      if (grid) grid.innerHTML = "";
      return;
    }
    host.open = true;
    const props = (widget.component_props || widget.props || {});
    const keys = Object.keys(props);
    if (!keys.length) keys.push("title");
    grid.innerHTML = "";
    keys.forEach((key) => {
      const label = document.createElement("label");
      label.className = "span-2";
      label.dataset.valueSource = (sources && sources["prop:" + key]) || "组件覆盖";
      label.dataset.updateKind = "热更新";
      const input = document.createElement("input");
      input.name = "prop__" + key;
      input.value = props[key] != null ? props[key] : "";
      input.placeholder = key;
      label.appendChild(document.createTextNode(key + " "));
      label.appendChild(input);
      grid.appendChild(label);
      input.addEventListener("input", () => {
        pendingPropertyPatch = Object.assign(pendingPropertyPatch || {}, {
          props: Object.assign({}, (pendingPropertyPatch && pendingPropertyPatch.props) || {}, { [key]: input.value }),
        });
        if (propertyCommitTimer) window.clearTimeout(propertyCommitTimer);
        propertyCommitTimer = window.setTimeout(commitPendingProperty, 150);
      });
    });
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
    const nav = root.querySelector(":scope > .side-tabs");
    if (!nav) return;
    nav.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-panel]");
      if (!btn || !nav.contains(btn)) return;
      const name = btn.getAttribute("data-panel");
      nav.querySelectorAll("[data-panel]").forEach((item) => item.classList.toggle("on", item === btn));
      root.querySelectorAll(":scope > .side-panel").forEach((panel) => {
        panel.classList.toggle("is-open", panel.getAttribute("data-panel") === name);
      });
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

  function hideContextMenu() {
    const menu = $("ctx-menu");
    if (!menu) return;
    menu.hidden = true;
    menu.innerHTML = "";
  }

  function showContextMenu(x, y, items) {
    const menu = $("ctx-menu");
    if (!menu) return;
    menu.innerHTML = "";
    items.forEach((item) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = item.label;
      btn.disabled = !!item.disabled;
      btn.addEventListener("click", () => {
        hideContextMenu();
        if (!item.disabled && item.run) item.run();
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

  window.EditorChrome = {
    showContextMenu: showContextMenu,
    hideContextMenu: hideContextMenu,
    renameWidget: renameWidget,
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
    const menu = $("ctx-menu");
    if (menu && !menu.hidden && !menu.contains(ev.target)) hideContextMenu();
  });
  window.addEventListener("blur", hideContextMenu);
  window.addEventListener("resize", hideContextMenu);

  bindLayerTabs($("left"));
  bindLayerTabs($("right"));

  $("btn-pick-image").addEventListener("click", (ev) => {
    ev.preventDefault();
    pickImage(true);
  });
  $("props").elements.event_action.addEventListener("change", () => {
    const form = $("props");
    const action = form.elements.event_action.value;
    const hasWidget = !!(form.elements.id && form.elements.id.value);
    setFieldEnabled(form, "event_page", hasWidget && action === "navigate");
    setFieldEnabled(form, "event_target", hasWidget && ["toggle", "show", "hide"].includes(action));
  });

  $("btn-design").addEventListener("click", () => command("set_run_mode", { run: false }));
  $("btn-run").addEventListener("click", () => command("set_run_mode", { run: true }));
  $("btn-sim").addEventListener("click", () => {
    command($("btn-sim").dataset.running === "1" ? "stop_simulator" : "start_simulator");
  });
  $("btn-repair").addEventListener("click", () => command("repair_webview2"));
  $("language").addEventListener("change", (ev) => command("set_language", { language: ev.target.value }));
  $("layout-assist").addEventListener("change", (ev) => command("set_layout_assist", { enabled: ev.target.checked }));
  $("grid-enabled").addEventListener("change", (ev) => command("set_grid", { enabled: ev.target.checked }));
  $("screen-w").addEventListener("change", () => command("set_screen", { width: Number($("screen-w").value), height: Number($("screen-h").value) }));
  $("screen-h").addEventListener("change", () => command("set_screen", { width: Number($("screen-w").value), height: Number($("screen-h").value) }));

  document.querySelectorAll("[data-cmd]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cmd = btn.getAttribute("data-cmd");
      if (cmd === "open") $("file-open").click();
      else if (cmd === "save") saveDsl();
      else if (cmd === "new") command("new_project");
      else if (cmd === "example") command("open_example");
      else if (cmd === "validate") command("validate");
      else if (cmd === "generate") command("generate", {});
      else if (cmd === "new-page") command("new_page");
      else if (cmd === "rename-page") renamePage();
      else if (cmd === "delete-page") command("delete_page", {});
      else if (cmd === "set-initial") command("set_initial_page");
      else if (cmd === "apply-dsl") command("dsl_replace", { text: $("dsl").value });
      else if (cmd === "repair") command("repair_webview2");
    });
  });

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
    command("open_text", { text: text });
    ev.target.value = "";
  });

  function saveDsl() {
    const blob = new Blob([$("dsl").value || ""], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = $("file-save");
    a.href = url;
    a.download = "project.json";
    a.click();
    URL.revokeObjectURL(url);
  }

  $("props").addEventListener("submit", (ev) => {
    ev.preventDefault();
    pendingPropertyPatch = null;
    if (propertyCommitTimer) window.clearTimeout(propertyCommitTimer);
    propertyCommitTimer = 0;
    const form = ev.target;
    const patch = {};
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
    if (form.elements.text && !form.elements.text.disabled) patch.text = form.elements.text.value;
    ["bg_color", "text_color", "border_color", "font_family", "target", "asset", "image_align", "parent", "id"].forEach((name) => {
      const input = form.elements[name];
      if (!input || input.disabled) return;
      patch[name] = input.value;
    });
    ["checked", "visible", "locked"].forEach((name) => {
      const input = form.elements[name];
      if (!input || input.disabled) return;
      patch[name] = input.value === "true";
    });
    if (form.elements.event_action && !form.elements.event_action.disabled) {
      const action = form.elements.event_action.value;
      if (!action) {
        patch.events = null;
      } else {
        const trigger = (form.elements.event_trigger && form.elements.event_trigger.value) || "clicked";
        const event = { action: action };
        if (action === "navigate") event.page = form.elements.event_page ? form.elements.event_page.value : "";
        if (["toggle", "show", "hide"].includes(action)) event.target = form.elements.event_target ? form.elements.event_target.value : "";
        patch.events = {};
        patch.events[trigger] = event;
      }
    }
    command("apply_properties", { patch: patch });
  });

  $("props").addEventListener("focusin", (ev) => {
    const input = ev.target;
    if (!input || !LIVE_PROPERTY_FIELDS.has(input.name)) return;
    propertyInteraction = "property-" + (++propertyInteractionCounter);
  });
  $("props").addEventListener("input", (ev) => previewAndQueueProperty(ev.target));
  $("props").addEventListener("change", (ev) => {
    if (ev.target && ev.target.tagName === "SELECT") {
      previewAndQueueProperty(ev.target);
      commitPendingProperty();
    }
  });
  $("props").addEventListener("focusout", (ev) => {
    if (ev.target && LIVE_PROPERTY_FIELDS.has(ev.target.name)) commitPendingProperty();
  });
  $("props").querySelectorAll("[name]").forEach((input) => {
    const label = input.closest("label");
    if (!label) return;
    let kind = "重建";
    if (LIVE_PROPERTY_FIELDS.has(input.name)) kind = ["width", "height"].includes(input.name) ? "布局" : "热更新";
    if (["asset", "font_family"].includes(input.name)) kind = "资源";
    if (["event_trigger", "event_action", "event_page", "event_target"].includes(input.name)) kind = "逻辑";
    label.dataset.updateKind = kind;
    label.title = "预览更新类型：" + kind;
  });

  window.addEventListener("keydown", (ev) => {
    const modal = $("app-modal");
    if (modal && !modal.hidden) {
      if (ev.key === "Escape") {
        ev.preventDefault();
        closeModal(null);
      }
      return;
    }
    if (ev.target && /INPUT|TEXTAREA|SELECT/.test(ev.target.tagName)) return;
    if (ev.ctrlKey && ev.key.toLowerCase() === "z") {
      ev.preventDefault();
      command("undo");
    }
    if (ev.ctrlKey && ev.key.toLowerCase() === "y") {
      ev.preventDefault();
      command("redo");
    }
    if (ev.key === "F2") {
      ev.preventDefault();
      const form = $("props");
      const selected = form && form.elements.id ? form.elements.id.value : "";
      if (selected) renameWidget(selected);
      else renamePage();
    }
    if (ev.key === "Escape") {
      hideContextMenu();
      if (!(window.CanvasInteract && window.CanvasInteract.selectParent && window.CanvasInteract.selectParent())) {
        command("cancel_place");
      }
      ev.preventDefault();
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
    left_width: 280,
    right_width: 300,
    left_collapsed: false,
    right_collapsed: false,
    zoom: 100,
    zoom_mode: "fit",
  };
  let layoutSaveTimer = null;

  function applyWorkspaceLayout(layout) {
    if (!layout || !workspace) return;
    workspaceLayout = Object.assign(workspaceLayout, layout);
    const left = $("left");
    const right = $("right");
    if (left) left.style.width = Math.max(180, Number(workspaceLayout.left_width) || 280) + "px";
    if (right) right.style.width = Math.max(180, Number(workspaceLayout.right_width) || 300) + "px";
    workspace.classList.toggle("left-collapsed", !!workspaceLayout.left_collapsed);
    workspace.classList.toggle("right-collapsed", !!workspaceLayout.right_collapsed);
    const zoomMode = $("zoom-mode");
    const zoomPct = $("zoom-pct");
    if (zoomMode) zoomMode.value = workspaceLayout.zoom_mode || "fit";
    if (zoomPct) {
      zoomPct.value = String(workspaceLayout.zoom || 100);
      zoomPct.disabled = (workspaceLayout.zoom_mode || "fit") === "fit";
    }
    if (window.CanvasRenderer && typeof window.CanvasRenderer.setZoom === "function") {
      window.CanvasRenderer.setZoom(workspaceLayout.zoom_mode === "fit" ? "fit" : (Number(workspaceLayout.zoom) || 100) / 100);
    }
  }

  function persistWorkspaceLayout() {
    clearTimeout(layoutSaveTimer);
    layoutSaveTimer = setTimeout(() => {
      command("set_workspace_layout", { workspace_layout: workspaceLayout });
    }, 150);
  }

  function bindSplitter(el, side) {
    if (!el) return;
    el.addEventListener("pointerdown", (ev) => {
      ev.preventDefault();
      const startX = ev.clientX;
      const startW = side === "left"
        ? ($("left") ? $("left").getBoundingClientRect().width : 280)
        : ($("right") ? $("right").getBoundingClientRect().width : 300);
      const onMove = (moveEv) => {
        const dx = moveEv.clientX - startX;
        if (side === "left") {
          workspaceLayout.left_width = Math.max(180, Math.min(480, Math.round(startW + dx)));
        } else {
          workspaceLayout.right_width = Math.max(180, Math.min(520, Math.round(startW - dx)));
        }
        applyWorkspaceLayout(workspaceLayout);
      };
      const onUp = () => {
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

  function updateNarrowMode() {
    if (!workspace) return;
    const narrow = window.innerWidth <= 1024;
    workspace.classList.toggle("auto-narrow", narrow);
    if (!narrow) {
      workspace.classList.remove("drawer-left-open", "drawer-right-open");
    }
  }
  window.addEventListener("resize", updateNarrowMode);
  updateNarrowMode();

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
  if ($("drawer-left")) {
    $("drawer-left").addEventListener("click", () => workspace.classList.toggle("drawer-left-open"));
  }
  if ($("drawer-right")) {
    $("drawer-right").addEventListener("click", () => workspace.classList.toggle("drawer-right-open"));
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

  window.CanvasBridgeClient.onUiState = function (next) {
    applyState(next);
    if (next && next.workspace_layout) applyWorkspaceLayout(next.workspace_layout);
    const codeFile = $("code-file");
    if (codeFile && next && Array.isArray(next.generated_files)) {
      const current = codeFile.value;
      codeFile.innerHTML = "";
      next.generated_files.forEach((name) => {
        const opt = document.createElement("option");
        opt.value = name;
        opt.textContent = name;
        codeFile.appendChild(opt);
      });
      if (current) codeFile.value = current;
    }
  };
})();
