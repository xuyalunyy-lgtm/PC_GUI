/* Left-sidebar draggable widget palette with drop-to-canvas coordinate placement. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.EditorWidgetPalette = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const PALETTE_GROUPS = [
    { id: "basic", label: "基础", types: ["label", "button", "image", "line", "spangroup", "video"] },
    { id: "input", label: "输入控制", types: ["slider", "switch", "checkbox", "dropdown", "roller", "spinbox", "textarea", "keyboard"] },
    { id: "data", label: "数据展示", types: ["bar", "arc", "chart", "scale", "meter", "led", "spinner"] },
    { id: "layout", label: "容器与导航", types: ["container", "list", "table", "tabview", "tileview", "component"] },
  ];

  const MIME_TYPE = "application/x-lvgl-widget-type";

  function clamp(value, low, high) {
    return Math.max(low, Math.min(high, value));
  }

  function clientToStagePoint(clientX, clientY, rect, screenW, screenH, gridStep) {
    const sw = Math.max(1, Number(screenW) || 320);
    const sh = Math.max(1, Number(screenH) || 240);
    if (!rect || !rect.width || !rect.height) {
      return { x: 0, y: 0 };
    }
    let x = Math.round(((clientX - rect.left) * sw) / rect.width);
    let y = Math.round(((clientY - rect.top) * sh) / rect.height);
    const step = Number(gridStep) || 0;
    if (step > 1) {
      x = Math.round(x / step) * step;
      y = Math.round(y / step) * step;
    }
    return {
      x: clamp(x, 0, Math.max(0, sw - 1)),
      y: clamp(y, 0, Math.max(0, sh - 1)),
    };
  }

  function filterPaletteTypes(query, catalog) {
    const q = String(query || "").trim().toLowerCase();
    const labels = (catalog && catalog.WIDGET_TYPE_LABELS) || {};
    const uses = (catalog && catalog.WIDGET_USES) || {};
    return PALETTE_GROUPS.map((group) => {
      const types = group.types.filter((type) => {
        if (!q) return true;
        const hay = `${type} ${labels[type] || ""} ${uses[type] || ""}`.toLowerCase();
        return hay.includes(q);
      });
      return { id: group.id, label: group.label, types };
    }).filter((group) => group.types.length > 0);
  }

  function mountWidgetPalette(opts) {
    const {
      container,
      searchInput,
      toggleButton,
      contentEl,
      stageEl,
      screenEl,
      getScreenSize,
      getGridStep,
      isEditEnabled,
      isTypeUnavailable,
      onClickAdd,
      onDropAdd,
      catalog,
    } = opts || {};

    if (!container) return { refresh() {} };
    const labels = (catalog && catalog.WIDGET_TYPE_LABELS) || {};
    const icons = (catalog && catalog.WIDGET_ICONS) || {};
    const uses = (catalog && catalog.WIDGET_USES) || {};
    const widgetCategory = (catalog && catalog.widgetCategory) || (() => "basic");
    const workbenchIcon = (catalog && catalog.workbenchIcon) || null;

    let draggingType = "";
    let dropGhost = null;

    function ensureDropGhost() {
      if (!stageEl) return null;
      if (!dropGhost) {
        dropGhost = document.createElement("div");
        dropGhost.id = "palette-drop-ghost";
        dropGhost.hidden = true;
        stageEl.appendChild(dropGhost);
      }
      return dropGhost;
    }

    function hideDropGhost() {
      if (dropGhost) dropGhost.hidden = true;
      if (stageEl) stageEl.classList.remove("is-palette-drop-target");
    }

    function render(query) {
      const groups = filterPaletteTypes(query, catalog);
      const frag = document.createDocumentFragment();
      if (!groups.length) {
        const empty = document.createElement("p");
        empty.className = "palette-empty";
        empty.textContent = "未找到匹配控件";
        frag.appendChild(empty);
      } else {
        groups.forEach((group) => {
          const section = document.createElement("div");
          section.className = "palette-group";
          const title = document.createElement("div");
          title.className = "palette-group-title";
          title.textContent = group.label;
          section.appendChild(title);
          const grid = document.createElement("div");
          grid.className = "palette-grid";
          group.types.forEach((type) => {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "palette-item";
            btn.dataset.widgetType = type;
            btn.dataset.category = widgetCategory(type);
            btn.draggable = true;
            const reason = typeof isTypeUnavailable === "function" ? isTypeUnavailable(type) : "";
            btn.disabled = !!reason;
            btn.title = reason || `${labels[type] || type}：${uses[type] || ""}（点击添加，或拖到画布指定位置）`;
            if (workbenchIcon) {
              btn.appendChild(workbenchIcon(icons[type] || "widget"));
            }
            const span = document.createElement("span");
            span.textContent = labels[type] || type;
            btn.appendChild(span);
            btn.addEventListener("click", (ev) => {
              if (btn.disabled) return;
              if (typeof onClickAdd === "function") onClickAdd(type, !!ev.shiftKey);
            });
            btn.addEventListener("dragstart", (ev) => {
              if (btn.disabled || (typeof isEditEnabled === "function" && !isEditEnabled())) {
                ev.preventDefault();
                return;
              }
              draggingType = type;
              btn.classList.add("is-dragging");
              if (ev.dataTransfer) {
                ev.dataTransfer.effectAllowed = "copy";
                ev.dataTransfer.setData(MIME_TYPE, type);
                ev.dataTransfer.setData("text/plain", type);
              }
            });
            btn.addEventListener("dragend", () => {
              draggingType = "";
              btn.classList.remove("is-dragging");
              hideDropGhost();
            });
            grid.appendChild(btn);
          });
          section.appendChild(grid);
          frag.appendChild(section);
        });
      }
      container.replaceChildren(frag);
    }

    if (searchInput) {
      searchInput.addEventListener("input", () => render(searchInput.value));
    }

    if (toggleButton && contentEl) {
      const PREF_KEY = "agent_gui_palette_collapsed";
      let collapsed = false;
      try {
        collapsed = window.localStorage.getItem(PREF_KEY) === "1";
      } catch (_err) { /* ignore */ }
      const applyCollapsed = () => {
        contentEl.hidden = collapsed;
        toggleButton.setAttribute("aria-expanded", String(!collapsed));
        toggleButton.textContent = collapsed ? "展开" : "折叠";
      };
      applyCollapsed();
      toggleButton.addEventListener("click", () => {
        collapsed = !collapsed;
        applyCollapsed();
        try { window.localStorage.setItem(PREF_KEY, collapsed ? "1" : "0"); } catch (_err) { /* ignore */ }
      });
    }

    const dropTarget = screenEl || stageEl;
    if (dropTarget) {
      const resolveDraggedType = (ev) => {
        if (draggingType) return draggingType;
        const dt = ev.dataTransfer;
        if (!dt) return "";
        return dt.getData(MIME_TYPE) || "";
      };

      dropTarget.addEventListener("dragover", (ev) => {
        const type = resolveDraggedType(ev);
        if (!type) return;
        if (typeof isEditEnabled === "function" && !isEditEnabled()) return;
        ev.preventDefault();
        if (ev.dataTransfer) ev.dataTransfer.dropEffect = "copy";
        const size = typeof getScreenSize === "function" ? getScreenSize() : { width: 320, height: 240 };
        const rect = (screenEl || stageEl).getBoundingClientRect();
        const pt = clientToStagePoint(ev.clientX, ev.clientY, rect, size.width, size.height, typeof getGridStep === "function" ? getGridStep() : 0);
        const ghost = ensureDropGhost();
        if (ghost) {
          ghost.hidden = false;
          ghost.style.left = `${pt.x}px`;
          ghost.style.top = `${pt.y}px`;
          ghost.textContent = `${labels[type] || type} (${pt.x}, ${pt.y})`;
        }
        if (stageEl) stageEl.classList.add("is-palette-drop-target");
      });

      dropTarget.addEventListener("dragleave", (ev) => {
        if (ev.relatedTarget && dropTarget.contains(ev.relatedTarget)) return;
        hideDropGhost();
      });

      dropTarget.addEventListener("drop", (ev) => {
        const type = resolveDraggedType(ev);
        hideDropGhost();
        draggingType = "";
        if (!type) return;
        if (typeof isEditEnabled === "function" && !isEditEnabled()) return;
        ev.preventDefault();
        const size = typeof getScreenSize === "function" ? getScreenSize() : { width: 320, height: 240 };
        const rect = (screenEl || stageEl).getBoundingClientRect();
        const pt = clientToStagePoint(ev.clientX, ev.clientY, rect, size.width, size.height, typeof getGridStep === "function" ? getGridStep() : 0);
        if (typeof onDropAdd === "function") {
          onDropAdd(type, pt.x, pt.y);
        }
      });
    }

    render(searchInput ? searchInput.value : "");
    return {
      refresh() {
        render(searchInput ? searchInput.value : "");
      },
    };
  }

  return {
    PALETTE_GROUPS,
    MIME_TYPE,
    clientToStagePoint,
    filterPaletteTypes,
    mountWidgetPalette,
  };
});
