/* Drag-and-drop reparenting & sibling reordering for #widget-tree. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.EditorWidgetTreeOps = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const TREE_MIME = "application/x-lvgl-tree-widget";

  function isDescendant(candidateId, ancestorId, byId) {
    let cur = candidateId;
    const seen = new Set();
    while (cur && !seen.has(cur)) {
      if (cur === ancestorId) return true;
      seen.add(cur);
      const node = byId instanceof Map ? byId.get(cur) : byId && byId[cur];
      cur = node && node.parent ? String(node.parent) : "";
    }
    return false;
  }

  function computeTreeDropTarget(dragId, targetWidget, relYRatio, isContainer, byId) {
    if (!dragId || !targetWidget || !targetWidget.id) return null;
    if (dragId === targetWidget.id) return null;
    if (isDescendant(targetWidget.id, dragId, byId)) return null;
    const ratio = Math.max(0, Math.min(1, Number(relYRatio) || 0));
    if (isContainer) {
      if (ratio < 0.25) {
        return { mode: "before", parent: targetWidget.parent || null, before_id: targetWidget.id };
      }
      if (ratio > 0.75) {
        return { mode: "after", parent: targetWidget.parent || null, after_id: targetWidget.id };
      }
      return { mode: "inside", parent: targetWidget.id };
    }
    if (ratio < 0.5) {
      return { mode: "before", parent: targetWidget.parent || null, before_id: targetWidget.id };
    }
    return { mode: "after", parent: targetWidget.parent || null, after_id: targetWidget.id };
  }

  function clearDropClasses(el) {
    if (!el || !el.classList) return;
    el.classList.remove("drop-before", "drop-inside", "drop-after");
  }

  let activeDragId = "";

  function attachTreeRowDragDrop(row, initialWidget, opts) {
    const { containerTypes, getWidgetsById, isEditEnabled, onReparent, getWidget = () => initialWidget } = opts || {};
    if (!row || !initialWidget) return;
    row.draggable = !initialWidget.locked;

    row.addEventListener("dragstart", (ev) => {
      const widget = getWidget();
      if (widget.locked || (typeof isEditEnabled === "function" && !isEditEnabled())) {
        ev.preventDefault();
        return;
      }
      activeDragId = widget.id;
      row.classList.add("is-tree-dragging");
      if (ev.dataTransfer) {
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData(TREE_MIME, widget.id);
        ev.dataTransfer.setData("text/plain", widget.id);
      }
    });

    row.addEventListener("dragend", () => {
      activeDragId = "";
      row.classList.remove("is-tree-dragging");
      clearDropClasses(row);
    });

    row.addEventListener("dragover", (ev) => {
      const widget = getWidget();
      const dragId = activeDragId || (ev.dataTransfer && ev.dataTransfer.getData(TREE_MIME)) || "";
      if (!dragId) return;
      if (typeof isEditEnabled === "function" && !isEditEnabled()) return;
      const rect = row.getBoundingClientRect();
      const ratio = rect.height > 0 ? (ev.clientY - rect.top) / rect.height : 0.5;
      const isCont = containerTypes ? containerTypes.has(widget.type) : false;
      const plan = computeTreeDropTarget(dragId, widget, ratio, isCont, typeof getWidgetsById === "function" ? getWidgetsById() : null);
      clearDropClasses(row);
      // Even an invalid row target owns this event. Never bubble it to
      // the empty-space handler that moves a widget to the page root.
      ev.stopPropagation();
      if (!plan) {
        if (ev.dataTransfer) ev.dataTransfer.dropEffect = "none";
        return;
      }
      ev.preventDefault();
      if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move";
      row.classList.add("drop-" + plan.mode);
    });

    row.addEventListener("dragleave", () => {
      clearDropClasses(row);
    });

    row.addEventListener("drop", (ev) => {
      const widget = getWidget();
      const dragId = activeDragId || (ev.dataTransfer && ev.dataTransfer.getData(TREE_MIME)) || "";
      clearDropClasses(row);
      if (!dragId) return;
      if (typeof isEditEnabled === "function" && !isEditEnabled()) return;
      const rect = row.getBoundingClientRect();
      const ratio = rect.height > 0 ? (ev.clientY - rect.top) / rect.height : 0.5;
      const isCont = containerTypes ? containerTypes.has(widget.type) : false;
      const plan = computeTreeDropTarget(dragId, widget, ratio, isCont, typeof getWidgetsById === "function" ? getWidgetsById() : null);
      activeDragId = "";
      // Even an invalid row target owns this event. Never bubble it to
      // the empty-space handler that moves a widget to the page root.
      ev.stopPropagation();
      if (!plan) {
        if (ev.dataTransfer) ev.dataTransfer.dropEffect = "none";
        return;
      }
      ev.preventDefault();
      if (typeof onReparent === "function") {
        onReparent({
          id: dragId,
          parent: plan.parent,
          before_id: plan.before_id || null,
          after_id: plan.after_id || null,
        });
      }
    });
  }

  function attachTreeRootDrop(treeHost, opts) {
    const { isEditEnabled, onReparent } = opts || {};
    if (!treeHost || treeHost.__rootDropBound) return;
    treeHost.__rootDropBound = true;
    treeHost.addEventListener("dragover", (ev) => {
      const dragId = activeDragId || (ev.dataTransfer && ev.dataTransfer.getData(TREE_MIME)) || "";
      if (!dragId) return;
      if (typeof isEditEnabled === "function" && !isEditEnabled()) return;
      ev.preventDefault();
      treeHost.classList.add("is-root-drop-target");
      if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move";
    });
    treeHost.addEventListener("dragleave", (ev) => {
      if (ev.relatedTarget && treeHost.contains(ev.relatedTarget)) return;
      treeHost.classList.remove("is-root-drop-target");
    });
    treeHost.addEventListener("drop", (ev) => {
      const dragId = activeDragId || (ev.dataTransfer && ev.dataTransfer.getData(TREE_MIME)) || "";
      treeHost.classList.remove("is-root-drop-target");
      activeDragId = "";
      if (!dragId) return;
      if (typeof isEditEnabled === "function" && !isEditEnabled()) return;
      ev.preventDefault();
      if (typeof onReparent === "function") {
        onReparent({ id: dragId, parent: null });
      }
    });
  }

  return {
    TREE_MIME,
    isDescendant,
    computeTreeDropTarget,
    attachTreeRowDragDrop,
    attachTreeRootDrop,
  };
});
