/* Widget tree view helpers: filtering, the parent/child forest, change detection
 * and the virtualised row list. editor.js decides what a row looks like and
 * what clicking it does; drag-and-drop lives in widget_tree_ops.js.
 */
(function (root, factory) {
  const api = factory(root);
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.EditorWidgetTreeView = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function (root) {
  "use strict";

  // Looked up on use: widget_catalog.js loads after this file.
  function widgetTypeLabel(widget) {
    const catalog = root.EditorWidgetCatalog;
    return catalog ? catalog.widgetTypeLabel(widget) : String(widget.type || "");
  }

  function widgetMatchesFilter(widget, query) {
    if (!query) return true;
    const type = String(widget.type || "");
    const hay = [widget.id, type, widgetTypeLabel(widget), widget.text, widget.native_mp4]
      .map((v) => String(v || "").toLowerCase())
      .join(" ");
    return hay.indexOf(query) >= 0;
  }

  function setHighlightedText(host, text, query) {
    host.textContent = "";
    const source = String(text || "");
    const needle = String(query || "").toLowerCase();
    if (!needle) { host.textContent = source; return; }
    let cursor = 0;
    let at = source.toLowerCase().indexOf(needle);
    while (at >= 0) {
      host.appendChild(document.createTextNode(source.slice(cursor, at)));
      const mark = document.createElement("mark");
      mark.textContent = source.slice(at, at + needle.length);
      host.appendChild(mark);
      cursor = at + needle.length;
      at = source.toLowerCase().indexOf(needle, cursor);
    }
    host.appendChild(document.createTextNode(source.slice(cursor)));
  }

  function buildWidgetForest(widgets) {
    const byId = {};
    const children = {};
    (widgets || []).forEach((widget) => {
      byId[widget.id] = widget;
      children[widget.id] = [];
    });
    const roots = [];
    (widgets || []).forEach((widget) => {
      const parent = widget.parent;
      if (parent && byId[parent]) children[parent].push(widget);
      else roots.push(widget);
    });
    return { byId: byId, children: children, roots: roots };
  }

  function collectVisibleTreeIds(forest, filter, expanded) {
    const matched = new Set();
    const keepAncestors = new Set();
    function mark(widget) {
      if (!widget || !widget.id) return false;
      const kids = forest.children[widget.id] || [];
      let childHit = false;
      kids.forEach((child) => { if (mark(child)) childHit = true; });
      const selfHit = widgetMatchesFilter(widget, filter);
      if (selfHit || childHit) {
        matched.add(widget.id);
        if (childHit && filter) expanded[widget.id] = true;
        return true;
      }
      return false;
    }
    forest.roots.forEach(mark);
    function walkUp(id) {
      let cur = forest.byId[id];
      while (cur && cur.parent && forest.byId[cur.parent]) {
        keepAncestors.add(cur.parent);
        expanded[cur.parent] = true;
        cur = forest.byId[cur.parent];
      }
    }
    matched.forEach(walkUp);
    return { matched: matched, keepAncestors: keepAncestors };
  }

  function treeStructureKey(widgets, filter, expanded) {
    const parts = (widgets || []).map((widget) => [
      widget.id || "",
      widget.type || "",
      widget.parent || "",
      widget.text || "",
      widget.native_mp4 || "",
      widget.visible === false ? "0" : "1",
      widget.locked ? "1" : "0",
      widget.data_bound ? "1" : "0",
      widget.layout_type || "",
      expanded[widget.id] === false ? "0" : "1",
    ].join("\x1f"));
    return parts.join("\n") + "\n#" + String(filter || "");
  }

  function updateTreeSelectionOnly(host, selectedIds) {
    const virtual = host.__virtualTree;
    if (virtual && selectedIds && selectedIds.length) {
      const index = virtual.rows.findIndex(({ widget }) => widget.id === selectedIds[0]);
      if (index >= 0) {
        const rowHeight = virtual.rowHeight;
        const top = index * rowHeight;
        const bottom = top + rowHeight;
        if (top < host.scrollTop || bottom > host.scrollTop + host.clientHeight) {
          host.scrollTop = Math.max(0, top - rowHeight * 2);
          virtual.mount();
        }
      }
    }
    const selected = new Set(selectedIds || []);
    host.querySelectorAll(".widget-tree-row").forEach((row) => {
      const active = selected.has(row.dataset.widget);
      row.classList.toggle("active", active);
      row.setAttribute("aria-selected", String(active));
    });
    const active = host.querySelector(".widget-tree-row.active");
    if (active && typeof active.scrollIntoView === "function") {
      active.scrollIntoView({ block: "nearest" });
    }
  }

  function mountWidgetRows(host, rows, renderRow, scrollTop) {
    if (host.__virtualTree) {
      host.removeEventListener("scroll", host.__virtualTree.onScroll);
      if (host.__virtualTree.raf) window.cancelAnimationFrame(host.__virtualTree.raf);
      host.__virtualTree = null;
    }
    if (rows.length <= 200) {
      host.replaceChildren(...rows.map(renderRow));
      host.scrollTop = scrollTop;
      return;
    }
    const rowHeight = 30;
    const top = document.createElement("div");
    const bottom = document.createElement("div");
    top.setAttribute("aria-hidden", "true");
    bottom.setAttribute("aria-hidden", "true");
    const state = {
      rows,
      rowHeight,
      top,
      bottom,
      raf: 0,
      start: -1,
      end: -1,
      mount() {
        const count = Math.max(1, Math.ceil(host.clientHeight / rowHeight) + 20);
        const start = Math.max(0, Math.floor(host.scrollTop / rowHeight) - 10);
        const end = Math.min(rows.length, start + count);
        if (start === state.start && end === state.end) return;
        state.start = start;
        state.end = end;
        top.style.height = (start * rowHeight) + "px";
        bottom.style.height = Math.max(0, (rows.length - end) * rowHeight) + "px";
        const frag = document.createDocumentFragment();
        for (let i = start; i < end; i += 1) frag.appendChild(renderRow(rows[i]));
        host.replaceChildren(top, frag, bottom);
      },
      onScroll() {
        if (state.raf) return;
        state.raf = window.requestAnimationFrame(() => {
          state.raf = 0;
          state.mount();
        });
      },
    };
    host.__virtualTree = state;
    bottom.style.height = (rows.length * rowHeight) + "px";
    host.replaceChildren(top, bottom);
    host.scrollTop = scrollTop;
    state.mount();
    host.addEventListener("scroll", state.onScroll, { passive: true });
  }

  return {
    widgetMatchesFilter,
    setHighlightedText,
    buildWidgetForest,
    collectVisibleTreeIds,
    treeStructureKey,
    updateTreeSelectionOnly,
    mountWidgetRows,
  };
});
