/* DSL / scene → DOM + SVG */
(function (global) {
  "use strict";

  function clamp(n, lo, hi) {
    return Math.max(lo, Math.min(hi, n));
  }

  function asInt(v, d) {
    const n = Number(v);
    return Number.isFinite(n) ? Math.trunc(n) : d;
  }

  function dim(value, parent, fallback) {
    if (typeof value === "number") return Math.max(0, Math.trunc(value));
    const text = String(value == null ? "" : value).trim().toLowerCase();
    if (text.endsWith("%")) {
      const pct = parseFloat(text.slice(0, -1));
      if (Number.isFinite(pct)) return Math.max(0, Math.round(parent * pct / 100));
      return fallback;
    }
    if (text === "content" || text === "auto" || text === "") return fallback;
    const n = parseFloat(text);
    return Number.isFinite(n) ? Math.max(0, Math.trunc(n)) : fallback;
  }

  function styleOf(widget) {
    const style = Object.assign({}, widget.style || {});
    const styles = widget.styles || [];
    for (const entry of styles) {
      if (!entry || typeof entry !== "object") continue;
      const part = String(entry.part || "main");
      const state = String(entry.state || "default");
      if (state !== "default" && state !== "") continue;
      const props = entry.props || {};
      if (part === "main" || part === "") Object.assign(style, props);
      else if (part === "indicator" && props.bg_color) style.indicator_color = props.bg_color;
      else if (part === "knob" && props.bg_color) style.knob_color = props.bg_color;
    }
    return style;
  }

  function contentSize(widget) {
    const text = String(widget.text || widget.id || "");
    const font = asInt(styleOf(widget).font_size, 14);
    let w = Math.max(24, Math.min(240, 8 + Math.trunc(text.length * font * 0.6)));
    let h = Math.max(20, font + 12);
    const t = String(widget.type || "");
    if (t === "slider" || t === "bar") return [120, 20];
    if (t === "switch" || t === "led" || t === "checkbox") return [48, 28];
    if (t === "arc") return [80, 80];
    if (t === "image") return [64, 64];
    if (["container", "custom_container", "list", "table", "tabview", "tileview"].includes(t)) return [120, 80];
    return [w, h];
  }

  function absXY(widgetsById, id, memo) {
    if (memo[id]) return memo[id];
    const w = widgetsById[id];
    if (!w) return [0, 0];
    const parent = w.parent;
    let x = asInt(w.x, 0);
    let y = asInt(w.y, 0);
    if (parent && widgetsById[parent]) {
      const [px, py] = absXY(widgetsById, parent, memo);
      x += px;
      y += py;
    }
    memo[id] = [x, y];
    return memo[id];
  }

  function pageBackground(page, project) {
    for (const source of [page, project]) {
      if (source && source.style && source.style.bg_color) return String(source.style.bg_color);
    }
    if (project.screen && project.screen.bg_color) return String(project.screen.bg_color);
    return "#f3f5f7";
  }

  function buildSceneFromSnapshot(snapshot, options) {
    options = options || {};
    const project = snapshot || {};
    const pages = project.pages || [{ name: "main", widgets: [] }];
    const wanted = options.page || project.initial_page || (pages[0] && pages[0].name) || "main";
    let page = pages.find((p) => p.name === wanted) || pages[0] || { name: "main", widgets: [] };
    const screen = project.screen || {};
    const screenW = asInt(screen.width, 320);
    const screenH = asInt(screen.height, 240);
    const widgets = page.widgets || [];
    const byId = {};
    for (const w of widgets) if (w && w.id) byId[w.id] = w;
    const sizes = {};
    function sizeOf(id) {
      if (sizes[id]) return sizes[id];
      const widget = byId[id];
      const parent = widget && widget.parent;
      const pw = parent && byId[parent] ? sizeOf(parent)[0] : screenW;
      const ph = parent && byId[parent] ? sizeOf(parent)[1] : screenH;
      const [cw, ch] = contentSize(widget);
      const width = dim(widget.width != null ? widget.width : cw, pw, cw);
      const height = dim(widget.height != null ? widget.height : ch, ph, ch);
      sizes[id] = [width, height];
      return sizes[id];
    }
    const memo = {};
    const selected = new Set(options.selected_ids || []);
    const nodes = [];
    for (const widget of widgets) {
      if (!widget || !widget.id) continue;
      const [x, y] = absXY(byId, widget.id, memo);
      const [w, h] = sizeOf(widget.id);
      const style = styleOf(widget);
      let assetUrl = null;
      if (widget.asset) assetUrl = "/assets/project/" + String(widget.asset).replace(/^\/+/, "");
      nodes.push({
        id: String(widget.id),
        type: String(widget.type || "label"),
        x, y, w, h,
        text: String(widget.text || ""),
        selected: selected.has(String(widget.id)),
        style: {
          bg_color: style.bg_color || null,
          text_color: style.text_color || "#20252B",
          border_color: style.border_color || null,
          border_width: asInt(style.border_width, 0),
          radius: asInt(style.radius, 0),
          opa: clamp(asInt(style.opa, 255) / 255, 0, 1),
          font_size: asInt(style.font_size, 14),
          pad_all: asInt(style.pad_all, 0),
          indicator_color: style.indicator_color || null,
          knob_color: style.knob_color || null,
        },
        value: widget.value,
        min_value: widget.min_value != null ? widget.min_value : 0,
        max_value: widget.max_value != null ? widget.max_value : 100,
        checked: !!widget.checked,
        scrollable: String(widget.scrollable || "off"),
        asset: widget.asset || null,
        asset_url: assetUrl,
        image_align: String(widget.image_align || "contain"),
        layout: widget.layout || null,
        parent: widget.parent || null,
      });
    }
    return {
      screen: { width: screenW, height: screenH, bg_color: pageBackground(page, project) },
      page: String(page.name || "main"),
      nodes,
      selected_ids: Array.from(selected),
      layout_assist: !!options.layout_assist,
      grid: { enabled: !!options.grid_enabled, size: Math.max(1, asInt(options.grid_size, 8)) },
    };
  }

  function applyBoxStyle(el, node) {
    const s = node.style || {};
    el.style.left = node.x + "px";
    el.style.top = node.y + "px";
    el.style.width = node.w + "px";
    el.style.height = node.h + "px";
    el.style.opacity = String(s.opa != null ? s.opa : 1);
    el.style.borderRadius = (s.radius || 0) + "px";
    el.style.fontSize = (s.font_size || 14) + "px";
    el.style.fontFamily = (s.font_family === "latin" || s.font_family === "montserrat")
      ? "Segoe UI, Arial, sans-serif"
      : "\"Microsoft YaHei\", \"PingFang SC\", sans-serif";
    el.style.color = s.text_color || "#20252B";
    el.style.background = s.bg_color || "transparent";
    el.style.border = (s.border_width || 0) > 0
      ? (s.border_width + "px solid " + (s.border_color || "#d7dee9"))
      : "none";
    el.style.padding = (s.pad_all || 0) + "px";
    if (node.scrollable === "on") el.style.overflow = "auto";
  }

  function svgSlider(node) {
    const min = Number(node.min_value) || 0;
    const max = Number(node.max_value) || 100;
    const value = Number(node.value != null ? node.value : min);
    const ratio = max === min ? 0 : clamp((value - min) / (max - min), 0, 1);
    const ind = (node.style && node.style.indicator_color) || "#3478C9";
    const knob = (node.style && node.style.knob_color) || "#FFFFFF";
    const y = Math.max(4, node.h / 2);
    const x = 6 + ratio * Math.max(0, node.w - 12);
    return `<svg class="svg-host" viewBox="0 0 ${node.w} ${node.h}" xmlns="http://www.w3.org/2000/svg">
      <rect x="4" y="${y - 3}" width="${node.w - 8}" height="6" rx="3" fill="#d7dee9"/>
      <rect x="4" y="${y - 3}" width="${Math.max(0, x - 4)}" height="6" rx="3" fill="${ind}"/>
      <circle cx="${x}" cy="${y}" r="7" fill="${knob}" stroke="#8b96a3" stroke-width="1"/>
    </svg>`;
  }

  function svgBar(node) {
    const min = Number(node.min_value) || 0;
    const max = Number(node.max_value) || 100;
    const value = Number(node.value != null ? node.value : min);
    const ratio = max === min ? 0 : clamp((value - min) / (max - min), 0, 1);
    const ind = (node.style && node.style.indicator_color) || "#3478C9";
    return `<svg class="svg-host" viewBox="0 0 ${node.w} ${node.h}" xmlns="http://www.w3.org/2000/svg">
      <rect x="0" y="0" width="${node.w}" height="${node.h}" rx="4" fill="#d7dee9"/>
      <rect x="0" y="0" width="${Math.round(node.w * ratio)}" height="${node.h}" rx="4" fill="${ind}"/>
    </svg>`;
  }

  function svgSwitch(node) {
    const on = !!node.checked || Number(node.value) >= 1;
    const bg = on ? ((node.style && node.style.indicator_color) || "#3478C9") : "#c5cedb";
    const kx = on ? node.w - node.h / 2 : node.h / 2;
    return `<svg class="svg-host" viewBox="0 0 ${node.w} ${node.h}" xmlns="http://www.w3.org/2000/svg">
      <rect x="1" y="1" width="${node.w - 2}" height="${node.h - 2}" rx="${node.h / 2}" fill="${bg}"/>
      <circle cx="${kx}" cy="${node.h / 2}" r="${node.h / 2 - 3}" fill="#fff"/>
    </svg>`;
  }

  function svgArc(node) {
    const min = Number(node.min_value) || 0;
    const max = Number(node.max_value) || 100;
    const value = Number(node.value != null ? node.value : min);
    const ratio = max === min ? 0 : clamp((value - min) / (max - min), 0, 1);
    const cx = node.w / 2, cy = node.h / 2;
    const r = Math.min(cx, cy) - 6;
    const start = -Math.PI * 0.75;
    const end = start + ratio * Math.PI * 1.5;
    const x1 = cx + r * Math.cos(start), y1 = cy + r * Math.sin(start);
    const x2 = cx + r * Math.cos(end), y2 = cy + r * Math.sin(end);
    const large = ratio > 0.66 ? 1 : 0;
    const ind = (node.style && node.style.indicator_color) || "#3478C9";
    return `<svg class="svg-host" viewBox="0 0 ${node.w} ${node.h}" xmlns="http://www.w3.org/2000/svg">
      <path d="M ${cx + r * Math.cos(start)} ${cy + r * Math.sin(start)} A ${r} ${r} 0 1 1 ${cx + r * Math.cos(start + Math.PI * 1.5)} ${cy + r * Math.sin(start + Math.PI * 1.5)}"
        fill="none" stroke="#d7dee9" stroke-width="8" stroke-linecap="round"/>
      <path d="M ${x1} ${y1} A ${r} ${r} 0 ${large} 1 ${x2} ${y2}" fill="none" stroke="${ind}" stroke-width="8" stroke-linecap="round"/>
      <text x="${cx}" y="${cy + 4}" text-anchor="middle" font-size="12" fill="#20252B">${Math.round(value)}</text>
    </svg>`;
  }

  function renderNode(node) {
    const el = document.createElement("div");
    el.className = "widget " + node.type + (node.image_align ? " " + node.image_align : "");
    el.dataset.id = node.id;
    applyBoxStyle(el, node);
    const t = node.type;
    if (t === "slider") el.innerHTML = svgSlider(node);
    else if (t === "bar") el.innerHTML = svgBar(node);
    else if (t === "switch") el.innerHTML = svgSwitch(node);
    else if (t === "arc") el.innerHTML = svgArc(node);
    else if (t === "led") {
      el.style.borderRadius = "50%";
      el.style.background = node.checked || Number(node.value) ? ((node.style && node.style.bg_color) || "#e53935") : "#8b96a3";
    } else if (t === "checkbox") {
      el.style.justifyContent = "flex-start";
      el.style.gap = "6px";
      el.style.background = "transparent";
      const box = document.createElement("span");
      box.style.width = "14px";
      box.style.height = "14px";
      box.style.border = "2px solid #3478C9";
      box.style.borderRadius = "3px";
      box.style.background = node.checked ? "#3478C9" : "#fff";
      box.style.flex = "0 0 14px";
      el.appendChild(box);
      el.appendChild(document.createTextNode(node.text || ""));
    } else if (t === "dropdown") {
      if (!(node.style && node.style.bg_color)) el.style.background = "#ffffff";
      el.style.justifyContent = "space-between";
      el.style.padding = "0 8px";
      el.style.border = "1px solid #d7dee9";
      el.textContent = (node.text || "").split("\n")[0] || node.id;
      const caret = document.createElement("span");
      caret.textContent = "▾";
      el.appendChild(caret);
    } else if (t === "roller") {
      el.style.background = "#ffffff";
      el.style.flexDirection = "column";
      const items = (node.text || "").split("\n").filter(Boolean);
      items.slice(0, 3).forEach((item, index) => {
        const row = document.createElement("div");
        row.textContent = item;
        row.style.opacity = index === 1 || items.length === 1 ? "1" : "0.45";
        el.appendChild(row);
      });
    } else if (t === "textarea") {
      el.style.background = (node.style && node.style.bg_color) || "#ffffff";
      el.style.border = "1px solid " + ((node.style && node.style.border_color) || "#8b96a3");
      el.style.alignItems = "flex-start";
      el.style.justifyContent = "flex-start";
      el.style.padding = "4px";
      el.textContent = node.text || "";
    } else if (t === "keyboard") {
      if (node.hidden) el.style.display = "none";
      el.style.background = (node.style && node.style.bg_color) || "#e9eef5";
      el.style.display = node.hidden ? "none" : "grid";
      el.style.gridTemplateColumns = "repeat(10, 1fr)";
      el.style.gap = "3px";
      el.style.padding = "6px";
      el.style.overflow = "hidden";
      const keys = "1234567890qwertyuiopasdfghjklz".split("");
      keys.forEach((ch) => {
        const key = document.createElement("button");
        key.type = "button";
        key.dataset.key = ch;
        key.textContent = ch;
        key.style.fontSize = "11px";
        key.style.padding = "0";
        key.style.background = "#fff";
        key.style.color = "#20252b";
        el.appendChild(key);
      });
      [["space", "␣"], ["bksp", "⌫"], ["ok", "OK"]].forEach(([code, label]) => {
        const key = document.createElement("button");
        key.type = "button";
        key.dataset.key = code;
        key.textContent = label;
        key.style.gridColumn = "span 2";
        key.style.fontSize = "11px";
        key.style.background = "#fff";
        el.appendChild(key);
      });
    } else if (t === "chart") {
      el.innerHTML = `<svg class="svg-host" viewBox="0 0 ${node.w} ${node.h}" xmlns="http://www.w3.org/2000/svg">
        <rect width="100%" height="100%" fill="#fff"/>
        <polyline fill="none" stroke="#3478C9" stroke-width="2" points="4,${node.h - 8} ${node.w * 0.3},${node.h * 0.4} ${node.w * 0.6},${node.h * 0.55} ${node.w - 4},8"/>
      </svg>`;
    } else if (t === "spinner") {
      el.style.border = "3px solid #d7dee9";
      el.style.borderTopColor = "#3478C9";
      el.style.borderRadius = "50%";
      el.style.background = "transparent";
    } else if (t === "meter" || t === "scale") {
      el.style.background = "#ffffff";
      el.style.border = "1px solid #d7dee9";
      el.textContent = node.text || t;
    } else if (["container", "custom_container", "list", "table", "tabview", "tileview"].includes(t)) {
      if (!(node.style && node.style.bg_color)) el.style.background = "rgba(255,255,255,0.35)";
      if (!(node.style && node.style.border_width)) {
        el.style.border = "1px dashed #c5cedb";
      }
      if (t === "tabview") el.textContent = node.text || "Tab";
      if (t === "list") el.style.justifyContent = "flex-start";
    } else if (t === "image" && node.asset_url) {
      const img = document.createElement("img");
      img.src = node.asset_url;
      img.alt = node.asset || "";
      el.appendChild(img);
    } else if (t === "button") {
      if (!(node.style && node.style.bg_color)) el.style.background = "#3478C9";
      if (!(node.style && node.style.text_color)) el.style.color = "#ffffff";
      if (!(node.style && node.style.radius)) el.style.borderRadius = "6px";
      el.textContent = node.text || node.id;
    } else {
      el.textContent = node.text || "";
    }
    return el;
  }

  function paintScene(scene, roots) {
    const screen = roots.screen;
    const assist = roots.assist;
    const selection = roots.selection;
    const sw = scene.screen.width;
    const sh = scene.screen.height;
    screen.style.width = sw + "px";
    screen.style.height = sh + "px";
    // WASM overlay 时背景必须透明，否则会盖住下方 #lvgl-canvas（inline style 优先于 CSS）。
    if (screen.dataset.previewFallback === "overlay") {
      screen.style.background = "transparent";
    } else {
      screen.style.background = scene.screen.bg_color || "#f3f5f7";
    }
    screen.innerHTML = "";
    for (const node of scene.nodes || []) {
      screen.appendChild(renderNode(node));
    }
    assist.hidden = !scene.layout_assist;
    assist.innerHTML = "";
    if (scene.layout_assist) {
      if (scene.grid && scene.grid.enabled) {
        const grid = document.createElement("div");
        grid.className = "assist-grid";
        grid.style.backgroundSize = scene.grid.size + "px " + scene.grid.size + "px";
        assist.appendChild(grid);
      }
      for (const node of scene.nodes || []) {
        const box = document.createElement("div");
        box.className = "assist-bounds";
        box.style.left = node.x + "px";
        box.style.top = node.y + "px";
        box.style.width = node.w + "px";
        box.style.height = node.h + "px";
        assist.appendChild(box);
      }
    }
    selection.innerHTML = "";
    const runMode = !!(window.CanvasBridgeClient && window.CanvasBridgeClient.options && window.CanvasBridgeClient.options.run_mode);
    if (!runMode) {
    const selected = new Set(scene.selected_ids || []);
    for (const node of scene.nodes || []) {
      if (!selected.has(node.id) && !node.selected) continue;
      const box = document.createElement("div");
      box.className = "sel-box";
      box.dataset.id = node.id;
      box.style.left = node.x + "px";
      box.style.top = node.y + "px";
      box.style.width = node.w + "px";
      box.style.height = node.h + "px";
      const handle = document.createElement("div");
      handle.className = "sel-handle";
      handle.dataset.id = node.id;
      box.appendChild(handle);
      selection.appendChild(box);
    }
    }
    fitStage(roots.stage, sw, sh);
  }

  function fitStage(stage, sw, sh) {
    const slot = document.getElementById("stage-slot") || stage.parentElement;
    const wrap = document.getElementById("stage-wrap") || (slot && slot.parentElement);
    const pad = 24;
    const aw = Math.max(40, (wrap ? wrap.clientWidth : 320) - pad);
    const ah = Math.max(40, (wrap ? wrap.clientHeight : 240) - pad);
    const scale = Math.max(0.15, Math.min(aw / sw, ah / sh, 2));
    if (slot) {
      slot.style.width = Math.round(sw * scale) + "px";
      slot.style.height = Math.round(sh * scale) + "px";
    }
    stage.style.width = sw + "px";
    stage.style.height = sh + "px";
    stage.style.transformOrigin = "top left";
    stage.style.transform = "scale(" + scale + ")";
    stage.dataset.scale = String(scale);
  }

  global.CanvasRenderer = {
    buildSceneFromSnapshot,
    paintScene,
    fitStage,
    asInt,
    dim,
  };
})(window);
