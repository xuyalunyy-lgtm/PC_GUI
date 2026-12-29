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
    scale: 20, meter: 21, spinner: 22, led: 23, spinbox: 24, line: 25, spangroup: 26,
  });
  const STYLE = Object.freeze({
    bg_color: 0, text_color: 1, border_color: 2, border_width: 3,
    radius: 4, opa: 5, pad_all: 6, pad_top: 7, pad_bottom: 8,
    pad_left: 9, pad_right: 10, text_align: 11, text_letter_space: 12,
    text_line_space: 13, shadow_width: 14, shadow_opa: 15,
    outline_width: 16, outline_opa: 17, transform_rotation: 18,
    transform_scale_x: 19, transform_scale_y: 20, font_size: 21,
    font_family: 22, indicator_color: 23, knob_color: 24,
    transform_scale: 25, outline_color: 26, shadow_color: 27,
    bg_grad_color: 28, bg_grad_dir: 29, line_color: 30, line_width: 31,
  });
  const PART = Object.freeze({ main: 0, indicator: 1, knob: 2, items: 3, selected: 4, cursor: 5, scrollbar: 6 });
  const STATE = Object.freeze({ default: 0, pressed: 1, focused: 2, checked: 3, disabled: 4, edited: 5 });
  const MOTION = Object.freeze({ fade: 1, slide_left: 2, move_left: 2, slide_right: 3, move_right: 3, over_left: 4, over_right: 5 });

  /* Kernel font families: 0 Latin built-ins, 1 the project's CJK subset, 2+ one
   * per named project font ("font:<id>"). Codes stay stable for a runtime. */
  function fontFamilyCode(runtime, family) {
    const name = String(family == null ? "cjk" : family);
    if (name === "cjk") return 1;
    if (name.indexOf("font:") !== 0 || name.length <= 5) return 0;
    const codes = runtime._fontFamilyCodes || (runtime._fontFamilyCodes = Object.create(null));
    if (!(name in codes)) codes[name] = 2 + Object.keys(codes).length;
    return codes[name];
  }
  const SIZE = Object.freeze({ px: 0, pct: 1, content: 2, auto: 3 });
  const FLEX_FLOW = Object.freeze({ row: 0, row_wrap: 1, row_reverse: 2, row_wrap_reverse: 3, column: 4, column_wrap: 5, column_reverse: 6, column_wrap_reverse: 7 });
  const FLEX_ALIGN = Object.freeze({ start: 0, end: 1, center: 2, space_evenly: 3, space_around: 4, space_between: 5 });
  const GRID_ALIGN = Object.freeze({ start: 0, end: 1, center: 2, stretch: 3, space_evenly: 4, space_around: 5, space_between: 6 });
  /* lv_text_align_t (lv_text.h): AUTO, LEFT, CENTER, RIGHT. Programs carry the
   * code as value_code (codegen.pipeline.TEXT_ALIGN_CODES); this table only
   * serves programs without it. */
  const TEXT_ALIGN = Object.freeze({ auto: 0, left: 1, center: 2, right: 3 });
  /* 增量路径跳过：对象树 / 布局配置已由 structureKey 锁定，勿重复 create。 */
  /* set_text roles; arc_value: an arc without text shows (and follows) its value, as on the device. */
  const TEXT_ROLE = Object.freeze({ button_label: 1, arc_label: 2, arc_value: 3 });
  const TREE_OPS = Object.freeze({
    reset: 1, create: 1, attach: 1, delete: 1,
    configure_flex: 1, configure_grid: 1, set_grid_cell: 1,
    begin_page: 1, end_page: 1, register_event: 1, load_font: 1, set_spans: 1, presentation: 1,
  });

  function retainedStateKeys(program) {
    const keys = new Set();
    for (const op of program.ops) {
      if (op.op === "load_font") keys.add(`font:${op.size}:${op.family || "cjk"}`);
      else if (op.op === "apply_style") keys.add(`style:${op.handle}:${op.name}:${op.part}:${op.state}`);
      else if (op.op === "load_image") keys.add(imageIdentity(op));
      else if (op.op.startsWith("set_")) keys.add(`${op.op}:${op.handle}:${op.role || ""}`);
    }
    return keys;
  }

  function keepsRetainedState(previous, next) {
    if (!previous) return false;
    for (const key of previous) if (!next.has(key)) return false;
    return true;
  }

  function imageIdentity(op) {
    return JSON.stringify(["image", op.handle, op.asset, op.digest || op.sha256 || "", !!op.first_frame, op.pixel_format || ""]);
  }

  function sizeKindOf(value) {
    if (value && typeof value === "object" && value.kind) return String(value.kind);
    return "px";
  }

  function isExprSize(value) {
    const kind = sizeKindOf(value);
    return kind === "pct" || kind === "content" || kind === "auto";
  }

  function sizeWire(value) {
    if (value && typeof value === "object") {
      return {
        kind: sizeKindOf(value),
        value: value.value == null ? 0 : Number(value.value) || 0,
      };
    }
    return { kind: "px", value: Number(value) || 0 };
  }

  /**
   * 统一更新分类器：决定是否可复用现有 host。
   * structureKey 不含绝对 px 几何、样式、文本、可见性、checked、图片路径与重复 load_font。
   * fontDigest 仅含实际使用字体的稳定内容摘要（size/asset/family/bpp/digest）。
   */
  function classifyProgramUpdate(ops, screen) {
    const width = Number(screen && screen.width) || 320;
    const height = Number(screen && screen.height) || 240;
    const structural = [];
    const reasons = [];
    const fonts = [];

    for (const op of ops || []) {
      if (!op || !op.op) continue;
      switch (op.op) {
        case "create":
          structural.push({
            op: "create",
            handle: Number(op.handle) || 0,
            kind: op.kind || "",
            kind_code: op.kind_code == null ? null : Number(op.kind_code),
            ...(op.plain_root ? { plain_root: true } : {}),
          });
          reasons.push("create:" + (Number(op.handle) || 0));
          break;
        case "attach":
          structural.push({
            op: "attach",
            handle: Number(op.handle) || 0,
            parent: Number(op.parent) || 0,
          });
          reasons.push("attach:" + (Number(op.handle) || 0));
          break;
        case "delete":
          structural.push({ op: "delete", handle: Number(op.handle) || 0 });
          reasons.push("delete:" + (Number(op.handle) || 0));
          break;
        case "configure_flex":
          structural.push({
            op: "configure_flex",
            handle: Number(op.handle) || 0,
            flow: op.flow || "row",
            main_place: op.main_place || "start",
            cross_place: op.cross_place || "start",
            track_place: op.track_place || "start",
            row_gap: Number(op.row_gap) || 0,
            column_gap: Number(op.column_gap) || 0,
          });
          reasons.push("flex:" + (Number(op.handle) || 0));
          break;
        case "configure_grid":
          structural.push({
            op: "configure_grid",
            handle: Number(op.handle) || 0,
            columns: op.columns || [],
            rows: op.rows || [],
            column_gap: Number(op.column_gap) || 0,
            row_gap: Number(op.row_gap) || 0,
          });
          reasons.push("grid:" + (Number(op.handle) || 0));
          break;
        case "apply_style":
          if (op.token_slot != null) structural.push([op.op, op.handle, op.token_slot, op.part, op.state]);
          break;
        case "set_spans": case "presentation": case "set_scroll_policy":
          structural.push(op);
          break;
        case "set_tabs":
          structural.push({ op: "set_tabs", handle: op.handle, count: op.titles.length });
          break;
        case "set_grid_cell":
          structural.push({
            op: "set_grid_cell",
            handle: Number(op.handle) || 0,
            column: Number(op.column) || 0,
            row: Number(op.row) || 0,
            column_span: Number(op.column_span) || 1,
            row_span: Number(op.row_span) || 1,
            x_align: op.x_align || "start",
            y_align: op.y_align || "start",
          });
          reasons.push("grid_cell:" + (Number(op.handle) || 0));
          break;
        case "set_geometry": {
          const x = sizeWire(op.x);
          const y = sizeWire(op.y);
          const w = sizeWire(op.w);
          const h = sizeWire(op.h);
          if (isExprSize(x) || isExprSize(y) || isExprSize(w) || isExprSize(h)) {
            structural.push({
              op: "set_geometry",
              handle: Number(op.handle) || 0,
              x: isExprSize(x) ? x : { kind: "px" },
              y: isExprSize(y) ? y : { kind: "px" },
              w: isExprSize(w) ? w : { kind: "px" },
              h: isExprSize(h) ? h : { kind: "px" },
            });
            reasons.push("geometry_expr:" + (Number(op.handle) || 0));
          }
          break;
        }
        case "load_font":
          fonts.push({
            size: Number(op.size) || 14,
            asset: String(op.asset || ""),
            family: String(op.family || "cjk"),
            bpp: op.bpp == null ? 4 : Number(op.bpp) || 4,
            digest: String(op.digest || op.sha256 || op.content_hash || ""),
          });
          break;
        default:
          break;
      }
    }

    fonts.sort(function (a, b) {
      if (a.size !== b.size) return a.size - b.size;
      if (a.family !== b.family) return a.family < b.family ? -1 : 1;
      if (a.asset !== b.asset) return a.asset < b.asset ? -1 : 1;
      return a.digest < b.digest ? -1 : a.digest > b.digest ? 1 : 0;
    });

    return {
      structureKey: JSON.stringify({ w: width, h: height, ops: structural }),
      fontDigest: JSON.stringify(fonts),
      reasons: reasons,
      fontDeps: fonts,
      screen: { width: width, height: height },
    };
  }

  function diffStructuralReasons(prevKey, nextClassification) {
    if (!prevKey) return ["initial"];
    if (prevKey === nextClassification.structureKey) return [];
    const reasons = [];
    try {
      const prev = JSON.parse(prevKey);
      const next = JSON.parse(nextClassification.structureKey);
      if (prev.w !== next.w || prev.h !== next.h) reasons.push("screen_size");
      const prevOps = {};
      for (const op of prev.ops || []) prevOps[JSON.stringify(op)] = op;
      const nextOps = {};
      for (const op of next.ops || []) nextOps[JSON.stringify(op)] = op;
      Object.keys(nextOps).forEach(function (key) {
        if (!prevOps[key]) {
          const op = nextOps[key];
          reasons.push(op.op + (op.handle != null ? (":" + op.handle) : ""));
        }
      });
      Object.keys(prevOps).forEach(function (key) {
        if (!nextOps[key]) {
          const op = prevOps[key];
          reasons.push("removed:" + op.op + (op.handle != null ? (":" + op.handle) : ""));
        }
      });
    } catch (_err) {
      reasons.push("structure_changed");
    }
    return reasons.length ? reasons : ["structure_changed"];
  }

  /**
   * 统一资源缓存：image / GIF / binfont。
   * 键 = 类型|路径|内容摘要|解码参数；命中则跳过 fetch/decode。
   */
  function AssetCache() {
    this.entries = Object.create(null);
    this.stats = { hits: 0, misses: 0, last_load_ms: 0, abort_count: 0 };
    this.errors = [];
  }

  AssetCache.makeKey = function (type, path, digest, params) {
    return [String(type || ""), String(path || ""), String(digest || ""), String(params || "")].join("|");
  };

  AssetCache.prototype._pushError = function (entry, stage, message) {
    const item = {
      key: entry && entry.key,
      type: entry && entry.type,
      path: entry && entry.path,
      stage: stage || "unknown",
      message: String(message || ""),
      at: Date.now(),
    };
    this.errors.push(item);
    if (this.errors.length > 32) this.errors.shift();
    if (entry) {
      entry.status = "error";
      entry.error = item.message;
      entry.stage = item.stage;
    }
  };

  AssetCache.prototype.peek = function (key) {
    return this.entries[key] || null;
  };

  AssetCache.prototype.getOrLoad = async function (meta, loader) {
    const key = meta.key || AssetCache.makeKey(meta.type, meta.path, meta.digest, meta.params);
    let entry = this.entries[key];
    if (entry && entry.status === "ready" && entry.bytes) {
      entry.hits = (entry.hits || 0) + 1;
      entry.last_used = Date.now();
      this.stats.hits += 1;
      return entry;
    }
    if (entry && entry._inflight) {
      return entry._inflight;
    }
    this.stats.misses += 1;
    entry = entry || {
      key: key,
      type: meta.type,
      path: meta.path,
      digest: meta.digest || "",
      params: meta.params || "",
      size: 0,
      hits: 0,
      status: "loading",
      stage: "fetch",
      error: "",
      load_ms: 0,
      last_used: 0,
      bytes: null,
      decoded: null,
    };
    entry.status = "loading";
    entry.stage = "fetch";
    entry.error = "";
    this.entries[key] = entry;
    const started = (global.performance && performance.now) ? performance.now() : Date.now();
    const self = this;
    entry._inflight = Promise.resolve()
      .then(function () { return loader(entry); })
      .then(function (payload) {
        const ended = (global.performance && performance.now) ? performance.now() : Date.now();
        entry.load_ms = Math.max(0, Math.round(ended - started));
        self.stats.last_load_ms = entry.load_ms;
        if (payload && payload.bytes) {
          entry.bytes = payload.bytes;
          entry.size = payload.bytes.byteLength || payload.bytes.length || 0;
        }
        if (payload && payload.decoded) entry.decoded = payload.decoded;
        entry.status = "ready";
        entry.stage = "ready";
        entry.error = "";
        entry.last_used = Date.now();
        entry._inflight = null;
        return entry;
      })
      .catch(function (err) {
        entry._inflight = null;
        if (err && (err.name === "AbortError" || err.code === 20)) {
          self.stats.abort_count += 1;
          entry.status = entry.bytes ? "ready" : "aborted";
          entry.stage = "abort";
          throw err;
        }
        const stage = (err && err.stage) || entry.stage || "fetch";
        self._pushError(entry, stage, (err && err.message) || String(err));
        throw err;
      });
    return entry._inflight;
  };

  AssetCache.prototype.snapshot = function () {
    const list = [];
    let bytes = 0;
    Object.keys(this.entries).forEach(function (key) {
      const entry = this.entries[key];
      bytes += Number(entry.size) || 0;
      list.push({
        key: entry.key,
        type: entry.type,
        path: entry.path,
        digest: entry.digest,
        params: entry.params,
        size: entry.size || 0,
        hits: entry.hits || 0,
        status: entry.status,
        stage: entry.stage || "",
        error: entry.error || "",
        load_ms: entry.load_ms || 0,
        last_used: entry.last_used || 0,
      });
    }, this);
    const attempts = this.stats.hits + this.stats.misses;
    return {
      entries: list,
      errors: this.errors.slice(),
      count: list.length,
      bytes: bytes,
      hits: this.stats.hits,
      misses: this.stats.misses,
      hit_rate: attempts ? this.stats.hits / attempts : 0,
      last_load_ms: this.stats.last_load_ms,
      abort_count: this.stats.abort_count,
    };
  };

  function assetFail(stage, message) {
    const err = new Error(message);
    err.stage = stage;
    return err;
  }

  function LvglPreviewRuntime(options) {
    this.options = options || {};
    this.lvglRelease = null;
    this._loadSerial = 0;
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
    this._idleFrames = 0;
    this._keepAlive = false;
    this._keepAliveUntil = 0;
    this._pendingAssets = [];
    this._requestToken = 0;
    this._applyTail = Promise.resolve();
    this._structKey = "";
    this._resourceScope = "";
    this._fontDigest = "";
    this._retainedState = null;
    this._assetAbort = null;
    this._metrics = {
      full_rebuild_count: 0,
      incremental_apply_count: 0,
      delta_apply_count: 0,
      host_recreate_count: 0,
      discarded_requests: 0,
      last_apply_mode: "none",
      last_structural_reasons: [],
      applied_ops: 0,
      peak_wasm_heap: 0,
      baseline_wasm_heap: 0,
    };
    this._heapWatermarkRatio = Number(this.options.heapWatermarkRatio) || 1.35;
    this.onStatus = this.options.onStatus || function () {};
    this.onError = this.options.onError || function () {};
    this.onEvents = this.options.onEvents || function () {};
    this.onAssets = this.options.onAssets || function () {};
    this._handleToId = Object.create(null);
    this._idToHandle = Object.create(null);
    this._geometryById = Object.create(null);
    this._kindById = Object.create(null);
    this._transientEdits = Object.create(null);
    this._frameCache = null;
    this._imageData = null;
    this._frameSuspended = false;
    this._pointerDown = false;
    this._keyDown = false;
    this._assets = new AssetCache();
  }

  LvglPreviewRuntime.STATUS = STATUS;
  LvglPreviewRuntime.PROTOCOL_VERSION = 2;
  LvglPreviewRuntime.WIDGET = WIDGET;
  LvglPreviewRuntime.STYLE = STYLE;
  LvglPreviewRuntime.classifyProgramUpdate = classifyProgramUpdate;
  LvglPreviewRuntime.AssetCache = AssetCache;
  /* Both hosts map their native event codes onto this stable protocol. */
  LvglPreviewRuntime.LV_EVENT = Object.freeze({
    PRESSED: 1,
    CLICKED: 10,
    RELEASED: 11,
    FOCUSED: 19,
    DEFOCUSED: 20,
    VALUE_CHANGED: 35,
  });
  LvglPreviewRuntime.LV_KEY = Object.freeze({
    UP: 17,
    DOWN: 18,
    RIGHT: 19,
    LEFT: 20,
    ESC: 27,
    DEL: 127,
    BACKSPACE: 8,
    ENTER: 10,
    NEXT: 9,
    PREV: 11,
    HOME: 2,
    END: 3,
  });

  LvglPreviewRuntime.prototype.setStatus = function (status, detail) {
    this.status = status;
    this.onStatus(status, detail || {});
  };

  LvglPreviewRuntime.prototype.load = async function (scriptUrl) {
    const serial = ++this._loadSerial;
    this.setStatus(STATUS.LOADING);
    const expected = this.options.lvglRelease || "9.5.0";
    const legacy = expected === "8.4.0";
    const factory = legacy ? "createLvglPreview8" : "createLvglPreview";
    const url = scriptUrl || this.options.scriptUrl || "/preview_wasm/dist/" + (legacy ? "lvgl8/" : "") + "lvgl_preview.js";
    try {
      if (typeof global[factory] !== "function") await loadScript(url);
      if (serial !== this._loadSerial) return false;
      if (typeof global[factory] !== "function") {
        this.setStatus(STATUS.MISSING, { url: url });
        return false;
      }
      const instance = await global[factory]({
        locateFile: (path) => path.endsWith(".wasm")
          ? (this.options.wasmUrl || url.replace(/\.js$/i, ".wasm")) : path,
      });
      if (serial !== this._loadSerial) return false;
      const version = instance._js_preview_lvgl_version();
      const actual = [Math.floor(version / 10000), Math.floor(version / 100) % 100, version % 100].join(".");
      if (actual !== expected) throw new Error("LVGL 版本不匹配，工程 " + expected + "，内核 " + actual);
      const depth = instance._js_preview_color_depth?.();
      if (depth !== 16) throw new Error("LVGL 内核色深不匹配，需要 RGB565，请更新预览内核并重新加载");
      this.module = instance;
      this.lvglRelease = actual;
      this.setStatus(STATUS.READY, { lvglRelease: actual, colorDepth: depth });
      return true;
    } catch (err) {
      if (serial !== this._loadSerial) return false;
      this.setStatus(STATUS.FAILED, { message: String(err && err.message || err) });
      this.onError(err);
      return false;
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

  // Optimistic inspector updates arrive before the Python validator.
  // Never let a transient zero span or an overflowing v8 arc reach LVGL.
  function assertRange(op, kind, release) {
    if (!["arc", "bar", "slider"].includes(kind)) return;
    const low = op.min ?? 0, high = op.max ?? 100, value = op.value ?? low;
    const narrow = kind === "arc" && release === "8.4.0";
    if (![low, high, value].every(Number.isInteger) || low >= high || value < low || value > high
        || low < (narrow ? -32768 : -2147483648) || high > (narrow ? 32767 : 2147483647)
        || high - low > 2147483647) throw new Error("控件数值或上下限无效");
  }

  LvglPreviewRuntime.prototype._applyOp = function (op, easeValues) {
    const m = this.module;
    const h = this.host;
    const g = this.generation;
    let rc = 0;
    switch (op.op) {
      case "reset": rc = m._js_preview_host_reset(h, g); break;
      case "begin_page": case "end_page": case "register_event": case "presentation": break;
      case "set_spinbox":
        rc = m._preview_host_spinbox(h, g, op.handle, op.digits, op.separator, op.step, op.min, op.max);
        break;
      case "set_line": {
        const ptr = m._malloc(op.points.length * 8);
        if (!ptr) throw new Error("折线内存不足");
        try {
          m.HEAP32.set(op.points.flat(), ptr >> 2);
          rc = m._preview_host_line(h, g, op.handle, ptr, op.points.length);
        } finally { m._free(ptr); }
        break;
      }
      case "set_spans":
        for (const [text, color, size] of op.spans) {
          rc = this._withString(text, ptr => m._preview_host_span(h, g, op.handle, ptr, color ? parseInt(color.slice(1), 16) : -1, size || 0));
          checkedCall(this, rc, op);
        }
        break;
      case "set_scroll_policy": {
        const snap = ["none", "start", "end", "center"];
        rc = m._preview_host_scroll_policy(h, g, op.handle, snap.indexOf(op.scroll_snap_x), snap.indexOf(op.scroll_snap_y),
          ["off", "on", "active", "auto"].indexOf(op.scrollbar_mode));
        break;
      }
      case "create":
        if (!(op.kind in WIDGET)) throw new Error("未知预览控件: " + op.kind);
        rc = m._js_preview_host_create_object(h, g, op.handle, op.kind_code == null ? WIDGET[op.kind] : op.kind_code, op.plain_root ? 1 : 0);
        break;
      case "attach": rc = m._js_preview_host_attach(h, g, op.handle, op.parent || 0); break;
      case "set_geometry": {
        const x = sizeValue(op.x), y = sizeValue(op.y), w = sizeValue(op.w), he = sizeValue(op.h);
        rc = m._js_preview_host_set_geometry(h, g, op.handle, x[0], x[1], y[0], y[1], w[0], w[1], he[0], he[1]);
        break;
      }
      case "set_text":
        rc = this._withString(op.text, (ptr) => m._js_preview_host_set_text(h, g, op.handle, ptr, TEXT_ROLE[op.role] || 0));
        break;
      case "set_options":
        rc = this._withString(op.text, (ptr) => m._js_preview_host_set_options(h, g, op.handle, ptr));
        break;
      case "set_chart_series": {
        const ptr = m._malloc(op.samples.length * 4);
        if (!ptr) throw new Error("图表采样点内存分配失败");
        try {
          m.HEAP32.set(op.samples, ptr >> 2);
          rc = m._js_preview_host_set_chart_series(h, g, op.handle, ptr, op.samples.length, op.color || 0, op.min, op.max,
            op.color_slot == null ? 0 : op.color_slot + 1);
        } finally { m._free(ptr); }
        break;
      }
      case "set_tabs":
        for (const [index, title] of op.titles.entries()) {
          rc = this._withString(title, ptr => m._js_preview_host_set_tab(h, g, op.handle, index, ptr));
          if (rc < 0) break;
        }
        break;
      case "set_table":
        checkedCall(this, m._js_preview_host_set_table_size(h, g, op.handle, op.rows.length, op.columns, op.column_width), op);
        for (const [row, cells] of op.rows.entries()) {
          for (let column = 0; column < op.columns; column++) {
            rc = this._withString(cells[column] || "", ptr => m._js_preview_host_set_table_cell(h, g, op.handle, row, column, ptr));
            checkedCall(this, rc, op);
          }
        }
        break;
      case "set_placeholder":
        rc = this._withString(op.text, (ptr) => m._js_preview_host_set_placeholder(h, g, op.handle, ptr));
        break;
      case "set_keyboard_target": rc = m._js_preview_host_set_keyboard_target(h, g, op.handle, op.target); break;
      case "set_scrollable": rc = m._js_preview_host_set_scrollable(h, g, op.handle, op.scrollable ? 1 : 0); break;
      case "set_value":
        assertRange(op, op.rangeKind || this._kindById[this._handleToId[op.handle]], this.lvglRelease);
        rc = easeValues && op.value_ms
          ? m._js_preview_host_ease_value(h, g, op.handle, op.min ?? 0, op.max ?? 100, op.value || 0, op.value_ms)
          : m._js_preview_host_set_value(h, g, op.handle, op.min ?? 0, op.max ?? 100, op.value || 0);
        break;
      case "set_state": rc = m._js_preview_host_set_checked(h, g, op.handle, op.checked ? 1 : 0); break;
      case "load_font":
        /* 由 _applyProgramNow 预加载，避免控件样式先于工程字到位。 */
        break;
      case "set_default_font":
        /* 设备在页面根对象上设置工程字体，未单独设字体的控件继承它。 */
        rc = m._js_preview_host_set_default_font(h, g, op.size || 14, fontFamilyCode(this, op.family));
        break;
      case "apply_style": {
        if (!(op.name in STYLE)) throw new Error("未知预览样式: " + op.name);
        if (op.token_slot != null) {
          rc = m._js_preview_palette_attach(h, op.handle, op.token_slot, op.part_code, op.state_code);
          break;
        }
        let value = op.value, rgb = 0;
        if (value && typeof value === "object" && value.kind === "color") { rgb = Number(value.rgb) >>> 0; value = 0; }
        if (op.name === "bg_grad_dir") value = ["none", "ver", "hor"].indexOf(value);
        else if (op.name === "text_align") {
          value = op.value_code != null ? op.value_code : TEXT_ALIGN[String(value)] == null ? 0 : TEXT_ALIGN[String(value)];
        }
        else if (op.name === "font_family") value = fontFamilyCode(this, value);
        const style = op.style_code == null ? STYLE[op.name] : op.style_code;
        if ((style === STYLE.shadow_width || style === STYLE.outline_width) &&
            (!Number.isInteger(value) || value < 0 || value > 64)) {
          throw new Error("阴影和轮廓宽度须为 0 至 64 像素");
        }
        rc = m._js_preview_host_set_style(h, g, op.handle,
          style, Number(value) || 0, rgb,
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

  LvglPreviewRuntime.prototype._loadFont = async function (op, warnings, isCurrent) {
    const list = warnings || [];
    const signal = this._assetAbort && this._assetAbort.signal;
    const path = String(op.asset || "");
    const digest = String(op.digest || op.sha256 || "");
    const size = Number(op.size) || 14;
    const family = String(op.family || "cjk");
    const bpp = op.bpp == null ? 4 : Number(op.bpp) || 4;
    const key = AssetCache.makeKey("binfont", path, digest, size + ":" + family + ":" + bpp);
    const self = this;
    try {
      const entry = await this._assets.getOrLoad({
        key: key, type: "binfont", path: path, digest: digest, params: size + ":" + family + ":" + bpp,
      }, async function () {
        let encoded = null;
        if (typeof self.options.readFontBytes === "function") {
          encoded = await self.options.readFontBytes(op.asset);
          if (encoded && !(encoded instanceof Uint8Array)) encoded = new Uint8Array(encoded);
        } else if (typeof global.fetch === "function") {
          const root = self.options.fontRoot || "/assets/preview_fonts/";
          const urlPath = path.replace(/\\/g, "/").split("/").map(encodeURIComponent).join("/");
          const fontSuffix = digest ? ("?v=" + encodeURIComponent(digest)) : "";
          const fetchCache = digest ? "default" : "no-store";
          const response = await global.fetch(root + urlPath + fontSuffix, { cache: fetchCache, signal: signal || undefined });
          if (!response.ok) throw assetFail("fetch", "字体加载失败: " + path + " (HTTP " + response.status + ")");
          encoded = new Uint8Array(await response.arrayBuffer());
        }
        if (!encoded || !encoded.length) throw assetFail("fetch", "字体加载失败: " + path);
        return { bytes: encoded };
      });
      if (!isCurrent()) return;
      this._emitAssets();
      const encoded = entry.bytes;
      const ptr = this.module._malloc(encoded.length);
      if (!ptr) {
        warnAsset(this, list, "字体 WASM 内存分配失败: " + path, op);
        return;
      }
      try {
        this.module.HEAPU8.set(encoded, ptr);
        const familyCode = fontFamilyCode(this, family);
        const rc = this.module._js_preview_host_load_font(
          this.host, this.generation, size, familyCode, ptr, encoded.length
        );
        if (rc < 0) warnAsset(this, list, "字体注册失败: " + path + " (" + rc + ")", op);
      } finally {
        this.module._free(ptr);
      }
    } catch (err) {
      if (!isCurrent() || (err && (err.name === "AbortError" || err.code === 20))) return;
      warnAsset(this, list, String(err && err.message || err), op);
      this._emitAssets();
    }
  };

  LvglPreviewRuntime.prototype._loadImage = async function (op, warnings, isCurrent) {
    const list = warnings || [];
    if (typeof global.fetch !== "function" && typeof this.options.readAssetBytes !== "function") {
      warnAsset(this, list, "当前环境无法拉取图片: " + op.asset, op);
      return;
    }
    const signal = this._assetAbort && this._assetAbort.signal;
    const path = String(op.asset || "");
    const digest = String(op.digest || op.sha256 || "");
    const aligns = { contain: 0, stretch: 1, cover: 2, center: 3 };
    const alignName = op.align || "contain";
    const align = aligns[alignName] == null ? 0 : aligns[alignName];
    const kind = /\.gif$/i.test(path) ? "gif" : /\.png$/i.test(path) ? "png" : "image";
    const key = AssetCache.makeKey(kind, path, digest, alignName);
    const self = this;
    try {
      const entry = await this._assets.getOrLoad({
        key: key, type: kind, path: path, digest: digest, params: alignName,
      }, async function (cacheEntry) {
        let encoded = null;
        cacheEntry.stage = "fetch";
        if (typeof self.options.readAssetBytes === "function") {
          encoded = await self.options.readAssetBytes(op.asset);
          if (encoded && !(encoded instanceof Uint8Array)) encoded = new Uint8Array(encoded);
        } else {
          const root = self.options.assetRoot || "/assets/project/";
          const urlPath = path.replace(/\\/g, "/").split("/").map(encodeURIComponent).join("/");
          const response = await global.fetch(root + urlPath, { cache: "no-store", signal: signal || undefined });
          if (!response.ok) throw assetFail("fetch", "图片加载失败: " + path + " (HTTP " + response.status + ")");
          encoded = new Uint8Array(await response.arrayBuffer());
        }
        if (!encoded || !encoded.length) throw assetFail("fetch", "图片加载失败: " + path);

        if (kind === "gif" || kind === "png") {
          return { bytes: encoded };
        }

        cacheEntry.stage = "decode";
        if (typeof global.createImageBitmap === "function") {
          const bitmap = await global.createImageBitmap(new Blob([encoded]));
          try {
            let canvas;
            if (typeof global.OffscreenCanvas === "function") canvas = new global.OffscreenCanvas(bitmap.width, bitmap.height);
            else {
              canvas = document.createElement("canvas");
              canvas.width = bitmap.width;
              canvas.height = bitmap.height;
            }
            const context = canvas.getContext("2d", { willReadFrequently: true });
            context.drawImage(bitmap, 0, 0);
            const pixels = new Uint8Array(context.getImageData(0, 0, bitmap.width, bitmap.height).data);
            return {
              bytes: encoded,
              decoded: { width: bitmap.width, height: bitmap.height, rgba: pixels },
            };
          } finally {
            if (bitmap.close) bitmap.close();
          }
        }
        if (typeof global.Image !== "function" || typeof global.URL === "undefined" || !global.URL.createObjectURL) {
          throw assetFail("decode", "当前环境无法解码静态图片: " + path);
        }
        const blob = new Blob([encoded]);
        const url = global.URL.createObjectURL(blob);
        try {
          const image = await new Promise(function (resolve, reject) {
            const img = new global.Image();
            img.onload = function () { resolve(img); };
            img.onerror = function () { reject(assetFail("decode", "image decode failed")); };
            img.src = url;
          });
          const canvas = document.createElement("canvas");
          canvas.width = image.naturalWidth || image.width;
          canvas.height = image.naturalHeight || image.height;
          const context = canvas.getContext("2d", { willReadFrequently: true });
          context.drawImage(image, 0, 0);
          const pixels = new Uint8Array(context.getImageData(0, 0, canvas.width, canvas.height).data);
          return {
            bytes: encoded,
            decoded: { width: canvas.width, height: canvas.height, rgba: pixels },
          };
        } finally {
          global.URL.revokeObjectURL(url);
        }
      });
      if (!isCurrent()) return;
      this._emitAssets();

      if (kind === "gif") {
        const ptr = this.module._malloc(entry.bytes.length);
        if (!ptr) {
          warnAsset(this, list, "GIF WASM 内存分配失败: " + path, op);
          return;
        }
        try {
          this.module.HEAPU8.set(entry.bytes, ptr);
          const rc = this.module._js_preview_host_set_image_gif(
            this.host, this.generation, op.handle, ptr, entry.bytes.length, align, op.image_scale || 256, op.first_frame ? 1 : 0
          );
          if (rc < 0) warnAsset(this, list, "GIF 注册失败: " + path + " (" + rc + ")", op);
        } finally { this.module._free(ptr); }
        return;
      }
      // Match preview_image_format_t. The decoded asset cache stays lossless.
      const format = ({ auto: 1, RGB565: 2, RGB565A8: 3 })[op.pixel_format] || 0;
      if (kind === "png" && typeof this.module._js_preview_host_set_image_png === "function") {
        const ptr = this.module._malloc(entry.bytes.length);
        if (!ptr) {
          warnAsset(this, list, "PNG WASM 内存分配失败: " + path, op);
          return;
        }
        try {
          this.module.HEAPU8.set(entry.bytes, ptr);
          const rc = this.module._js_preview_host_set_image_png(
            this.host, this.generation, op.handle, ptr, entry.bytes.length, align, op.image_scale || 256, format
          );
          if (rc < 0) warnAsset(this, list, "PNG 注册失败: " + path + " (" + rc + ")", op);
        } finally { this.module._free(ptr); }
        return;
      }
      const decoded = entry.decoded;
      if (!decoded || !decoded.rgba) {
        warnAsset(this, list, "图片解码结果缺失: " + path, op);
        return;
      }
      const ptr = this.module._malloc(decoded.rgba.length);
      if (!ptr) {
        warnAsset(this, list, "图片 WASM 内存分配失败: " + path, op);
        return;
      }
      try {
        this.module.HEAPU8.set(decoded.rgba, ptr);
        const rc = this.module._js_preview_host_set_image_rgba(
          this.host, this.generation, op.handle, decoded.width, decoded.height,
          ptr, decoded.rgba.length, align, op.image_scale || 256, format
        );
        if (rc < 0) warnAsset(this, list, "图片注册失败: " + path + " (" + rc + ")", op);
      } finally {
        this.module._free(ptr);
      }
    } catch (err) {
      if (!isCurrent() || (err && (err.name === "AbortError" || err.code === 20))) return;
      warnAsset(this, list, String(err && err.message || err), op);
      this._emitAssets();
    }
  };

  LvglPreviewRuntime.prototype._emitAssets = function () {
    try { this.onAssets(this.getAssetDiagnostics()); } catch (_err) { /* ignore */ }
  };

  LvglPreviewRuntime.prototype.getAssetDiagnostics = function () {
    const snap = this._assets ? this._assets.snapshot() : {
      entries: [], errors: [], count: 0, bytes: 0, hits: 0, misses: 0, hit_rate: 0, last_load_ms: 0, abort_count: 0,
    };
    let wasmHeap = 0;
    if (this.module) {
      if (this.module.HEAPU8 && this.module.HEAPU8.buffer) wasmHeap = this.module.HEAPU8.buffer.byteLength;
      else if (this.module.wasmMemory && this.module.wasmMemory.buffer) wasmHeap = this.module.wasmMemory.buffer.byteLength;
    }
    return Object.assign({}, snap, {
      wasm_heap_bytes: wasmHeap,
      host_asset_bytes: snap.bytes,
    });
  };

  function structureKey(ops, screen) {
    return classifyProgramUpdate(ops, screen).structureKey;
  }

  LvglPreviewRuntime.prototype._preparePalette = function (config, carry, selected) {
    if (!config?.slots.length) return;
    const m = this.module, h = this.host, names = Object.keys(config.palettes);
    checkedCall(this, m._js_preview_palette_init(h, carry, config.slots.length, names.length), config);
    if (carry) return;
    names.forEach((name, theme) => config.slots.forEach(([prop, token], slot) => {
      const rgb = parseInt(config.palettes[name][token].slice(1), 16);
      checkedCall(this, m._js_preview_palette_color(h, theme, slot, STYLE[prop], rgb), config);
    }));
    checkedCall(this, m._js_preview_palette_select(h, names.indexOf(selected)), config);
  };

  LvglPreviewRuntime.prototype.setTheme = function (name) {
    const config = this._presentation;
    if (!this.host || this._frameSuspended || !config || !Object.hasOwn(config.palettes, name)) return false;
    if (config.slots.length) checkedCall(this, this.module._js_preview_palette_select(this.host, this._themeIndices.get(name)), config);
    this._theme = name;
    this.wake();
    return true;
  };

  LvglPreviewRuntime.prototype.setOverlay = function (name, visible) {
    const overlays = this._presentation?.overlays || [];
    const index = overlays.findIndex(o => o.name === name);
    if (index < 0 || !this.host || this._frameSuspended) return false;
    const ok = this.module._js_preview_overlay_visible(this.host, index, visible ? 1 : 0) >= 0;
    if (ok) {
      const timeoutMs = Number(overlays[index]?.timeout_ms || 0);
      if (visible && timeoutMs > 0) this._extendKeepAlive(timeoutMs);
      this.wake();
    }
    return ok;
  };

  LvglPreviewRuntime.prototype._installPresentation = function (config, program, options, carry) {
    const m = this.module, h = this.host, handles = program.handles;
    const check = rc => checkedCall(this, rc, config);
    if (carry) m._js_preview_overlay_transfer(h, carry, !!options.entering);
    else if (config.overlays.length) check(m._js_preview_overlay_storage(h, config.overlays.length));
    config.overlays.forEach((o, i) => {
      if (!carry) {
        check(this._withString(o.text, ptr => m._js_preview_overlay_mount(h, i, o.kind !== "bar",
          ["top", "center", "bottom"].indexOf(o.align), o.width, o.height, o.timeout_ms, ptr, o.font_size || 14)));
        o.buttons.forEach((b, j) => check(this._withString(b.text, ptr => m._js_preview_overlay_button(h, i, j,
          o.buttons.length, ptr, program.pages.indexOf(b.page)))));
        for (const prop of ["bg_color", "text_color"]) {
          const color = o[prop], token = color.startsWith("$");
          const slot = token ? config.slots.findIndex(([key, name]) => key === prop && name === color.slice(1)) : -1;
          check(m._js_preview_overlay_color(h, i, prop === "text_color", slot, token ? 0 : parseInt(color.slice(1), 16)));
        }
      }
      if (options.interactive) for (const trigger of o.show_on) if (trigger.page === program.initial_page)
        check(m._js_preview_overlay_trigger(h, i, handles[trigger.widget]));
    });
    if (!options.interactive) return;
    for (const {trigger, tracks} of config.timelines) {
      const timeline = m._js_preview_timeline(h, handles[trigger.widget] || 0, ["page_enter", "clicked", "data_changed"].indexOf(trigger.event));
      if (!timeline) throw new Error("时间轴初始化失败");
      for (const t of tracks) check(m._js_preview_track(h, timeline, handles[t.widget],
        ["x", "y", "opa", "width", "height", "scale", "value"].indexOf(t.property), t.from, t.to, t.delay_ms || 0,
        t.duration_ms ?? 250, ["linear", "ease_out", "overshoot"].indexOf(t.easing || "linear")));
    }
    if (options.entering) {
      m._js_preview_signal(h, 0);
      this._extendKeepAlive(this._timelineMaxDurationMs(config, "page_enter"));
    }
  };

  LvglPreviewRuntime.prototype._presentationInputs = function (program, notify) {
    if (!this._presentation || !program) return;
    const data = new Map(), watched = new Set(this._presentation.timelines
      .filter(t => t.trigger.event === "data_changed").map(t => program.handles[t.trigger.widget]));
    if (!watched.size) return;
    for (const op of program.ops) {
      if (watched.has(op.handle) && ["set_text", "set_value", "set_options", "set_state", "show", "hide"].includes(op.op)) {
        const list = data.get(op.handle) || [];
        list.push([op.op, op.value ?? op.text ?? op.checked]);
        data.set(op.handle, list);
      }
    }
    let signaled = false;
    for (const [id, values] of data) {
      const key = JSON.stringify(values);
      if (notify && this._timelineInputs?.has(id) && this._timelineInputs.get(id) !== key) {
        this.module._js_preview_signal(this.host, id);
        signaled = true;
      }
      data.set(id, key);
    }
    if (signaled) {
      this._extendKeepAlive(this._timelineMaxDurationMs(this._presentation, "data_changed"));
      this.wake();
    }
    this._timelineInputs = data;
  };

  LvglPreviewRuntime.prototype.getDiagnostics = function () {
    const assets = this.getAssetDiagnostics();
    const hostObjects = (this.module && this.host && typeof this.module._js_preview_host_object_count === "function")
      ? (this.module._js_preview_host_object_count(this.host) | 0)
      : 0;
    const hostBuffers = (this.module && this.host && typeof this.module._js_preview_host_buffer_bytes === "function")
      ? (this.module._js_preview_host_buffer_bytes(this.host) | 0)
      : 0;
    return {
      lvglRelease: this.lvglRelease,
      full_rebuild_count: this._metrics.full_rebuild_count,
      incremental_apply_count: this._metrics.incremental_apply_count,
      delta_apply_count: this._metrics.delta_apply_count,
      host_recreate_count: this._metrics.host_recreate_count,
      discarded_requests: this._metrics.discarded_requests,
      last_apply_mode: this._metrics.last_apply_mode,
      last_structural_reasons: this._metrics.last_structural_reasons.slice(),
      applied_ops: this._metrics.applied_ops,
      structure_key: this._structKey,
      font_digest: this._fontDigest,
      generation: this.generation,
      host: !!this.host,
      host_object_count: hostObjects,
      host_buffer_bytes: hostBuffers,
      peak_wasm_heap: this._metrics.peak_wasm_heap,
      baseline_wasm_heap: this._metrics.baseline_wasm_heap,
      assets: assets,
    };
  };

  LvglPreviewRuntime.prototype._recordApply = function (mode, applied, reasons) {
    this._metrics.last_apply_mode = mode;
    this._metrics.applied_ops = applied;
    this._metrics.last_structural_reasons = Array.isArray(reasons) ? reasons.slice() : [];
    if (mode === "incremental") this._metrics.incremental_apply_count += 1;
    else if (mode === "full") this._metrics.full_rebuild_count += 1;
    else if (mode === "delta") this._metrics.delta_apply_count += 1;
    else if (mode === "stale") this._metrics.discarded_requests += 1;
    this._noteHeap();
  };

  LvglPreviewRuntime.prototype._noteHeap = function () {
    const bytes = (this.getAssetDiagnostics() || {}).wasm_heap_bytes || 0;
    if (!bytes) return;
    if (!this._metrics.baseline_wasm_heap) this._metrics.baseline_wasm_heap = bytes;
    if (bytes > this._metrics.peak_wasm_heap) this._metrics.peak_wasm_heap = bytes;
  };

  /** 对象槽位接近上限时强制整树重建，避免泄漏后继续增量。WASM 线性内存只增不减，不用 heap 比值误触发。 */
  LvglPreviewRuntime.prototype._shouldForceHostRecreate = function () {
    this._noteHeap();
    const objects = (this.module && this.host && typeof this.module._js_preview_host_object_count === "function")
      ? (this.module._js_preview_host_object_count(this.host) | 0)
      : 0;
    return objects >= 900;
  };

  LvglPreviewRuntime.prototype._destroyHostQuiet = function () {
    if (!this.module || !this.host) return;
    try { this.module._js_preview_host_destroy(this.host); } catch (_err) { /* ignore */ }
    this.host = 0;
    this._structKey = "";
    this._fontDigest = "";
    this._transientEdits = Object.create(null);
    this._metrics.host_recreate_count += 1;
  };

  LvglPreviewRuntime.prototype.cancelPendingApply = function () {
    this._requestToken += 1;
    if (this._assetAbort) this._assetAbort.abort();
    this._assetAbort = null;
  };

  LvglPreviewRuntime.prototype._beginApply = function () {
    this.cancelPendingApply();
    this._assetAbort = typeof global.AbortController === "function" ? new global.AbortController() : null;
    return this._requestToken;
  };

  // The optional owner predicate is checked after asynchronous assets and
  // before canvas writes. onPaint runs synchronously after a real blit.
  LvglPreviewRuntime.prototype.applyProgram = function (program, options = {}) {
    const token = this._beginApply();
    const isCurrent = () => token === this._requestToken && (!options.isCurrent || options.isCurrent());
    const run = () => {
      if (!isCurrent()) {
        this._recordApply("stale", 0, ["stale_request"]);
        return { applied: 0, mode: "stale", warnings: [], incremental: false, diagnostics: this.getDiagnostics() };
      }
      if (options.canStart && !options.canStart()) return { mode: "deferred" };
      return this._applyProgramNow(program, isCurrent, options);
    };
    return queueReplay(this, run, options);
  };

  /**
   * PreviewDelta 热路径：属性/绝对几何增量，不整树重建。
   * layout/tree/full 回退到 applyProgram。
   */
  LvglPreviewRuntime.prototype.applyDelta = function (delta, fullProgram, options = {}) {
    const kind = String(delta && delta.kind || "");
    const token = this._beginApply();
    const isCurrent = () => token === this._requestToken && (!options.isCurrent || options.isCurrent());
    const self = this;
    const run = async function () {
      if (!isCurrent()) {
        self._recordApply("stale", 0, ["stale_request"]);
        return { applied: 0, mode: "stale", warnings: [], incremental: true, delta: true, diagnostics: self.getDiagnostics() };
      }
      if (options.canStart && !options.canStart()) return { mode: "deferred" };
      if (!self.host || self._frameSuspended || !delta || delta.base_generation !== self.generation
          || (fullProgram && (fullProgram.resource_scope || "") !== self._resourceScope)
          // A failed replacement must never leave the old image under the new asset name.
          || (fullProgram && (delta.ops || []).some(op =>
            op.op === "load_image" && !self._retainedState?.has(imageIdentity(op))))
          || (kind !== "hot" && kind !== "resource")) {
        return self._applyProgramNow(fullProgram || {
          version: LvglPreviewRuntime.PROTOCOL_VERSION,
          generation: Number(delta && delta.generation) || self.generation + 1,
          screen: (delta && delta.screen) || { width: self.width, height: self.height },
          ops: (delta && delta.ops) || [],
        }, isCurrent, options);
      }
      const nextGeneration = Number(delta.generation) || self.generation;
      if (nextGeneration < self.generation) {
        self._recordApply("stale", 0, ["old_generation"]);
        return { applied: 0, mode: "stale", warnings: [], incremental: true, delta: true, diagnostics: self.getDiagnostics() };
      }
      const toggleEcho = kind === "hot" && options.allowToggleEcho && self._imageData
        && typeof self.module._js_preview_host_get_value === "function"
        && Array.isArray(delta.ops) && delta.ops.length > 0 && delta.ops.every(op => {
          if (op.op !== "set_state" || typeof op.checked !== "boolean") return false;
          const widget = self._kindById[self._handleToId[op.handle]];
          return (widget === "switch" || widget === "checkbox")
            && self.module._js_preview_host_get_value(self.host, op.handle) === Number(op.checked);
        });
      self.generation = nextGeneration;
      if (typeof self.module._js_preview_host_adopt_generation === "function") {
        checkedCall(self, self.module._js_preview_host_adopt_generation(self.host, self.generation), { op: "adopt_generation" });
      }
      if (toggleEcho) {
        // No tree or geometry changed. Leave the animation and pending dirty region to the frame loop.
        self._retainedState = fullProgram ? retainedStateKeys(fullProgram) : null;
        self._presentationInputs(fullProgram, options.interactive);
        self.wake();
        self._recordApply("delta", 0, ["toggle_echo"]);
        return { applied: 0, mode: "wasm", retained: true, painted: false, warnings: [],
          incremental: true, delta: true, diagnostics: self.getDiagnostics() };
      }
      self._frameSuspended = true;
      const warnings = [];
      const program = { ops: delta.ops || [], generation: nextGeneration, screen: delta.screen || {} };
      // An indexed bridge update shares the immutable handle table with
      // its base. Only existing text/geometry slots were replaced; no new
      // resources, widget roles or continuous animations can appear here.
      const indexed = kind === "hot" && delta.indexed && fullProgram?.handles
        && fullProgram.handles === self._handlesSource && self._retainedState
        && program.ops.every(op => (op.op === "set_geometry" || op.op === "set_text")
          && self._handleToId[op.handle] && self._retainedState.has(`${op.op}:${op.handle}:${op.role || ""}`));
      if (indexed) {
        for (const op of program.ops) {
          if (op.op === "set_geometry") self._geometryById[self._handleToId[op.handle]] = op;
        }
        self._transientEdits = Object.create(null);
      } else if (fullProgram && fullProgram.ops) self.rememberHandles(fullProgram);
      const reloadFonts = kind === "resource";
      const mutate = await self._applyMutateOps(program, isCurrent, warnings, { ...options, reloadFonts, delta: true });
      if (mutate.stale || !isCurrent()) {
        self._recordApply("stale", 0, ["stale_request"]);
        return { applied: 0, mode: "stale", warnings: [], incremental: true, delta: true, diagnostics: self.getDiagnostics() };
      }
      self._presentationInputs(fullProgram, options.interactive);
      if (options.interactive) self.pollEvents();
      const painted = self._paint();
      if (!indexed) self._retainedState = fullProgram ? retainedStateKeys(fullProgram) : null;
      self._frameSuspended = false;
      if (painted && options.onPaint) options.onPaint();
      self._recordApply("delta", mutate.applied, delta.reasons || [kind]);
      self.setStatus(STATUS.READY, {
        applied: mutate.applied,
        warnings: warnings.length,
        incremental: true,
        delta: true,
        diagnostics: self.getDiagnostics(),
      });
      if (!indexed) self._keepAlive = self._programNeedsContinuousLoop(fullProgram || delta);
      self._startLoop();
      return {
        applied: mutate.applied,
        mode: "wasm",
        painted: painted,
        warnings: warnings,
        incremental: true,
        delta: true,
        diagnostics: self.getDiagnostics(),
      };
    };
    return queueReplay(this, run, options);
  };

  function replayBudget(options, count) {
    return options.yieldToUi && count > 256 && typeof global.requestAnimationFrame === "function"
      ? global.performance.now() + 8 : Infinity;
  }

  function yieldReplay() {
    return global.scheduler && typeof global.scheduler.yield === "function"
      ? global.scheduler.yield() : new Promise((resolve) => global.setTimeout(resolve, 0));
  }

  function queueReplay(runtime, run, options) {
    const start = () => options.yieldToUi && global.scheduler?.postTask
      ? global.scheduler.postTask(run, { priority: "background" }) : run();
    const result = runtime._applyTail.then(start, start);
    runtime._applyTail = result.catch(function () {});
    return result;
  }

  LvglPreviewRuntime.prototype._applyMutateOps = async function (program, isCurrent, warnings, opts) {
    const reloadFonts = !!opts.reloadFonts;
    let applied = 0;
    if (reloadFonts) {
      const fontOps = (program.ops || []).filter(function (op) { return op && op.op === "load_font"; });
      if (fontOps.length) {
        await Promise.all(fontOps.map((op) => this._loadFont(op, warnings, isCurrent)));
        if (!isCurrent()) return { applied: 0, stale: true };
        applied += fontOps.length;
      }
    }
    this._pendingAssets = [];
    let deadline = replayBudget(opts, (program.ops || []).length);
    for (const op of program.ops || []) {
      if (!isCurrent()) return { applied: 0, stale: true };
      if (!op || TREE_OPS[op.op] || op.op === "commit" || op.token_slot != null) continue;
      if (op.op === "load_image") {
        this._pendingAssets.push(this._loadImage(op, warnings, isCurrent));
        continue;
      }
      this._applyOp(op, opts.interactive);
      applied += 1;
      if (deadline !== Infinity && (applied & 31) === 0 && global.performance.now() >= deadline) {
        await yieldReplay();
        deadline = global.performance.now() + 8;
      }
    }
    if (this._pendingAssets.length) {
      await Promise.all(this._pendingAssets);
      if (!isCurrent()) return { applied: 0, stale: true };
    }
    if (applied || this._pendingAssets.length) {
      if (!isCurrent()) return { applied: 0, stale: true };
      checkedCall(this, this.module._js_preview_host_commit(this.host, this.generation), { op: "commit" });
      applied += 1;
    }
    return { applied: applied, stale: false };
  };

  LvglPreviewRuntime.prototype._applyProgramNow = async function (program, isCurrent, options) {
    const errors = LvglPreviewRuntime.validateProgram(program);
    if (errors.length) throw new Error(errors.join("; "));
    /* 迟到的旧 generation 静默丢弃，不当作同步失败。 */
    if ((program.resource_scope || "") === this._resourceScope && Number(program.generation) < this.generation) {
      this._recordApply("stale", 0, ["old_generation"]);
      return { applied: 0, mode: "stale", warnings: [], incremental: false, diagnostics: this.getDiagnostics() };
    }
    if (!this.module) {
      this.setStatus(STATUS.MISSING);
      this._recordApply("none", 0, ["wasm_missing"]);
      return { applied: 0, mode: "none", warnings: [], incremental: false, diagnostics: this.getDiagnostics() };
    }
    const nextGeneration = Number(program.generation) || 1;
    const screen = program.screen || {};
    const nextWidth = Number(screen.width) || 320;
    const nextHeight = Number(screen.height) || 240;
    const classification = classifyProgramUpdate(program.ops, { width: nextWidth, height: nextHeight });
    const nextStruct = classification.structureKey;
    const nextFontDigest = classification.fontDigest;
    const scope = program.resource_scope || "";
    const scopeChanged = scope !== this._resourceScope;
    const nextStateKeys = retainedStateKeys(program);
    // An image which fails to load must not inherit the last project's
    // descriptor on an otherwise identical widget. Switch hosts, not just URLs.
    const canIncremental = !!(
      this.host
      && !scopeChanged
      && !this._frameSuspended
      && this._structKey
      && this._structKey === nextStruct
      && !options.resetInput
      && keepsRetainedState(this._retainedState, nextStateKeys)
      && this.width === nextWidth
      && this.height === nextHeight
      && typeof this.module._js_preview_host_adopt_generation === "function"
      && !this._shouldForceHostRecreate()
    );

    if (canIncremental) {
      this._frameSuspended = true;
      this.rememberHandles(program);
      this.generation = nextGeneration;
      checkedCall(this, this.module._js_preview_host_adopt_generation(this.host, this.generation), { op: "adopt_generation" });
      const warnings = [];
      const fontChanged = !!options.retryFonts || this._fontDigest !== nextFontDigest;
      this.setStatus(STATUS.SYNCING, {
        ops: program.ops.length,
        incremental: true,
        font_reload: fontChanged,
      });
      try {
        const mutate = await this._applyMutateOps(program, isCurrent, warnings, { ...options, reloadFonts: fontChanged });
        if (mutate.stale || !isCurrent()) {
          this._recordApply("stale", 0, ["stale_request"]);
          return { applied: 0, mode: "stale", warnings: [], incremental: false, diagnostics: this.getDiagnostics() };
        }
        this._fontDigest = nextFontDigest;
        this._retainedState = nextStateKeys;
        this._presentationInputs(program, options.interactive);
        if (options.interactive) this.pollEvents();
        const painted = this._paint();
        this._frameSuspended = false;
        if (painted && options.onPaint) options.onPaint();
        this._recordApply("incremental", mutate.applied, fontChanged ? ["font_digest"] : []);
        this.setStatus(STATUS.READY, {
          applied: mutate.applied,
          warnings: warnings.length,
          incremental: true,
          diagnostics: this.getDiagnostics(),
        });
        this._keepAlive = this._programNeedsContinuousLoop(program);
      this._startLoop();
        return {
          applied: mutate.applied,
          mode: "wasm",
          painted: painted,
          warnings: warnings,
          incremental: true,
          diagnostics: this.getDiagnostics(),
        };
      } catch (err) {
        if (isCurrent()) {
          this.cancelPendingApply();
          this.setStatus(STATUS.DEGRADED, { message: String(err && err.message || err), retained_frame: true });
        }
        throw err;
      }
    }

    const structuralReasons = diffStructuralReasons(this._structKey, classification);
    if (this._shouldForceHostRecreate()) {
      structuralReasons.push("heap_watermark");
    }
    const previous = {
      host: this.host, generation: this.generation, width: this.width, height: this.height,
      stride: this.stride, suspended: this._frameSuspended, assets: this._assets,
    };
    const module = this.module;
    const config = program.ops.find(op => op.op === "presentation");
    const sameSession = options.interactive && this._interactive && !scopeChanged && this._epoch === options.runEpoch;
    const nextTheme = (sameSession && config && Object.hasOwn(config.palettes, this._theme)) ? this._theme : config?.default_theme;
    const sharePalette = sameSession && config && this._presentation &&
      JSON.stringify(config.slots) === JSON.stringify(this._presentation.slots) &&
      JSON.stringify(config.palettes) === JSON.stringify(this._presentation.palettes);
    let transferred = false;
    const candidate = module._js_preview_host_create(nextWidth, nextHeight);
    if (!candidate) throw new Error("LVGL framebuffer 创建失败");
    this.host = candidate;
    this.generation = nextGeneration;
    this.width = nextWidth;
    this.height = nextHeight;
    this.stride = module._js_preview_host_stride(candidate);
    this._frameSuspended = true;
    if (scopeChanged) this._assets = new AssetCache();
    const restore = () => {
      // destroy() already freed the active candidate while its assets were pending.
      if (this.module !== module) {
        if (previous.host) module._js_preview_host_destroy(previous.host);
        return;
      }
      if (transferred) module._js_preview_overlay_transfer(previous.host, candidate, false);
      this.module._js_preview_host_destroy(candidate);
      this.host = previous.host;
      this.generation = previous.generation;
      this.width = previous.width;
      this.height = previous.height;
      this.stride = previous.stride;
      this._frameSuspended = previous.suspended;
      this._assets = previous.assets;
    };
    const discard = () => {
      restore();
      this._recordApply("stale", 0, ["stale_request"]);
      return { applied: 0, mode: "stale", warnings: [], incremental: false, diagnostics: this.getDiagnostics() };
    };
    this._pendingAssets = [];
    const warnings = [];
    this.setStatus(STATUS.SYNCING, { ops: program.ops.length, structural_reasons: structuralReasons });
    let applied = 0;
    let painted = false;
    try {
      this.module._js_preview_host_begin_rebuild(this.host);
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
      this._preparePalette(config, sharePalette ? previous.host : 0, nextTheme);
      if (fontOps.length) {
        await Promise.all(fontOps.map((op) => this._loadFont(op, warnings, isCurrent)));
        if (!isCurrent()) return discard();
        applied += fontOps.length;
      }
      let deadline = replayBudget(options, otherOps.length);
      // Coalesce the program's commit and asynchronous image completion.
      for (const op of otherOps) {
        if (!isCurrent()) return discard();
        if (op.op === "commit") continue;
        if (op.op === "load_image") {
          this._pendingAssets.push(this._loadImage(op, warnings, isCurrent));
          continue;
        }
        this._applyOp(op);
        applied += 1;
        if (deadline !== Infinity && (applied & 31) === 0 && global.performance.now() >= deadline) {
          await yieldReplay();
          deadline = global.performance.now() + 8;
        }
      }
      if (this._pendingAssets.length) {
        await Promise.all(this._pendingAssets);
      }
      if (!isCurrent()) return discard();
      if (config) {
        const carry = config.overlays.length && sharePalette && previous.host &&
          JSON.stringify(program.pages) === JSON.stringify(this._pages) &&
          JSON.stringify(config.overlays) === JSON.stringify(this._presentation.overlays) ? previous.host : 0;
        transferred = !!carry;
        this._installPresentation(config, program, options, carry);
      }
      if (options.entering) {
        for (const op of otherOps) {
          if (op.op === "create" && op.entry) {
            checkedCall(this, module._js_preview_host_enter(candidate, nextGeneration, op.handle, MOTION[op.entry], op.duration_ms), op);
            this._extendKeepAlive(Number(op.duration_ms) || 250);
          }
        }
        if (previous.host && options.transition) {
          const { type, duration_ms } = options.transition;
          checkedCall(this, module._js_preview_host_transition(candidate, previous.host, MOTION[type], duration_ms), { op: "transition" });
          this._extendKeepAlive(Number(duration_ms) || 250);
        }
      }
      if (deadline === Infinity) {
        checkedCall(this, module._js_preview_host_commit(candidate, nextGeneration), { op: "commit" });
      } else {
        // Opcode yielding is not enough: LVGL can spend a long task drawing
        // a dense page in one commit. Refresh bands of the offscreen host,
        // with the same layout and animation time, before a single blit.
        const bandRows = Math.max(1, Math.min(24, Math.floor(16384 / nextWidth)));
        const op = { op: "render_band" };
        for (let y = 0; y < nextHeight; y += bandRows) {
          const rows = Math.min(bandRows, nextHeight - y);
          checkedCall(this, module._js_preview_host_render_band(candidate, nextGeneration, y, rows), op);
          if (y + rows < nextHeight) {
            await yieldReplay();
            if (!isCurrent()) return discard();
          }
        }
      }
      applied += 1;
      // Only a committed host writes the canvas. In particular, resizing an
      // HTML canvas clears it even if the dimensions have not changed.
      painted = this._paint("full");
    } catch (err) {
      restore();
      if (isCurrent()) {
        this.cancelPendingApply();
        this.setStatus(STATUS.DEGRADED, { message: String(err && err.message || err), retained_frame: !!previous.host });
      }
      throw err;
    }
    if (previous.host) {
      if (transferred && options.entering) module._js_preview_overlay_finish_route(candidate);
      this.module._js_preview_host_destroy(previous.host);
      if (structuralReasons.indexOf("heap_watermark") >= 0) this._metrics.host_recreate_count += 1;
    }
    this._pointerDown = false;
    this._keyDown = false;
    this._frameSuspended = false;
    this._structKey = nextStruct;
    this._resourceScope = scope;
    this._presentation = config;
    this._theme = nextTheme;
    this._themeIndices = config ? new Map(Object.keys(config.palettes).map((name, i) => [name, i])) : null;
    this._interactive = !!options.interactive;
    this._epoch = options.runEpoch;
    this._pages = program.pages;
    this._presentationInputs(program, false);
    this._retainedState = nextStateKeys;
    this._fontDigest = nextFontDigest;
    this.rememberHandles(program);
    if (options.interactive) this.pollEvents();
    if (painted && options.onPaint) options.onPaint();
    this._recordApply("full", applied, structuralReasons);
    this.setStatus(STATUS.READY, {
      applied: applied,
      warnings: warnings.length,
      incremental: false,
      diagnostics: this.getDiagnostics(),
    });
    this._keepAlive = this._programNeedsContinuousLoop(program);
    this._startLoop();
    return {
      applied: applied,
      mode: "wasm",
      painted: painted,
      warnings: warnings,
      incremental: false,
      diagnostics: this.getDiagnostics(),
    };
  };

  LvglPreviewRuntime.prototype.copyFrame = function () {
    if (!this.module || !this.host) return null;
    const ptr = this.module._js_preview_host_rgba(this.host);
    const size = this.stride * this.height;
    return new Uint8ClampedArray(this.module.HEAPU8.slice(ptr, ptr + size));
  };

  LvglPreviewRuntime.prototype.rememberHandles = function (program) {
    const map = Object.create(null);
    const reverse = Object.create(null);
    const geometry = Object.create(null);
    const kinds = Object.create(null);
    const handles = program && program.handles;
    if (handles && typeof handles === "object") {
      Object.keys(handles).forEach(function (id) {
        const handle = Number(handles[id]);
        map[handle] = id;
        reverse[id] = handle;
      });
    }
    for (const op of (program && program.ops) || []) {
      if (!op) continue;
      if (op.op === "create") {
        const objectId = String(op.object_id || "");
        if (objectId) {
          const handle = Number(op.handle) || 0;
          map[handle] = objectId;
          reverse[objectId] = handle;
          kinds[objectId] = String(op.kind || "");
        }
      } else if (op.op === "set_geometry") {
        const objectId = map[Number(op.handle) || 0];
        if (objectId) geometry[objectId] = op;
      }
    }
    this._handlesSource = handles;
    this._handleToId = map;
    this._idToHandle = reverse;
    this._geometryById = geometry;
    this._kindById = kinds;
    this._transientEdits = Object.create(null);
  };

  function pxDimension(value) {
    const item = value && typeof value === "object" ? value : { kind: "px", value: value };
    if (String(item.kind || "px") !== "px") return null;
    const number = Number(item.value);
    return Number.isFinite(number) ? number : 0;
  }

  /**
   * 设计器临时事务：直接改当前 LVGL host，不提升 generation，也不写 DSL。
   * 正式文档 revision 到达后，正常 PreviewProgram 会覆盖临时值。
   */
  LvglPreviewRuntime.prototype.beginTransientEdit = function (id) {
    if (this._frameSuspended) return false;
    const key = String(id || "");
    const base = this._geometryById[key];
    if (!this.host || !base || !this._idToHandle[key]) return false;
    const values = [pxDimension(base.x), pxDimension(base.y), pxDimension(base.w), pxDimension(base.h)];
    if (values.some(function (value) { return value == null; })) return false;
    const handle = this._idToHandle[key];
    if (this.module && typeof this.module._js_preview_host_begin_transient_edit === "function") {
      const rc = this.module._js_preview_host_begin_transient_edit(this.host, this.generation, handle);
      if (rc < 0) return false;
    }
    this._transientEdits[key] = { values };
    return true;
  };

  LvglPreviewRuntime.prototype.setTransientGeometry = function (id, patch) {
    if (this._frameSuspended) return false;
    const key = String(id || "");
    const edit = this._transientEdits[key];
    const handle = this._idToHandle[key];
    if (!edit || !handle || !this.module || !this.host) return false;
    const delta = patch || {};
    const values = (edit.current || edit.values).slice();
    if (Number.isFinite(Number(delta.dx))) values[0] = edit.values[0] + Number(delta.dx);
    if (Number.isFinite(Number(delta.dy))) values[1] = edit.values[1] + Number(delta.dy);
    if (Number.isFinite(Number(delta.width))) values[2] = Math.max(1, Number(delta.width));
    if (Number.isFinite(Number(delta.height))) values[3] = Math.max(1, Number(delta.height));
    let rc = -1;
    if (typeof this.module._js_preview_host_set_transient_geometry === "function") {
      rc = this.module._js_preview_host_set_transient_geometry(
        this.host, this.generation, handle,
        SIZE.px, values[0], SIZE.px, values[1], SIZE.px, values[2], SIZE.px, values[3]
      );
    } else {
      rc = this.module._js_preview_host_set_geometry(
        this.host, this.generation, handle,
        SIZE.px, values[0], SIZE.px, values[1], SIZE.px, values[2], SIZE.px, values[3]
      );
    }
    if (rc < 0) return false;
    edit.current = values;
    this.module._js_preview_host_commit(this.host, this.generation);
    this._paint("dirty");
    this.wake();
    return true;
  };

  LvglPreviewRuntime.prototype.commitTransientEdit = function (id) {
    if (this._frameSuspended) return false;
    const key = String(id || "");
    const handle = this._idToHandle[key];
    if (!this._transientEdits[key]) return false;
    if (this.module && this.host && handle && typeof this.module._js_preview_host_commit_transient_edit === "function") {
      this.module._js_preview_host_commit_transient_edit(this.host, this.generation, handle);
    }
    delete this._transientEdits[key];
    return true;
  };

  LvglPreviewRuntime.prototype.rollbackTransientEdit = function (id) {
    if (this._frameSuspended) return false;
    const key = String(id || "");
    const edit = this._transientEdits[key];
    const handle = this._idToHandle[key];
    if (!edit || !handle || !this.module || !this.host) return false;
    let rc = -1;
    if (typeof this.module._js_preview_host_rollback_transient_edit === "function") {
      rc = this.module._js_preview_host_rollback_transient_edit(this.host, this.generation, handle);
    } else {
      const values = edit.values;
      rc = this.module._js_preview_host_set_geometry(
        this.host, this.generation, handle,
        SIZE.px, values[0], SIZE.px, values[1], SIZE.px, values[2], SIZE.px, values[3]
      );
    }
    delete this._transientEdits[key];
    if (rc < 0) return false;
    this.module._js_preview_host_commit(this.host, this.generation);
    this._paint("dirty");
    this.wake();
    return true;
  };

  function colorValue(value) {
    const text = String(value || "").trim();
    if (!/^#[0-9a-fA-F]{6}$/.test(text)) return null;
    return parseInt(text.slice(1), 16) >>> 0;
  }

  /** 热属性的本地乐观预览；失败返回 false，由正式文档同步兜底。 */
  LvglPreviewRuntime.prototype.setTransientProperty = function (id, name, value, meta) {
    if (this._frameSuspended) return false;
    const key = String(id || "");
    const handle = this._idToHandle[key];
    if (!handle || !this.module || !this.host) return false;
    const info = meta || {};
    const kind = info.type || this._kindById[key];
    let op = null;
    if (name === "text") {
      if (kind === "table" || kind === "tabview") return false; // Their structured program owns the cells/pages.
      op = { op: "set_text", handle: handle, text: String(value == null ? "" : value), role: kind === "button" ? "button_label" : kind === "arc" ? "arc_label" : "" };
    } else if (name === "value" && (kind === "switch" || kind === "checkbox" || kind === "led")) {
      op = { op: "set_state", handle: handle, checked: Boolean(Number(value)) };
    } else if (name === "value" || name === "min_value" || name === "max_value") {
      op = {
        op: "set_value", handle: handle, rangeKind: kind,
        min: Number(name === "min_value" ? value : info.min_value ?? 0),
        max: Number(name === "max_value" ? value : info.max_value ?? 100),
        value: Number(name === "value" ? value : info.value ?? 0),
      };
    } else if (name === "checked") {
      op = { op: "set_state", handle: handle, checked: !!value };
    } else if (name === "visible") {
      op = { op: value ? "show" : "hide", handle: handle };
    } else if (name in STYLE) {
      const rgb = /_color$/.test(name) ? colorValue(value) : null;
      if (/_color$/.test(name) && rgb == null) return false;
      op = {
        op: "apply_style", handle: handle, name: name,
        value: rgb == null ? value : { kind: "color", rgb: rgb },
        part: "main", state: "default",
      };
    }
    if (!op) return false;
    try {
      this._applyOp(op);
      this.module._js_preview_host_commit(this.host, this.generation);
      this._paint("dirty");
      this.wake();
      return true;
    } catch (_err) {
      return false;
    }
  };

  LvglPreviewRuntime.prototype.canReceiveInput = function () {
    return !!(this.module && this.host && !this._frameSuspended
      && typeof this.module._js_preview_host_set_pointer === "function");
  };

  LvglPreviewRuntime.prototype.hasPressedInput = function () {
    return this._pointerDown || this._keyDown;
  };

  LvglPreviewRuntime.prototype.setPointer = function (x, y, pressed) {
    if (!this.canReceiveInput()) return;
    this.module._js_preview_host_set_pointer(this.host, x | 0, y | 0, pressed ? 1 : 0);
    this._pointerDown = pressed;
    if (!pressed && this._interactive) this._extendKeepAliveForInteractiveClick();
    this.wake();
  };

  LvglPreviewRuntime.prototype.flushInput = function () {
    if (!this.canReceiveInput()) return;
    // LVGL samples every 16 ms. Press and release must be separate reads
    // even when both browser events arrive before the next animation frame.
    this._step(16, true);
    this.wake();
  };

  LvglPreviewRuntime.prototype.cancelInput = function (pointerOnly) {
    if (!this.module || !this.host) return;
    let cancelled = false;
    if (this._pointerDown) {
      this.module._js_preview_host_set_pointer(this.host, 0, 0, -1);
      this._pointerDown = false;
      cancelled = true;
    }
    if (!pointerOnly && this._keyDown) {
      this.module._js_preview_host_set_key(this.host, 0, -1);
      this._keyDown = false;
      cancelled = true;
    }
    if (cancelled && !this._frameSuspended) this._step(16, false);
  };

  LvglPreviewRuntime.prototype.setKey = function (key, pressed) {
    if (!this.canReceiveInput() || typeof this.module._js_preview_host_set_key !== "function") return;
    this.module._js_preview_host_set_key(this.host, key >>> 0, pressed ? 1 : 0);
    this._keyDown = pressed;
    if (!pressed && this._interactive) this._extendKeepAliveForInteractiveClick();
    this.wake();
  };

  LvglPreviewRuntime.prototype.setFocusChain = function (program, preferred) {
    if (!this.host || !program) return;
    const controls = program.ops.filter(op => op.op === "create" && op.focusable)
      .sort((a, b) => (a.focus_order ?? Infinity) - (b.focus_order ?? Infinity));
    const ptr = controls.length ? this.module._malloc(controls.length * 4) : 0;
    if (controls.length && !ptr) throw new Error("旋钮焦点表内存不足");
    try {
      if (ptr) this.module.HEAP32.set(controls.map(op => op.handle), ptr >> 2);
      this.module._js_preview_host_focus_chain(this.host, ptr, controls.length, this._idToHandle[preferred] || 0);
    } finally {
      if (ptr) this.module._free(ptr);
    }
    this.wake();
  };

  LvglPreviewRuntime.prototype.focusedId = function () {
    return this.host ? this._handleToId[this.module._js_preview_host_focused(this.host)] || "" : "";
  };

  LvglPreviewRuntime.prototype.setEncoderEditing = function (editing, restoreValue) {
    this.module._js_preview_host_encoder_edit(this.host, Number(editing), Number(restoreValue != null), restoreValue || 0);
    this.wake();
  };

  LvglPreviewRuntime.prototype.addWheel = function (diff) {
    if (!this.module || !this.host || typeof this.module._js_preview_host_add_wheel !== "function") return;
    const delta = Number(diff) || 0;
    if (!delta) return;
    this.module._js_preview_host_add_wheel(this.host, delta | 0);
    this.wake();
  };

  LvglPreviewRuntime.prototype.pollEvents = function () {
    const events = [];
    if (!this.module || !this.host || typeof this.module._js_preview_host_poll_event !== "function") return events;
    const ptr = this.module._malloc(16);
    if (!ptr) return events;
    try {
      while (this.module._js_preview_host_poll_event(this.host, ptr, ptr + 4, ptr + 8, ptr + 12)) {
        // The packaged Emscripten module exports HEAP32, not HEAPU32.
        // Refresh the view after the native call in case linear memory grew.
        const heap = this.module.HEAP32;
        const generation = heap[ptr >> 2] >>> 0;
        const handle = heap[(ptr + 4) >> 2] >>> 0;
        const code = heap[(ptr + 8) >> 2];
        const value = heap[(ptr + 12) >> 2];
        if (generation !== this.generation) continue;
        events.push({
          generation: generation,
          handle: handle,
          code: code,
          value: value,
          id: this._handleToId[handle] || "",
          ...(handle === 0xffffffff ? { overlayRoute: this._pages?.[value] } : {}),
          lvgl_event: code,
        });
      }
    } finally {
      this.module._free(ptr);
    }
    return events;
  };

  /** Read the live numeric/checked value without modifying the preview host. */
  LvglPreviewRuntime.prototype.getValue = function (id) {
    const handle = this._idToHandle[String(id || "")];
    if (!handle || !this.canReceiveInput() || typeof this.module._js_preview_host_get_value !== "function") return null;
    return this.module._js_preview_host_get_value(this.host, handle);
  };

  /** Read textarea content after LVGL input so a PreviewProgram rebuild can
   * restore it without treating the text as a design-time DSL edit. */
  LvglPreviewRuntime.prototype.getText = function (id) {
    const handle = this._idToHandle[String(id || "")];
    if (!handle || !this.module || !this.host || typeof this.module._js_preview_host_get_text !== "function") return null;
    const length = Number(this.module._js_preview_host_get_text(this.host, handle, 0, 0));
    // A UI preview must never allocate an unbounded browser buffer for a
    // malformed textarea. Normal editor input is far below this limit.
    if (!Number.isFinite(length) || length < 0 || length > 262144) return null;
    const capacity = length + 1;
    const ptr = this.module._malloc(capacity);
    if (!ptr) return null;
    try {
      const copied = Number(this.module._js_preview_host_get_text(this.host, handle, ptr, capacity));
      if (!Number.isFinite(copied) || copied < 0) return null;
      return new TextDecoder().decode(this.module.HEAPU8.subarray(ptr, ptr + Math.min(length, copied)));
    } finally {
      this.module._free(ptr);
    }
  };

  LvglPreviewRuntime.prototype._paint = function (mode) {
    if (!this.canvas || !this.host) return false;
    // Consume damage on synchronous paints too, so the next edit starts with its own bounds.
    const dirty = this.module._js_preview_host_take_dirty(this.host);
    if (mode === "dirty" && !dirty) return false;
    let replaceFrame = mode === "full";
    const ptr = this.module._js_preview_host_rgba(this.host);
    const size = this.stride * this.height;
    if (!ptr || !size) return false;
    const context = this.canvas.getContext("2d", { alpha: false });
    if (!context) return false;
    const resized = this.canvas.width !== this.width || this.canvas.height !== this.height;
    if (!this._imageData || this._imageData.width !== this.width || this._imageData.height !== this.height) {
      this._frameCache = new Uint8ClampedArray(size);
      this._imageData = new ImageData(this._frameCache, this.width, this.height);
      replaceFrame = true;
    }
    if (resized) {
      this.canvas.width = this.width;
      this.canvas.height = this.height;
    }
    const width = replaceFrame || resized ? 0 : this.module._js_preview_host_dirty_width(this.host);
    const height = width > 0 ? this.module._js_preview_host_dirty_height(this.host) : 0;
    const heap = this.module.HEAPU8;
    if (width > 0 && height > 0) {
      const x = this.module._js_preview_host_dirty_x(this.host);
      const y = this.module._js_preview_host_dirty_y(this.host);
      const left = Math.max(0, x | 0);
      const top = Math.max(0, y | 0);
      const right = Math.min(this.width, left + (width | 0));
      const bottom = Math.min(this.height, top + (height | 0));
      for (let row = top; row < bottom; row += 1) {
        const start = row * this.stride + left * 4;
        const end = row * this.stride + right * 4;
        this._frameCache.set(heap.subarray(ptr + start, ptr + end), start);
      }
      context.putImageData(this._imageData, 0, 0, left, top, right - left, bottom - top);
    } else {
      this._frameCache.set(heap.subarray(ptr, ptr + size));
      context.putImageData(this._imageData, 0, 0);
    }
    return true;
  };

  LvglPreviewRuntime.prototype._step = function (elapsed, dispatch) {
    const host = this.host;
    this.module._js_preview_host_tick(host, elapsed);
    const events = this.pollEvents();
    if (events.length && dispatch) {
      try { this.onEvents(events); } catch (_err) { /* 事件桥失败不中断绘制 */ }
    }
    let painted = false;
    if (this.host === host && !this._frameSuspended) painted = !!this._paint("dirty");
    return painted || events.length > 0;
  };

  LvglPreviewRuntime.prototype._extendKeepAlive = function (durationMs) {
    const ms = Number(durationMs) || 0;
    if (ms <= 0) return;
    this._keepAliveUntil = Math.max(this._keepAliveUntil || 0, Date.now() + ms + 500);
  };

  LvglPreviewRuntime.prototype._timelineMaxDurationMs = function (config, eventName) {
    if (!config || !Array.isArray(config.timelines)) return 0;
    let maxMs = 0;
    for (let i = 0; i < config.timelines.length; i += 1) {
      const tl = config.timelines[i];
      if (!tl || (eventName && tl.trigger && tl.trigger.event !== eventName)) continue;
      const tracks = Array.isArray(tl.tracks) ? tl.tracks : [];
      for (let j = 0; j < tracks.length; j += 1) {
        const t = tracks[j];
        if (!t) continue;
        const endMs = Math.max(0, Number(t.delay_ms) || 0) + Math.max(0, t.duration_ms == null ? 250 : Number(t.duration_ms) || 0);
        if (endMs > maxMs) maxMs = endMs;
      }
    }
    return maxMs;
  };

  LvglPreviewRuntime.prototype._extendKeepAliveForInteractiveClick = function () {
    const config = this._presentation;
    if (!config) return;
    let maxMs = this._timelineMaxDurationMs(config, "clicked");
    const overlays = Array.isArray(config.overlays) ? config.overlays : [];
    for (let i = 0; i < overlays.length; i += 1) {
      const o = overlays[i];
      if (o && Array.isArray(o.show_on) && o.show_on.length && Number(o.timeout_ms) > 0) {
        maxMs = Math.max(maxMs, Number(o.timeout_ms));
      }
    }
    if (maxMs > 0) this._extendKeepAlive(maxMs);
  };

  /* Replay entry animations in place on the live frame. The kernel animates
   * type and duration; a delay only postpones the start (the widget keeps its
   * resting look until then) and the curve is the kernel's ease-out. */
  LvglPreviewRuntime.prototype.replayEntries = function (items) {
    this.cancelEntryReplay();
    if (!this.module || !this.host || !Array.isArray(items)
        || typeof this.module._js_preview_host_enter !== "function") return 0;
    const self = this, host = this.host, generation = this.generation;
    const handles = this._idToHandle || {};
    const timers = this._entryReplayTimers = [];
    let started = 0, endMs = 0;
    items.forEach(function (item) {
      const handle = item && handles[item.id];
      const kind = item && MOTION[item.entry];
      if (!handle || !kind) return;
      const duration = Math.max(1, Number(item.duration_ms) || 250);
      const delay = Math.max(0, Number(item.delay_ms) || 0);
      const play = function () {
        if (!self.module || self.host !== host || self.generation !== generation) return;
        self.module._js_preview_host_enter(host, generation, handle, kind, duration);
        self.wake();
      };
      if (delay) timers.push(global.setTimeout(play, delay));
      else play();
      started += 1;
      endMs = Math.max(endMs, delay + duration);
    });
    if (started) {
      this._extendKeepAlive(endMs);
      this.wake();
    }
    return started;
  };

  LvglPreviewRuntime.prototype.cancelEntryReplay = function () {
    const timers = this._entryReplayTimers || [];
    this._entryReplayTimers = [];
    timers.forEach(function (id) { global.clearTimeout(id); });
  };

  LvglPreviewRuntime.prototype.wake = function () {
    this._idleFrames = 0;
    this._startLoop();
  };

  LvglPreviewRuntime.prototype._programNeedsContinuousLoop = function (program) {
    if (!program || !Array.isArray(program.ops)) return false;
    for (let i = 0; i < program.ops.length; i += 1) {
      const op = program.ops[i];
      if (!op) continue;
      if (op.op === "create" && op.kind === "spinner") return true;
      if (op.op === "load_image" && !op.first_frame && typeof op.asset === "string" && op.asset.toLowerCase().endsWith(".gif")) return true;
    }
    return false;
  };

  LvglPreviewRuntime.prototype._startLoop = function () {
    this._idleFrames = 0;
    if (this._raf || typeof global.requestAnimationFrame !== "function") return;
    const self = this;
    const IDLE_SLEEP_FRAMES = 45;
    const step = function (ts) {
      if (!self.module || !self.host || self._frameSuspended || self.options.shouldTick?.() === false) {
        self._raf = 0;
        self._lastTs = 0;
        return;
      }
      const elapsed = self._lastTs ? Math.max(1, Math.min(40, Math.round(ts - self._lastTs))) : 16;
      self._lastTs = ts;
      let active;
      try {
        active = self._step(elapsed, true);
      } catch (error) {
        // The callback has already fired. A stale nonzero id blocks wake().
        self._raf = self._lastTs = 0;
        (self.options.onFrameError || self.onError)(error);
        return;
      }
      const timedAlive = self._keepAliveUntil > 0 && Date.now() < self._keepAliveUntil;
      if (active || self.hasPressedInput() || self._keepAlive || timedAlive) {
        self._idleFrames = 0;
      } else {
        self._idleFrames += 1;
        if (self._idleFrames >= IDLE_SLEEP_FRAMES) {
          self._raf = 0;
          self._lastTs = 0;
          return;
        }
      }
      self._raf = global.requestAnimationFrame(step);
    };
    this._raf = global.requestAnimationFrame(step);
  };

  LvglPreviewRuntime.prototype.destroy = function () {
    ++this._loadSerial;
    this.lvglRelease = null;
    this.cancelPendingApply();
    this.cancelEntryReplay();
    if (this._raf && typeof global.cancelAnimationFrame === "function") global.cancelAnimationFrame(this._raf);
    this._raf = 0; this._lastTs = 0;
    if (this.module && this.host) this.module._js_preview_host_destroy(this.host);
    this.host = 0; this.module = null; this.width = 0; this.height = 0; this.stride = 0;
    this._pendingAssets = [];
    this._structKey = "";
    this._resourceScope = "";
    this._fontDigest = "";
    this._retainedState = null;
    this._handlesSource = null;
    this._handleToId = Object.create(null);
    this._idToHandle = Object.create(null);
    this._geometryById = Object.create(null);
    this._kindById = Object.create(null);
    this._transientEdits = Object.create(null);
    this._frameCache = null;
    this._imageData = null;
    this._frameSuspended = false;
    this._pointerDown = false;
    this._keyDown = false;
    this._idleFrames = 0;
    this._keepAlive = false;
    this._keepAliveUntil = 0;
  };

  LvglPreviewRuntime.validateProgram = function (program) {
    const errors = [];
    if (!program || typeof program !== "object") return ["program must be an object"];
    if (Number(program.version) !== LvglPreviewRuntime.PROTOCOL_VERSION) errors.push("version must be " + LvglPreviewRuntime.PROTOCOL_VERSION);
    if (!Array.isArray(program.ops)) return errors.concat("ops must be an array");
    const handles = new Set([0]);
    const kinds = new Map();
    for (const op of program.ops) {
      if (!op || typeof op.op !== "string") { errors.push("op missing"); continue; }
      if (op.op === "create") {
        if (!(op.kind in WIDGET)) errors.push("unknown widget " + op.kind);
        if (handles.has(op.handle)) errors.push("duplicate handle " + op.handle);
        handles.add(op.handle);
        kinds.set(op.handle, op.kind);
      }
      if (op.op === "set_value") {
        try { assertRange(op, kinds.get(op.handle), program.lvgl_release); }
        catch (error) { errors.push(error.message); }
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

  LvglPreviewRuntime.fontFamilyCode = fontFamilyCode;
  global.LvglPreviewRuntime = LvglPreviewRuntime;
})(typeof window !== "undefined" ? window : globalThis);
