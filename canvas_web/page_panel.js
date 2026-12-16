(function (root) {
  "use strict";

  const STORAGE_KEY = "uiproductivity.pagePanel.v1";
  const instances = new WeakMap();
  const preferredHeight = (value) => Math.max(180, Math.min(1200, Math.round(value)));

  function initialize(doc, options = {}) {
    if (instances.has(doc)) return instances.get(doc);
    const panel = doc.getElementById("page-panel");
    const content = doc.getElementById("page-panel-content");
    const toggle = doc.getElementById("page-panel-toggle");
    const resizer = doc.getElementById("page-panel-resizer");
    const container = doc.getElementById("left");
    if (!panel || !content || !toggle || !resizer || !container) return null;
    const win = doc.defaultView || root;
    let storage = options.storage;
    if (storage === undefined) {
      try { storage = win.localStorage; } catch (_) { storage = null; }
    }
    let state = { collapsed: false, height: 260 };
    try {
      const saved = storage && JSON.parse(storage.getItem(STORAGE_KEY));
      if (saved && typeof saved.collapsed === "boolean") state.collapsed = saved.collapsed;
      if (saved && Number.isFinite(saved.height) && saved.height > 0) state.height = preferredHeight(saved.height);
    } catch (_) { /* Layout preferences must never prevent opening the editor. */ }

    const removers = [];
    let drag = null;
    let currentHeight = state.height;
    let currentBounds = { min: 128, max: 600 };
    let committedState = { ...state };
    const styleOf = (element) => win.getComputedStyle ? win.getComputedStyle(element) : {};
    const px = (value) => Number.parseFloat(value) || 0;
    const clamp = (value, bounds) => Math.min(bounds.max, Math.max(bounds.min, value));
    const on = (element, type, handler) => {
      element.addEventListener(type, handler);
      removers.push(() => element.removeEventListener(type, handler));
    };
    const persist = () => {
      try { if (storage) storage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (_) { /* Optional storage. */ }
      const changed = committedState.collapsed !== state.collapsed || committedState.height !== state.height;
      committedState = { ...state };
      if (changed && typeof options.onChange === "function") options.onChange({ ...state });
    };

    function bounds() {
      // Hidden drawers have no size. Retain the preferred height until opened.
      if (!container.clientHeight) return currentBounds;
      const style = styleOf(container);
      const handle = styleOf(resizer);
      const gap = px(style.rowGap || style.gap);
      // The tab strip above the page list takes a row of the column and a gap.
      const tabs = typeof container.querySelector === "function" ? container.querySelector(":scope > .side-tabs") : null;
      const tabRow = tabs && tabs.offsetHeight ? tabs.offsetHeight + gap : 0;
      const usable = container.clientHeight - px(style.paddingTop) - px(style.paddingBottom) - tabRow
        - 2 * gap - (resizer.offsetHeight || 8)
        - px(handle.marginTop) - px(handle.marginBottom);
      const treeReserve = Math.min(160, Math.max(64, usable * 0.45));
      const max = Math.min(1200, Math.max(64, Math.floor(usable - treeReserve)));
      return { min: Math.min(180, max), max };
    }

    function render() {
      panel.classList.toggle("is-collapsed", state.collapsed);
      content.hidden = state.collapsed;
      resizer.hidden = state.collapsed;
      toggle.setAttribute("aria-expanded", String(!state.collapsed));
      toggle.textContent = state.collapsed ? "展开" : "折叠";
      toggle.title = state.collapsed ? "展开页面列表" : "折叠页面列表，保留当前页切换";
      if (state.collapsed) return;
      currentBounds = bounds();
      currentHeight = Math.round(clamp(state.height, currentBounds));
      panel.style.setProperty("--page-panel-height", currentHeight + "px");
      resizer.setAttribute("aria-valuemin", String(currentBounds.min));
      resizer.setAttribute("aria-valuemax", String(currentBounds.max));
      resizer.setAttribute("aria-valuenow", String(currentHeight));
      resizer.setAttribute("aria-valuetext", "页面区高度 " + currentHeight + " 像素");
    }

    function finishDrag(cancelled) {
      if (!drag) return;
      const previous = drag;
      drag = null;
      resizer.classList.remove("is-resizing");
      if (cancelled) state.height = previous.preferredHeight;
      if (typeof resizer.hasPointerCapture === "function" && resizer.hasPointerCapture(previous.pointerId)) {
        resizer.releasePointerCapture(previous.pointerId);
      }
      render();
      if (!cancelled) persist();
    }

    on(toggle, "click", () => {
      finishDrag(true);
      state.collapsed = !state.collapsed;
      render();
      persist();
    });
    on(resizer, "keydown", (event) => {
      if (state.collapsed) return;
      const step = event.shiftKey ? 48 : 16;
      const values = {
        ArrowUp: currentHeight - step,
        ArrowDown: currentHeight + step,
        Home: currentBounds.min,
        End: currentBounds.max,
      };
      if (!(event.key in values)) return;
      event.preventDefault();
      state.height = preferredHeight(clamp(values[event.key], currentBounds));
      render();
      persist();
    });
    on(resizer, "pointerdown", (event) => {
      if (state.collapsed || event.button !== 0 || event.isPrimary === false) return;
      event.preventDefault();
      resizer.focus();
      drag = { pointerId: event.pointerId, y: event.clientY, height: currentHeight, preferredHeight: state.height };
      if (event.isTrusted !== false && typeof resizer.setPointerCapture === "function") resizer.setPointerCapture(event.pointerId);
      resizer.classList.add("is-resizing");
    });
    on(resizer, "pointermove", (event) => {
      if (!drag || drag.pointerId !== event.pointerId) return;
      state.height = preferredHeight(clamp(drag.height + event.clientY - drag.y, bounds()));
      render();
    });
    on(resizer, "pointerup", (event) => {
      if (drag && drag.pointerId === event.pointerId) finishDrag(false);
    });
    on(resizer, "pointercancel", (event) => {
      if (drag && drag.pointerId === event.pointerId) finishDrag(true);
    });
    on(resizer, "lostpointercapture", () => finishDrag(false));
    on(win, "resize", render);
    const Observer = options.ResizeObserver || win.ResizeObserver;
    const observer = Observer ? new Observer(render) : null;
    if (observer) observer.observe(container);
    const api = {
      refresh: render,
      getState: () => ({ collapsed: state.collapsed, height: state.height, renderedHeight: currentHeight }),
      applyState(next) {
        // A delayed backend echo must not interrupt the current pointer gesture.
        // Its final preference is sent by onChange when the pointer is released.
        if (drag || !next || typeof next !== "object") return;
        const height = Number.isFinite(next.height) && next.height > 0 ? preferredHeight(next.height) : state.height;
        const collapsed = typeof next.collapsed === "boolean" ? next.collapsed : state.collapsed;
        if (height === state.height && collapsed === state.collapsed) return;
        state.height = height;
        state.collapsed = collapsed;
        committedState = { ...state };
        // Backend preferences are authoritative across changing localhost ports.
        try { if (storage) storage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (_) { /* Optional storage. */ }
        render();
      },
      destroy() {
        finishDrag(true);
        removers.forEach((remove) => remove());
        if (observer) observer.disconnect();
        instances.delete(doc);
      },
    };
    instances.set(doc, api);
    render();
    return api;
  }

  const api = { initialize, STORAGE_KEY };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.PagePanel = api;
})(typeof window !== "undefined" ? window : globalThis);
