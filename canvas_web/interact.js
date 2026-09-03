/* Selection, drag, resize — visual updates locally; commit via intent */
(function (global) {
  "use strict";

  const Interact = {
    scene: null,
    roots: null,
    drag: null,

    bind(roots) {
      this.roots = roots;
      const stage = roots.stage;
      stage.addEventListener("pointerdown", (ev) => this.onDown(ev));
      window.addEventListener("pointermove", (ev) => this.onMove(ev));
      window.addEventListener("pointerup", (ev) => this.onUp(ev));
    },

    setScene(scene) {
      this.scene = scene;
    },

    localPoint(ev) {
      const stage = this.roots.stage;
      const scale = Number(stage.dataset.scale || 1);
      const rect = stage.getBoundingClientRect();
      return {
        x: (ev.clientX - rect.left) / scale,
        y: (ev.clientY - rect.top) / scale,
      };
    },

    hitTest(x, y) {
      if (!this.scene) return null;
      const nodes = (this.scene.nodes || []).slice().reverse();
      for (const node of nodes) {
        if (x >= node.x && y >= node.y && x <= node.x + node.w && y <= node.y + node.h) {
          return node;
        }
      }
      return null;
    },

    onDown(ev) {
      if (!this.scene) return;
      const handle = ev.target.closest && ev.target.closest(".sel-handle");
      const pt = this.localPoint(ev);
      if (handle) {
        const id = handle.dataset.id;
        const node = (this.scene.nodes || []).find((n) => n.id === id);
        if (!node) return;
        this.drag = {
          mode: "resize",
          id,
          startX: pt.x,
          startY: pt.y,
          orig: { x: node.x, y: node.y, w: node.w, h: node.h },
        };
        ev.preventDefault();
        return;
      }
      const node = this.hitTest(pt.x, pt.y);
      const multi = ev.shiftKey;
      const ids = multi
        ? toggleId(this.scene.selected_ids || [], node && node.id)
        : (node ? [node.id] : []);
      global.CanvasBridgeClient.intent({ type: "select", ids, additive: multi });
      this.scene.selected_ids = ids;
      global.CanvasRenderer.paintScene(this.scene, this.roots);
      if (!node || multi) return;
      this.drag = {
        mode: "move",
        id: node.id,
        startX: pt.x,
        startY: pt.y,
        orig: { x: node.x, y: node.y, w: node.w, h: node.h },
      };
      ev.preventDefault();
    },

    onMove(ev) {
      if (!this.drag || !this.scene) return;
      const pt = this.localPoint(ev);
      const dx = pt.x - this.drag.startX;
      const dy = pt.y - this.drag.startY;
      const node = (this.scene.nodes || []).find((n) => n.id === this.drag.id);
      if (!node) return;
      if (this.drag.mode === "move") {
        node.x = Math.round(this.drag.orig.x + dx);
        node.y = Math.round(this.drag.orig.y + dy);
      } else {
        node.w = Math.max(8, Math.round(this.drag.orig.w + dx));
        node.h = Math.max(8, Math.round(this.drag.orig.h + dy));
      }
      global.CanvasRenderer.paintScene(this.scene, this.roots);
    },

    onUp(_ev) {
      if (!this.drag || !this.scene) return;
      const node = (this.scene.nodes || []).find((n) => n.id === this.drag.id);
      const mode = this.drag.mode;
      this.drag = null;
      if (!node) return;
      if (mode === "move") {
        global.CanvasBridgeClient.intent({
          type: "move",
          id: node.id,
          x: node.x,
          y: node.y,
        });
      } else {
        global.CanvasBridgeClient.intent({
          type: "resize",
          id: node.id,
          width: node.w,
          height: node.h,
        });
      }
    },
  };

  function toggleId(list, id) {
    if (!id) return list.slice();
    const set = new Set(list);
    if (set.has(id)) set.delete(id);
    else set.add(id);
    return Array.from(set);
  }

  global.CanvasInteract = Interact;
})(window);
