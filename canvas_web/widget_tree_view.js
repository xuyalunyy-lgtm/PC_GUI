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

  // The bridge replaces edited projection rows, so unchanged rows can share
  // their normalized search text across keystrokes without retaining old pages.
  const searchText = new WeakMap();
  function widgetMatchesFilter(widget, query) {
    if (!query) return true;
    let hay = searchText.get(widget);
    if (hay === undefined) {
      hay = [widget.id, widget.type, widgetTypeLabel(widget), widget.text || "", widget.native_mp4 || ""]
        .join(" ").toLowerCase();
      searchText.set(widget, hay);
    }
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
    return { byId, children, roots, flat: roots.length === (widgets || []).length };
  }

  function createTreeSearch() {
    let source = null, forest = null, backup = null;
    return {
      reset() { source = forest = backup = null; },
      project(widgets, filter, filterChanged, expanded, scrollTop) {
        const rebuilt = widgets !== source;
        if (rebuilt) {
          forest = buildWidgetForest(widgets);
          if (forest.flat) forest.rows = forest.roots.map(widget => ({ widget, depth: 0 }));
          source = widgets;
        }
        if (filter) {
          if (!backup) backup = { expanded: { ...expanded }, scrollTop };
          if (filterChanged) scrollTop = 0;
        } else if (backup) {
          ({ expanded, scrollTop } = backup);
          backup = null;
        }
        // A flat page needs neither an ancestor walk nor visibility sets.
        const rows = filter && forest.flat ? forest.rows.filter(row => widgetMatchesFilter(row.widget, filter)) : forest.rows;
        return { rebuilt, forest, expanded, scrollTop, rows };
      },
    };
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

  const rowHeight = 30; // .widget-tree-row
  const virtualLimit = 200;

  function needsTreeReveal(rows, ids, previous) {
    if (!rows) return false;
    return ids.some(id => !previous.has(id) && !rows.some(row => row.widget.id === id));
  }

  function treeScrollTop(rows, scrollTop, height, selectedIds) {
    if (!height) return scrollTop;
    const limit = Math.max(0, rows.length * rowHeight - height);
    const start = Math.max(0, Math.min(scrollTop, limit));
    if (!limit || !selectedIds?.length) return start;
    const virtual = rows.length > virtualLimit;
    let index = virtual ? rows.findIndex(({ widget }) => widget.id === selectedIds[0]) : -1;
    if (index < 0 && (!virtual || selectedIds.length > 1)) {
      const selected = new Set(selectedIds);
      index = rows.findIndex(({ widget }) => selected.has(widget.id));
    }
    if (index < 0) return start;
    const top = index * rowHeight, bottom = top + rowHeight;
    if (top >= start && bottom <= start + height) return start;
    // Preserve two rows of context in long lists. A short list scrolls only
    // the minimum distance, without scrolling any ancestor of the tree.
    const target = virtual ? Math.max(top - 2 * rowHeight, bottom - height) : (top < start ? top : bottom - height);
    return Math.min(limit, Math.max(0, target));
  }

  function updateTreeSelectionOnly(host, selectedIds) {
    if (host.__treeRows && selectedIds?.length) {
      // Reusing the last mounted viewport avoids forcing a layout of the
      // inspector on every click. Scroll and resize invalidate it below.
      const viewport = host.__virtualTree?.viewport;
      const current = viewport?.top ?? host.scrollTop, height = viewport?.height ?? host.clientHeight;
      const target = treeScrollTop(host.__treeRows, current, height, selectedIds);
      if (target !== current) {
        host.scrollTop = target;
        host.__virtualTree?.mount(target, height);
      }
    }
    const selected = new Set(selectedIds || []);
    host.querySelectorAll(".widget-tree-row").forEach((row) => {
      const active = selected.has(row.dataset.widget);
      row.classList.toggle("active", active);
      if (row.getAttribute("aria-selected") !== String(active)) row.setAttribute("aria-selected", String(active));
    });
  }

  function mountWidgetRows(host, rows, renderRow, scrollTop, selectedIds, viewport) {
    if (host.__virtualTree) {
      host.removeEventListener("scroll", host.__virtualTree.onScroll);
      host.__virtualTree.observer?.disconnect();
      if (host.__virtualTree.raf) window.cancelAnimationFrame(host.__virtualTree.raf);
      host.__virtualTree = null;
    }
    host.__treeRows = rows;
    const height = viewport?.height ?? host.clientHeight;
    const previous = viewport?.top ?? host.scrollTop ?? 0;
    const target = treeScrollTop(rows, scrollTop, height, selectedIds);
    // Moving up fits the old scroll range. Do it before replacing the list so
    // the browser need not synchronously lay out a shorter set of results.
    if (target < previous && rows.length * rowHeight > height) host.scrollTop = target;
    if (rows.length <= virtualLimit) {
      host.replaceChildren(...rows.map(renderRow));
      // No scroll write for a non-overflowing result: the browser clamps it
      // to zero at layout, without a forced synchronous layout here.
      if (target > previous) host.scrollTop = target;
      return;
    }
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
      refreshFlatRows(widgets) {
        // Only the complete, unfiltered flat list maps 1:1 to widget slots.
        // Never patch a reordered, nested or filtered tree by position.
        if (widgets.length !== rows.length) return false;
        const changed = [];
        for (let i = 0; i < rows.length; i++) {
          const before = rows[i].widget;
          if (before.parent || widgets[i].parent || before.id !== widgets[i].id) return false;
          if (before !== widgets[i]) changed.push(i);
        }
        if (changed.length > 32) return false;
        for (const index of changed) {
          rows[index] = { ...rows[index], widget: widgets[index] };
          if (index >= state.start && index < state.end) {
            // The leading spacer occupies child 0.
            host.children[1 + index - state.start].replaceWith(renderRow(rows[index]));
          }
        }
        return true;
      },
      mount(scroll = host.scrollTop, viewport = host.clientHeight) {
        if (state.observer) state.viewport = { top: scroll, height: viewport };
        const count = Math.max(1, Math.ceil(viewport / rowHeight) + 20);
        const start = Math.max(0, Math.floor(scroll / rowHeight) - 10);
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
        state.viewport = null;
        if (state.raf) return;
        state.raf = window.requestAnimationFrame(() => {
          state.raf = 0;
          state.mount();
        });
      },
    };
    host.__virtualTree = state;
    if (typeof root.ResizeObserver === "function") {
      state.observer = new root.ResizeObserver(() => {
        if (host.__virtualTree === state) state.mount();
      });
      state.observer.observe(host);
    }
    state.mount(target, height);
    if (target > previous) host.scrollTop = target;
    host.addEventListener("scroll", state.onScroll, { passive: true });
  }

  return {
    widgetMatchesFilter,
    setHighlightedText,
    buildWidgetForest,
    createTreeSearch,
    collectVisibleTreeIds,
    treeStructureKey,
    treeScrollTop,
    needsTreeReveal,
    updateTreeSelectionOnly,
    mountWidgetRows,
  };
});
