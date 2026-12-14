/* Canvas WYSIWYG State Style Preview + Interactive Bottom-Drawer Animation Timeline. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.EditorStateTimeline = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const STATE_LABELS = {
    default: "默认",
    pressed: "按下态",
    focused: "聚焦态",
    checked: "选中态",
    disabled: "禁用态",
    edited: "编辑态",
  };

  const ENTRY_OPTIONS = [
    { value: "fade", label: "淡入" },
    { value: "slide_left", label: "从右滑入" },
    { value: "slide_right", label: "从左滑入" },
  ];

  const EASING_OPTIONS = [
    { value: "ease_out", label: "缓出 (ease_out)" },
    { value: "ease_in", label: "缓入 (ease_in)" },
    { value: "ease_in_out", label: "缓入缓出" },
    { value: "linear", label: "线性" },
    { value: "overshoot", label: "过冲回弹" },
    { value: "bounce", label: "弹性弹跳" },
  ];

  function snapMs(ms, step = 10) {
    return Math.max(0, Math.round(Number(ms || 0) / step) * step);
  }

  function computeTimelineScaleMs(tracks) {
    const maxEnd = (tracks || []).reduce((acc, t) => {
      const a = (t && t.animation) || {};
      const end = Number(a.delay_ms || 0) + Number(a.duration_ms || 250);
      return Math.max(acc, end);
    }, 1000);
    return Math.max(1000, Math.ceil(maxEnd / 500) * 500);
  }

  function msToPercent(ms, scaleMs) {
    const total = Math.max(1, Number(scaleMs) || 1000);
    return Math.max(0, Math.min(100, (Number(ms || 0) / total) * 100));
  }

  function applyBarDragDelta({ mode, initialDelay, initialDuration, deltaPx, trackWidthPx, scaleMs }) {
    const width = Math.max(1, Number(trackWidthPx) || 1);
    const deltaMs = (Number(deltaPx || 0) / width) * (Number(scaleMs) || 1000);
    if (mode === "resize") {
      const duration_ms = Math.max(50, Math.min(10000, snapMs(Number(initialDuration || 250) + deltaMs, 10)));
      return { delay_ms: snapMs(initialDelay || 0, 10), duration_ms };
    }
    const delay_ms = Math.max(0, Math.min(60000, snapMs(Number(initialDelay || 0) + deltaMs, 10)));
    return { delay_ms, duration_ms: Math.max(50, snapMs(initialDuration || 250, 10)) };
  }

  function mountStatePreviewControls({ stateButtonsHost, previewToggle, bannerPill, commandAsync }) {
    let previewEnabled = false;
    let activeState = "default";

    function sync(next) {
      const mode = String((next && next.preview_state_mode) || "default");
      previewEnabled = mode !== "default";
      if (previewToggle) {
        previewToggle.checked = previewEnabled;
      }
      if (bannerPill) {
        bannerPill.hidden = !previewEnabled;
        if (previewEnabled) {
          const textEl = bannerPill.querySelector(".state-pill-text");
          if (textEl) textEl.textContent = "画布状态预览：" + (STATE_LABELS[mode] || mode);
        }
      }
    }

    if (stateButtonsHost) {
      stateButtonsHost.addEventListener("click", (ev) => {
        const btn = ev.target && ev.target.closest("button[data-state]");
        if (!btn) return;
        activeState = btn.dataset.state || "default";
        if (previewEnabled && typeof commandAsync === "function") {
          void commandAsync("set_preview_state", { state: activeState });
        }
      });
    }

    if (previewToggle) {
      previewToggle.addEventListener("change", () => {
        previewEnabled = !!previewToggle.checked;
        const selectedBtn = stateButtonsHost && stateButtonsHost.querySelector('button[data-state][aria-pressed="true"]');
        activeState = (selectedBtn && selectedBtn.dataset.state) || activeState || "pressed";
        const targetState = previewEnabled ? (activeState === "default" ? "pressed" : activeState) : "default";
        if (typeof commandAsync === "function") {
          void commandAsync("set_preview_state", { state: targetState });
        }
      });
    }

    if (bannerPill) {
      const exitBtn = bannerPill.querySelector("button");
      if (exitBtn) {
        exitBtn.addEventListener("click", () => {
          previewEnabled = false;
          if (previewToggle) previewToggle.checked = false;
          if (typeof commandAsync === "function") {
            void commandAsync("set_preview_state", { state: "default" });
          }
        });
      }
    }

    return { sync };
  }

  function mountAnimationTimeline({
    tracksHost,
    rulerHost,
    btnAddSelected,
    btnReplay,
    playheadEl,
    getState,
    commandAsync,
    onReplayCanvas,
  }) {
    if (!tracksHost) return { render() {} };
    let replayRaf = 0;

    function stopReplay() {
      if (replayRaf) {
        cancelAnimationFrame(replayRaf);
        replayRaf = 0;
      }
      if (playheadEl) playheadEl.hidden = true;
    }

    function render(next) {
      const tracks = (next && Array.isArray(next.page_animations)) ? next.page_animations : [];
      const scaleMs = computeTimelineScaleMs(tracks);

      if (rulerHost) {
        const ticks = [];
        for (let t = 0; t <= scaleMs; t += 250) {
          const span = document.createElement("span");
          span.className = "tl-tick";
          span.style.left = msToPercent(t, scaleMs) + "%";
          span.textContent = t + "ms";
          ticks.push(span);
        }
        rulerHost.replaceChildren(...ticks);
      }

      if (!tracks.length) {
        const empty = document.createElement("p");
        empty.className = "tl-empty";
        empty.textContent = "当前页面暂无控件入场动效。选中控件后点击上方「+ 添加入场动效」或在右侧检查器配置。";
        tracksHost.replaceChildren(empty);
        return;
      }

      const rows = tracks.map((item) => {
        const anim = item.animation || {};
        const entry = anim.entry || "fade";
        const delayMs = Number(anim.delay_ms || 0);
        const durationMs = Number(anim.duration_ms || 250);
        const easing = anim.easing || "ease_out";

        const row = document.createElement("div");
        row.className = "tl-row";
        row.dataset.widgetId = item.id;

        const meta = document.createElement("div");
        meta.className = "tl-meta";
        const nameBtn = document.createElement("button");
        nameBtn.type = "button";
        nameBtn.className = "tl-widget-name";
        nameBtn.textContent = item.id;
        nameBtn.addEventListener("click", () => { void commandAsync("select", { ids: [item.id] }); });

        const effectSel = document.createElement("select");
        effectSel.title = "入场方式";
        ENTRY_OPTIONS.forEach((o) => {
          const opt = document.createElement("option");
          opt.value = o.value;
          opt.textContent = o.label;
          effectSel.appendChild(opt);
        });
        effectSel.value = entry;
        effectSel.addEventListener("change", () => {
          void commandAsync("apply_properties", {
            ids: [item.id],
            patch: { animation: { ...anim, entry: effectSel.value, duration_ms: durationMs, delay_ms: delayMs, easing } },
          });
        });

        const easeSel = document.createElement("select");
        easeSel.title = "缓动曲线";
        EASING_OPTIONS.forEach((o) => {
          const opt = document.createElement("option");
          opt.value = o.value;
          opt.textContent = o.label;
          easeSel.appendChild(opt);
        });
        easeSel.value = easing;
        easeSel.addEventListener("change", () => {
          void commandAsync("apply_properties", {
            ids: [item.id],
            patch: { animation: { ...anim, entry, duration_ms: durationMs, delay_ms: delayMs, easing: easeSel.value } },
          });
        });

        meta.append(nameBtn, effectSel, easeSel);

        const lane = document.createElement("div");
        lane.className = "tl-lane";

        const bar = document.createElement("div");
        bar.className = "tl-bar";
        bar.style.left = msToPercent(delayMs, scaleMs) + "%";
        bar.style.width = Math.max(2, msToPercent(durationMs, scaleMs)) + "%";
        bar.title = `延时 ${delayMs}ms · 时长 ${durationMs}ms（拖动改延时，拖右边缘改时长）`;

        const barText = document.createElement("span");
        barText.textContent = `${delayMs}ms → ${durationMs}ms`;
        const handle = document.createElement("span");
        handle.className = "tl-resize-handle";
        bar.append(barText, handle);

        const startDrag = (mode, startEv) => {
          startEv.preventDefault();
          startEv.stopPropagation();
          const startX = startEv.clientX;
          const laneW = lane.getBoundingClientRect().width || 300;
          let curDelay = delayMs;
          let curDur = durationMs;

          const onMove = (moveEv) => {
            const nextTiming = applyBarDragDelta({
              mode,
              initialDelay: delayMs,
              initialDuration: durationMs,
              deltaPx: moveEv.clientX - startX,
              trackWidthPx: laneW,
              scaleMs,
            });
            curDelay = nextTiming.delay_ms;
            curDur = nextTiming.duration_ms;
            bar.style.left = msToPercent(curDelay, scaleMs) + "%";
            bar.style.width = Math.max(2, msToPercent(curDur, scaleMs)) + "%";
            barText.textContent = `${curDelay}ms → ${curDur}ms`;
          };

          const onUp = () => {
            window.removeEventListener("pointermove", onMove);
            window.removeEventListener("pointerup", onUp);
            if (curDelay !== delayMs || curDur !== durationMs) {
              void commandAsync("apply_properties", {
                ids: [item.id],
                patch: { animation: { ...anim, entry, delay_ms: curDelay, duration_ms: curDur, easing } },
              });
            }
          };

          window.addEventListener("pointermove", onMove);
          window.addEventListener("pointerup", onUp);
        };

        bar.addEventListener("pointerdown", (ev) => {
          startDrag(ev.target === handle ? "resize" : "move", ev);
        });

        lane.appendChild(bar);
        row.append(meta, lane);
        return row;
      });

      tracksHost.replaceChildren(...rows);
    }

    if (btnAddSelected) {
      btnAddSelected.addEventListener("click", () => {
        const st = typeof getState === "function" ? getState() : null;
        const ids = (st && st.selected_ids) || [];
        if (!ids.length) return;
        void commandAsync("apply_properties", {
          ids,
          patch: { animation: { entry: "fade", delay_ms: 0, duration_ms: 300, easing: "ease_out" } },
        });
      });
    }

    if (btnReplay) {
      btnReplay.addEventListener("click", () => {
        stopReplay();
        const st = typeof getState === "function" ? getState() : null;
        const tracks = (st && Array.isArray(st.page_animations)) ? st.page_animations : [];
        const scaleMs = computeTimelineScaleMs(tracks);
        const totalMs = Math.max(300, tracks.reduce((acc, t) => Math.max(acc, Number(t.animation?.delay_ms || 0) + Number(t.animation?.duration_ms || 250)), 400));
        if (typeof onReplayCanvas === "function") onReplayCanvas(tracks);
        if (playheadEl) {
          playheadEl.hidden = false;
          const t0 = performance.now();
          const step = (now) => {
            const elapsed = now - t0;
            playheadEl.style.left = msToPercent(Math.min(elapsed, totalMs), scaleMs) + "%";
            if (elapsed < totalMs) {
              replayRaf = requestAnimationFrame(step);
            } else {
              replayRaf = 0;
              setTimeout(() => { if (playheadEl) playheadEl.hidden = true; }, 350);
            }
          };
          replayRaf = requestAnimationFrame(step);
        }
      });
    }

    return { render, stopReplay };
  }

  const EASING_CSS = {
    linear: "linear", ease_in: "ease-in", ease_out: "ease-out", ease_in_out: "ease-in-out",
    overshoot: "cubic-bezier(0.34, 1.56, 0.64, 1)", bounce: "cubic-bezier(0.34, 1.8, 0.64, 1)",
  };

  function replayItems(tracks) {
    return (tracks || []).map((item) => {
      const anim = item.animation || {};
      return {
        id: item.id, entry: anim.entry || "fade", duration_ms: Number(anim.duration_ms || 250),
        delay_ms: Number(anim.delay_ms || 0), easing: anim.easing || "ease_out",
      };
    });
  }

  /* Replay entry animations where the user is looking: the live WASM frame
   * (LVGL 9.5), otherwise the DOM approximation layer. Returns "wasm", "dom" or "". */
  function replayOnCanvas(tracks, targets) {
    const { canvasApp, screen } = targets || {};
    const items = replayItems(tracks);
    if (canvasApp && typeof canvasApp.replayEntries === "function" && canvasApp.replayEntries(items) > 0) return "wasm";
    if (!screen) return "";
    const escapeId = (typeof CSS !== "undefined" && CSS.escape) ? CSS.escape : (value) => String(value).replace(/["\\]/g, "\\$&");
    items.forEach((item) => {
      const node = screen.querySelector(`.widget[data-id="${escapeId(item.id)}"]`);
      if (!node || typeof node.animate !== "function") return;
      const fromRight = ["slide_left", "move_left", "over_left"].includes(item.entry);
      const frames = item.entry === "fade"
        ? [{ opacity: 0 }, { opacity: 1 }]
        : [{ transform: `translateX(${fromRight ? 24 : -24}px)` }, { transform: "translateX(0px)" }];
      try {
        node.animate(frames, {
          delay: item.delay_ms, duration: item.duration_ms,
          easing: EASING_CSS[item.easing] || "ease-out", fill: "backwards",
        });
      } catch (_err) { /* the approximation layer is best effort */ }
    });
    return "dom";
  }

  return {
    STATE_LABELS,
    ENTRY_OPTIONS,
    EASING_OPTIONS,
    EASING_CSS,
    replayItems,
    replayOnCanvas,
    computeTimelineScaleMs,
    msToPercent,
    applyBarDragDelta,
    mountStatePreviewControls,
    mountAnimationTimeline,
  };
});
