/* 真实 LVGL WASM 预览运行时。JSON 在此解析，WASM 仅接收类型化参数。 */
(function (global) {
  "use strict";

  const STATUS = Object.freeze({
    LOADING: "loading_wasm", READY: "lvgl_ready", SYNCING: "syncing",
    FONT_CALIBRATING: "font_calibrating", DEGRADED: "preview_degraded",
    DOM_FALLBACK: "dom_fallback", FAILED: "lvgl_failed", MISSING: "wasm_missing",
  });
  const WIDGET = Object.freeze({
    label: 0, button: 1, slider: 2, image: 3, container: 4,
    custom_container: 5, component: 6, switch: 7, checkbox: 8, bar: 9,
    arc: 10, dropdown: 11, roller: 12, textarea: 13, keyboard: 14,
    list: 15, table: 16, tabview: 17, tileview: 18, chart: 19,
    scale: 20, meter: 21, spinner: 22, led: 23,
  });
  const STYLE = Object.freeze({
    bg_color: 0, text_color: 1, border_color: 2, border_width: 3,
    radius: 4, opa: 5, pad_all: 6, pad_top: 7, pad_bottom: 8,
    pad_left: 9, pad_right: 10, text_align: 11, text_letter_space: 12,
    text_line_space: 13, shadow_width: 14, shadow_opa: 15,
    outline_width: 16, outline_opa: 17, transform_rotation: 18,
    transform_scale_x: 19, transform_scale_y: 20, font_size: 21,
    font_family: 22, indicator_color: 23, knob_color: 24,
  });
  const PART = Object.freeze({ main: 0, indicator: 1, knob: 2, items: 3, selected: 4, cursor: 5, scrollbar: 6 });
  const STATE = Object.freeze({ default: 0, pressed: 1, focused: 2, checked: 3, disabled: 4, edited: 5 });
  const SIZE = Object.freeze({ px: 0, pct: 1, content: 2, auto: 3 });
  const FLEX_FLOW = Object.freeze({ row: 0, row_wrap: 1, row_reverse: 2, row_wrap_reverse: 3, column: 4, column_wrap: 5, column_reverse: 6, column_wrap_reverse: 7 });
  const FLEX_ALIGN = Object.freeze({ start: 0, end: 1, center: 2, space_evenly: 3, space_around: 4, space_between: 5 });
  const GRID_ALIGN = Object.freeze({ start: 0, end: 1, center: 2, stretch: 3, space_evenly: 4, space_around: 5, space_between: 6 });
  const TEXT_ALIGN = Object.freeze({ left: 0, center: 1, right: 2, auto: 3 });
  /* 改变控件树 / 资源身份的 opcode；仅 mutate 时复用原 host。 */
  const STRUCTURAL_OPS = Object.freeze({
    reset: 1, create: 1, attach: 1, delete: 1,
    configure_flex: 1, configure_grid: 1, set_grid_cell: 1,
    load_font: 1, load_image: 1,
  });

  function LvglPreviewRuntime(options) {
    this.options = options || {};
    this.canvas = this.options.canvas || null;
    this.status = STATUS.MISSING;
    this.module = null;
    this.host = 0;
    this.generation = 0;
    this.width = 0;
    this.height = 0;
    this.stride = 0;
    this._raf = 0;
    this._lastTs = 0;
    this._pendingAssets = [];
    this._requestToken = 0;
    this._applyTail = Promise.resolve();
    this._structKey = "";
    this._assetAbort = null;
    this.onStatus = this.options.onStatus || function () {};
    this.onError = this.options.onError || function () {};
  }

  LvglPreviewRuntime.STATUS = STATUS;
  LvglPreviewRuntime.PROTOCOL_VERSION = 2;
  LvglPreviewRuntime.WIDGET = WIDGET;
  LvglPreviewRuntime.STYLE = STYLE;

  LvglPreviewRuntime.prototype.setStatus = function (status, detail) {
    this.status = status;
    this.onStatus(status, detail || {});
  };

  LvglPreviewRuntime.prototype.load = async function (scriptUrl) {
    this.setStatus(STATUS.LOADING);
    const url = scriptUrl || this.options.scriptUrl || "/preview_wasm/dist/lvgl_preview.js";
    try {
      if (typeof global.createLvglPreview !== "function") await loadScript(url);
      if (typeof global.createLvglPreview !== "function") {
        this.setStatus(STATUS.MISSING, { url: url });
        return false;
      }
      this.module = await global.createLvglPreview({
        locateFile: (path) => path.endsWith(".wasm")
          ? (this.options.wasmUrl || url.replace(/\.js$/i, ".wasm")) : path,
      });
      this.setStatus(STATUS.READY);
      return true;
    } catch (err) {
      this.setStatus(STATUS.FAILED, { message: String(err && err.message || err) });
      this.onError(err);
      return false;
    }
  };

  LvglPreviewRuntime.prototype._ensureHost = function (width, height) {
    if (this.host && this.width === width && this.height === height) return;
    if (this.host) this.module._js_preview_host_destroy(this.host);
    this.host = this.module._js_preview_host_create(width, height);
    if (!this.host) throw new Error("LVGL framebuffer 创建失败");
    this.width = width;
    this.height = height;
    this.stride = this.module._js_preview_host_stride(this.host);
    if (this.canvas) {
      this.canvas.width = width;
      this.canvas.height = height;
    }
  };

  LvglPreviewRuntime.prototype._withString = function (value, callback) {
    const bytes = new TextEncoder().encode(String(value == null ? "" : value));
    const ptr = this.module._malloc(bytes.length + 1);
    if (!ptr) throw new Error("WASM 字符串内存分配失败");
    this.module.HEAPU8.set(bytes, ptr);
    this.module.HEAPU8[ptr + bytes.length] = 0;
    try { return callback(ptr); } finally { this.module._free(ptr); }
  };

  function sizeValue(value) {
    const item = value && typeof value === "object" ? value : { kind: "px", value: Number(value) || 0 };
    return [SIZE[item.kind] == null ? SIZE.px : SIZE[item.kind], Number(item.value) || 0];
  }

  function checkedCall(runtime, rc, op) {
    if (rc < 0) {
      const err = new Error("preview op failed: " + op.op + " (" + rc + ")");
      err.code = rc;
      err.op = op;
      runtime.setStatus(STATUS.DEGRADED, { op: op.op, code: rc, dsl_path: op.dsl_path || "" });
      throw err;
    }
  }

  function warnAsset(runtime, warnings, message, op) {
    warnings.push({ message: message, op: op && op.op, asset: op && op.asset, dsl_path: op && op.dsl_path });
    if (global.console && console.warn) console.warn("[LVGL preview]", message);
  }

  LvglPreviewRuntime.prototype._applyOp = function (op) {
    const m = this.module;
    const h = this.host;
    const g = this.generation;
    let rc = 0;
    switch (op.op) {
      case "reset": rc = m._js_preview_host_reset(h, g); break;
      case "begin_page": case "end_page": case "register_event": break;
      case "create":
        if (!(op.kind in WIDGET)) throw new Error("未知预览控件: " + op.kind);
        rc = m._js_preview_host_create_object(h, g, op.handle, op.kind_code == null ? WIDGET[op.kind] : op.kind_code);
        break;
      case "attach": rc = m._js_preview_host_attach(h, g, op.handle, op.parent || 0); break;
      case "set_geometry": {
        const x = sizeValue(op.x), y = sizeValue(op.y), w = sizeValue(op.w), he = sizeValue(op.h);
        rc = m._js_preview_host_set_geometry(h, g, op.handle, x[0], x[1], y[0], y[1], w[0], w[1], he[0], he[1]);
        break;
      }
      case "set_text":
        rc = this._withString(op.text, (ptr) => m._js_preview_host_set_text(h, g, op.handle, ptr, op.role === "arc_label" ? 2 : op.role === "button_label" ? 1 : 0));
        break;
      case "set_options":
        rc = this._withString(op.text, (ptr) => m._js_preview_host_set_options(h, g, op.handle, ptr));
        break;
      case "set_placeholder":
        rc = this._withString(op.text, (ptr) => m._js_preview_host_set_placeholder(h, g, op.handle, ptr));
        break;
      case "set_keyboard_target": rc = m._js_preview_host_set_keyboard_target(h, g, op.handle, op.target); break;
      case "set_scrollable": rc = m._js_preview_host_set_scrollable(h, g, op.handle, op.scrollable ? 1 : 0); break;
      case "set_value": rc = m._js_preview_host_set_value(h, g, op.handle, op.min == null ? 0 : op.min, op.max == null ? 100 : op.max, op.value || 0); break;
      case "set_state": rc = m._js_preview_host_set_checked(h, g, op.handle, op.checked ? 1 : 0); break;
      case "load_font":
        /* 由 _applyProgramNow 预加载，避免控件样式先于工程字到位。 */
        break;
      case "apply_style": {
        if (!(op.name in STYLE)) throw new Error("未知预览样式: " + op.name);
        let value = op.value, rgb = 0;
        if (value && typeof value === "object" && value.kind === "color") { rgb = Number(value.rgb) >>> 0; value = 0; }
        else if (op.name === "text_align") value = TEXT_ALIGN[String(value)] == null ? 0 : TEXT_ALIGN[String(value)];
        else if (op.name === "font_family") value = String(value) === "cjk" ? 1 : 0;
        rc = m._js_preview_host_set_style(h, g, op.handle,
          op.style_code == null ? STYLE[op.name] : op.style_code, Number(value) || 0, rgb,
          op.part_code == null ? (PART[op.part] || 0) : op.part_code,
          op.state_code == null ? (STATE[op.state] || 0) : op.state_code);
        break;
      }
      case "configure_flex":
        rc = m._js_preview_host_configure_flex(h, g, op.handle, FLEX_FLOW[op.flow] || 0,
          FLEX_ALIGN[op.main_place] || 0, FLEX_ALIGN[op.cross_place] || 0,
          FLEX_ALIGN[op.track_place] || 0, op.row_gap || 0, op.column_gap || 0);
        break;
      case "configure_grid": {
        const encode = (track) => track.kind === "content" ? -1 : track.kind === "fr" ? -1000 - (track.value || 1) : (track.value || 0);
        const cols = (op.columns || []).map(encode), rows = (op.rows || []).map(encode);
        const cp = m._malloc(Math.max(1, cols.length) * 4), rp = m._malloc(Math.max(1, rows.length) * 4);
        try {
          m.HEAP32.set(cols, cp >> 2); m.HEAP32.set(rows, rp >> 2);
          rc = m._js_preview_host_configure_grid(h, g, op.handle, cp, cols.length, rp, rows.length, op.column_gap || 0, op.row_gap || 0);
        } finally { m._free(cp); m._free(rp); }
        break;
      }
      case "set_grid_cell": rc = m._js_preview_host_set_grid_cell(h, g, op.handle, op.column || 0, op.row || 0, op.column_span || 1, op.row_span || 1, GRID_ALIGN[op.x_align] || 0, GRID_ALIGN[op.y_align] || 0); break;
      case "show": rc = m._js_preview_host_set_visible(h, g, op.handle, 1); break;
      case "hide": rc = m._js_preview_host_set_visible(h, g, op.handle, 0); break;
      case "delete": rc = m._js_preview_host_delete_object(h, g, op.handle); break;
      case "load_image": break; /* 由 _applyProgramNow 异步软加载 */
      case "commit": rc = m._js_preview_host_commit(h, g); break;
      default: throw new Error("未知 PreviewProgram opcode: " + op.op);
    }
    checkedCall(this, rc, op);
  };

  LvglPreviewRuntime.prototype._loadFont = async function (op, warnings) {
    const generation = this.generation;
    const list = warnings || [];
    const signal = this._assetAbort && this._assetAbort.signal;
    try {
      let encoded = null;
      if (typeof this.options.readFontBytes === "function") {
        encoded = await this.options.readFontBytes(op.asset);
        if (encoded && !(encoded instanceof Uint8Array)) encoded = new Uint8Array(encoded);
      } else if (typeof global.fetch === "function") {
        const root = this.options.fontRoot || "/assets/preview_fonts/";
        const path = String(op.asset || "").replace(/\\/g, "/").split("/").map(encodeURIComponent).join("/");
        const response = await global.fetch(root + path, { cache: "no-store", signal: signal || undefined });
        if (!response.ok) {
          warnAsset(this, list, "字体加载失败: " + op.asset + " (HTTP " + response.status + ")", op);
          return;
        }
        encoded = new Uint8Array(await response.arrayBuffer());
      }
      if (!encoded || !encoded.length) {
        warnAsset(this, list, "字体加载失败: " + op.asset, op);
        return;
      }
      if (generation !== this.generation) return;
      const ptr = this.module._malloc(encoded.length);
      if (!ptr) {
        warnAsset(this, list, "字体 WASM 内存分配失败: " + op.asset, op);
        return;
      }
      try {
        this.module.HEAPU8.set(encoded, ptr);
        const family = String(op.family || "cjk") === "cjk" ? 1 : 0;
        const rc = this.module._js_preview_host_load_font(
          this.host, this.generation, Number(op.size) || 14, family, ptr, encoded.length
        );
        if (rc < 0) warnAsset(this, list, "字体注册失败: " + op.asset + " (" + rc + ")", op);
      } finally {
        this.module._free(ptr);
      }
    } catch (err) {
      if (err && (err.name === "AbortError" || err.code === 20)) return;
      warnAsset(this, list, "字体加载异常: " + op.asset + " — " + String(err && err.message || err), op);
    }
  };

  LvglPreviewRuntime.prototype._loadImage = async function (op, warnings) {
    const list = warnings || [];
    if (typeof global.fetch !== "function") {
      warnAsset(this, list, "当前环境无法拉取图片: " + op.asset, op);
      return;
    }
    const generation = this.generation;
    const signal = this._assetAbort && this._assetAbort.signal;
    try {
      const root = this.options.assetRoot || "/assets/project/";
      const path = String(op.asset || "").replace(/\\/g, "/").split("/").map(encodeURIComponent).join("/");
      const response = await global.fetch(root + path, { cache: "no-store", signal: signal || undefined });
      if (!response.ok) {
        warnAsset(this, list, "图片加载失败: " + op.asset + " (HTTP " + response.status + ")", op);
        return;
      }
      const encoded = new Uint8Array(await response.arrayBuffer());
      const aligns = { contain: 0, stretch: 1, cover: 2, center: 3 };
      const align = aligns[op.align] == null ? 0 : aligns[op.align];
      if (/\.gif$/i.test(path)) {
        if (generation !== this.generation) return;
        const ptr = this.module._malloc(encoded.length);
        if (!ptr) {
          warnAsset(this, list, "GIF WASM 内存分配失败: " + op.asset, op);
          return;
        }
        try {
          this.module.HEAPU8.set(encoded, ptr);
          const rc = this.module._js_preview_host_set_image_gif(
            this.host, this.generation, op.handle, ptr, encoded.length, align
          );
          if (rc < 0) warnAsset(this, list, "GIF 注册失败: " + op.asset + " (" + rc + ")", op);
        } finally { this.module._free(ptr); }
        return;
      }
      /* PNG：内核用 lodepng 解码，不依赖浏览器 Image/createImageBitmap。 */
      if (/\.png$/i.test(path) && typeof this.module._js_preview_host_set_image_png === "function") {
        if (generation !== this.generation) return;
        const ptr = this.module._malloc(encoded.length);
        if (!ptr) {
          warnAsset(this, list, "PNG WASM 内存分配失败: " + op.asset, op);
          return;
        }
        try {
          this.module.HEAPU8.set(encoded, ptr);
          const rc = this.module._js_preview_host_set_image_png(
            this.host, this.generation, op.handle, ptr, encoded.length, align
          );
          if (rc < 0) warnAsset(this, list, "PNG 注册失败: " + op.asset + " (" + rc + ")", op);
        } finally { this.module._free(ptr); }
        return;
      }
      if (typeof global.createImageBitmap === "function") {
        const bitmap = await global.createImageBitmap(new Blob([encoded]));
        if (generation !== this.generation) { if (bitmap.close) bitmap.close(); return; }
        let canvas;
        if (typeof global.OffscreenCanvas === "function") canvas = new global.OffscreenCanvas(bitmap.width, bitmap.height);
        else {
          canvas = document.createElement("canvas"); canvas.width = bitmap.width; canvas.height = bitmap.height;
        }
        const context = canvas.getContext("2d", { willReadFrequently: true });
        context.drawImage(bitmap, 0, 0);
        const pixels = context.getImageData(0, 0, bitmap.width, bitmap.height).data;
        const ptr = this.module._malloc(pixels.length);
        if (!ptr) {
          if (bitmap.close) bitmap.close();
          warnAsset(this, list, "图片 WASM 内存分配失败: " + op.asset, op);
          return;
        }
        try {
          this.module.HEAPU8.set(pixels, ptr);
          const rc = this.module._js_preview_host_set_image_rgba(
            this.host, this.generation, op.handle, bitmap.width, bitmap.height,
            ptr, pixels.length, align
          );
          if (rc < 0) warnAsset(this, list, "图片注册失败: " + op.asset + " (" + rc + ")", op);
        } finally {
          this.module._free(ptr);
          if (bitmap.close) bitmap.close();
        }
        return;
      }
      /* 无 createImageBitmap 时用 HTMLImageElement 解码（兼容部分 WebView/Node polyfill）。 */
      if (typeof global.Image !== "function" || typeof global.URL === "undefined" || !global.URL.createObjectURL) {
        warnAsset(this, list, "当前环境无法解码静态图片: " + op.asset, op);
        return;
      }
      const blob = new Blob([encoded]);
      const url = global.URL.createObjectURL(blob);
      try {
        const image = await new Promise(function (resolve, reject) {
          const img = new global.Image();
          img.onload = function () { resolve(img); };
          img.onerror = function () { reject(new Error("image decode failed")); };
          img.src = url;
        });
        if (generation !== this.generation) return;
        const canvas = document.createElement("canvas");
        canvas.width = image.naturalWidth || image.width;
        canvas.height = image.naturalHeight || image.height;
        const context = canvas.getContext("2d", { willReadFrequently: true });
        context.drawImage(image, 0, 0);
        const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
        const ptr = this.module._malloc(pixels.length);
        if (!ptr) {
          warnAsset(this, list, "图片 WASM 内存分配失败: " + op.asset, op);
          return;
        }
        try {
          this.module.HEAPU8.set(pixels, ptr);
          const rc = this.module._js_preview_host_set_image_rgba(
            this.host, this.generation, op.handle, canvas.width, canvas.height,
            ptr, pixels.length, align
          );
          if (rc < 0) warnAsset(this, list, "图片注册失败: " + op.asset + " (" + rc + ")", op);
        } finally {
          this.module._free(ptr);
        }
      } finally {
        global.URL.revokeObjectURL(url);
      }
    } catch (err) {
      if (err && (err.name === "AbortError" || err.code === 20)) return;
      warnAsset(this, list, "图片加载异常: " + op.asset + " — " + String(err && err.message || err), op);
    }
  };

  function structureKey(ops, screen) {
    const structural = [];
    for (const op of ops || []) {
      if (!op || !STRUCTURAL_OPS[op.op]) continue;
      structural.push(op);
    }
    return JSON.stringify({
      w: screen && screen.width,
      h: screen && screen.height,
      ops: structural,
    });
  }

  LvglPreviewRuntime.prototype.applyProgram = function (program) {
    const token = ++this._requestToken;
    if (this._assetAbort) {
      try { this._assetAbort.abort(); } catch (_err) { /* ignore */ }
    }
    this._assetAbort = typeof global.AbortController === "function" ? new global.AbortController() : null;
    const run = () => token === this._requestToken
      ? this._applyProgramNow(program, token)
      : { applied: 0, mode: "stale", warnings: [] };
    const result = this._applyTail.then(run, run);
    this._applyTail = result.catch(function () {});
    return result;
  };

  LvglPreviewRuntime.prototype._applyProgramNow = async function (program, requestToken) {
    const errors = LvglPreviewRuntime.validateProgram(program);
    if (errors.length) throw new Error(errors.join("; "));
    /* 迟到的旧 generation 静默丢弃，不当作同步失败。 */
    if (Number(program.generation) < this.generation) {
      return { applied: 0, mode: "stale", warnings: [] };
    }
    if (!this.module) { this.setStatus(STATUS.MISSING); return { applied: 0, mode: "none", warnings: [] }; }
    const nextGeneration = Number(program.generation) || 1;
    const screen = program.screen || {};
    const nextWidth = Number(screen.width) || 320;
    const nextHeight = Number(screen.height) || 240;
    const nextStruct = structureKey(program.ops, { width: nextWidth, height: nextHeight });
    const canIncremental = !!(
      this.host
      && this._structKey
      && this._structKey === nextStruct
      && this.width === nextWidth
      && this.height === nextHeight
      && typeof this.module._js_preview_host_adopt_generation === "function"
    );

    if (canIncremental) {
      this.generation = nextGeneration;
      checkedCall(this, this.module._js_preview_host_adopt_generation(this.host, this.generation), { op: "adopt_generation" });
      const warnings = [];
      this.setStatus(STATUS.SYNCING, { ops: program.ops.length, incremental: true });
      try {
        let applied = 0;
        for (const op of program.ops) {
          if (requestToken !== this._requestToken) {
            return { applied: 0, mode: "stale", warnings: [] };
          }
          if (!op || STRUCTURAL_OPS[op.op] || op.op === "reset" || op.op === "begin_page" || op.op === "end_page" || op.op === "register_event") {
            continue;
          }
          if (op.op === "commit") {
            this._applyOp(op);
            applied += 1;
            continue;
          }
          this._applyOp(op);
          applied += 1;
        }
        this._paint();
        this.setStatus(STATUS.READY, { applied: applied, warnings: warnings.length, incremental: true });
        this._startLoop();
        return { applied: applied, mode: "wasm", warnings: warnings, incremental: true };
      } catch (err) {
        this.setStatus(STATUS.DEGRADED, { message: String(err && err.message || err), retained_frame: true });
        throw err;
      }
    }

    const previous = {
      host: this.host, generation: this.generation, width: this.width,
      height: this.height, stride: this.stride, structKey: this._structKey,
    };
    this.generation = nextGeneration;
    /* 在候选 host 上构建；失败时保留并恢复上一张有效 framebuffer。 */
    this.host = 0;
    this.width = 0;
    this.height = 0;
    this.stride = 0;
    this._structKey = "";
    this._ensureHost(nextWidth, nextHeight);
    const candidate = this.host;
    this._pendingAssets = [];
    const warnings = [];
    this.setStatus(STATUS.SYNCING, { ops: program.ops.length });
    try {
      let applied = 0;
      const fontOps = [];
      const otherOps = [];
      for (const op of program.ops) {
        if (op.op === "load_font") fontOps.push(op);
        else otherOps.push(op);
      }
      /* reset 必须先于 load_font（清空上一轮字库槽位）。 */
      while (otherOps.length && otherOps[0].op === "reset") {
        this._applyOp(otherOps.shift());
        applied += 1;
      }
      if (fontOps.length) {
        await Promise.all(fontOps.map((op) => this._loadFont(op, warnings)));
        if (requestToken !== this._requestToken) {
          if (candidate) this.module._js_preview_host_destroy(candidate);
          this.host = previous.host;
          this.generation = previous.generation;
          this.width = previous.width;
          this.height = previous.height;
          this.stride = previous.stride;
          this._structKey = previous.structKey;
          return { applied: 0, mode: "stale", warnings: [] };
        }
        applied += fontOps.length;
      }
      for (const op of otherOps) {
        if (requestToken !== this._requestToken) {
          if (candidate) this.module._js_preview_host_destroy(candidate);
          this.host = previous.host;
          this.generation = previous.generation;
          this.width = previous.width;
          this.height = previous.height;
          this.stride = previous.stride;
          this._structKey = previous.structKey;
          return { applied: 0, mode: "stale", warnings: [] };
        }
        if (op.op === "load_image") {
          this._pendingAssets.push(this._loadImage(op, warnings));
          continue;
        }
        this._applyOp(op);
        applied += 1;
      }
      if (this._pendingAssets.length) {
        const assetGeneration = this.generation;
        await Promise.all(this._pendingAssets);
        if (assetGeneration !== this.generation || requestToken !== this._requestToken) {
          if (candidate) this.module._js_preview_host_destroy(candidate);
          this.host = previous.host;
          this.generation = previous.generation;
          this.width = previous.width;
          this.height = previous.height;
          this.stride = previous.stride;
          this._structKey = previous.structKey;
          return { applied: 0, mode: "stale", warnings: [] };
        }
        checkedCall(this, this.module._js_preview_host_commit(this.host, this.generation), { op: "commit_assets" });
      }
      if (previous.host) this.module._js_preview_host_destroy(previous.host);
      this._structKey = nextStruct;
      this._paint();
      this.setStatus(STATUS.READY, { applied: applied, warnings: warnings.length });
      this._startLoop();
      return { applied: applied, mode: "wasm", warnings: warnings };
    } catch (err) {
      if (candidate) this.module._js_preview_host_destroy(candidate);
      this.host = previous.host;
      this.generation = previous.generation;
      this.width = previous.width;
      this.height = previous.height;
      this.stride = previous.stride;
      this._structKey = previous.structKey;
      this._paint();
      this.setStatus(STATUS.DEGRADED, { message: String(err && err.message || err), retained_frame: !!previous.host });
      throw err;
    }
  };

  LvglPreviewRuntime.prototype.copyFrame = function () {
    if (!this.module || !this.host) return null;
    const ptr = this.module._js_preview_host_rgba(this.host);
    const size = this.stride * this.height;
    return new Uint8ClampedArray(this.module.HEAPU8.slice(ptr, ptr + size));
  };

  LvglPreviewRuntime.prototype._paint = function () {
    if (!this.canvas || !this.host) return;
    const frame = this.copyFrame();
    if (!frame) return;
    const context = this.canvas.getContext("2d", { alpha: false });
    const image = new ImageData(frame, this.width, this.height);
    const x = this.module._js_preview_host_dirty_x(this.host);
    const y = this.module._js_preview_host_dirty_y(this.host);
    const width = this.module._js_preview_host_dirty_width(this.host);
    const height = this.module._js_preview_host_dirty_height(this.host);
    if (width > 0 && height > 0) context.putImageData(image, 0, 0, x, y, width, height);
    else context.putImageData(image, 0, 0);
  };

  LvglPreviewRuntime.prototype._startLoop = function () {
    if (this._raf || typeof global.requestAnimationFrame !== "function") return;
    const self = this;
    const step = function (ts) {
      self._raf = global.requestAnimationFrame(step);
      const elapsed = self._lastTs ? Math.max(1, Math.min(40, Math.round(ts - self._lastTs))) : 16;
      self._lastTs = ts;
      if (!self.module || !self.host) return;
      self.module._js_preview_host_tick(self.host, elapsed);
      if (self.module._js_preview_host_take_dirty(self.host)) self._paint();
    };
    this._raf = global.requestAnimationFrame(step);
  };

  LvglPreviewRuntime.prototype.destroy = function () {
    this._requestToken += 1;
    if (this._assetAbort) {
      try { this._assetAbort.abort(); } catch (_err) { /* ignore */ }
      this._assetAbort = null;
    }
    if (this._raf && typeof global.cancelAnimationFrame === "function") global.cancelAnimationFrame(this._raf);
    this._raf = 0; this._lastTs = 0;
    if (this.module && this.host) this.module._js_preview_host_destroy(this.host);
    this.host = 0; this.module = null; this.width = 0; this.height = 0; this.stride = 0;
    this._pendingAssets = [];
    this._structKey = "";
  };

  LvglPreviewRuntime.validateProgram = function (program) {
    const errors = [];
    if (!program || typeof program !== "object") return ["program must be an object"];
    if (Number(program.version) !== LvglPreviewRuntime.PROTOCOL_VERSION) errors.push("version must be " + LvglPreviewRuntime.PROTOCOL_VERSION);
    if (!Array.isArray(program.ops)) return errors.concat("ops must be an array");
    const handles = new Set([0]);
    for (const op of program.ops) {
      if (!op || typeof op.op !== "string") { errors.push("op missing"); continue; }
      if (op.op === "create") {
        if (!(op.kind in WIDGET)) errors.push("unknown widget " + op.kind);
        if (handles.has(op.handle)) errors.push("duplicate handle " + op.handle);
        handles.add(op.handle);
      }
      if (op.op === "attach" && (!handles.has(op.handle) || !handles.has(op.parent || 0))) errors.push("attach handle missing " + op.handle);
    }
    return errors;
  };

  function loadScript(url) {
    return new Promise(function (resolve, reject) {
      const script = document.createElement("script");
      script.src = url; script.async = true; script.dataset.lvglPreview = url;
      script.onload = resolve; script.onerror = function () { reject(new Error("failed to load " + url)); };
      document.head.appendChild(script);
    });
  }

  global.LvglPreviewRuntime = LvglPreviewRuntime;
})(typeof window !== "undefined" ? window : globalThis);
