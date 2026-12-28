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

  function syncRowSelection(row, selected) {
    const active = selected.has(row.dataset.widget);
    if (active) row.__showActions?.();
    row.classList.toggle("active", active);
    if (row.getAttribute("aria-selected") !== String(active)) row.setAttribute("aria-selected", String(active));
  }

  function updateTreeSelectionOnly(host, selectedIds) {
    const selected = new Set(selectedIds || []);
    if (host.__virtualTree) host.__virtualTree.selected = selected;
    if (host.__treeRows && selectedIds?.length) {
      // Reusing the last mounted viewport avoids forcing a layout of the
      // inspector on every click. Scroll and resize invalidate it below.
      const viewport = host.__virtualTree?.viewport;
      const current = viewport?.top ?? host.scrollTop, height = viewport?.height ?? host.clientHeight;
      const target = treeScrollTop(host.__treeRows, current, height, selectedIds);
      if (target !== current) {
        host.scrollTop = target;
        host.__virtualTree?.mount(target, height, true);
      }
    }
    host.querySelectorAll(".widget-tree-row").forEach(row => syncRowSelection(row, selected));
  }

  function mountWidgetRows(host, rows, renderRow, scrollTop, selectedIds, viewport, flat = false) {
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
    // Rows own their widget's listeners and icons. Keep one extra window of
    // detached rows only within this projection (page, order and filter).
    const parked = new Map();
    function park(index, element) {
      element.remove();
      parked.set(index, element);
    }
    function trimParked(count) {
      while (parked.size > count) parked.delete(parked.keys().next().value);
    }
    function windowFor(scroll, height, jump) {
      // A stationary flat list only needs a buffer for partial rows. Restore
      // the larger overscan as soon as the user actually scrolls the list.
      const visible = Math.max(1, Math.ceil(height / rowHeight));
      const margin = flat && jump ? 1 : Math.min(10, Math.max(4, Math.ceil(visible / 3)));
      const count = visible + 2 * margin;
      const start = Math.max(0, Math.floor(scroll / rowHeight) - margin);
      return { start, end: Math.min(rows.length, start + count), count };
    }
    function takeRow(i) {
      const row = parked.get(i);
      if (!row) return renderRow(rows[i]);
      parked.delete(i);
      row.classList.remove("is-tree-dragging", "drop-before", "drop-after", "drop-inside");
      syncRowSelection(row, state.selected);
      return row;
    }
    function fragment(first, last) {
      const frag = document.createDocumentFragment();
      for (let i = first; i < last; ++i) frag.appendChild(takeRow(i));
      return frag;
    }
    const state = {
      rows,
      selected: new Set(selectedIds || []),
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
          parked.delete(index);
          rows[index] = { ...rows[index], widget: widgets[index] };
          if (index >= state.start && index < state.end) {
            // The leading spacer occupies child 0.
            host.children[1 + index - state.start].replaceWith(renderRow(rows[index]));
          }
        }
        return true;
      },
      prepareSelection(ids) {
        // Build detached rows during the backend round trip. An unconfirmed
        // click must not scroll, focus a row, or change the active selection.
        // A scroll event can precede the next click by less than one frame.
        // Only detached preparation may use the last measurement as a hint.
        if (host.__virtualTree !== state || !state.lastViewport?.height || ids?.length !== 1) return;
        const { top, height } = state.lastViewport;
        const target = treeScrollTop(rows, top, height, ids);
        if (target === top) return;
        const { start, end, count } = windowFor(target, height, true);
        const disjoint = start >= state.end || end <= state.start;
        for (let i = start; i < end; ++i) {
          if (i >= state.start && i < state.end) continue;
          if (flat && disjoint && host.children[1 + i - start]?.__canReuse?.(rows[i].widget)) continue;
          const row = parked.get(i);
          if (row) parked.delete(i);
          parked.set(i, row || renderRow(rows[i]));
        }
        trimParked(count);
      },
      mount(scroll = host.scrollTop, viewport = host.clientHeight, jump = false) {
        if (host.__virtualTree !== state) return;
        const unchanged = state.lastViewport?.top === scroll && state.lastViewport.height === viewport;
        if (state.observer) state.lastViewport = state.viewport = { top: scroll, height: viewport };
        // Ignore ResizeObserver's initial notification and the scroll event
        // generated by our own reveal. Neither needs a second layout.
        if (unchanged) return;
        const { start, end, count } = windowFor(scroll, viewport, jump);
        const { start: oldStart, end: oldEnd } = state;
        if (start === state.start && end === state.end) return;
        state.start = start;
        state.end = end;
        top.style.height = (start * rowHeight) + "px";
        bottom.style.height = Math.max(0, (rows.length - end) * rowHeight) + "px";
        if (oldStart < 0 || start >= oldEnd || end <= oldStart) {
          if (flat && jump && oldStart >= 0 && oldEnd - oldStart === end - start) {
            // Only the confirmed projection can change a live row. Recheck
            // eligibility in case it gained focus or was edited in flight.
            for (let i = start; i < end; ++i) {
              const row = host.children[1 + i - start];
              if (row.__canReuse?.(rows[i].widget)) {
                parked.delete(i);
                row.__bindWidget(rows[i].widget);
              } else row.replaceWith(takeRow(i));
            }
            trimParked(count);
            return;
          }
          // A distant jump has no shared rows or focus to preserve. Swap
          // the whole window in one DOM write instead of removing each row.
          for (let i = oldStart; i < oldEnd; ++i) {
            parked.set(i, host.children[1 + i - oldStart]);
          }
          host.replaceChildren(top, fragment(start, end), bottom);
          trimParked(count);
          return;
        }
        // Don't detach overlapping rows, including the focused row or button.
        for (let i = oldStart; i < Math.min(start, oldEnd); i++) park(i, top.nextSibling);
        for (let i = oldEnd - 1; i >= Math.max(end, oldStart); i--) park(i, bottom.previousSibling);
        if (start < oldStart) host.insertBefore(fragment(start, Math.min(end, oldStart)), top.nextSibling);
        if (end > oldEnd) host.insertBefore(fragment(Math.max(start, oldEnd), end), bottom);
        trimParked(count);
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
    state.mount(target, height, true);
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
