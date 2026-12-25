/* Resource reports and draft changes are requested only while this dialog is open. */
(function (root) {
  "use strict";
  const units = ["B", "KiB", "MiB", "GiB"];
  function bytes(value, signed = false) {
    if (!Number.isFinite(value)) return "—";
    const exp = Math.min(3, Math.max(0, Math.floor(Math.log2(Math.abs(value)) / 10)));
    return (value > 0 && signed ? "+" : "") + (value / 1024 ** exp).toFixed(exp ? 2 : 0) + " " + units[exp];
  }
  const opKey = op => JSON.stringify([op.kind, op.asset, op.font_id, op.from_size, op.component, op.widget]);
  function savings(rows, report, trial, group) {
    const after = new Map((trial?.report.rankings[group] || []).map(r => [r.key, r.bytes]));
    const assets = new Map((trial?.impacts || []).filter(op => op.kind === "image").map(op => [op.asset, op.result_asset]));
    return rows.map(row => {
      if (!trial || trial.report.estimates_partial || report.estimates_partial || row.removed) return row;
      const name = group === "flash" && assets.get(row.asset);
      const key = name ? "image:" + name : row.key;
      return { ...row, saved: row.bytes - (after.get(key) ?? 0) };
    });
  }
  function sourceList(info) {
    return [["新增编译", info.add_sources], ["移出编译", info.remove_sources], ["当前全部 LVGL 源文件", info.sources]]
      .map(([title, files]) => [title, ...(files.length ? files : ["（无）"])].join("\n")).join("\n\n");
  }
  function decode(data) {
    if (!data) throw new Error("预览资源缺失");
    return Uint8Array.from(root.atob(data), ch => ch.charCodeAt(0));
  }
  async function paintFrame(runtime, frame) {
    if (!(await runtime.load())) throw new Error("无法加载 LVGL " + frame.program.lvgl_release + " 内核");
    const result = await runtime.applyProgram(frame.program);
    if (result?.mode !== "wasm" || !result.painted) throw new Error("WASM 未能绘制此页");
    return result.warnings || [];
  }
  if (typeof module !== "undefined" && module.exports) {
    module.exports = { bytes, opKey, savings, sourceList, paintFrame };
    return;
  }
  const $ = id => document.getElementById(id);
  const dialog = $("resource-workbench");
  if (!dialog || !root.EditorChrome) return;
  const { commandAsync: send, flushPendingEdits: flush } = root.EditorChrome;
  const body = $("rw-body"), actions = $("rw-actions"), status = $("rw-status"), nav = $("rw-nav");
  const depth = $("rw-depth"), keep = $("rw-keep");
  const labels = { image: "图片", gif: "动图", font: "字库", style: "样式", static: "常驻", page: "页面", component: "组件", widget: "控件", transition: "转场" };
  const cards = [["flash", "Flash · 资源"], ["static_ram", "RAM · 常驻"], ["ram", "RAM · 最大单页"], ["switch_ram", "RAM · 切页峰值"]];
  const changes = new Map();
  let info, trial, sync, planId, view, selected, busy, timer, pairId = 0, kernels = [], commit = false;
  let sort = "bytes", filter = "", query = "", pageIndex = 0, epoch = 0;
  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function group(cls, ...children) {
    const n = el("div", cls);
    n.append(...children);
    return n;
  }
  const note = (text, cls = "muted") => el("p", cls, text);
  const line = (...children) => group("line", ...children);
  function button(title, action, primary = false) {
    const n = el("button", primary ? "primary" : "", title);
    n.type = "button";
    n.onclick = action;
    return n;
  }
  function select(title, options, value, change) {
    const n = el("select");
    n.setAttribute("aria-label", title);
    for (const [key, label] of options) n.add(new Option(label, key));
    n.value = String(value);
    if (change) n.onchange = () => change(n.value);
    return n;
  }
  function check(label, value) {
    const n = el("label"), input = el("input");
    input.type = "checkbox";
    input.checked = value;
    n.append(input, label);
    return [n, input];
  }
  function details(title, ...children) {
    const n = el("details");
    n.append(el("summary", "", title), ...children);
    return n;
  }
  function table(cols, cls = "") {
    const t = el("table", cls), tr = t.createTHead().insertRow();
    cols.forEach(c => tr.append(el("th", "", c)));
    t.createTBody();
    return t;
  }
  const style = delta => delta < 0 ? "gain" : delta > 0 ? "warn" : "muted";
  function say(text, cls = "muted") {
    status.className = cls;
    status.textContent = text;
  }
  function destroyFrames() {
    pairId++;
    for (const k of kernels) k.destroy();
    kernels = [];
  }
  function lock(value) {
    busy = value;
    for (const n of [body, actions, nav, depth, $("rw-refresh")]) n.inert = value;
    keep.disabled = value || !info || info.api < 3;
    $("rw-close").disabled = commit;
    dialog.setAttribute("aria-busy", String(value));
  }
  const context = () => ({ revision: info?.revision, asset_context_token: info?.asset_context_token,
    color_depth: Number(depth.value), keep_page: keep.checked });
  async function request(name, payload = {}) {
    const token = epoch;
    const r = await send(name, { ...context(), ...payload });
    if (epoch !== token) throw new Error("窗口已关闭");
    if (!r?.ok) throw new Error(r?.cancelled ? "已取消" : r?.error || "未收到编辑器响应");
    return r;
  }
  async function work(message, callback) {
    if (busy || !dialog.open) return;
    clearTimeout(timer);
    lock(true);
    say(message);
    try { await callback(); }
    catch (err) { say(err.message, "error"); }
    finally {
      commit = false;
      lock(false);
    }
  }
  function summary() {
    const report = info.report, proposed = trial?.report;
    $("rw-summary").replaceChildren(...cards.map(([key, title]) => {
      const box = el("article"), val = proposed || report;
      const diff = proposed ? (report.estimates_partial || proposed.estimates_partial ? null : proposed[key] - report[key]) : report.delta?.[key];
      const metric = el("strong", "", (val.estimates_partial ? "≥ " : "") + bytes(val[key]));
      metric.title = val[key] + " B";
      const caption = proposed ? "试算前 " + bytes(report[key]) : "上次同步";
      const delta = el("small", style(diff), (proposed ? "试算 " : "较上次同步 ") + bytes(diff, true));
      delta.title = proposed ? caption : report.baseline_note;
      box.append(el("small", "", title + (proposed ? " · 试算" : "")), metric, delta);
      return box;
    }));
    $("rw-release").textContent = "LVGL " + info.release + " · API v" + info.api + " · 估算";
    nav.querySelector('[data-view="trial"]').textContent = "组合试算" + (changes.size ? " (" + changes.size + ")" : "");
    nav.querySelectorAll("button").forEach(n => n.setAttribute("aria-pressed", String(view === n.dataset.view)));
  }
  function render() {
    destroyFrames();
    body.replaceChildren();
    actions.replaceChildren();
    if (!info) return;
    summary();
    say(info.report.estimates_partial ? "无法核算 " + info.report.missing.join("、") + "，总计只含已知部分" : info.report.baseline_note,
      info.report.estimates_partial ? "warn" : "muted");
    if (view === "sync") return renderSync();
    if (changes.size && view !== "trial") actions.append(button("查看试算 · " + changes.size, () => switchView("trial"), true));
    if (view === "trial") renderTrial();
    else if (view === "remove") renderDecorations();
    else renderRanking();
  }
  function switchView(name) {
    filter = query = "";
    selected = null;
    view = name;
    render();
    if (changes.size && !trial && view === "trial") recalculate();
  }
  async function refresh() {
    trial = sync = planId = null;
    destroyFrames();
    info = await request("resource_overview");
    keep.checked = info.report.keep_page;
    selected = null;
    render();
    if (changes.size) await calculate();
  }
  async function open(start) {
    if (dialog.open || busy) return;
    const done = await flush();
    if (!done?.ok) return;
    epoch++;
    changes.clear();
    info = trial = sync = null;
    query = filter = "";
    view = start;
    body.replaceChildren();
    $("rw-summary").replaceChildren();
    actions.replaceChildren();
    dialog.showModal();
    await work("正在读取工程资源…", refresh);
  }
  async function locate(ref) {
    const result = await send("set_page", { page: ref.page });
    if (!result?.ok) return say(result?.error || "无法切页", "error");
    if (ref.id) await send("select", { ids: [ref.id] });
    dialog.close();
  }
  function rankDetail(side, row) {
    side.replaceChildren();
    if (!row) return side.append(note("没有符合条件的资源"));
    side.append(el("h3", "", row.name), note((row.removed ? "已移除" : labels[row.kind]) + " · " + bytes(row.bytes)));
    if (row.removed) return;
    if (row.asset && !row.component && view === "flash") imageForm(side, row);
    if (row.kind === "font") fontForm(side, row);
    if (row.component) side.append(button("查看可精简控件", () => {
      view = "remove";
      filter = row.component;
      render();
    }));
    if (row.kind === "page") {
      const p = info.report.pages.find(item => item.name === row.name);
      side.append(note("常驻中的页面上下文 " + bytes(p.context_ram) + " · 快照 " + bytes(p.snapshot_ram)),
        note("临时解码 " + bytes(p.scratch_ram) + " · 含常驻峰值 " + bytes(p.peak_ram)));
    }
    const links = group("links");
    for (const ref of row.refs) {
      const label = [ref.page, ...ref.path].join(" › ");
      links.append(button(label, () => locate(ref)));
    }
    if (row.refs.length) side.append(note(row.refs.length + " 处关联 · 点击定位"), links);
    else if (row.kind !== "static") side.append(note("没有直接引用或属于后备资源"));
    const r = info.report;
    side.append(details("估算依据与范围", ...r.assumptions.map(text => note(text))));
    if (r.warnings.length) side.append(details("工程提醒 · " + r.warnings.length, ...r.warnings.map(w => note(w.message, "warn"))));
  }
  function renderRanking() {
    const r = info.report, rows = savings(r.rankings[view], r, trial, view);
    const left = group("stack"), side = group("stack box");
    const choices = [["", "全部类别"], ...Array.from(new Set(rows.map(item => item.kind)), k => [k, labels[k]])];
    if (!choices.some(([key]) => key === filter)) filter = "";
    const input = el("input");
    input.type = "search";
    input.placeholder = "搜索资源或页面";
    input.value = query;
    const list = el("div");
    const sorter = select("排序依据", [["bytes", "当前占用 ↓"], ["delta", "较同步增量 ↓"], ["saved", "试算节省 ↓"]], sort, v => {
      sort = v;
      update();
    });
    left.append(line(input, select("类别", choices, filter, v => { filter = v; update(); }), sorter));
    if (view === "ram") left.append(note("最大单页 " + (r.peak_page || "—") + " · " +
      (r.keep_page ? "保留旧页 " : "先释放旧页 ") + r.switch_pages.join(" → ") +
      (r.transition_ram ? " · 动画转场快照 " + bytes(r.transition_ram) : "") + " · 页面含组件和控件，各行不可累加"));
    left.append(list);
    body.append(group("split", left, side));
    function update() {
      const shown = rows.filter(row => (!filter || row.kind === filter) && row.name.toLowerCase().includes(query.toLowerCase()))
        .sort((a, b) => (b[sort] ?? -Infinity) - (a[sort] ?? -Infinity));
      const t = table(["名称", "类别", "当前占用", "较同步", "试算节省"], "rank");
      const max = Math.max(1, ...shown.map(item => item.bytes || 0));
      const current = shown.find(row => row.key === selected) || shown[0];
      let active;
      for (const row of shown) {
        const tr = t.tBodies[0].insertRow();
        tr.tabIndex = 0;
        const name = tr.insertCell();
        name.textContent = (row.removed ? "已移除 · " : row.added ? "新增 · " : "") + row.name;
        const meter = el("div", "meter");
        meter.style.width = (row.bytes || 0) / max * 100 + "%";
        name.append(meter);
        tr.append(el("td", "muted", labels[row.kind]), el("td", "num", bytes(row.bytes)),
          el("td", "num " + style(row.delta), bytes(row.delta, true)), el("td", "num " + style(-row.saved), bytes(row.saved, true)));
        if (row === current) { active = tr; tr.className = "selected"; }
        tr.onclick = () => {
          if (active) active.className = "";
          active = tr;
          selected = row.key;
          tr.className = "selected";
          rankDetail(side, row);
        };
        tr.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); tr.click(); } };
      }
      list.replaceChildren(t);
      rankDetail(side, current);
    }
    input.oninput = () => { query = input.value; update(); };
    update();
  }
  function add(op) {
    changes.set(opKey(op), op);
    recalculate();
  }
  function imageForm(side, row) {
    const r = info.report;
    const image = r.assets.find(item => item.name === row.asset);
    if (!image || image.bytes == null) return side.append(note("请先补齐原图", "warn"));
    const op = { kind: "image", asset: row.asset };
    const previous = changes.get(opKey(op));
    const w = el("input");
    w.type = "number";
    w.min = 1;
    w.max = image.width;
    w.value = previous?.width || image.width;
    w.setAttribute("aria-label", "目标宽度");
    const size = note("");
    w.oninput = () => { size.textContent = "等比高度 " + Math.max(1, Math.round(Number(w.value) * image.height / image.width)) + " px"; };
    w.oninput();
    side.append(note(image.width + " × " + image.height + " px · " + image.format),
      line("目标宽度", w, size));
    const current = r.image_formats[row.asset] || r.image_format;
    const fmt = select("图片格式", ["auto", "RGB565", "RGB565A8", "ARGB8888", "I4", "L8", "A8"].map(x => [x, x]), previous?.format || current);
    const v8 = info.release.startsWith("8.");
    if (v8) side.append(note("8.4 随原生色深和透明度选择格式"));
    else side.append(line("图片格式", fmt));
    const gif = /\.gif$/i.test(row.asset);
    if (gif) side.append(note("此调整会将动图换成静态首帧，保留原始 GIF。", "warn"));
    side.append(button(previous ? "更新图片试算" : "加入图片试算", () => {
      if (!w.reportValidity() || !w.value) return;
      const edit = { ...op };
      if (gif) edit.first_frame = true;
      if (gif || Number(w.value) < image.width) edit.width = Number(w.value);
      if (!v8 && current !== fmt.value) edit.format = fmt.value;
      if (Object.keys(edit).length === 2) return say("请先调整图片宽度或格式", "warn");
      add(edit);
    }, true));
  }
  function fontForm(side, row) {
    const r = info.report;
    const fid = row.font_id, op = { kind: "font", font_id: fid };
    const saved = changes.get(opKey(op));
    const entry = fid === "default" ? r.project_font : r.project_fonts.find(item => item.id === fid);
    const bpp = select("字体位深", [1, 2, 4].map(n => [n, n + " bpp"]), saved?.bpp ?? row.bpp);
    const [label, box] = check("设备字库使用 RLE 压缩", saved?.compress ?? r.project_font.compress ?? false);
    side.append(note((entry?.source || "内置思源黑体") + " · " + row.glyphs + " 字形 · " + row.bpp + " bpp"),
      note(entry?.characters ? "保留手动指定字符集" : "保留自动提取的工程文本与后备字符"),
      line("此字体的全部字号", bpp));
    const src = row.origins;
    if (src) {
      side.append(note("静态 " + src.static + " · 翻译 " + src.translation + " · 运行时 " + src.runtime + " · 其他 " + src.extra));
      if (src.missing) side.append(note("可能缺少 " + src.missing + " 个字形，例如 " + src.missing_sample, "warn"));
    }
    if (row.embedded === false) side.append(note("当前依赖系统字体，启用工程字库后会增加交付体积。", "warn"));
    if (fid === "default") side.append(label, note("压缩影响所有大于 1 bpp 的字体，需要 LV_USE_FONT_COMPRESSED。"));
    side.append(button(saved ? "更新字库试算" : "加入字库试算", () => {
      const edit = { ...op, bpp: Number(bpp.value) };
      if (fid === "default") edit.compress = box.checked;
      if (edit.bpp === row.bpp && (fid !== "default" || box.checked === !!r.project_font.compress)) return say("请先调整字库参数", "warn");
      add(edit);
    }, true));
    const sizes = info.options.sizes;
    if (sizes.length > 1) {
      const options = sizes.map(n => [n, n + " px"]);
      const start = sizes.includes(row.size) ? row.size : sizes[0];
      const from = select("原字号", options, start);
      const to = select("合并到字号", options, sizes.filter(n => n !== start).sort((a, b) => Math.abs(a - start) - Math.abs(b - start))[0]);
      side.append(note("合并设计稿字号 · 影响使用该字号的全部字体"),
        line(from, "→", to, button("加入合并", () => {
          if (from.value === to.value) return say("请选择两个不同的设计字号", "warn");
          add({ kind: "merge_size", from_size: Number(from.value), to_size: Number(to.value) });
        })));
    }
  }
  function renderDecorations() {
    const options = info.options.decorations;
    const components = Array.from(new Set(options.map(item => item.component)), name => [name, name]);
    const div = group("stack", line(note("勾选要移除的装饰控件，改动会作用于该定义的所有实例。"),
      select("组件", [["", "全部组件"], ...components], filter, name => { filter = name; render(); })));
    body.append(div);
    if (!options.length) return div.append(note("工程中没有可分析的组件控件"));
    const t = table(["移除", "组件 / 控件", "类型", "实例", "受影响页面", "保护原因"]);
    for (const item of options) {
      if (filter && item.component !== filter) continue;
      const op = { kind: "remove", component: item.component, widget: item.widget };
      const tr = t.tBodies[0].insertRow();
      const n = el("input");
      n.type = "checkbox";
      n.setAttribute("aria-label", "移除 " + item.component + "." + item.widget);
      n.disabled = item.blockers.length > 0;
      n.checked = changes.has(opKey(op));
      n.onchange = () => {
        if (n.checked) changes.set(opKey(op), op);
        else changes.delete(opKey(op));
        recalculate();
      };
      tr.insertCell().append(n);
      tr.append(el("td", "", item.component + " / " + item.widget), el("td", "", item.type), el("td", "num", item.instances),
        el("td", "", item.pages.join("、") || "未使用"), el("td", n.disabled ? "muted" : "gain", item.blockers.join("、") || "可移除"));
    }
    div.append(t);
  }
  function recalculate() {
    clearTimeout(timer);
    trial = null;
    pageIndex = 0;
    const top = body.scrollTop;
    render();
    body.scrollTop = top;
    if (!changes.size) {
      void send("discard_resource_trial", {});
      return;
    }
    say("正在准备组合试算…");
    timer = setTimeout(() => work("正在重算组合开销…", calculate), 230);
  }
  async function calculate() {
    if (!changes.size) return;
    trial = await request("resource_trial", { changes: Array.from(changes.values()) });
    const top = body.scrollTop;
    render();
    body.scrollTop = top;
    say("已重新计算 " + changes.size + " 项调整，影响 " + trial.pages.length + " 页。尚未修改工程。", "gain");
  }
  function renderTrial() {
    if (!changes.size) return body.append(group("stack", el("h3", "", "从资源排行开始试算"),
      note("在 Flash 中调整图片和字体，或在精简组件中勾选装饰控件。这里会重新计算整组改动的收益。"),
      line(button("查看 Flash", () => switchView("flash")), button("精简组件", () => switchView("remove")))));
    const list = group("stack"), preview = group("stack box");
    body.append(group("split", preview, list));
    for (const [key, op] of changes) {
      const item = trial?.impacts.find(x => opKey(x) === key);
      const title = item?.summary || [op.asset, op.font_id, op.component, op.widget,
        op.from_size && op.from_size + " → " + op.to_size].filter(Boolean).join(" / ");
      const box = group("stack box", line(el("b", "", title), button("移出", () => { changes.delete(key); recalculate(); })));
      if (item) box.append(note(item.pages.join("、") || "没有引用页面"),
        details("涉及 " + item.paths.length + " 个位置", ...item.paths.map(p => note(p))));
      list.append(box);
    }
    actions.append(button("清空", () => { changes.clear(); recalculate(); }));
    if (!trial) {
      preview.append(note("等待组合试算结果。若调整冲突，请移出相关项后重试。"));
      actions.append(button("重新试算", recalculate));
      return;
    }
    const detail = table(["整组变化", "当前", "试算后", "节省"]);
    for (const [key, label] of cards) {
      const a = info.report[key], b = trial.report[key];
      const saved = trial.report.estimates_partial || info.report.estimates_partial ? null : a - b;
      detail.tBodies[0].insertRow().append(el("td", "", label), el("td", "num", bytes(a)), el("td", "num", bytes(b)),
        el("td", "num " + style(-saved), bytes(saved, true)));
    }
    preview.append(detail);
    if (trial.warnings.length) list.prepend(group("stack", ...trial.warnings.map(w => note(w, "warn"))));
    const fontChanges = trial.impacts.some(op => op.kind === "font" || op.kind === "merge_size");
    const samples = fontChanges ? info.report.rankings.flash.filter(r => r.kind === "font" && !r.removed)
      .map(r => ({ sample: {font_id: r.font_id, size: r.size}, label: "字样 · " + r.name })) : [];
    const choices = [...trial.pages.map(page => ({ page, label: "页面 · " + page })), ...samples,
      ...trial.impacts.filter(op => op.kind === "image").map(op => ({ asset: op.asset, label: "图片 · " + op.asset }))];
    if (choices.length) {
      const area = group("stack");
      const mode = select("预览页面或原图", choices.map((o, i) => [i, o.label]), pageIndex, v => {
        pageIndex = Number(v);
        void showPair(area, choices[pageIndex]);
      });
      mode.style.maxWidth = "100%";
      preview.append(line("页面、字样与图片", mode), area);
      void showPair(area, choices[pageIndex]);
    }
    list.append(note("一次应用全部调整，可用 Ctrl+Z 一次撤销。原图和派生文件都会保留，固件需重新生成后另行同步。"));
    const [confirmLabel, checkbox] = check("已核对影响范围和画面", false);
    const apply = button("应用 " + changes.size + " 项", () => work("正在应用…", async () => {
      await request("apply_resource_trial", { trial_id: trial.trial_id });
      dialog.close();
      root.EditorChrome.setStatus("已应用整组资源优化 · Ctrl+Z 可撤销");
    }), true);
    apply.disabled = true;
    checkbox.onchange = () => { apply.disabled = !checkbox.checked; };
    actions.append(confirmLabel, apply);
  }
  async function showPair(area, choice) {
    destroyFrames();
    const serial = pairId;
    const current = () => serial === pairId && dialog.open;
    area.replaceChildren(note("正在准备独立预览…"));
    try {
      const frames = await request("resource_preview", { trial_id: trial.trial_id, page: choice.page, asset: choice.asset, sample: choice.sample });
      if (!current()) return;
      const pair = group("pair"), surfaces = [], jobs = [];
      const zoom = select("预览比例", [[0, "适合窗口"], [1, "100%"], [2, "200%"], [4, "400%"]], 0, value => {
        for (const s of surfaces) {
          s.style.maxWidth = Number(value) ? "none" : "100%";
          s.style.width = Number(value) ? (s.naturalWidth || s.width) * value + "px" : "";
          s.style.imageRendering = Number(value) >= 2 ? "pixelated" : "auto";
        }
      });
      area.replaceChildren(line(note(choice.asset ? "棋盘格表示透明区域" : "LVGL " + info.release + " · WASM · 固定 RGB565 内核"), zoom), pair);
      if (choice.sample) area.append(note("使用实际子集，未收录的字符可能缺失。合并后显示最近的可用字号。"));
      for (const side of ["before", "after"]) {
        const surface = el(choice.asset ? "img" : "canvas");
        surfaces.push(surface);
        const label = (side === "before" ? "当前" : "试算后") + (choice.sample ? " · " + frames[side].size + " px" : "");
        pair.append(group("", note(label), group("frame", surface)));
        if (choice.asset) {
          surface.alt = choice.asset;
          surface.src = "data:image/" + (frames.pair[side].startsWith("R0lG") ? "gif" : "png") + ";base64," + frames.pair[side];
        } else {
          const frame = frames[side];
          const kernel = new root.LvglPreviewRuntime({ canvas: surface, lvglRelease: frame.program.lvgl_release,
            readFontBytes: name => decode(frame.fonts[name]), readAssetBytes: name => decode(frame.images[name]) });
          kernels.push(kernel);
          jobs.push(paintFrame(kernel, frame));
        }
      }
      const results = await Promise.all(jobs);
      if (!current()) return;
      if (results.some(w => w.length)) area.append(note("部分资源未能加载，请检查图片和字体。", "warn"));
      if (!choice.asset && depth.value === "32") area.append(note("32 位用于开销估算，页面仍由 16 位预览内核绘制。", "warn"));
    } catch (err) {
      if (current()) { destroyFrames(); area.replaceChildren(note("预览失败 · " + err.message, "error")); }
    }
  }
  function syncPreview(rollback, prior = false) {
    return work("正在核对实际文件和交付记录…", async () => {
      sync = planId = null;
      render();
      const response = await request(prior ? "pick_firmware_receipt" : "firmware_preview", { rollback });
      sync = response.sync;
      planId = response.plan_id;
      render();
    });
  }
  function renderSync() {
    const target = info.sync.target, output = info.output;
    const panel = group("stack", el("h3", "", "同步 LVGL 生成文件"),
      note("先生成独立复制包，核对差异后再写入。只管理清单中的 LVGL 文件，保留 user/、业务文件、lv_conf.h 和工程配置。"));
    body.append(panel);
    if (!info.can_sync) {
      panel.append(note("请在桌面编辑器中保存工程后使用固件同步。", "warn"));
      return;
    }
    if (changes.size) {
      panel.append(note("组合试算尚未应用。请先应用或清空试算，再同步固件。", "warn"));
      actions.append(button("查看试算", () => switchView("trial"), true));
      return;
    }
    const choose = button(target ? "更换目录…" : "选择 UI 目录…", () => work("请选择固件 UI 目录…", async () => {
      await request("pick_firmware_target");
      await refresh();
    }));
    const destination = group("stack box", line(el("b", "", "固件 UI 目录"), choose), note(target || "尚未选择"));
    const generate = button(target ? "生成并核对…" : "生成…", async () => {
      dialog.close();
      const result = await root.EditorChrome.commands.execute("generate");
      if (result?.ok && result.delivery_path && !result.delivery_error) {
        await open("sync");
        if (info?.sync.target && info.output && dialog.open && view === "sync") await syncPreview(false);
      }
    });
    panel.append(group("pair", group("stack box", line(el("b", "", "交付包" + (output ? " · LVGL " + info.delivery_release : "")), generate),
      note(output ? output + "-delivery/firmware" : "当前版本尚无可同步的生成记录")), destination));
    if (info.sync.error) panel.append(note(info.sync.error, "warn"));
    if (!target) return;
    const tools = group("line");
    if (output) {
      tools.append(button("预览同步差异", () => syncPreview(false), true));
      if (info.sync.initial) tools.append(button("使用旧交付清单…", () => syncPreview(false, true)));
    }
    if (info.sync.can_rollback) tools.append(button("预览回滚上次同步", () => syncPreview(true)));
    panel.append(tools);
    if (!sync) {
      panel.append(note("首次接管已手动复制的目录时，可选择旧复制包中的 .agent-gui/firmware-delivery.json 证明文件归属。遇到冲突将停止整批写入。"));
      return;
    }
    const rollback = sync.mode === "rollback";
    const names = { conflict: "冲突", add: "新增", repair: "补齐", update: "更新", remove: rollback ? "移出" : "备份后移出", same: "相同" };
    const diff = table(["操作", "相对路径", "核对结果"]);
    const same = sync.changes.filter(c => c.kind === "same");
    const changed = sync.changes.filter(c => c.kind !== "same").sort((a, b) =>
      Object.keys(names).indexOf(a.kind) - Object.keys(names).indexOf(b.kind));
    for (const c of changed) diff.tBodies[0].insertRow().append(
      el("td", { conflict: "error", remove: "warn", add: "gain" }[c.kind], names[c.kind]),
      el("td", "", c.path), el("td", "muted", c.reason));
    panel.append(el("h3", "", (rollback ? "回滚" : "同步") + " · " + changed.length + " 项差异"));
    if (changed.length) panel.append(diff);
    if (same.length) panel.append(details("相同的 " + same.length + " 项", ...same.map(c => note(c.path))));
    if (sync.initial && !rollback && planId) panel.append(note("首次同步将登记内容相同的交付文件，并建立资源比较基准。"));
    const files = el("textarea", "files");
    files.readOnly = true;
    files.value = sourceList(sync);
    files.setAttribute("aria-label", "LVGL 源文件变更清单");
    function copy(title, text) {
      return button(title, async () => {
        try { await navigator.clipboard.writeText(text); say("清单已复制", "gain"); }
        catch (_) {
          files.focus();
          const start = files.value.indexOf(text);
          files.setSelectionRange(start, start + text.length);
          say("已选中清单，请按 Ctrl+C 复制");
        }
      });
    }
    const copies = line(el("b", "", "编译清单 · 请手动更新工程"));
    if (sync.add_sources.length) copies.append(copy("复制新增", sync.add_sources.join("\n")));
    if (sync.remove_sources.length) copies.append(copy("复制移出", sync.remove_sources.join("\n")));
    copies.append(copy("复制完整清单", files.value));
    panel.append(copies, files);
    if (sync.completed) return say((rollback ? "已回滚" : "同步成功") + " · 已回读校验并更新比较基准", "gain");
    if (!sync.can_apply) return say("存在冲突，整批操作已阻止。请先核对文件归属和手动修改。", "error");
    const [label, box] = check("已核对目录和差异", false);
    const apply = button(rollback ? "确认回滚" : "备份并同步", () => {
      if (!planId || !box.checked) return;
      commit = true;
      void work("正在校验、写入并回读…", async () => {
        const id = planId;
        sync = planId = null;
        render();
        const result = await request("firmware_commit", { plan_id: id, confirm: true });
        const receipt = { ...result.sync, completed: true };
        let refreshError;
        try { await refresh(); } catch (err) { refreshError = err; }
        sync = receipt;
        render();
        if (refreshError) say((rollback ? "已回滚" : "同步成功") + "，资源刷新失败 · " + refreshError.message, "warn");
      });
    }, true);
    apply.disabled = true;
    box.onchange = () => { apply.disabled = !box.checked; };
    actions.append(label, apply);
    say(rollback ? "回滚仅恢复上次同步涉及的文件和资源基准。" : "确认后才会写入，已手改的文件会阻止整批操作。");
  }
  nav.querySelectorAll("button").forEach(n => { n.onclick = () => switchView(n.dataset.view); });
  $("rw-close").onclick = () => dialog.close();
  $("rw-refresh").onclick = depth.onchange = keep.onchange = () => work("正在重新计算…", refresh);
  dialog.addEventListener("cancel", e => { if (commit) e.preventDefault(); });
  dialog.addEventListener("close", () => {
    epoch++;
    clearTimeout(timer);
    destroyFrames();
    changes.clear();
    trial = info = sync = planId = null;
    body.replaceChildren();
    void send("discard_resource_trial", {});
  });
  for (const id of ["budget-analyze", "status-resources"]) $(id).onclick = () => open("flash");
  $("firmware-sync-open").onclick = () => open("sync");
})(typeof window !== "undefined" ? window : globalThis);
