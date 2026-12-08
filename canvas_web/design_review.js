/* Design references are editor-session assets. Only a confirmed field review edits the document. */
(function (global) {
  "use strict";
  const $ = id => document.getElementById(id);
  const bridge = global.CanvasBridgeClient;
  const dialog = $("design-review");
  const layer = $("design-reference-layer");
  const references = new Map();
  const pageSize = 40;
  let state, referenceRequest = 0, pixelRequest = 0, reviewRequest = 0;
  let baseline = null, review = null, chosen = new Set(), listPage = 0;
  let lastPoint = null, pixelReadback = null;

  function reference() {
    return state && !state.edit_scope ? references.get(state.current_page) : null;
  }

  function fits(ref) {
    return ref && ref.image.naturalWidth === state.screen.width && ref.image.naturalHeight === state.screen.height;
  }

  function updateLayer() {
    const ref = reference();
    const available = !state.run_mode && fits(ref);
    $("reference-switch").hidden = !available;
    $("reference-visible").checked = !!ref?.visible;
    layer.hidden = !available || !ref.visible;
    if (!available) layer.removeAttribute("src");
    else {
      if (layer.src !== ref.image.src) layer.src = ref.image.src;
      layer.style.opacity = ref.opacity / 100;
    }
  }

  async function loadPng(file, size) {
    const header = new DataView(await file.slice(0, 24).arrayBuffer());
    if (header.byteLength < 24 || header.getUint32(0) !== 0x89504e47 || header.getUint32(4) !== 0x0d0a1a0a) {
      throw new Error("请选择 PNG 图片。");
    }
    const width = header.getUint32(16), height = header.getUint32(20);
    if (width !== size.width || height !== size.height) {
      throw new Error(`图片是 ${width} × ${height}，本页需要 ${size.width} × ${size.height} 的 1× 图。`);
    }
    const image = new Image();
    image.src = URL.createObjectURL(file);
    try { await image.decode(); }
    catch { URL.revokeObjectURL(image.src); throw new Error("无法读取 PNG 图片。"); }
    return image;
  }

  function resetPixels() {
    pixelRequest++;
    pixelReadback = lastPoint = null;
    $("reference-sample").textContent = $("reference-diff").textContent = "";
    $("reference-locate").hidden = true;
    const canvas = $("reference-map");
    canvas.width = canvas.height = 0;
    const ref = reference();
    if (!dialog.open || !$("reference-section").open || !$("reference-pixels").open || !fits(ref)) return;
    canvas.width = ref.image.naturalWidth;
    canvas.height = ref.image.naturalHeight;
    const context = canvas.getContext("2d", { willReadFrequently: true });
    context.drawImage(ref.image, 0, 0);
    pixelReadback = context.getImageData(0, 0, canvas.width, canvas.height);
  }

  function showReference() {
    const ref = reference();
    $("reference-section").hidden = !!state.edit_scope;
    $("reference-info").textContent = ref ? `${ref.name} · ${ref.image.naturalWidth} × ${ref.image.naturalHeight}` +
      (fits(ref) ? "" : " · 页面尺寸已变，参考图已隐藏") : "本页尚未选择参考图。";
    $("reference-options").hidden = !ref;
    $("reference-pixels").hidden = !fits(ref);
    $("reference-opacity").value = ref?.opacity ?? 50;
    $("reference-percent").value = `${ref?.opacity ?? 50}%`;
    $("reference-frame").hidden = !state.options?.wasm_preview;
    $("reference-capture").value = "";
    resetPixels();
    updateLayer();
  }

  $("reference-file").addEventListener("change", async event => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file) return;
    const request = ++referenceRequest, page = state.current_page;
    try {
      const image = await loadPng(file, state.screen);
      if (request !== referenceRequest || !dialog.open) { URL.revokeObjectURL(image.src); return; }
      const old = reference();
      if (old) URL.revokeObjectURL(old.image.src);
      references.set(page, { image, name: file.name, opacity: 50, visible: true });
      showReference();
    } catch (error) {
      if (request === referenceRequest) $("reference-info").textContent = error.message;
    }
  });
  $("reference-remove").onclick = () => {
    ++referenceRequest;
    const ref = reference();
    if (ref) URL.revokeObjectURL(ref.image.src);
    references.delete(state.current_page);
    showReference();
  };
  $("reference-visible").onchange = event => {
    const ref = reference();
    if (ref) ref.visible = event.target.checked;
    updateLayer();
  };
  $("reference-opacity").oninput = event => {
    const ref = reference();
    if (!ref) return;
    ref.opacity = event.target.valueAsNumber;
    $("reference-percent").value = ref.opacity + "%";
    updateLayer();
  };
  $("reference-section").ontoggle = $("reference-pixels").ontoggle = resetPixels;

  function comparePixels(source, label) {
    resetPixels();
    if (!pixelReadback) return;
    const canvas = $("reference-map"), ctx = canvas.getContext("2d");
    const w = canvas.width, h = canvas.height;
    if ((source.naturalWidth || source.width) !== w || (source.naturalHeight || source.height) !== h) {
      throw new Error("渲染尺寸与设计稿不一致，不能逐像素比较。");
    }
    ctx.clearRect(0, 0, w, h);
    ctx.drawImage(source, 0, 0);
    const diff = ctx.getImageData(0, 0, w, h), target = diff.data, design = pixelReadback.data;
    let changed = 0, opaque = 0, x1 = w, y1 = h, x2 = -1, y2 = -1;
    for (let i = 0; i < target.length; i += 4) {
      if (design[i + 3] !== 255) { target[i + 3] = 0; continue; }
      ++opaque;
      if (target[i] === design[i] && target[i + 1] === design[i + 1] && target[i + 2] === design[i + 2] && target[i + 3] === 255) {
        target[i + 3] = 65;
        continue;
      }
      ++changed;
      const pos = i / 4, x = pos % w, y = Math.floor(pos / w);
      x1 = Math.min(x1, x); y1 = Math.min(y1, y); x2 = Math.max(x2, x); y2 = Math.max(y2, y);
      target[i] = 255; target[i + 1] = 66; target[i + 2] = 92; target[i + 3] = 255;
    }
    ctx.putImageData(diff, 0, 0);
    $("reference-diff").textContent = label + (opaque ? `：${changed} / ${opaque} 个像素不同` : "：无不透明像素可比") +
      (changed ? `，范围 (${x1}, ${y1})–(${x2}, ${y2})。` : "。");
  }

  $("reference-capture").onchange = async event => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file) return;
    const request = ++pixelRequest;
    let image;
    try {
      image = await loadPng(file, state.screen);
      if (request === pixelRequest) comparePixels(image, file.name);
    } catch (error) {
      if (request === pixelRequest) $("reference-diff").textContent = error.message;
    } finally { if (image) URL.revokeObjectURL(image.src); }
  };
  $("reference-frame").onclick = () => {
    const frame = global.CanvasApp.getPerformanceSnapshot();
    if (!frame.frame_current || frame.painted_page !== state.current_page || frame.painted_document_revision !== state.revision ||
        frame.painted_resource_scope !== state.options?.asset_context_token) {
      resetPixels();
      $("reference-diff").textContent = "当前页的 LVGL 帧尚未就绪。请稍后再试，或选择原生截图。";
      return;
    }
    try { comparePixels($("lvgl-canvas"), "LVGL WASM"); }
    catch (error) { $("reference-diff").textContent = error.message; }
  };
  $("reference-map").onclick = event => {
    if (!pixelReadback) return;
    const canvas = event.currentTarget, box = canvas.getBoundingClientRect();
    const x = Math.min(canvas.width - 1, Math.max(0, Math.floor((event.clientX - box.left) * canvas.width / box.width)));
    const y = Math.min(canvas.height - 1, Math.max(0, Math.floor((event.clientY - box.top) * canvas.height / box.height)));
    const i = (y * canvas.width + x) * 4, data = pixelReadback.data;
    const hex = Array.from(data.slice(i, i + 3), n => n.toString(16).padStart(2, "0")).join("").toUpperCase();
    const distance = lastPoint ? ` · Δx ${x - lastPoint.x}，Δy ${y - lastPoint.y} px` : "";
    $("reference-sample").textContent = `原图 (${x}, ${y}) · #${hex} · α ${data[i + 3]}/255${distance}`;
    lastPoint = { x, y };
    $("reference-locate").hidden = !global.CanvasInteract.hitTest(x, y);
  };
  $("reference-locate").onclick = () => {
    const node = lastPoint && global.CanvasInteract.hitTest(lastPoint.x, lastPoint.y);
    if (node) { dialog.close(); global.EditorChrome.commandAsync("select", { ids: [node.id] }); }
  };

  function discard(reviewId) {
    if (reviewId) global.EditorChrome.commandAsync("discard_design_review", {review_id: reviewId});
  }
  function clearReview(message = "", keepApproval = false) {
    ++reviewRequest;
    if (!keepApproval) discard(review?.review_id);
    review = null;
    chosen.clear();
    $("review-results").hidden = true;
    $("review-apply").disabled = true;
    $("review-rows").replaceChildren();
    $("review-message").textContent = message;
  }

  function showSourceOptions() {
    const selected = state.selected_ids || [];
    const selectedSet = new Set(selected);
    const rows = (state.widgets || []).filter(w => selectedSet.has(w.id));
    const type = rows.length && rows.every(w => w.type === rows[0].type) ? rows[0].type : "";
    const options = [];
    const targetGroup = state.edit_scope ? "components" : "pages", targetScope = state.edit_scope?.name || state.current_page;
    if (type) {
      for (const group of ["components", "pages"]) {
        for (const scope of bridge.snapshot[group] || []) {
          for (const w of scope.widgets || []) {
            if (w.type !== type || !(Object.keys(w.style || {}).length || w.styles?.length)) continue;
            if (group === targetGroup && scope.name === targetScope && selected.length === 1 && selected[0] === w.id) continue;
            options.push(new Option(`${group === "pages" ? "页面" : "公共组件"} ${scope.name} / ${w.id}`,
              JSON.stringify({ group, scope: scope.name, id: w.id })));
          }
        }
      }
    }
    $("review-source").replaceChildren(...options);
    $("review-copy").disabled = !options.length;
    $("review-targets").textContent = !type ? "先在画布上选择同类型的目标控件。" :
      `应用到 ${targetScope} / ${selected.join("、")}${options.length ? "" : " · 工程内没有可复用的同类型样式"}`;
  }

  function renderRows() {
    const rows = [], start = listPage * pageSize;
    const format = value => value == null ? "未设置" : JSON.stringify(value);
    const fields = {x: "横坐标", y: "纵坐标", width: "宽度", height: "高度", text: "文字", radius: "圆角",
      text_color: "文字色", bg_color: "背景色", border_color: "边框色", indicator_color: "指示器色", knob_color: "旋钮色",
      row_gap: "行间距", column_gap: "列间距", font_size: "字号"};
    review.changes.slice(start, start + pageSize).forEach((row, offset) => {
      const index = start + offset, item = document.createElement("li"), label = document.createElement("label");
      const check = document.createElement("input"), text = document.createElement("span");
      check.type = "checkbox"; check.checked = chosen.has(index); check.disabled = !!row.blocked;
      check.onchange = () => {
        if (check.checked) chosen.add(index); else chosen.delete(index);
        updateApply();
      };
      const scope = row.group === "pages" ? `页面 ${row.scope}` : `公共组件 ${row.scope}（${review.instances[row.scope] || 0} 个实例）`;
      label.dataset.conflict = String(row.conflict);
      const name = fields[row.field[row.field.length - 1]];
      const heading = document.createElement("strong"), values = document.createElement("small");
      heading.textContent = `${scope} / ${row.id} · ${name ? name + " " : ""}`;
      const path = document.createElement("code");
      path.textContent = row.field.join(".");
      heading.append(path);
      values.textContent = (row.conflict ? `冲突：原稿 ${format(row.old)} · ` : "") +
        `当前 ${format(row.current)} → 新值 ${format(row.new)}` + (row.blocked ? ` · ${row.blocked}` : "");
      text.append(heading, values);
      label.append(check, text); item.append(label); rows.push(item);
    });
    $("review-rows").replaceChildren(...rows);
    $("review-rows").scrollTop = 0;
    $("review-prev").hidden = $("review-next").hidden = review.changes.length <= pageSize;
    $("review-prev").disabled = listPage === 0;
    $("review-next").disabled = start + pageSize >= review.changes.length;
    $("review-range").textContent = review.changes.length > pageSize ? `${start + 1}–${start + rows.length} / ${review.changes.length}` : "";
    updateApply();
  }
  function updateApply() {
    $("review-apply").disabled = !chosen.size;
    $("review-apply").textContent = `应用勾选项（${chosen.size}）`;
  }
  function chooseUncontested() {
    chosen = new Set(review.changes.flatMap((row, i) => !row.blocked && !row.conflict ? [i] : []));
    renderRows();
  }
  $("review-safe").onclick = chooseUncontested;
  $("review-none").onclick = () => { chosen.clear(); renderRows(); };

  async function preview(appearance) {
    clearReview("正在比较…");
    const request = reviewRequest;
    const payload = { revision: state.revision, asset_context_token: state.options.asset_context_token };
    try {
      if (appearance) {
        payload.appearance_source = JSON.parse($("review-source").value);
        payload.target_scope = state.edit_scope ? ["components", state.edit_scope.name] : ["pages", state.current_page];
        payload.target_ids = state.selected_ids;
      } else {
        const original = $("review-original").files[0], updated = $("review-updated").files[0];
        if (!(original || baseline) || !updated) throw new Error("请选择原稿和新稿，或先记住当前工程作原稿。");
        [payload.original, payload.updated] = await Promise.all([original ? original.text() : baseline, updated.text()]);
      }
      if (request !== reviewRequest) return;
      const result = await global.EditorChrome.commandAsync("preview_design_review", payload);
      if (request !== reviewRequest) { discard(result.review_id); return; }
      if (!result.ok) throw new Error(result.error || "比较失败");
      if (result.revision !== state.revision || payload.asset_context_token !== state.options.asset_context_token) {
        discard(result.review_id);
        throw new Error("工程已改变，请重新比较。");
      }
      review = result;
      listPage = 0;
      $("review-message").textContent = result.changes.length ? `共 ${result.changes.length} 项差异，${result.changes.filter(r => r.conflict).length} 项冲突。` : "没有待更新的外观属性。";
      const notes = $("review-skipped");
      notes.hidden = !result.skipped.length;
      notes.querySelector("summary").textContent = `未匹配的结构（${result.skipped.length}）`;
      notes.querySelector("ul").replaceChildren(...result.skipped.map(note => {
        const item = document.createElement("li"); item.textContent = note; return item;
      }));
      $("review-results").hidden = !(result.changes.length || result.skipped.length);
      chooseUncontested();
      $("review-message").scrollIntoView({block: "nearest"});
    } catch (error) { if (request === reviewRequest) clearReview(error.message); }
  }
  $("review-original").onchange = () => {
    baseline = null;
    $("review-baseline-label").textContent = "";
    clearReview();
  };
  $("review-updated").onchange = $("review-source").onchange = () => clearReview();
  $("review-baseline").onclick = () => {
    if (!bridge.snapshot || bridge.revision !== state.revision) { clearReview("工程正在同步，请稍后重试。"); return; }
    baseline = JSON.stringify(bridge.snapshot);
    $("review-original").value = "";
    $("review-baseline-label").textContent = `已记住版本 ${state.revision}（本次会话）`;
    clearReview();
  };
  $("review-compare").onclick = () => preview(false);
  $("review-copy").onclick = () => preview(true);
  $("review-apply").onclick = async () => {
    if (!review || !chosen.size) return;
    const approved = review;
    const selected = [...chosen];
    clearReview("正在应用…", true);
    const request = reviewRequest;
    const result = await global.EditorChrome.commandAsync("apply_design_review", { review_id: approved.review_id, selected });
    if (request !== reviewRequest || !dialog.open) return;
    if (result.ok) dialog.close();
    else clearReview(result.error || "未应用，请重新比较。");
  };
  $("review-cancel").onclick = () => clearReview("已取消，工程未改动。");
  $("review-prev").onclick = () => { listPage--; renderRows(); };
  $("review-next").onclick = () => { listPage++; renderRows(); };
  $("review-close").onclick = () => dialog.close();
  dialog.addEventListener("click", event => {
    if (event.target.closest("summary")?.parentElement.getAttribute("name") === "design-review-mode") clearReview();
  });
  dialog.onclose = () => { ++referenceRequest; clearReview(); resetPixels(); };

  global.DesignReview = {
    referenceImage() { const ref = reference(); return fits(ref) ? ref.image : null; },
    open() {
      if (!state || state.run_mode || !bridge.snapshot || dialog.open) return;
      dialog.showModal();
      $("review-context").textContent = `${state.edit_scope ? "公共组件 " + state.edit_scope.name : "页面 " + state.current_page} · ${state.screen.width} × ${state.screen.height} · LVGL ${state.lvgl_release}`;
      showReference();
      showSourceOptions();
    },
    sync(next, previous) {
      state = next;
      if (previous?.document_open_revision !== next.document_open_revision) {
        for (const ref of references.values()) URL.revokeObjectURL(ref.image.src);
        references.clear();
        baseline = null;
        $("review-original").value = $("review-updated").value = $("review-baseline-label").textContent = "";
      } else if (references.size && next.pages && next.pages !== previous.pages) {
        const names = new Set(next.pages.map(p => p.name));
        for (const [name, ref] of references) {
          if (!names.has(name)) { URL.revokeObjectURL(ref.image.src); references.delete(name); }
        }
      }
      if (previous?.document_open_revision !== next.document_open_revision || previous?.current_page !== next.current_page ||
          previous?.edit_scope?.name !== next.edit_scope?.name || previous?.run_mode !== next.run_mode) {
        if (dialog.open) dialog.close();
        ++referenceRequest;
      } else if (dialog.open && previous?.revision !== state.revision) {
        if (review) clearReview("工程已改变，请重新比较。");
        showReference();
        showSourceOptions();
      } else if (dialog.open && next.selected_ids !== previous?.selected_ids &&
                 JSON.stringify(next.selected_ids) !== JSON.stringify(previous?.selected_ids)) {
        clearReview("选区已改变，请重新比较。");
        showSourceOptions();
      }
      $("design-review-open").hidden = !!state.run_mode;
      if (references.size || !layer.hidden || !$("reference-switch").hidden) updateLayer();
    },
  };
})(window);
