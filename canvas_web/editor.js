/* Editor chrome: menus, inspector, DSL — talks to Python via command messages */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);

  function command(name, payload) {
    window.CanvasBridgeClient.push({ type: "command", name: name, payload: payload || {} });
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
      $("btn-sim").textContent = next.simulator_running ? "停止模拟器" : "验证 LVGL / 运行模拟器";
      if (window.CanvasBridgeClient) {
        window.CanvasBridgeClient.options = Object.assign(window.CanvasBridgeClient.options || {}, next.options || {}, {
          run_mode: !!next.run_mode,
          selected_ids: next.selected_ids || [],
          page: next.current_page,
          layout_assist: !!next.layout_assist,
          grid_enabled: !!next.grid_enabled,
        });
      }
      renderLists(next);
      renderProps(next.selected_widget);
      if (next.kernel === "unavailable") {
        $("kernel-error").hidden = false;
        $("kernel-error-detail").textContent = next.kernel_error || "";
      } else {
        $("kernel-error").hidden = true;
      }
      if (next.scene && window.CanvasRenderer && window.CanvasInteract) {
        window.CanvasInteract.setScene(next.scene);
        window.CanvasRenderer.paintScene(next.scene, {
          stage: $("stage"),
          screen: $("screen"),
          assist: $("assist"),
          selection: $("selection"),
          banner: $("kernel-error"),
        });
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
      li.addEventListener("click", () => command("set_page", { page: page.name }));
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
      let depth = 0;
      let parent = widget.parent;
      while (parent && byId[parent] && depth < 8) {
        depth += 1;
        parent = byId[parent].parent;
      }
      li.style.paddingLeft = (6 + depth * 14) + "px";
      li.addEventListener("click", () => command("select", { ids: [widget.id] }));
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
      (next.widget_types || []).forEach((type) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.textContent = type;
        btn.addEventListener("click", () => command("add_widget", { widget_type: type }));
        bar.appendChild(btn);
      });
      bar.dataset.ready = "1";
    }
  }

  function renderProps(widget) {
    const form = $("props");
    const fields = ["id", "type", "x", "y", "width", "height", "text", "min_value", "max_value", "value"];
    fields.forEach((name) => {
      const input = form.elements[name];
      if (!input) return;
      input.value = widget && widget[name] != null ? widget[name] : "";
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

  bindLayerTabs($("left"));
  bindLayerTabs($("right"));

  $("btn-design").addEventListener("click", () => command("set_run_mode", { run: false }));
  $("btn-run").addEventListener("click", () => command("set_run_mode", { run: true }));
  $("btn-sim").addEventListener("click", () => command("start_simulator"));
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
      else if (cmd === "example") command("open_example");
      else if (cmd === "validate") command("validate");
      else if (cmd === "generate") command("generate", {});
      else if (cmd === "new-page") command("new_page");
      else if (cmd === "set-initial") command("set_initial_page");
      else if (cmd === "apply-dsl") command("dsl_replace", { text: $("dsl").value });
      else if (cmd === "repair") command("repair_webview2");
    });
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
    const form = ev.target;
    const patch = {};
    ["x", "y", "width", "height", "min_value", "max_value", "value"].forEach((name) => {
      const value = form.elements[name].value;
      if (value !== "") patch[name] = Number(value);
    });
    patch.text = form.elements.text.value;
    command("apply_properties", { patch: patch });
  });

  window.addEventListener("keydown", (ev) => {
    if (ev.target && /INPUT|TEXTAREA|SELECT/.test(ev.target.tagName)) return;
    if (ev.ctrlKey && ev.key.toLowerCase() === "z") {
      ev.preventDefault();
      command("undo");
    }
    if (ev.ctrlKey && ev.key.toLowerCase() === "y") {
      ev.preventDefault();
      command("redo");
    }
    if (ev.key === "Delete") command("delete");
    if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(ev.key)) {
      ev.preventDefault();
      command("nudge", { keysym: ev.key.replace("Arrow", ""), state: ev.shiftKey ? 1 : 0 });
    }
  });

  window.CanvasBridgeClient.onUiState = applyState;
})();
