/* The route graph is editor-only; preview controls address the active LVGL host. */
(function () {
  "use strict";
  const $ = id => document.getElementById(id);
  const bridge = () => window.CanvasBridgeClient;
  const cmd = (name, payload = {}) => window.EditorChrome.commandAsync(name, payload);
  const json = value => JSON.stringify(value, null, 2);
  const entries = (obj, keys) => Object.fromEntries(keys.filter(k => k in obj).map(k => [k, obj[k]]));
  let target;

  function routes(spec) {
    const result = [];
    const components = new Map((spec.components || []).map(c => [c.name, c]));
    for (const page of spec.pages) {
      function visit(w, path, seen) {
        for (const [name, e] of Object.entries(w.events || {})) {
          if (e.action !== "navigate" && e.action !== "back") continue;
          result.push({from: page.name, to: e.action === "back" ? "↩ 栈顶" : e.page,
            label: `${path} · ${name} · ${e.action === "back" ? "出栈" : "入栈"}${e.transition ? ` · ${e.transition} ${e.duration_ms ?? 250} ms` : ""}`});
        }
        const c = components.get(w.component);
        if (c && !seen.has(c.name)) for (const child of c.widgets) visit(child, path + "/" + child.id, new Set([...seen, c.name]));
      }
      for (const w of page.widgets) visit(w, w.id, new Set());
    }
    for (const o of spec.overlays || []) for (const b of o.buttons || []) {
      if (b.page) result.push({from: `全局 · ${o.name}`, to: b.page, label: `${b.text} · 点击 · 入栈`});
    }
    return result;
  }

  function drawRoutes(spec, current, edges) {
    const ns = "http://www.w3.org/2000/svg";
    const element = (tag, attrs, text) => {
      const el = document.createElementNS(ns, tag);
      for (const [key, val] of Object.entries(attrs)) el.setAttribute(key, val);
      if (text != null) el.textContent = text;
      return el;
    };
    const pages = spec.pages.map(p => p.name);
    const nodes = [...new Set([...pages, ...edges.map(e => e.from), ...edges.map(e => e.to)])];
    const cols = Math.min(3, Math.max(1, nodes.length));
    const boxW = 152, boxH = 34, gapX = 48, gapY = 44, padX = 20, padY = 24;
    const pos = new Map();
    nodes.forEach((name, idx) => {
      const col = idx % cols;
      const row = Math.floor(idx / cols);
      pos.set(name, { x: padX + col * (boxW + gapX), y: padY + row * (boxH + gapY) });
    });
    const rows = Math.max(1, Math.ceil(nodes.length / cols));
    const width = padX * 2 + cols * boxW + Math.max(0, cols - 1) * gapX;
    const height = padY * 2 + rows * boxH + Math.max(0, rows - 1) * gapY;
    const svg = element("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": "页面导航拓扑图" });
    for (const edge of edges) {
      const a = pos.get(edge.from), b = pos.get(edge.to);
      if (!a || !b) continue;
      const x1 = a.x + boxW / 2, y1 = a.y + boxH / 2;
      const x2 = b.x + boxW / 2, y2 = b.y + boxH / 2;
      const dx = x2 - x1, dy = y2 - y1;
      const mx = (x1 + x2) / 2 - dy * 0.18;
      const my = (y1 + y2) / 2 + dx * 0.18;
      const path = element("path", { d: `M ${x1} ${y1} Q ${mx} ${my}, ${x2} ${y2}`, class: "route-curve" });
      path.append(element("title", {}, edge.label));
      svg.append(path);
    }
    nodes.forEach((name) => {
      const p = pos.get(name);
      svg.append(element("rect", {
        x: p.x, y: p.y, width: boxW, height: boxH, rx: 7,
        class: name === current ? "route-current" : "route-node",
      }));
      const label = element("text", { x: p.x + 10, y: p.y + 21 }, (name === spec.initial_page ? "⌂ " : "") + name);
      label.append(element("title", {}, name));
      svg.append(label);
    });
    $("route-map-drawing").replaceChildren(svg);
  }

  $("route-map-open").onclick = async () => {
    const client = bridge(), spec = client.snapshot, current = client.options.page;
    if (!spec?.pages) return;
    const edges = routes(spec);
    drawRoutes(spec, current, edges);
    $("route-map-edges").replaceChildren(...edges.map(e => {
      const li = document.createElement("li"); li.textContent = `${e.from} → ${e.to}　${e.label}`; return li;
    }));
    $("route-map-history").textContent = `初始页：${spec.initial_page}　当前页：${current}　跳转：${edges.length}`;
    $("route-map").showModal();
    if (client.options.run_mode) {
      const r = await cmd("get_route_history");
      if (r.ok && $("route-map").open) $("route-map-history").append(`　返回栈（底 → 顶）：${r.history.join(" → ") || "空"}`);
    }
  };

  const read = id => JSON.parse($(id).value);
  const write = (id, value) => { $(id).value = json(value); };
  const status = text => { $("presentation-message").textContent = text; };
  const attempt = fn => async () => {
    try { await fn(); } catch (e) { status(e.message); }
  };
  $("presentation-open").onclick = () => {
    const client = bridge(), spec = client.snapshot, options = client.options;
    if (!spec?.pages) return;
    const page = spec.pages.find(p => p.name === options.page);
    if (!page) return;
    const id = options.selected_ids?.length === 1 ? options.selected_ids[0] : null;
    const widget = page.widgets.find(w => w.id === id);
    target = {page: page.name, widget: widget?.id || "", revision: client.revision, asset_context_token: options.asset_context_token};
    $("presentation-context").textContent = `${spec.project} / ${page.name}${widget ? " / " + widget.id : ""}`;
    status("");
    $("presentation-design").hidden = !!options.run_mode || !!options.edit_scope || spec.framework !== "lvgl";
    $("presentation-live").hidden = !options.run_mode || !options.wasm_preview;
    if (options.run_mode && !options.wasm_preview) status("在原生模拟器中运行此 SDK 的浮层与主题。");
    else if (options.edit_scope) status("返回页面后可编辑工程设置。");
    const themes = Object.keys(spec.themes || {});
    if (!themes.length && spec.design_tokens) themes.push("light");
    $("presentation-theme").replaceChildren(...themes.map(n => new Option(n, n)));
    $("presentation-theme").value = window.CanvasApp.runTheme?.() || spec.default_theme || themes[0] || "";
    $("presentation-overlay").replaceChildren(...(spec.overlays || []).map(o => new Option(o.name, o.name)));
    write("presentation-colors", entries(spec, ["design_tokens", "default_theme", "themes"]));
    write("presentation-overlays", spec.overlays || []);
    write("presentation-timelines", page.timelines || []);
    $("presentation-widget-section").hidden = !widget;
    $("presentation-add-track").disabled = !widget;
    if (widget) write("presentation-widget", entries(widget, ["style", "styles", "scroll_snap_x", "scroll_snap_y", "scrollbar_mode",
      ...({line: ["points"], spangroup: ["spans"], spinbox: ["digits", "step", "separator", "min_value", "max_value", "value"]}[widget.type] || [])]));
    $("presentation-dialog").showModal();
  };
  $("presentation-theme").onchange = () => status(window.CanvasApp.setRunTheme($("presentation-theme").value) ? "已切换运行配色" : "预览未就绪");
  for (const [id, visible] of [["show", true], ["hide", false]]) $("presentation-" + id).onclick = () => {
    const ok = window.CanvasApp.setRunOverlay($("presentation-overlay").value, visible);
    status(ok ? "已更新运行浮层" : "预览未就绪或未选择浮层");
  };
  $("presentation-seed").onclick = attempt(() => {
    const original = read("presentation-colors");
    const defaults = {surface: "#F5F7FA", primary: "#176488", text: "#19232C", accent: "#17847A", danger: "#BB3936"};
    write("presentation-colors", {...original, design_tokens: {...defaults, ...original.design_tokens}, default_theme: original.default_theme || "light",
      themes: {light: {}, dark: {surface: "#182128", text: "#F2F7FA"}, contrast: {surface: "#000000", text: "#FFFFFF", accent: "#FFFF00"}, ...original.themes}});
  });
  $("presentation-add-overlay").onclick = attempt(() => {
    const items = read("presentation-overlays");
    items.push({name: "notice_" + (items.length + 1), kind: "toast", text: "已保存", timeout_ms: 1500,
      show_on: target.widget ? [{page: target.page, widget: target.widget}] : []});
    write("presentation-overlays", items);
  });
  $("presentation-add-track").onclick = attempt(() => {
    const items = read("presentation-timelines");
    items.push({name: "entry_" + (items.length + 1), trigger: {event: "page_enter"}, tracks: [
      {widget: target.widget, property: "opa", from: 0, to: 255, delay_ms: 0, duration_ms: 250, easing: "ease_out"}]});
    write("presentation-timelines", items);
  });
  $("presentation-save").onclick = attempt(async () => {
    const project = read("presentation-colors"), overlays = read("presentation-overlays");
    if (!Array.isArray(overlays)) throw new Error("浮层必须是数组");
    if (overlays.length) project.overlays = overlays;
    const r = await cmd("set_presentation", {...target, project, timelines: read("presentation-timelines"),
      widget_settings: target.widget ? read("presentation-widget") : {}});
    if (!r.ok) return status(r.error || "未保存");
    $("presentation-dialog").close();
  });
})();
