/* Compute positions on the rendered canvas; send one document edit for the whole selection. */
"use strict";
window.selectionLayout = function (mode, state, scene, project) {
  const scope = state.edit_scope?.name;
  const definition = scope ? project?.components?.find(item => item.name === scope) :
    project?.pages?.find(item => item.name === state.current_page) || (project?.page === state.current_page ? project : null);
  if (!definition || !scene || (scope ? scene.edit_scope?.name !== scope : scene.page !== state.current_page) ||
      (scene.document_revision != null && scene.document_revision !== state.revision)) return null;
  const widgets = new Map(definition.widgets.map(w => [w.id, w]));
  const boxes = new Map(scene.nodes.map(w => [w.id, w]));
  const selected = new Set(state.selected_ids);
  const roots = state.selected_ids.filter(id => {
    for (let p = widgets.get(id)?.parent; p; p = widgets.get(p)?.parent) if (selected.has(p)) return false;
    return widgets.has(id) && boxes.has(id);
  });
  if (roots.length !== state.arrange_count || roots.length < (mode.endsWith("space") ? 3 : 2)) return null;
  const horizontal = ["left", "hcenter", "right", "hspace", "width"].includes(mode);
  const axis = horizontal ? "x" : "y", size = horizontal ? "w" : "h", field = horizontal ? "width" : "height";
  const edits = {};
  if (mode === field) {
    const extent = boxes.get(roots[0])[size];
    for (const id of roots) if (boxes.get(id)[size] !== extent) edits[id] = extent;
    return {field, edits};
  }
  function position(id, target) {
    const widget = widgets.get(id), box = boxes.get(id), delta = Math.round(target) - box[axis];
    if (!delta) return;
    const raw = widget[axis] || 0, extent = boxes.get(widget.parent)?.[size] ?? scene.screen[field];
    const offset = String(raw).endsWith("%") ? extent * parseFloat(raw) / 100 : Number(raw);
    edits[id] = Math.round(offset + delta);
  }
  const nodes = roots.map(id => boxes.get(id));
  if (mode.endsWith("space")) {
    nodes.sort((a, b) => a[axis] - b[axis]);
    const last = nodes[nodes.length - 1];
    const gap = (last[axis] + last[size] - nodes[0][axis] - nodes.reduce((sum, n) => sum + n[size], 0)) / (nodes.length - 1);
    let at = nodes[0][axis] + nodes[0][size] + gap;
    for (const node of nodes.slice(1, -1)) {
      position(node.id, at);
      at += node[size] + gap;
    }
  } else {
    const start = Math.min(...nodes.map(n => n[axis])), end = Math.max(...nodes.map(n => n[axis] + n[size]));
    const fraction = mode.endsWith("center") ? .5 : (mode === "right" || mode === "bottom" ? 1 : 0);
    for (const node of nodes) position(node.id, start + fraction * (end - start - node[size]));
  }
  return {field: axis, edits};
};
