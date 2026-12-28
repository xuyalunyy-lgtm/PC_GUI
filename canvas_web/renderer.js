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
    const theme = project.default_theme || Object.keys(project.themes || {})[0];
    const palette = {...project.design_tokens, ...project.themes?.[theme]};
    const resolve = color => typeof color === "string" && color.startsWith("$") ? palette[color.slice(1)] : color;
    const pages = project.pages || [{ name: "main", widgets: [] }];
    const wanted = options.page || project.initial_page || (pages[0] && pages[0].name) || "main";
    const editScope = options.edit_scope?.kind === "component" ? options.edit_scope : null;
    const component = editScope && (project.components || []).find((item) => item.name === editScope.name);
    const page = editScope
      ? { name: "component:" + editScope.name, widgets: component?.widgets || [] }
      : pages.find((p) => p.name === wanted) || pages[0] || { name: "main", widgets: [] };
    const screen = (editScope ? component : project.screen) || {};
    const screenW = asInt(screen.width, editScope ? 160 : 320);
    const screenH = asInt(screen.height, editScope ? 80 : 240);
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
      for (const key of Object.keys(style)) if (key.endsWith("_color")) style[key] = resolve(style[key]);
      let assetUrl = null;
      if (widget.asset && options.asset_context_token) {
        const parts = String(widget.asset).replace(/\\/g, "/").split("/");
        if (parts.every(part => part && part !== "." && part !== "..")) {
          assetUrl = "/assets/project/" + encodeURIComponent(options.asset_context_token) + "/" + parts.map(encodeURIComponent).join("/");
        }
      }
      nodes.push({
        id: String(widget.id),
        type: String(widget.type || "label"),
        x, y, w, h,
        text: String(widget.text || ""),
        ...(widget.type === "chart" ? { samples: widget.samples || [] } : {}),
        points: widget.points, spans: widget.spans, digits: widget.digits, separator: widget.separator,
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
          bg_grad_color: style.bg_grad_color, bg_grad_dir: style.bg_grad_dir, line_color: style.line_color, line_width: style.line_width,
        },
        value: widget.value,
        min_value: widget.min_value != null ? widget.min_value : 0,
        max_value: widget.max_value != null ? widget.max_value : 100,
        checked: widget.type === "led" && widget.checked === undefined ? !!Number(widget.value) : !!widget.checked,
        scrollable: String(widget.scrollable || "off"),
        asset: widget.asset || null,
        asset_url: assetUrl,
        native_mp4: widget.native_mp4,
        image_align: String(widget.image_align || "contain"),
        layout: widget.layout || null,
        parent: widget.parent || null,
        parent_layout: widget.parent && byId[widget.parent] && byId[widget.parent].layout
          ? String(byId[widget.parent].layout.type || "absolute") : "absolute",
        grid_cell: widget.grid || null,
        hidden: widget.visible === false,
        locked: !!widget.locked,
      });
    }
    return {
      screen: { width: screenW, height: screenH, bg_color: editScope ? "#e8f5e9" : resolve(pageBackground(page, project)) },
      page: String(page.name || "main"),
      nodes,
      selected_ids: Array.from(selected),
      layout_assist: !!options.layout_assist,
      layout_guides: nodes.filter(function (node) {
        return node.layout && (node.layout.type === "flex" || node.layout.type === "grid");
      }).map(function (node) {
        const layout = node.layout || {};
        return {
          id: node.id,
          type: layout.type,
          x: node.x,
          y: node.y,
          w: node.w,
          h: node.h,
          flow: String(layout.flow || "row"),
          row_gap: Number(layout.row_gap) || 0,
          column_gap: Number(layout.column_gap) || 0,
          main_place: String(layout.main_place || "start"),
          cross_place: String(layout.cross_place || "start"),
          columns: layout.columns || [],
          rows: layout.rows || [],
        };
      }),
      grid: { enabled: !!options.grid_enabled, size: Math.max(1, asInt(options.grid_size, 8)) },
      edit_scope: editScope,
    };
  }

  function updateSize(el, rect, w, h) {
    if (rect.w !== w) el.style.width = (rect.w = w) + "px";
    if (rect.h !== h) el.style.height = (rect.h = h) + "px";
  }

  function updateRect(el, node) {
    const rect = el.__rect || (el.__rect = {});
    if (rect.x !== node.x) el.style.left = (rect.x = node.x) + "px";
    if (rect.y !== node.y) el.style.top = (rect.y = node.y) + "px";
    updateSize(el, rect, node.w, node.h);
  }

  function applyBoxStyle(el, node) {
    const s = node.style || {};
    updateRect(el, node);
    el.style.opacity = String(s.opa != null ? s.opa : 1);
    el.style.borderRadius = (s.radius || 0) + "px";
    el.style.fontSize = (s.font_size || 14) + "px";
    el.style.fontFamily = (s.font_family === "latin" || s.font_family === "montserrat")
      ? "Segoe UI, Arial, sans-serif"
      : "\"Microsoft YaHei\", \"PingFang SC\", sans-serif";
    el.style.color = s.text_color || "#20252B";
    el.style.background = s.bg_color || "transparent";
    if (s.bg_grad_color && ["ver", "hor"].includes(s.bg_grad_dir)) {
      el.style.backgroundImage = `linear-gradient(to ${s.bg_grad_dir === "hor" ? "right" : "bottom"}, ${s.bg_color || "#ffffff"}, ${s.bg_grad_color})`;
    }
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
    const ind = (node.style && node.style.indicator_color) || "#2196F3";
    const knob = (node.style && node.style.knob_color) || ind;
    const trackH = Math.min(node.h, 10);
    const knobR = Math.max(7, Math.min(11, trackH * 0.9));
    const y = node.h / 2;
    const x = knobR + ratio * Math.max(0, node.w - knobR * 2);
    return `<svg class="svg-host" style="overflow:visible" viewBox="0 0 ${node.w} ${node.h}" xmlns="http://www.w3.org/2000/svg">
      <rect x="0" y="${y - trackH / 2}" width="${node.w}" height="${trackH}" rx="${trackH / 2}" fill="rgba(33,150,243,0.22)"/>
      <rect x="0" y="${y - trackH / 2}" width="${Math.max(trackH, x)}" height="${trackH}" rx="${trackH / 2}" fill="${ind}"/>
      <circle cx="${x}" cy="${y}" r="${knobR}" fill="${knob}"/>
    </svg>`;
  }

  function svgBar(node) {
    const min = Number(node.min_value) || 0;
    const max = Number(node.max_value) || 100;
    const value = Number(node.value != null ? node.value : min);
    const ratio = max === min ? 0 : clamp((value - min) / (max - min), 0, 1);
    const ind = (node.style && node.style.indicator_color) || "#2196F3";
    const rx = Math.round(node.h / 2);
    return `<svg class="svg-host" viewBox="0 0 ${node.w} ${node.h}" xmlns="http://www.w3.org/2000/svg">
      <rect x="0" y="0" width="${node.w}" height="${node.h}" rx="${rx}" fill="rgba(33,150,243,0.22)"/>
      <rect x="0" y="0" width="${Math.round(node.w * ratio)}" height="${node.h}" rx="${rx}" fill="${ind}"/>
    </svg>`;
  }

  function svgSwitch(node) {
    const on = !!node.checked || Number(node.value) >= 1;
    const bg = on ? ((node.style && node.style.indicator_color) || "#2196F3") : "#e0e0e0";
    const pad = Math.max(3, Math.round(node.h * 0.12));
    const kr = Math.max(4, node.h / 2 - pad);
    const kx = on ? node.w - node.h / 2 : node.h / 2;
    return `<svg class="svg-host" viewBox="0 0 ${node.w} ${node.h}" xmlns="http://www.w3.org/2000/svg">
      <rect x="0" y="0" width="${node.w}" height="${node.h}" rx="${node.h / 2}" fill="${bg}"/>
      <circle cx="${kx}" cy="${node.h / 2}" r="${kr}" fill="#ffffff"/>
    </svg>`;
  }

  function svgArc(node) {
    const min = Number(node.min_value) || 0;
    const max = Number(node.max_value) || 100;
    const value = Number(node.value != null ? node.value : min);
    const ratio = max === min ? 0 : clamp((value - min) / (max - min), 0, 1);
    const cx = node.w / 2, cy = node.h / 2;
    const strokeW = Math.max(6, Math.min(10, Math.round(Math.min(node.w, node.h) * 0.095)));
    const r = Math.min(cx, cy) - strokeW / 2 - 4;
    const start = Math.PI * 0.75;
    const end = start + ratio * Math.PI * 1.5;
    const x1 = cx + r * Math.cos(start), y1 = cy + r * Math.sin(start);
    const x2 = cx + r * Math.cos(end), y2 = cy + r * Math.sin(end);
    const large = ratio > 0.66 ? 1 : 0;
    const ind = (node.style && node.style.indicator_color) || "#2196F3";
    return `<svg class="svg-host" viewBox="0 0 ${node.w} ${node.h}" xmlns="http://www.w3.org/2000/svg">
      <path d="M ${x1} ${y1} A ${r} ${r} 0 1 1 ${cx + r * Math.cos(start + Math.PI * 1.5)} ${cy + r * Math.sin(start + Math.PI * 1.5)}"
        fill="none" stroke="#e0e0e0" stroke-width="${strokeW}" stroke-linecap="round"/>
      <path d="M ${x1} ${y1} A ${r} ${r} 0 ${large} 1 ${x2} ${y2}" fill="none" stroke="${ind}" stroke-width="${strokeW}" stroke-linecap="round"/>
      <circle cx="${x2}" cy="${y2}" r="${strokeW * 0.75}" fill="${ind}"/>
    </svg>`;
  }

  function renderNode(node) {
    const el = document.createElement("div");
    el.className = "widget " + node.type + (node.image_align ? " " + node.image_align : "");
    el.dataset.id = node.id;
    applyBoxStyle(el, node);
    const t = node.type;
    if (node.hidden) el.style.display = "none";
    if (t === "slider") el.innerHTML = svgSlider(node);
    else if (t === "bar") el.innerHTML = svgBar(node);
    else if (t === "switch") el.innerHTML = svgSwitch(node);
    else if (t === "arc") el.innerHTML = svgArc(node);
    else if (t === "led") {
      const lit = node.checked;
      const col = (node.style && node.style.bg_color) || "#2196F3";
      el.style.borderRadius = "50%";
      el.style.background = lit ? `radial-gradient(circle at 35% 30%, #ffffff 0%, ${col} 45%, ${col} 100%)` : "#1e3a52";
      el.style.boxShadow = lit ? `0 0 10px ${col}88, inset 0 -2px 4px rgba(0,0,0,0.2)` : "inset 0 1px 3px rgba(0,0,0,0.35)";
    } else if (t === "checkbox") {
      el.style.justifyContent = "flex-start";
      el.style.gap = "6px";
      el.style.background = "transparent";
      const box = document.createElement("span");
      box.style.width = "14px";
      box.style.height = "14px";
      const cbAccent = (node.style && node.style.indicator_color) || "#2196F3";
      box.style.border = "2px solid " + cbAccent;
      box.style.borderRadius = "3px";
      box.style.background = node.checked ? cbAccent : ((node.style && node.style.bg_color) || "#fff");
      box.style.flex = "0 0 14px";
      el.appendChild(box);
      el.appendChild(document.createTextNode(node.text || ""));
    } else if (t === "dropdown") {
      if (!(node.style && node.style.bg_color)) el.style.background = "#ffffff";
      el.style.justifyContent = "space-between";
      el.style.padding = "0 8px";
      if (!(node.style && node.style.border_width)) el.style.border = "1px solid " + ((node.style && node.style.border_color) || "#d7dee9");
      const opts = (node.text || "").split("\n").filter(Boolean);
      const selected = Math.max(0, Math.min(opts.length - 1, Number(node.value) || 0));
      el.textContent = opts[selected] || node.id;
      const caret = document.createElement("span");
      caret.textContent = "▾";
      el.appendChild(caret);
    } else if (t === "roller") {
      if (!(node.style && node.style.bg_color)) el.style.background = "#ffffff";
      if (!(node.style && node.style.border_width)) el.style.border = "1px solid " + ((node.style && node.style.border_color) || "#d7dee9");
      el.style.flexDirection = "column";
      const items = (node.text || "").split("\n").filter(Boolean);
      const selected = Math.max(0, Math.min(items.length - 1, Number(node.value) || 0));
      items.slice(0, 3).forEach((item, index) => {
        const row = document.createElement("div");
        row.textContent = item;
        row.style.opacity = index === Math.min(selected, 2) || items.length === 1 ? "1" : "0.45";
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
      el.style.background = (node.style && node.style.bg_color) || "#e9eef5";
      if (!node.hidden) el.style.display = "grid";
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
    } else if (t === "spinbox") {
      const value = Number(node.value ?? node.min_value ?? 0);
      const digits = String(Math.abs(value)).padStart(node.digits || 4, "0");
      const sep = node.separator;
      const sign = value < 0 ? "-" : node.min_value < 0 ? "+" : "";
      el.textContent = sign + (sep > 0 && sep < digits.length ? digits.slice(0, sep) + "." + digits.slice(sep) : digits);
    } else if (t === "spangroup") {
      el.style.alignItems = "baseline";
      el.style.justifyContent = "flex-start";
      for (const run of node.spans || [{text: node.text || "0"}, {text: " %", color: "#808080"}]) {
        const span = document.createElement("span");
        span.textContent = run.text;
        span.style.whiteSpace = "pre-wrap";
        if (run.color) span.style.color = run.color;
        if (run.font_size) span.style.fontSize = run.font_size + "px";
        el.appendChild(span);
      }
    } else if (t === "line") {
      const ns = "http://www.w3.org/2000/svg";
      const svg = document.createElementNS(ns, "svg");
      svg.setAttribute("width", "100%"); svg.setAttribute("height", "100%");
      const line = document.createElementNS(ns, "polyline");
      line.setAttribute("points", (node.points || [[0, 0], [60, 0]]).map(p => p.join(",")).join(" "));
      line.setAttribute("fill", "none");
      line.setAttribute("stroke", node.style.line_color || "#20252B");
      line.setAttribute("stroke-width", node.style.line_width ?? 1);
      svg.appendChild(line); el.appendChild(svg);
    } else if (t === "chart") {
      const chartBg = (node.style && node.style.bg_color) || "#ffffff";
      const chartLine = (node.style && node.style.indicator_color) || "#2196F3";
      const chartGrid = (node.style && node.style.border_color) || "#d7dee9";
      const samples = node.samples || [];
      const low = Math.min(0, ...samples), high = Math.max(100, ...samples);
      const points = samples.map((sample, index) => {
        const x = 4 + index * (node.w - 8) / Math.max(1, samples.length - 1);
        return x + "," + (4 + (high - sample) * (node.h - 8) / (high - low));
      }).join(" ");
      el.innerHTML = `<svg class="svg-host" viewBox="0 0 ${node.w} ${node.h}" xmlns="http://www.w3.org/2000/svg">
        <rect width="100%" height="100%" fill="${chartBg}"/>
        <line x1="0" y1="${node.h * 0.33}" x2="${node.w}" y2="${node.h * 0.33}" stroke="${chartGrid}" stroke-opacity="0.45" stroke-width="1"/>
        <line x1="0" y1="${node.h * 0.66}" x2="${node.w}" y2="${node.h * 0.66}" stroke="${chartGrid}" stroke-opacity="0.45" stroke-width="1"/>
        <polyline fill="none" stroke="${chartLine}" stroke-width="2" points="${points}"/>
      </svg>`;
    } else if (t === "spinner") {
      el.style.border = "3px solid " + ((node.style && node.style.bg_color) || "#d7dee9");
      el.style.borderTopColor = (node.style && node.style.indicator_color) || "#2196F3";
      el.style.borderRadius = "50%";
      el.style.background = "transparent";
    } else if (t === "meter" || t === "scale") {
      if (!(node.style && node.style.bg_color)) el.style.background = "#ffffff";
      if (!(node.style && node.style.border_width)) el.style.border = "1px solid " + ((node.style && node.style.border_color) || "#d7dee9");
      el.textContent = node.text || t;
    } else if (t === "container" && node.native_mp4) {
      el.classList.add("video-placeholder");
      el.textContent = "▶  " + String(node.native_mp4).split(/[\\/]/).pop();
      el.title = "视频播放区域 · 点击「原生验证」播放";
    } else if (["container", "custom_container", "list", "table", "tabview", "tileview"].includes(t)) {
      if (!(node.style && node.style.bg_color)) el.style.background = "rgba(255,255,255,0.35)";
      if (!(node.style && node.style.border_width)) {
        el.style.border = "1px dashed #c5cedb";
      }
      if (t === "tabview") {
        const bar = document.createElement("div");
        bar.className = "preview-tabs";
        String(node.text || "").split(/\r\n?|\n/).forEach((title, index) => {
          const tab = document.createElement("span");
          tab.dataset.tabIndex = String(index);
          tab.textContent = title;
          tab.classList.toggle("active", index === (node.value || 0));
          bar.appendChild(tab);
        });
        el.appendChild(bar);
      }
      if (t === "table" && node.text) {
        const table = document.createElement("table");
        table.className = "preview-table";
        for (const line of node.text.split(/\r\n?|\n/)) {
          const row = table.insertRow();
          for (const cell of line.split(line.includes("\t") ? "\t" : "|")) row.insertCell().textContent = cell;
        }
        el.appendChild(table);
      }
      if (t === "list") el.style.justifyContent = "flex-start";
    } else if (t === "image" && node.asset_url) {
      const img = document.createElement("img");
      img.src = node.asset_url;
      img.alt = node.asset || "";
      if (node.image_align === "center" && node.image_scale && node.image_scale !== 256) {
        img.style.width = "auto";
        img.style.height = "auto";
        img.style.maxWidth = "none";
        img.style.flexShrink = "0";
        img.style.transform = `scale(${node.image_scale / 256})`;
      }
      el.appendChild(img);
    } else if (t === "button") {
      if (!(node.style && node.style.bg_color)) el.style.background = "#3478C9";
      if (!(node.style && node.style.text_color)) el.style.color = "#ffffff";
      if (!(node.style && node.style.radius)) el.style.borderRadius = "6px";
      el.textContent = node.text || node.id;
    } else {
      el.textContent = node.text || "";
    }
    return rememberWidget(el, node);
  }

  function rememberWidget(el, node) {
    // Keep the rendered values separate from the scene's mutable drag/edit nodes.
    el.__paintedNode = { ...node, style: node.style && { ...node.style } };
    return el;
  }

  // Only these values affect renderNode(); selection, lock and layout metadata
  // are consumed by the interaction layer, not the widget's presentation.
  const SIZE_DEPENDENT_TYPES = new Set(["slider", "bar", "switch", "arc", "chart"]);

  function sameWidgetAppearance(previous, node, ignoreText = false) {
    if (previous.type !== node.type || (!ignoreText && previous.text !== node.text) || previous.hidden !== node.hidden
        || previous.scrollable !== node.scrollable || previous.image_align !== node.image_align) return false;
    if (node.type !== "button" && node.type !== "label" && (previous.checked !== node.checked
        || previous.value !== node.value || previous.min_value !== node.min_value || previous.max_value !== node.max_value
        || previous.native_mp4 !== node.native_mp4 || previous.asset !== node.asset
        || previous.asset_url !== node.asset_url || previous.image_scale !== node.image_scale)) return false;
    if ((previous.w !== node.w || previous.h !== node.h) && SIZE_DEPENDENT_TYPES.has(node.type)) return false;
    if (node.type === "chart" && String(previous.samples) !== String(node.samples)) return false;
    if (node.type === "spinbox" && (previous.digits !== node.digits || previous.separator !== node.separator)) return false;
    if (node.type === "spangroup" && previous.spans !== node.spans) return false;
    if (node.type === "line" && (previous.points !== node.points || previous.style?.line_color !== node.style?.line_color
        || previous.style?.line_width !== node.style?.line_width)) return false;
    const a = previous.style;
    const b = node.style;
    if (!a || !b) return a === b;
    // Use direct property reads in the full-page comparison loop.
    return a.opa === b.opa && a.radius === b.radius && a.font_size === b.font_size
      && a.font_family === b.font_family && a.text_color === b.text_color && a.bg_color === b.bg_color
      && a.bg_grad_color === b.bg_grad_color && a.bg_grad_dir === b.bg_grad_dir
      && a.border_width === b.border_width && a.border_color === b.border_color
      && a.pad_all === b.pad_all && a.indicator_color === b.indicator_color && a.knob_color === b.knob_color;
  }

  function syncWidget(node, el, replace = false) {
    if (replace || !el || !sameWidgetAppearance(el.__paintedNode, node)) {
      const next = renderNode(node);
      if (el) {
        el.replaceWith(next);
        // Leaf updates can replace a mounted widget between full scene paints.
        if (el.__slot) {
          next.__slot = el.__slot;
          next.__slot.element = next;
          el.__slot = null;
        }
      }
      return next;
    }
    updateRect(el, node);
    if (el.__transformed) {
      // A committed or cancelled gesture owns left/top again, even when
      // the authoritative geometry equals the original box.
      el.style.transform = "";
      el.__transformed = false;
    }
    return el;
  }

  function sceneNodesById(scene) {
    if (scene.__nodeById) return scene.__nodeById;
    const nodes = new Map();
    for (const node of scene.nodes || []) nodes.set(node.id, node);
    return (scene.__nodeById = nodes);
  }

  // Pages built from the same layout often have different IDs and captions.
  // Reuse only plain text elements with no focus, scroll or gesture state.
  function reuseTextWidgets(order, nodes, existing) {
    if (order?.length !== nodes.length) return false;
    const replace = [];
    for (let i = 0; i < nodes.length; ++i) {
      const node = nodes[i];
      const el = order[i].element;
      if ((node.type !== "button" && node.type !== "label") || node.scrollable === "on"
          || el.__transformed || !sameWidgetAppearance(el.__paintedNode, node, true)) {
        // If most of the stack changes, replace it as one fragment instead.
        if (replace.push(i) > nodes.length / 2) return false;
      }
    }
    existing.clear();
    let cursor = 0;
    for (let i = 0; i < nodes.length; ++i) {
      const node = nodes[i], slot = order[i], el = slot.element;
      slot.id = node.id;
      if (i === replace[cursor]) {
        cursor++;
        syncWidget(node, el, true);
      } else {
        el.dataset.id = node.id;
        updateRect(el, node);
        const text = node.text || (node.type === "button" ? node.id : "");
        if (el.firstChild?.nodeType === 3 && text) {
          if (el.firstChild.data !== text) el.firstChild.data = text;
        } else if (el.textContent !== text) el.textContent = text;
        rememberWidget(el, node);
      }
      existing.set(node.id, slot.element);
    }
    return true;
  }

  function reconcileWidgets(scene, screen) {
    const existing = screen.__widgetElements || (screen.__widgetElements = new Map());
    const ordered = scene.nodes || [];
    const order = screen.__widgetOrder;
    // Keep the mounted order separate from the live scene. During a deferred
    // paint, hit testing can already point to another page.
    if (order && order.length === ordered.length && existing.size === ordered.length
        && ordered.every((node, i) => node.id === order[i].id)) {
      for (let i = 0; i < ordered.length; ++i) {
        const node = ordered[i];
        const current = order[i].element;
        const el = syncWidget(node, current);
        if (el !== current) existing.set(node.id, el);
      }
      return;
    }
    const nextOrder = [];
    if (ordered.length && (!existing.size || (screen.replaceChildren && !ordered.some(node => existing.has(node.id))))) {
      if (ordered.length >= 160 && reuseTextWidgets(order, ordered, existing)) return;
      // New page without shared widgets. Mount once instead of detaching
      // hundreds of siblings individually before installing the new stack.
      const fragment = document.createDocumentFragment();
      const next = new Map();
      // Only reuse a fresh, detached text widget in this batch. Mounted
      // elements may already carry gesture transforms or preview styles.
      let template;
      for (const node of ordered) {
        let el;
        if ((node.type === "button" || node.type === "label") && template?.cloneNode
            && sameWidgetAppearance(template.__paintedNode, node, true)) {
          el = template.cloneNode(false);
          el.dataset.id = node.id;
          el.__rect = { ...template.__rect };
          updateRect(el, node);
          el.textContent = node.text || (node.type === "button" ? node.id : "");
          rememberWidget(el, node);
        } else {
          template = el = renderNode(node);
        }
        nextOrder.push(el.__slot = {id: node.id, element: el});
        next.set(node.id, el);
        fragment.appendChild(el);
      }
      if (existing.size) screen.replaceChildren(fragment);
      else screen.appendChild(fragment);
      screen.__widgetElements = next;
      screen.__widgetOrder = nextOrder;
      return;
    }
    const nodes = sceneNodesById(scene);
    for (const [id, el] of existing) {
      if (!nodes.has(id)) {
        el.remove();
        existing.delete(id);
      }
    }
    // Bringing a widget to the front should move that single element. A
    // forward walk alone would detach every sibling following the widget.
    const front = ordered[ordered.length - 1]?.id;
    if (order && front !== order[order.length - 1]?.id && existing.has(front)) {
      screen.appendChild(existing.get(front));
    }
    let cursor = screen.firstChild;
    for (const node of ordered) {
      const current = existing.get(node.id);
      const el = syncWidget(node, current);
      if (el !== current) {
        existing.set(node.id, el);
        if (cursor === current) cursor = el;
      }
      // Only move a node if it is not already at its scene z-order position.
      if (el !== cursor) screen.insertBefore(el, cursor);
      nextOrder.push(el.__slot || (el.__slot = {id: node.id, element: el}));
      cursor = el.nextSibling;
    }
    screen.__widgetOrder = nextOrder;
  }

  // The outlines are decorative. On a dense page a separate dashed DOM
  // border per item makes the browser repaint the entire stack on zoom.
  // Keep the selection, handles, layout labels and hit testing independent.
  function paintDenseBounds(scene, assist, leaf) {
    const { width, height } = scene.screen;
    let layer = assist.__boundsLayer;
    if (!layer) {
      const canvas = document.createElement("canvas");
      const ctx = canvas.getContext?.("2d");
      if (!ctx || !ctx.roundRect) return false;
      canvas.className = "assist-outlines";
      canvas.setAttribute("aria-hidden", "true");
      layer = assist.__boundsLayer = { canvas, ctx, rectangles: new Map() };
      assist.appendChild(canvas);
    }
    const { canvas, ctx, rectangles } = layer;
    const scale = width * height <= 524288 ? 2 : 1;
    const sameSize = layer.width === width && layer.height === height && rectangles.size === scene.nodes.length;
    const previous = sameSize && leaf && ctx.clip && rectangles.get(leaf.id);
    if (previous) {
      // Clip to whole backing pixels. A long move should not repaint the
      // strip between the two outlines, and overlapping clips must draw once.
      const regions = [];
      for (const { x, y, w, h } of [previous, leaf]) {
        if (w <= 1 || h <= 1 || x >= width || y >= height || x + w <= 0 || y + h <= 0) continue;
        regions.push({
          left: Math.max(0, Math.floor(x * scale) / scale),
          top: Math.max(0, Math.floor(y * scale) / scale),
          right: Math.min(width, Math.ceil((x + w) * scale) / scale),
          bottom: Math.min(height, Math.ceil((y + h) * scale) / scale),
        });
      }
      const { id, x, y, w, h } = leaf;
      Object.assign(previous, { x, y, w, h });
      if (!regions.length) return true;
      ctx.save();
      try {
        ctx.beginPath();
        for (const { left, top, right, bottom } of regions) {
          ctx.clearRect(left, top, right - left, bottom - top);
          ctx.rect(left, top, right - left, bottom - top);
        }
        ctx.clip();
        drawDenseOutlines(layer, scale, rectangles.values(), regions);
      } finally {
        ctx.restore();
      }
      return true;
    }
    if (sameSize && scene.nodes.every((node, i) => {
          const old = layer.order[i];
          return old.x === node.x && old.y === node.y && old.w === node.w && old.h === node.h;
        })) {
      // Outlines depend only on geometry. Keep the index for the next leaf
      // edit current even if the new page uses completely different IDs.
      if (scene.nodes.some((node, i) => node.id !== layer.order[i].id)) {
        rectangles.clear();
        layer.order.forEach((rect, i) => {
          rect.id = scene.nodes[i].id;
          rectangles.set(rect.id, rect);
        });
      }
      return true;
    }
    layer.width = width;
    layer.height = height;
    if (canvas.width !== width * scale || canvas.height !== height * scale) {
      canvas.width = width * scale;
      canvas.height = height * scale;
    }
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    ctx.clearRect(0, 0, width, height);
    rectangles.clear();
    layer.order = [];
    drawDenseOutlines(layer, scale, scene.nodes);
    return true;
  }

  function drawDenseOutlines(layer, scale, nodes, regions) {
    const { ctx, width, height, rectangles } = layer;
    // Per-paint cache only, bounded even for many distinct widget sizes.
    const stamps = new Map();
    function outline(target, x, y, w, h) {
      target.strokeStyle = "rgba(78,96,132,0.16)";
      target.setLineDash([3, 3]);
      target.beginPath();
      target.roundRect(x + 0.5, y + 0.5, w - 1, h - 1, 2.5);
      target.stroke();
    }
    for (const { id, x, y, w, h } of nodes) {
      if (!regions) {
        const rect = { id, x, y, w, h };
        rectangles.set(id, rect);
        layer.order.push(rect);
      }
      if (w <= 1 || h <= 1 || x >= width || y >= height || x + w <= 0 || y + h <= 0) continue;
      if (regions && !regions.some(r => x < r.right && y < r.bottom && x + w > r.left && y + h > r.top)) continue;
      const key = w + "x" + h;
      let stamp = stamps.get(key);
      if (!stamp && stamps.size < 16 && w * h <= 16384 && Number.isInteger(w) && Number.isInteger(h)) {
        stamp = document.createElement("canvas");
        stamp.width = w * scale;
        stamp.height = h * scale;
        const brush = stamp.getContext("2d");
        if (brush) {
          brush.scale(scale, scale);
          outline(brush, 0, 0, w, h);
          stamps.set(key, stamp);
        } else stamp = null;
      }
      if (stamp) ctx.drawImage(stamp, x, y, w, h);
      else outline(ctx, x, y, w, h);
    }
  }

  function updateAssist(scene, assist) {
    const hidden = !scene.layout_assist;
    if (assist.hidden !== hidden) assist.hidden = hidden;
    const bounds = assist.__bounds || (assist.__bounds = new Map());
    const guides = assist.__guides || (assist.__guides = new Map());
    let grid = assist.__grid;
    if (scene.layout_assist && scene.grid && scene.grid.enabled) {
      if (!grid) {
        grid = document.createElement("div");
        grid.className = "assist-grid";
        assist.prepend(grid);
        assist.__grid = grid;
      }
      const size = scene.grid.size + "px " + scene.grid.size + "px";
      if (grid.style.backgroundSize !== size) grid.style.backgroundSize = size;
    } else if (grid) {
      grid.remove();
      assist.__grid = null;
    }
    const dense = !hidden && scene.nodes?.length >= 160 && scene.screen.width * scene.screen.height <= 2097152;
    if (!dense && assist.__boundsLayer) {
      assist.__boundsLayer.canvas.remove();
      assist.__boundsLayer = null;
    }
    if (hidden) {
      for (const box of bounds.values()) box.remove();
      for (const box of guides.values()) box.remove();
      bounds.clear();
      guides.clear();
      return;
    }
    const nodes = sceneNodesById(scene);
    const wantedGuides = new Set();
    for (const guide of scene.layout_guides || []) {
      wantedGuides.add(guide.id);
      let box = guides.get(guide.id);
      if (!box) {
        box = document.createElement("div");
        box.className = "layout-guide";
        box.dataset.id = guide.id;
        for (const name of ["axis", "label", "tracks"]) {
          const child = document.createElement("div");
          child.className = "layout-guide-" + name;
          box.appendChild(child);
        }
        assist.appendChild(box);
        guides.set(guide.id, box);
      }
      updateRect(box, nodes.get(guide.id) || guide);
      updateLayoutGuide(box, guide);
    }
    for (const [id, box] of guides) {
      if (!wantedGuides.has(id)) {
        box.remove();
        guides.delete(id);
      }
    }
    if (dense && paintDenseBounds(scene, assist)) {
      for (const box of bounds.values()) box.remove();
      bounds.clear();
      return;
    }
    for (const [id, box] of bounds) {
      if (!nodes.has(id)) {
        box.remove();
        bounds.delete(id);
      }
    }
    for (const node of scene.nodes || []) {
      let box = bounds.get(node.id);
      if (!box) {
        box = document.createElement("div");
        box.className = "assist-bounds";
        box.dataset.id = node.id;
        assist.appendChild(box);
        bounds.set(node.id, box);
      }
      updateRect(box, node);
    }
  }

  function updateLayoutGuide(box, guide) {
    const axis = box.firstChild;
    const label = axis.nextSibling;
    const tracks = label.nextSibling;
    const rowGap = Number(guide.row_gap) || 0;
    const columnGap = Number(guide.column_gap) || 0;
    const grid = guide.type === "grid";
    const cols = grid ? (guide.columns?.length || 0) : 0;
    const rows = grid ? (guide.rows?.length || 0) : 0;
    const flow = String(guide.flow || "row");
    const mode = grid ? "grid" : (flow.includes("column") ? "column" : "row");
    const axisClass = "layout-guide-axis is-" + mode;
    const caption = grid ? "Grid · " + cols + "×" + rows + " · gap " + columnGap + "/" + rowGap
      : "Flex · " + flow + " · gap " + rowGap + "/" + columnGap;
    if (box.dataset.type !== guide.type) box.dataset.type = guide.type;
    if (axis.className !== axisClass) axis.className = axisClass;
    if (label.textContent !== caption) label.textContent = caption;
    if (tracks.__columns === cols && tracks.__rows === rows) return;
    tracks.__columns = cols;
    tracks.__rows = rows;
    if (tracks.firstChild) tracks.textContent = "";
    for (let c = 1; c < cols; c += 1) {
      const line = document.createElement("div");
      line.className = "layout-guide-track is-col";
      line.style.left = ((c / cols) * 100) + "%";
      tracks.appendChild(line);
    }
    for (let r = 1; r < rows; r += 1) {
      const line = document.createElement("div");
      line.className = "layout-guide-track is-row";
      line.style.top = ((r / rows) * 100) + "%";
      tracks.appendChild(line);
    }
  }

  const HANDLE_DIRECTIONS = ["nw", "n", "ne", "e", "se", "s", "sw", "w"];

  function updateSelection(scene, selection) {
    const runMode = !!(window.CanvasBridgeClient && window.CanvasBridgeClient.options && window.CanvasBridgeClient.options.run_mode);
    const selected = runMode ? new Set() : new Set(scene.selected_ids || []);
    const nodes = sceneNodesById(scene);
    const existing = selection.__selectionElements || new Map();
    if (!selection.__selectionElements) selection.__selectionElements = existing;
    selected.forEach((id) => {
      const node = nodes.get(id);
      if (!node) return;
      let box = existing.get(id);
      if (!box) {
        box = document.createElement("div");
        box.className = "sel-box";
        box.dataset.id = id;
        for (const direction of HANDLE_DIRECTIONS) {
          const handle = document.createElement("div");
          handle.className = "sel-handle handle-" + direction;
          handle.dataset.id = id;
          handle.dataset.direction = direction;
          box.appendChild(handle);
        }
        selection.appendChild(box);
        existing.set(id, box);
      }
      box.classList.toggle("movable", !node.locked && !node.hidden);
      updateRect(box, node);
    });
    existing.forEach((box, id) => { if (!selected.has(id) || !nodes.has(id)) { box.remove(); existing.delete(id); } });
  }

  function paintChangedNodes(scene, roots, changed, options, leafOnly = true) {
    const layer = roots.assist.__boundsLayer;
    let boundsChanged = false;
    for (const changedNode of changed) {
      const widgets = roots.screen.__widgetElements;
      const widget = widgets && widgets.get(changedNode.id);
      if (widget) widgets.set(changedNode.id, syncWidget(changedNode, widget));
      if (!options || options.assist !== false) {
        if (layer) {
          const old = layer.rectangles.get(changedNode.id);
          if (!old || old.x !== changedNode.x || old.y !== changedNode.y ||
              old.w !== changedNode.w || old.h !== changedNode.h) boundsChanged = true;
        }
        const bounds = roots.assist.__bounds?.get(changedNode.id);
        const guide = roots.assist.__guides?.get(changedNode.id);
        if (bounds) updateRect(bounds, changedNode);
        if (guide) updateRect(guide, changedNode);
      }
    }
    if (boundsChanged) paintDenseBounds(scene, roots.assist, leafOnly && changed.length === 1 && changed[0]);
    updateSelection(scene, roots.selection);
  }

  /** Selection updates leave both the widget stack and the layout assist alone. */
  function updateInteraction(scene, roots, changedNode, options) {
    if (!scene || !roots) return;
    paintChangedNodes(scene, roots, changedNode ? [changedNode] : [], options, false);
  }

  function updateTransientNode(node, roots, base) {
    if (!node || !roots) return;
    const widget = roots.screen.__widgetElements && roots.screen.__widgetElements.get(node.id);
    if (!widget) return;
    if (base && Number.isFinite(Number(base.x)) && Number.isFinite(Number(base.y))) {
      const transform = "translate3d(" + (node.x - base.x) + "px," + (node.y - base.y) + "px,0)";
      if (widget.style.transform !== transform) widget.style.transform = transform;
      widget.__transformed = true;
      updateSize(widget, widget.__rect, node.w, node.h);
    } else {
      roots.screen.__widgetElements.set(node.id, syncWidget(node, widget));
    }
  }

  function updateHover(scene, roots, hoveredId) {
    if (!roots || !roots.selection) return;
    const selection = roots.selection;
    const runMode = !!(window.CanvasBridgeClient && window.CanvasBridgeClient.options && window.CanvasBridgeClient.options.run_mode);
    let box = selection.__hoverBox || null;
    const selected = scene && Array.isArray(scene.selected_ids) ? scene.selected_ids : [];
    const node = (!runMode && scene && hoveredId && !selected.includes(hoveredId))
      ? sceneNodesById(scene).get(hoveredId)
      : null;
    if (!node || node.hidden) {
      if (box) box.hidden = true;
      return;
    }
    if (!box) {
      box = document.createElement("div");
      box.className = "hover-box";
      const tag = document.createElement("span");
      tag.className = "hover-box-tag";
      box.appendChild(tag);
      box.__tag = tag;
      selection.appendChild(box);
      selection.__hoverBox = box;
    }
    box.hidden = false;
    box.dataset.id = node.id;
    if (box.__tag && box.__tag.textContent !== node.id) box.__tag.textContent = node.id;
    updateRect(box, node);
  }

  function updateMarquee(roots, rect) {
    let box = roots.selection.querySelector(":scope > .selection-marquee");
    if (!rect) {
      if (box) box.remove();
      return;
    }
    if (!box) {
      box = document.createElement("div");
      box.className = "selection-marquee";
      roots.selection.appendChild(box);
    }
    box.style.left = rect.x + "px";
    box.style.top = rect.y + "px";
    box.style.width = rect.w + "px";
    box.style.height = rect.h + "px";
  }

  function updateLayoutTarget(roots, node) {
    let box = roots.selection.querySelector(":scope > .layout-drop-target");
    if (!node) {
      if (box) box.remove();
      return;
    }
    if (!box) {
      box = document.createElement("div");
      box.className = "layout-drop-target";
      roots.selection.appendChild(box);
    }
    box.style.left = node.x + "px";
    box.style.top = node.y + "px";
    box.style.width = node.w + "px";
    box.style.height = node.h + "px";
  }

  function updateSnapGuides(roots, guides) {
    const host = roots.assist || roots.selection;
    if (!host) return;
    const cache = host.__snapGuideElements || { x: [], y: [] };
    host.__snapGuideElements = cache;
    const syncAxis = (axis, values) => {
      const lines = cache[axis];
      const wanted = values || [];
      for (let index = 0; index < wanted.length; index += 1) {
        let line = lines[index];
        if (!line) {
          line = document.createElement("div");
          line.className = "snap-guide is-" + axis;
          lines[index] = line;
          host.appendChild(line);
        }
        if (axis === "x") line.style.left = wanted[index] + "px";
        else line.style.top = wanted[index] + "px";
      }
      while (lines.length > wanted.length) lines.pop().remove();
    };
    syncAxis("x", guides && guides.x);
    syncAxis("y", guides && guides.y);
  }

  function updateTransformHud(roots, info) {
    let hud = roots.selection.querySelector(":scope > .transform-hud");
    if (!info) {
      if (hud) hud.remove();
      return;
    }
    if (!hud) {
      hud = document.createElement("div");
      hud.className = "transform-hud";
      roots.selection.appendChild(hud);
    }
    hud.textContent = info.label || (info.x + "," + info.y + " · " + info.w + "×" + info.h);
    hud.style.left = Math.max(0, info.x) + "px";
    hud.style.top = Math.max(0, info.y - 18) + "px";
  }

  function updateEditScope(roots, scope) {
    let banner = document.getElementById("edit-scope-banner");
    if (!scope) {
      if (banner) banner.hidden = true;
      if (roots.stage) roots.stage.classList.remove("is-component-scope");
      return;
    }
    if (!banner) {
      banner = document.createElement("div");
      banner.id = "edit-scope-banner";
      banner.innerHTML = '<span></span><button type="button" id="btn-exit-scope">退出</button>';
      const wrap = document.getElementById("stage-wrap") || roots.stage && roots.stage.parentElement;
      if (wrap) wrap.prepend(banner);
      banner.querySelector("#btn-exit-scope").addEventListener("click", function () {
        window.CanvasBridgeClient.intent({ type: "exit_scope" });
      });
    }
    banner.hidden = false;
    banner.querySelector("span").textContent = scope.label || ("编辑组件 " + (scope.name || ""));
    if (roots.stage) roots.stage.classList.add("is-component-scope");
  }

  function updateScreenBackground(screen, sceneScreen) {
    const background = screen.dataset.previewFallback === "overlay" ? "transparent" : (sceneScreen?.bg_color || "#f3f5f7");
    if (screen.__background === background) return;
    screen.style.background = background;
    screen.__background = background;
  }

  function paintScene(scene, roots, deferWidgetLayers = false) {
    const screen = roots.screen;
    const sw = scene.screen.width;
    const sh = scene.screen.height;
    const size = screen.__size || (screen.__size = {});
    const needsFit = size.w !== sw || size.h !== sh;
    updateSize(screen, size, sw, sh);
    if (needsFit) fitStage(roots.stage, sw, sh);
    updateScreenBackground(screen, scene.screen);
    if (!deferWidgetLayers) {
      reconcileWidgets(scene, screen);
      updateAssist(scene, roots.assist);
    }
    updateSelection(scene, roots.selection);
  }

  let zoomOverride = null;
  function fitStage(stage, sw, sh) {
    const slot = document.getElementById("stage-slot") || stage.parentElement;
    const wrap = document.getElementById("stage-wrap") || (slot && slot.parentElement);
    const pad = 24;
    const aw = Math.max(40, (wrap ? wrap.clientWidth : 320) - pad);
    const toolbar = document.getElementById("canvas-toolbar");
    const ah = Math.max(40, (wrap ? wrap.clientHeight : 240) - pad * 2 - (toolbar ? toolbar.offsetHeight : 0));
    const dpr = Math.max(1, Number(global.devicePixelRatio) || 1);
    const rawFit = Math.max(0.15, Math.min(aw / sw, ah / sh, 2));
    // Snap auto-fit to half-integer physical pixel steps (>= 1.0 physical px) so e.g. 1.75x fits at 1.5x instead of dropping to 1.0x.
    const fitScale = rawFit * dpr >= 1
      ? Math.max(0.15, Math.floor(rawFit * dpr * 2) / (dpr * 2))
      : Math.max(0.15, Math.floor(rawFit * 20) / 20);
    // Manual zoom stops are expressed in physical device pixels (100% = 1:1 physical pixel, 200% = 2:1)
    // so 100%/200%/300%/400% stay crisp ("pixelated") even under 125%/150% Windows display scaling.
    const manualPhys = Math.max(0.25, Math.min(Number(zoomOverride) || 1, 4));
    const scale = zoomOverride == null ? fitScale : Math.max(0.1, Math.min(manualPhys / dpr, 4));
    if (slot) {
      slot.style.width = Math.round(sw * scale) + "px";
      slot.style.height = Math.round(sh * scale) + "px";
    }
    const captionSize = document.getElementById("artboard-size");
    if (captionSize) captionSize.textContent = `${sw} × ${sh}`;
    stage.style.width = sw + "px";
    stage.style.height = sh + "px";
    stage.style.transformOrigin = "top left";
    stage.style.transform = "scale(" + scale + ")";
    const handles = document.getElementById("selection") || stage;
    handles.style.setProperty("--handle-unscale", String(1 / scale));
    const physScale = scale * dpr;
    stage.dataset.scale = String(scale);
    stage.dataset.dpr = String(dpr);
    stage.dataset.physicalScale = String(physScale);
    const exactPixel = Math.abs(physScale - Math.round(physScale)) < 0.02;
    const lvglCanvas = document.getElementById("lvgl-canvas");
    if (lvglCanvas) lvglCanvas.style.imageRendering = exactPixel ? "pixelated" : "auto";
  }

  function setZoom(value) {
    zoomOverride = value === "fit" || value == null ? null : Number(value);
    const current = document.getElementById("screen");
    const stage = document.getElementById("stage");
    if (current && stage && current.style.width && current.style.height) {
      fitStage(stage, parseFloat(current.style.width), parseFloat(current.style.height));
      if (global.CanvasInteract && typeof global.CanvasInteract.refreshStageMetrics === "function") {
        global.CanvasInteract.refreshStageMetrics();
      }
    }
  }

  global.CanvasRenderer = {
    buildSceneFromSnapshot,
    paintScene,
    paintChangedNodes,
    reconcileWidgets,
    updateScreenBackground,
    updateInteraction,
    updateSelectionOnly: updateSelection,
    updateTransientNode,
    updateHover,
    updateMarquee,
    updateLayoutTarget,
    updateSnapGuides,
    updateTransformHud,
    updateEditScope,
    fitStage,
    setZoom,
    asInt,
    dim,
  };
})(window);
