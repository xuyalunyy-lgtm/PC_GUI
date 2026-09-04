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
      stage.addEventListener("contextmenu", (ev) => this.onContextMenu(ev));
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

    onContextMenu(ev) {
      ev.preventDefault();
      const runMode = !!(global.CanvasBridgeClient.options && global.CanvasBridgeClient.options.run_mode);
      if (runMode || !this.scene) return;
      const pt = this.localPoint(ev);
      const node = this.hitTest(pt.x, pt.y);
      if (!node || !global.EditorChrome) return;
      global.CanvasBridgeClient.intent({ type: "select", ids: [node.id] });
      global.EditorChrome.showContextMenu(ev.clientX, ev.clientY, [
        { label: "重命名", run: () => global.EditorChrome.renameWidget(node.id) },
        { label: "删除", run: () => {
          global.CanvasBridgeClient.push({ type: "command", name: "select", payload: { ids: [node.id] } });
          global.CanvasBridgeClient.push({ type: "command", name: "delete", payload: {} });
        } },
      ]);
    },

    onDown(ev) {
      if (!this.scene) return;
      const runMode = !!(global.CanvasBridgeClient.options && global.CanvasBridgeClient.options.run_mode);
      const placeTool = global.CanvasBridgeClient.options && global.CanvasBridgeClient.options.place_tool;
      const handle = ev.target.closest && ev.target.closest(".sel-handle");
      const pt = this.localPoint(ev);
      if (runMode && global.CanvasApp && typeof global.CanvasApp.forwardRunPointer === "function"
          && global.CanvasApp.useWasmInput && global.CanvasApp.useWasmInput()) {
        global.CanvasApp.forwardRunPointer(ev, "down", pt);
        this.drag = { mode: "wasm_pointer" };
        try { this.roots.stage.setPointerCapture(ev.pointerId); } catch (_err) { /* ignore */ }
        ev.preventDefault();
        return;
      }
      if (!runMode && placeTool && placeTool.type) {
        global.CanvasBridgeClient.intent({ type: "place", x: pt.x, y: pt.y });
        ev.preventDefault();
        return;
      }
      if (handle && !runMode) {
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
      if (runMode) {
        /* DOM 降级：无 WASM indev 时仍用命中测试模拟。 */
        if (!node) return;
        const t = node.type;
        if (t === "switch" || t === "checkbox" || t === "led") {
          global.CanvasBridgeClient.intent({ type: "toggle", id: node.id });
        } else if (t === "slider" || t === "arc") {
          this.drag = { mode: "value", id: node.id, startX: pt.x, node };
          this.applyValue(node, pt);
        } else if (t === "textarea") {
          global.CanvasBridgeClient.intent({ type: "focus", id: node.id });
        } else if (t === "keyboard") {
          const key = ev.target.closest && ev.target.closest("[data-key]");
          if (key) global.CanvasBridgeClient.intent({ type: "key", id: node.id, key: key.dataset.key });
        } else {
          global.CanvasBridgeClient.intent({ type: "click", id: node.id });
        }
        ev.preventDefault();
        return;
      }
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

    applyValue(node, pt) {
      const min = Number(node.min_value) || 0;
      const max = Number(node.max_value) || 100;
      let ratio = 0;
      if (node.type === "arc") {
        const cx = node.x + node.w / 2;
        const cy = node.y + node.h / 2;
        const angle = Math.atan2(cy - pt.y, pt.x - cx);
        const start = (225 * Math.PI) / 180;
        const sweep = (270 * Math.PI) / 180;
        let delta = (start - angle) % (Math.PI * 2);
        if (delta < 0) delta += Math.PI * 2;
        ratio = Math.max(0, Math.min(1, delta / sweep));
      } else {
        ratio = Math.max(0, Math.min(1, (pt.x - node.x) / Math.max(node.w, 1)));
      }
      const value = Math.round(min + ratio * (max - min));
      node.value = value;
      global.CanvasRenderer.paintScene(this.scene, this.roots);
      return value;
    },

    onMove(ev) {
      if (!this.drag || !this.scene) return;
      const pt = this.localPoint(ev);
      if (this.drag.mode === "wasm_pointer") {
        if (global.CanvasApp && typeof global.CanvasApp.forwardRunPointer === "function") {
          global.CanvasApp.forwardRunPointer(ev, "move", pt);
        }
        return;
      }
      const node = (this.scene.nodes || []).find((n) => n.id === this.drag.id);
      if (!node) return;
      if (this.drag.mode === "value") {
        this.applyValue(node, pt);
        return;
      }
      const dx = pt.x - this.drag.startX;
      const dy = pt.y - this.drag.startY;
      if (this.drag.mode === "move") {
        node.x = Math.round(this.drag.orig.x + dx);
        node.y = Math.round(this.drag.orig.y + dy);
      } else {
        node.w = Math.max(8, Math.round(this.drag.orig.w + dx));
        node.h = Math.max(8, Math.round(this.drag.orig.h + dy));
      }
      global.CanvasRenderer.paintScene(this.scene, this.roots);
    },

    onUp(ev) {
      if (!this.drag || !this.scene) return;
      const mode = this.drag.mode;
      if (mode === "wasm_pointer") {
        const pt = this.localPoint(ev);
        if (global.CanvasApp && typeof global.CanvasApp.forwardRunPointer === "function") {
          global.CanvasApp.forwardRunPointer(ev, "up", pt);
        }
        this.drag = null;
        return;
      }
      const node = (this.scene.nodes || []).find((n) => n.id === this.drag.id);
      this.drag = null;
      if (!node) return;
      if (mode === "value") {
        global.CanvasBridgeClient.intent({ type: "value", id: node.id, value: node.value });
        return;
      }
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
