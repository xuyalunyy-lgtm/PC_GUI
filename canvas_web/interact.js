/* Selection, drag, resize — visual updates locally; commit via intent */
(function (global) {
  "use strict";

  const SNAP_THRESHOLD = 6;
  const MOVE_THRESHOLD = 4;

  const Interact = {
    scene: null,
    roots: null,
    drag: null,
    nodeById: new Map(),
    zOrderById: new Map(),
    sceneNodesRef: null,
    spatialBuckets: new Map(),
    indexedRects: [],
    spatialBucketSize: 64,
    // Pointer dragging is armed only after moving past MOVE_THRESHOLD px so
    // plain clicks never cause accidental position shifts.
    allowNodeMove: true,
    moveRaf: 0,
    pendingPoint: null,
    cycleKey: "",
    cycleIndex: 0,
    hoveredId: null,
    hoverRaf: 0,
    pendingHoverPoint: null,

    bind(roots) {
      this.roots = roots;
      const stage = roots.stage;
      stage.addEventListener("pointerdown", (ev) => this.onDown(ev));
      stage.addEventListener("pointerleave", () => this.clearHover());
      stage.addEventListener("dblclick", (ev) => this.onDblClick(ev));
      stage.addEventListener("contextmenu", (ev) => this.onContextMenu(ev));
      window.addEventListener("pointermove", (ev) => this.onMove(ev));
      window.addEventListener("pointerup", (ev) => this.onUp(ev));
      window.addEventListener("pointercancel", (ev) => {
        if (this.drag && this.drag.pointerId != null && ev.pointerId != null && ev.pointerId !== this.drag.pointerId) return;
        this.cancelDrag();
      });
      stage.addEventListener("lostpointercapture", (ev) => {
        if (this.drag && this.drag.capturedPointerId != null && ev.pointerId === this.drag.capturedPointerId) this.cancelDrag();
      });
      window.addEventListener("blur", () => {
        if (this.drag) this.cancelDrag();
      });
      window.addEventListener("keydown", (ev) => {
        if (ev.key === "Escape" && this.drag) {
          ev.preventDefault();
          ev.stopPropagation();
          this.cancelDrag();
        }
      }, true);
      const scrollHost = stage.parentElement;
      if (scrollHost && typeof scrollHost.addEventListener === "function") {
        scrollHost.addEventListener("scroll", () => this.refreshStageMetrics(), { passive: true });
      }
      window.addEventListener("resize", () => this.refreshStageMetrics(), { passive: true });
    },

    _capturePointer(ev) {
      if (!this.roots || !this.roots.stage || !this.drag || ev == null || ev.pointerId == null) return;
      if (ev.isTrusted === false) return;
      try {
        if (typeof this.roots.stage.setPointerCapture === "function") {
          this.roots.stage.setPointerCapture(ev.pointerId);
          this.drag.capturedPointerId = ev.pointerId;
        }
      } catch (_err) { /* window still receives release */ }
    },

    _releasePointer(drag) {
      if (!drag || drag.capturedPointerId == null || !this.roots || !this.roots.stage) return;
      const pid = drag.capturedPointerId;
      drag.capturedPointerId = null;
      try {
        if (typeof this.roots.stage.releasePointerCapture === "function") {
          this.roots.stage.releasePointerCapture(pid);
        }
      } catch (_err) { /* already released */ }
    },

    refreshStageMetrics() {
      if (!this.drag || !this.roots || !this.roots.stage) return;
      const metrics = this._stageMetrics();
      this.drag.stageRect = metrics.rect;
      this.drag.stageScale = metrics.scale;
    },

    runIntentContext() {
      const bridge = global.CanvasBridgeClient;
      const options = bridge.options;
      return {
        run_epoch: options.run_epoch ?? 0, page: options.page,
        document_revision: bridge.revision, resource_scope: options.asset_context_token,
      };
    },

    sendRunIntent(intent, context = this.runIntentContext()) {
      global.CanvasBridgeClient.intent({ ...intent, ...context });
    },

    setScene(scene) {
      const nodes = scene && scene.nodes || [];
      const structureChanged = this.scene !== scene || this.sceneNodesRef !== nodes;
      const previousPage = this.scene?.page;
      this.scene = scene;
      if (structureChanged) {
        // Undo and redo can send a new scene for just a text change. Always
        // take its nodes (including new text/lock state), but retain hit-test
        // structures when their ordered IDs and indexed geometry still match.
        const byId = new Map();
        let reusable = nodes.length === this.indexedRects.length;
        let stringIds = true;
        for (let i = 0; i < nodes.length; ++i) {
          const node = nodes[i];
          const id = String(node.id);
          byId.set(id, node);
          if (id !== node.id) stringIds = false;
          if (!reusable) continue;
          const old = this.indexedRects[i];
          reusable = old.id === node.id && old.x === node.x && old.y === node.y
            && old.w === node.w && old.h === node.h && old.hidden === node.hidden;
        }
        this.nodeById = byId;
        if (scene && stringIds) scene.__nodeById = byId;
        this.sceneNodesRef = nodes;
        if (!reusable) {
          this.zOrderById = new Map();
          for (let i = 0; i < nodes.length; ++i) this.zOrderById.set(String(nodes[i].id), i);
          this.rebuildSpatialIndex();
        }
        if (this.drag?.mode === "move" || this.drag?.mode === "resize" || this.drag?.mode === "layout_move") {
          this.refreshGeometryDrag(previousPage);
        }
      }
      if (this.hoveredId && !this.getNode(this.hoveredId)) this.clearHover();
      if (global.CanvasRenderer && global.CanvasRenderer.updateEditScope) {
        global.CanvasRenderer.updateEditScope(this.roots, scene && scene.edit_scope);
      }
    },

    refreshGeometryDrag(previousPage) {
      const drag = this.drag;
      const ids = drag.ids || [drag.id];
      const moving = ids.map(id => this.getNode(id));
      const preview = drag.previewNodes?.map(item => this.getNode(item.id)) || moving;
      const layout = drag.mode === "layout_move";
      if (this.scene?.page !== previousPage || preview.some(item => !item)
          || moving.some(item => item.hidden || item.locked || this.hasAncestor(item, parent => parent.locked)
            || (layout ? item.parent !== drag.moving[0].parent || item.parent_layout !== drag.moving[0].parent_layout
              : item.parent_layout === "flex" || item.parent_layout === "grid"))) {
        // The replacement scene already owns the geometry, even if a new
        // page contains a widget with the same ID as the previous target.
        this.cancelDrag({ restoreGeometry: false });
        return;
      }
      // A delayed scene update can replace the objects painted in the last
      // animation frame. Pointerup must apply its position to the live nodes.
      drag.appliedPoint = null;
      if (layout || drag.mode === "move") {
        drag.moving = moving;
        if (!drag.armed) return;
        if (layout) {
          drag.layoutSiblings = this.collectLayoutSiblings(moving[0]);
          return;
        }
        drag.previewNodes = preview;
      }
      drag.snapTargets = this.collectSnapTargets(new Set(preview.map(item => item.id)));
    },

    // A leaf-only edit cannot reorder the display list. Validate the entire
    // batch before touching any hit-test or render state.
    replaceSceneLeaves(scene, nodes) {
      if (this.scene !== scene || this.sceneNodesRef !== scene.nodes || this.drag) return false;
      for (const node of nodes) {
        const index = this.zOrderById.get(node.id);
        if (index == null || scene.nodes[index]?.id !== node.id) return false;
      }
      for (const node of nodes) {
        const index = this.zOrderById.get(node.id);
        const old = scene.nodes[index];
        if (old.x !== node.x || old.y !== node.y || old.w !== node.w || old.h !== node.h || old.hidden !== node.hidden) {
          this.updateSpatialNode(node, old);
        }
        scene.nodes[index] = node;
        this.nodeById.set(node.id, node);
        scene.__nodeById?.set(node.id, node);
      }
      return true;
    },

    clearHover() {
      this.pendingHoverPoint = null;
      if (this.hoverRaf) {
        global.cancelAnimationFrame(this.hoverRaf);
        this.hoverRaf = 0;
      }
      if (this.hoveredId == null) return;
      this.hoveredId = null;
      if (global.CanvasRenderer && typeof global.CanvasRenderer.updateHover === "function") {
        global.CanvasRenderer.updateHover(this.scene, this.roots, null);
      }
    },

    _scheduleHoverUpdate(ev) {
      this.pendingHoverPoint = { clientX: ev.clientX, clientY: ev.clientY };
      if (this.hoverRaf) return;
      this.hoverRaf = global.requestAnimationFrame(() => {
        this.hoverRaf = 0;
        const point = this.pendingHoverPoint;
        this.pendingHoverPoint = null;
        if (!point || this.drag) return;
        this._updateHoverFromEvent(point);
      });
    },

    _updateHoverFromEvent(ev) {
      if (!this.scene || !this.roots || !this.roots.stage) return;
      const runMode = !!(global.CanvasBridgeClient && global.CanvasBridgeClient.options && global.CanvasBridgeClient.options.run_mode);
      if (runMode) {
        this.clearHover();
        return;
      }
      const metrics = this._stageMetrics();
      const pt = this.localPoint(ev, metrics.rect, metrics.scale);
      const hit = this.hitTest(pt.x, pt.y);
      const nextId = hit ? hit.id : null;
      if (nextId === this.hoveredId) return;
      this.hoveredId = nextId;
      if (global.CanvasRenderer && typeof global.CanvasRenderer.updateHover === "function") {
        global.CanvasRenderer.updateHover(this.scene, this.roots, nextId);
      }
    },

    getNode(id) {
      return this.nodeById.get(String(id)) || null;
    },

    _bucketKey(x, y) {
      const size = this.spatialBucketSize;
      return Math.floor(x / size) + ":" + Math.floor(y / size);
    },

    rebuildSpatialIndex() {
      this.spatialBuckets = new Map();
      this.indexedRects = [];
      (this.scene && this.scene.nodes || []).forEach((node, i) => this._indexNode(node, i));
    },

    _indexNode(node, index) {
      // The live scene can be mutated by drag and inspector previews. Compare
      // future scenes with what was actually indexed, never mutable references.
      const { id, x, y, w, h, hidden } = node;
      this.indexedRects[index] = { id, x, y, w, h, hidden };
      if (hidden) return;
      const size = this.spatialBucketSize;
      const left = Math.floor(node.x / size);
      const right = Math.floor((node.x + node.w) / size);
      const top = Math.floor(node.y / size);
      const bottom = Math.floor((node.y + node.h) / size);
      for (let bx = left; bx <= right; bx += 1) {
        for (let by = top; by <= bottom; by += 1) {
          const key = bx + ":" + by;
          let bucket = this.spatialBuckets.get(key);
          if (!bucket) { bucket = new Set(); this.spatialBuckets.set(key, bucket); }
          bucket.add(node.id);
        }
      }
    },

    updateSpatialNode(node, previous) {
      if (!node) return;
      if (previous) {
        const size = this.spatialBucketSize;
        const left = Math.floor(previous.x / size);
        const right = Math.floor((previous.x + previous.w) / size);
        const top = Math.floor(previous.y / size);
        const bottom = Math.floor((previous.y + previous.h) / size);
        for (let bx = left; bx <= right; bx += 1) for (let by = top; by <= bottom; by += 1) {
          const bucket = this.spatialBuckets.get(bx + ":" + by);
          if (!bucket) continue;
          bucket.delete(node.id);
          if (!bucket.size) this.spatialBuckets.delete(bx + ":" + by);
        }
      }
      this._indexNode(node, this.zOrderById.get(String(node.id)));
    },

    spatialCandidates(x, y) {
      const size = this.spatialBucketSize;
      const bucket = this.spatialBuckets.get(Math.floor(x / size) + ":" + Math.floor(y / size));
      return bucket || new Set();
    },

    _stageMetrics() {
      const stage = this.roots.stage;
      return {
        rect: stage.getBoundingClientRect(),
        scale: Number(stage.dataset.scale || 1),
      };
    },

    localPoint(ev, cachedRect, cachedScale) {
      const stage = this.roots.stage;
      const scale = cachedScale || Number(stage.dataset.scale || 1);
      const rect = cachedRect || stage.getBoundingClientRect();
      return {
        x: (ev.clientX - rect.left) / scale,
        y: (ev.clientY - rect.top) / scale,
      };
    },

    hasAncestor(node, test) {
      for (let item = node.parent && this.getNode(node.parent); item; item = item.parent && this.getNode(item.parent)) {
        if (test(item)) return true;
      }
      return false;
    },

    hitTest(x, y) {
      const hits = this.hitTestAll(x, y);
      return hits[0] || null;
    },

    hitTestAll(x, y) {
      if (!this.scene) return [];
      const candidates = this.spatialCandidates(x, y);
      const hits = [];
      candidates.forEach((id) => {
        const node = this.getNode(id);
        if (!node || node.locked || node.hidden) return;
        if (x >= node.x && y >= node.y && x <= node.x + node.w && y <= node.y + node.h) hits.push(node);
      });
      hits.sort((a, b) => (this.zOrderById.get(String(b.id)) || 0) - (this.zOrderById.get(String(a.id)) || 0));
      return hits;
    },

    /** Ctrl/Cmd：在重叠栈中向父层穿透（更深一层）。 */
    pierceSelect(hits, currentIds) {
      if (!hits.length) return null;
      const current = (currentIds || [])[0];
      const index = hits.findIndex((item) => item.id === current);
      if (index < 0) return hits[Math.min(1, hits.length - 1)] || hits[0];
      return hits[Math.min(index + 1, hits.length - 1)] || hits[0];
    },

    onDblClick(ev) {
      const runMode = !!(global.CanvasBridgeClient.options && global.CanvasBridgeClient.options.run_mode);
      if (runMode || !this.scene) return;
      const pt = this.localPoint(ev);
      const node = this.hitTest(pt.x, pt.y);
      if (!node || node.type !== "component") return;
      ev.preventDefault();
      global.CanvasBridgeClient.intent({ type: "enter_component", id: node.id });
    },

    previewSelection(ids, dispatch) {
      const scene = this.scene;
      scene.selected_ids = ids;
      global.CanvasRenderer.updateInteraction(scene, this.roots);
      // The edit session can veto a click before sending it to the host.
      // Only roll back our own preview, never a newer click or scene refresh.
      dispatch?.then?.(result => {
        if (result?.ok !== false || this.scene !== scene || scene.selected_ids !== ids) return;
        const confirmed = global.CanvasBridgeClient.options?.selected_ids;
        if (!Array.isArray(confirmed)) return;
        this.cancelDrag();
        scene.selected_ids = confirmed.slice();
        global.CanvasRenderer.updateInteraction(scene, this.roots);
      });
    },

    onContextMenu(ev) {
      ev.preventDefault();
      const runMode = !!(global.CanvasBridgeClient.options && global.CanvasBridgeClient.options.run_mode);
      if (runMode || !this.scene) return;
      const pt = this.localPoint(ev);
      let node = this.hitTest(pt.x, pt.y);
      if (ev.altKey) {
        const hits = this.hitTestAll(pt.x, pt.y);
        const key = hits.map((item) => item.id).join("|");
        this.cycleIndex = key === this.cycleKey ? (this.cycleIndex + 1) % Math.max(1, hits.length) : 0;
        this.cycleKey = key;
        node = hits[this.cycleIndex] || null;
      } else {
        this.cycleKey = "";
        this.cycleIndex = 0;
      }
      if (!node || !global.EditorChrome) return;
      const selectedIds = (this.scene.selected_ids || []).includes(node.id)
        ? (this.scene.selected_ids || []).slice()
        : [node.id];
      const dispatch = global.EditorChrome.showWidgetContextMenu?.(ev.clientX, ev.clientY, node, selectedIds);
      this.previewSelection(selectedIds, dispatch);
    },

    onDown(ev) {
      if (!this.scene) return;
      this.clearHover();
      const runMode = !!(global.CanvasBridgeClient.options && global.CanvasBridgeClient.options.run_mode);
      if (runMode && (ev.button !== 0 || ev.isPrimary === false)) return;
      // An unavailable or loading kernel must not turn a native click into a DOM simulation.
      if (runMode && global.CanvasBridgeClient.options.wasm_preview && !global.CanvasApp?.useWasmInput?.()) {
        ev.preventDefault();
        return;
      }
      const placeTool = global.CanvasBridgeClient.options && global.CanvasBridgeClient.options.place_tool;
      const handle = ev.target.closest && ev.target.closest(".sel-handle");
      const metrics = this._stageMetrics();
      const pt = this.localPoint(ev, metrics.rect, metrics.scale);
      if (runMode && global.CanvasApp && typeof global.CanvasApp.forwardRunPointer === "function"
          && global.CanvasApp.useWasmInput && global.CanvasApp.useWasmInput()) {
        if (global.CanvasApp.forwardRunPointer(ev, "down", pt)) {
          this.drag = { mode: "wasm_pointer", pointerId: ev.pointerId, stageRect: metrics.rect, stageScale: metrics.scale };
          this._capturePointer(ev);
        }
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
        const node = this.getNode(id);
        if (!node) return;
        if (node.locked || this.hasAncestor(node, item => item.locked)) {
          global.EditorChrome?.setStatus?.("控件或父容器已锁定，请先解锁");
          return;
        }
        if (node.parent_layout === "flex" || node.parent_layout === "grid") {
          if (global.EditorChrome && global.EditorChrome.setStatus) {
            global.EditorChrome.setStatus("Flex/Grid 子控件尺寸由布局管理，请改父容器或内容");
          }
          return;
        }
        this.drag = {
          mode: "resize",
          pointerId: ev.pointerId,
          id,
          direction: handle.dataset.direction || "se",
          snapTargets: this.collectSnapTargets(new Set([id])),
          startX: pt.x,
          startY: pt.y,
          stageRect: metrics.rect,
          stageScale: metrics.scale,
          orig: { x: node.x, y: node.y, w: node.w, h: node.h },
        };
        this._capturePointer(ev);
        if (global.CanvasApp && global.CanvasApp.beginTransientEdit) global.CanvasApp.beginTransientEdit(id);
        ev.preventDefault();
        return;
      }
      const hits = this.hitTestAll(pt.x, pt.y);
      let node = hits[0] || null;
      if (ev.altKey) {
        const key = hits.map((item) => item.id).join("|");
        this.cycleIndex = key === this.cycleKey ? (this.cycleIndex + 1) % Math.max(1, hits.length) : 0;
        this.cycleKey = key;
        node = hits[this.cycleIndex] || null;
      } else if (ev.ctrlKey || ev.metaKey) {
        node = this.pierceSelect(hits, this.scene.selected_ids);
        this.cycleKey = "";
        this.cycleIndex = 0;
      } else {
        this.cycleKey = "";
        this.cycleIndex = 0;
      }
      if (runMode) {
        if (!node) return;
        const t = node.type;
        if (t === "switch" || t === "checkbox" || t === "led") {
          this.sendRunIntent({ type: "toggle", id: node.id });
        } else if (t === "slider" || t === "arc") {
          this.drag = { mode: "value", pointerId: ev.pointerId, id: node.id, startX: pt.x, node, stageRect: metrics.rect, stageScale: metrics.scale, context: this.runIntentContext() };
          this._capturePointer(ev);
          this.applyValue(node, pt);
        } else if (t === "textarea") {
          this.sendRunIntent({ type: "focus", id: node.id });
        } else if (t === "tabview" && ev.target.closest?.("[data-tab-index]")) {
          this.sendRunIntent({ type: "value", id: node.id, value: Number(ev.target.closest("[data-tab-index]").dataset.tabIndex) });
        } else if (t === "keyboard") {
          const key = ev.target.closest && ev.target.closest("[data-key]");
          if (key) this.sendRunIntent({ type: "key", id: node.id, key: key.dataset.key });
        } else {
          this.sendRunIntent({ type: "click", id: node.id });
        }
        ev.preventDefault();
        return;
      }
      const multi = ev.shiftKey;
      const currentIds = this.scene.selected_ids || [];
      const ids = multi
        ? toggleId(currentIds, node && node.id)
        : (node && currentIds.length > 1 && currentIds.includes(node.id) ? currentIds.slice() : (node ? [node.id] : []));
      this.previewSelection(ids, global.CanvasBridgeClient.intent({ type: "select", ids, additive: multi }));
      if (!node && !multi) {
        if (ev.button === 0 || ev.button === undefined) {
          this.drag = { mode: "marquee", pointerId: ev.pointerId, startX: pt.x, startY: pt.y, stageRect: metrics.rect, stageScale: metrics.scale };
          this._capturePointer(ev);
        }
        return;
      }
      if (!node || multi || (ev.button !== 0 && ev.button !== undefined)) return;
      if (!this.allowNodeMove || node.locked || node.hidden) {
        ev.preventDefault();
        return;
      }
      const managed = item => item.parent_layout === "flex" || item.parent_layout === "grid";
      const layoutManaged = ids.length === 1 && managed(node);
      const skipped = [];
      const candidates = ids.map(id => this.getNode(id)).filter(item => {
        if (!item || item.hidden) return false;
        if (item.locked || this.hasAncestor(item, p => p.locked) || (!layoutManaged && managed(item))) {
          skipped.push(item.id);
          return false;
        }
        return true;
      });
      if (skipped.length) global.EditorChrome?.setStatus?.("未移动已锁定或由 Flex/Grid 排列的控件：" + skipped.join("、"));
      const selected = new Set(candidates.map(item => item.id));
      const moving = candidates.filter(item => !this.hasAncestor(item, p => selected.has(p.id)));
      if (!moving.length) {
        ev.preventDefault();
        return;
      }
      const movingList = moving.map((item) => item.id);
      this.drag = {
        mode: layoutManaged ? "layout_move" : "move",
        pointerId: ev.pointerId,
        armed: false,
        id: movingList[0],
        ids: movingList,
        groupMove: moving.length < candidates.length,
        clientStartX: ev.clientX,
        clientStartY: ev.clientY,
        startX: pt.x,
        startY: pt.y,
        stageRect: metrics.rect,
        stageScale: metrics.scale,
        moving,
        layoutSiblings: null,
      };
      this._capturePointer(ev);
      ev.preventDefault();
    },

    collectLayoutSiblings(node) {
      return this.scene.nodes.filter(item =>
        item.id !== node.id && item.parent === node.parent && !item.locked && !item.hidden);
    },

    armMove(drag) {
      // A click needs only the selection. Scan the page once the pointer has
      // moved far enough, using any newer scene received since pointerdown.
      drag.armed = true;
      if (drag.mode === "layout_move") {
        drag.layoutSiblings = this.collectLayoutSiblings(drag.moving[0]);
        return;
      }
      const movingIds = new Set(drag.ids);
      // Descendants follow their parents on screen. Only roots move in LVGL.
      const followers = this.scene.nodes.filter(item =>
        !item.hidden && !movingIds.has(item.id) && this.hasAncestor(item, p => movingIds.has(p.id)));
      drag.previewNodes = drag.moving.concat(followers);
      drag.originals = Object.fromEntries(drag.previewNodes.map(item => [item.id, {
        x: item.x, y: item.y, w: item.w, h: item.h,
      }]));
      drag.snapTargets = this.collectSnapTargets(new Set(drag.previewNodes.map(item => item.id)));
      for (const id of drag.ids) global.CanvasApp?.beginTransientEdit?.(id);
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
      global.CanvasRenderer.updateInteraction(this.scene, this.roots, node);
      if (global.CanvasApp && global.CanvasApp.previewTransientProperty) {
        global.CanvasApp.previewTransientProperty(node.id, "value", value, node);
      }
      return value;
    },

    collectSnapTargets(excludeIds) {
      const screen = this.scene.screen || { width: 320, height: 240 };
      const xs = [0, screen.width / 2, screen.width];
      const ys = [0, screen.height / 2, screen.height];
      for (const node of (this.scene.nodes || [])) {
        if (excludeIds.has(node.id) || node.hidden) continue;
        xs.push(node.x, node.x + node.w / 2, node.x + node.w);
        ys.push(node.y, node.y + node.h / 2, node.y + node.h);
      }
      return { xs, ys };
    },

    snapAxis(value, size, targets, threshold) {
      let best = null;
      const edges = [value, value + size / 2, value + size];
      for (let edgeIndex = 0; edgeIndex < edges.length; edgeIndex += 1) {
        const edge = edges[edgeIndex];
        for (let targetIndex = 0; targetIndex < targets.length; targetIndex += 1) {
          const target = targets[targetIndex];
          const delta = Math.abs(target - edge);
          if (delta > threshold) continue;
          if (!best || delta < best.delta) {
            best = { delta: delta, guide: target, value: target - (edgeIndex * size / 2) };
          }
        }
      }
      return best;
    },

    applySmartSnap(item, targets) {
      const gridEnabled = this.scene.grid && this.scene.grid.enabled;
      const gridSize = gridEnabled ? Math.max(1, Number(this.scene.grid.size) || 1) : 0;
      let x = item.x;
      let y = item.y;
      const guides = { x: [], y: [] };
      if (gridSize) {
        x = Math.round(x / gridSize) * gridSize;
        y = Math.round(y / gridSize) * gridSize;
      }
      const snapX = this.snapAxis(x, item.w, targets.xs, SNAP_THRESHOLD);
      const snapY = this.snapAxis(y, item.h, targets.ys, SNAP_THRESHOLD);
      if (snapX) {
        x = snapX.value;
        guides.x.push(snapX.guide);
      }
      if (snapY) {
        y = snapY.value;
        guides.y.push(snapY.guide);
      }
      item.x = x;
      item.y = y;
      return guides;
    },

    updateHud(nodes, guides) {
      if (!global.CanvasRenderer) return;
      if (global.CanvasRenderer.updateSnapGuides) global.CanvasRenderer.updateSnapGuides(this.roots, guides || null);
      if (!global.CanvasRenderer.updateTransformHud) return;
      if (!nodes || !nodes.length) {
        global.CanvasRenderer.updateTransformHud(this.roots, null);
        return;
      }
      let minX = Infinity;
      let minY = Infinity;
      let maxX = -Infinity;
      let maxY = -Infinity;
      nodes.forEach((node) => {
        minX = Math.min(minX, node.x);
        minY = Math.min(minY, node.y);
        maxX = Math.max(maxX, node.x + node.w);
        maxY = Math.max(maxY, node.y + node.h);
      });
      const primary = nodes[0];
      global.CanvasRenderer.updateTransformHud(this.roots, {
        x: Math.round(minX),
        y: Math.round(minY),
        w: Math.round(maxX - minX),
        h: Math.round(maxY - minY),
        count: nodes.length,
        label: nodes.length > 1
          ? (nodes.length + " 项 · " + Math.round(maxX - minX) + "×" + Math.round(maxY - minY))
          : (Math.round(primary.x) + "," + Math.round(primary.y) + " · " + Math.round(primary.w) + "×" + Math.round(primary.h)),
      });
    },

    onMove(ev) {
      if (!this.scene) return;
      if (!this.drag) {
        if (ev && ev.target && this.roots && this.roots.stage && typeof this.roots.stage.contains === "function"
            && this.roots.stage.contains(ev.target)) {
          this._scheduleHoverUpdate(ev);
        } else if (this.hoveredId != null || this.hoverRaf || this.pendingHoverPoint) {
          this.clearHover();
        }
        return;
      }
      if (this.drag.pointerId != null && ev.pointerId != null && ev.pointerId !== this.drag.pointerId) return;
      if (this.drag.mode !== "wasm_pointer" && typeof ev.buttons === "number" && ev.buttons === 0
          && (ev.pointerType === "mouse" || ev.isTrusted === true)) {
        this.onUp(ev);
        return;
      }
      if ((this.drag.mode === "move" || this.drag.mode === "layout_move") && !this.drag.armed) {
        const dist = Math.hypot(ev.clientX - this.drag.clientStartX, ev.clientY - this.drag.clientStartY);
        if (dist < MOVE_THRESHOLD) return;
        this.armMove(this.drag);
      }
      const pt = this.localPoint(ev, this.drag.stageRect, this.drag.stageScale);
      if (this.drag.mode === "wasm_pointer") {
        // 直接写入 WASM 指针坐标（无渲染开销），避免与 LVGL rAF 主循环错帧抖动。
        if (global.CanvasApp && typeof global.CanvasApp.forwardRunPointer === "function") {
          global.CanvasApp.forwardRunPointer(ev, "move", pt);
        }
        return;
      }
      this.pendingPoint = pt;
      if (this.moveRaf) return;
      this.moveRaf = global.requestAnimationFrame(() => {
        this.moveRaf = 0;
        const latest = this.pendingPoint;
        this.pendingPoint = null;
        if (latest) this.applyMove(latest);
      });
    },

    applyMove(pt) {
      if (!this.drag || !this.scene) return;
      const started = global.performance && global.performance.now ? global.performance.now() : 0;
      if (this.drag.mode === "marquee") {
        const rect = {
          x: Math.min(this.drag.startX, pt.x),
          y: Math.min(this.drag.startY, pt.y),
          w: Math.abs(pt.x - this.drag.startX),
          h: Math.abs(pt.y - this.drag.startY),
        };
        this.drag.rect = rect;
        global.CanvasRenderer.updateMarquee(this.roots, rect);
        return;
      }
      const node = this.getNode(this.drag.id);
      if (!node) return;
      if (this.drag.mode === "layout_move") {
        const siblings = this.drag.layoutSiblings || [];
        let target = null;
        let distance = Infinity;
        siblings.forEach((item) => {
          const dx = pt.x - (item.x + item.w / 2);
          const dy = pt.y - (item.y + item.h / 2);
          const next = dx * dx + dy * dy;
          if (next < distance) { distance = next; target = item; }
        });
        this.drag.targetId = target && target.id;
        global.CanvasRenderer.updateLayoutTarget(this.roots, target);
        this.updateHud([node], null);
        return;
      }
      if (this.drag.mode === "value") {
        this.applyValue(node, pt);
        return;
      }
      // A pointerup can repeat the last animation frame. Reapplying that
      // position would run the entire LVGL layout and paint a second time.
      const previousPoint = this.drag.appliedPoint;
      if (previousPoint && previousPoint.x === pt.x && previousPoint.y === pt.y) return;
      this.drag.appliedPoint = pt;
      const dx = pt.x - this.drag.startX;
      const dy = pt.y - this.drag.startY;
      const gridSize = this.scene.grid && this.scene.grid.enabled ? Math.max(1, Number(this.scene.grid.size) || 1) : 1;
      const snap = (value) => Math.round(value / gridSize) * gridSize;
      if (this.drag.mode === "move") {
        const moving = this.drag.moving || [node];
        const primary = moving[0] || node;
        const primaryOrig = this.drag.originals && this.drag.originals[primary.id] || this.drag.orig;
        let guides = { x: [], y: [] };
        const transientUpdates = [];
        const previewNodes = this.drag.previewNodes || moving;
        const previousGeometry = new Map(previewNodes.map((item) => [item.id, {
          x: item.x, y: item.y, w: item.w, h: item.h,
        }]));
        primary.x = primaryOrig.x + dx;
        primary.y = primaryOrig.y + dy;
        guides = this.applySmartSnap(primary, this.drag.snapTargets || { xs: [], ys: [] });
        const snappedDx = primary.x - primaryOrig.x;
        const snappedDy = primary.y - primaryOrig.y;
        previewNodes.forEach((item, index) => {
          const orig = this.drag.originals && this.drag.originals[item.id] || this.drag.orig;
          const previous = previousGeometry.get(item.id);
          item.x = orig.x + snappedDx;
          item.y = orig.y + snappedDy;
          global.CanvasRenderer.updateTransientNode(item, this.roots, orig);
          this.updateSpatialNode(item, previous);
          if (index < moving.length) transientUpdates.push({ id: item.id, patch: { dx: item.x - orig.x, dy: item.y - orig.y } });
        });
        if (global.CanvasApp && global.CanvasApp.updateTransientGeometryBatch) {
          global.CanvasApp.updateTransientGeometryBatch(transientUpdates);
        }
        global.CanvasRenderer.updateInteraction(this.scene, this.roots, null, { assist: false });
        this.updateHud(moving, guides);
      } else {
        const direction = this.drag.direction || "se";
        const previous = { x: node.x, y: node.y, w: node.w, h: node.h };
        let left = this.drag.orig.x;
        let top = this.drag.orig.y;
        let right = this.drag.orig.x + this.drag.orig.w;
        let bottom = this.drag.orig.y + this.drag.orig.h;
        if (direction.includes("w")) left = Math.min(right - 8, snap(this.drag.orig.x + dx));
        if (direction.includes("e")) right = Math.max(left + 8, snap(this.drag.orig.x + this.drag.orig.w + dx));
        if (direction.includes("n")) top = Math.min(bottom - 8, snap(this.drag.orig.y + dy));
        if (direction.includes("s")) bottom = Math.max(top + 8, snap(this.drag.orig.y + this.drag.orig.h + dy));
        const guides = {x: [], y: []};
        const edge = (value, axis, allowed) => {
          const targets = this.drag.snapTargets?.[axis === "x" ? "xs" : "ys"] || [];
          const hit = this.snapAxis(value, 0, targets, SNAP_THRESHOLD);
          if (!hit || !allowed(hit.value)) return value;
          guides[axis].push(hit.guide);
          return hit.value;
        };
        if (direction.includes("w")) left = edge(left, "x", v => v <= right - 8);
        if (direction.includes("e")) right = edge(right, "x", v => v >= left + 8);
        if (direction.includes("n")) top = edge(top, "y", v => v <= bottom - 8);
        if (direction.includes("s")) bottom = edge(bottom, "y", v => v >= top + 8);
        node.x = left;
        node.y = top;
        node.w = right - left;
        node.h = bottom - top;
        this.updateSpatialNode(node, previous);
        global.CanvasRenderer.updateTransientNode(node, this.roots, this.drag.orig);
        global.CanvasRenderer.updateInteraction(this.scene, this.roots, null, { assist: false });
        if (global.CanvasApp && global.CanvasApp.updateTransientGeometry) {
          global.CanvasApp.updateTransientGeometry(node.id, {
            dx: node.x - this.drag.orig.x,
            dy: node.y - this.drag.orig.y,
            width: node.w,
            height: node.h,
          });
        }
        this.updateHud([node], guides);
      }
      if (started && global.CanvasApp && global.CanvasApp.recordPerformance) {
        global.CanvasApp.recordPerformance("overlay_ms", global.performance.now() - started);
      }
    },

    onUp(ev) {
      if (!this.drag || !this.scene) return;
      if (this.drag.pointerId != null && ev.pointerId != null && ev.pointerId !== this.drag.pointerId) return;
      if (this.moveRaf) {
        global.cancelAnimationFrame(this.moveRaf);
        this.moveRaf = 0;
      }
      if (this.drag.mode === "wasm_pointer") {
        const drag = this.drag;
        this._releasePointer(drag);
        this.drag = null;
        global.CanvasApp.forwardRunPointer(ev, "up", this.localPoint(ev, drag.stageRect, drag.stageScale));
        return;
      }
      const mode = this.drag.mode;
      if ((mode === "move" || mode === "layout_move") && !this.drag.armed) {
        this._releasePointer(this.drag);
        this.drag = null;
        this.pendingPoint = null;
        return;
      }
      const point = (mode === "move" || mode === "resize") && Number.isFinite(ev.clientX) && Number.isFinite(ev.clientY)
        ? this.localPoint(ev, this.drag.stageRect, this.drag.stageScale)
        : this.pendingPoint || this.localPoint(ev, this.drag.stageRect, this.drag.stageScale);
      this.pendingPoint = null;
      if ((mode === "move" || mode === "layout_move") && point.x === this.drag.startX && point.y === this.drag.startY) {
        this.cancelDrag();
        return;
      }
      this.applyMove(point);
      this.updateHud(null, null);
      if (mode === "marquee") {
        const rect = this.drag.rect || { x: point.x, y: point.y, w: 0, h: 0 };
        const ids = (this.scene.nodes || []).filter((node) => {
          if (node.locked || node.hidden) return false;
          return node.x < rect.x + rect.w && node.x + node.w > rect.x
            && node.y < rect.y + rect.h && node.y + node.h > rect.y;
        }).map((node) => node.id);
        this._releasePointer(this.drag);
        this.drag = null;
        global.CanvasRenderer.updateMarquee(this.roots, null);
        this.previewSelection(ids, global.CanvasBridgeClient.intent({ type: "select", ids, additive: false }));
        return;
      }
      const activeNode = (this.scene.nodes || []).find((item) => item.id === this.drag.id);
      if (mode === "layout_move") {
        const completed = this.drag;
        this._releasePointer(completed);
        this.drag = null;
        global.CanvasRenderer.updateLayoutTarget(this.roots, null);
        if (completed.targetId) {
          global.CanvasBridgeClient.intent({
            type: "layout_move", id: completed.id, target_id: completed.targetId,
            layout: activeNode && activeNode.parent_layout,
          });
        }
        return;
      }
      const completedDrag = this.drag;
      const node = this.getNode(completedDrag.id);
      this._releasePointer(completedDrag);
      this.drag = null;
      if (!node) return;
      if (global.CanvasApp && global.CanvasApp.commitTransientEdit) {
        (completedDrag.ids || [node.id]).forEach((id) => global.CanvasApp.commitTransientEdit(id));
      }
      if (mode === "value") {
        this.sendRunIntent({ type: "value", id: node.id, value: node.value }, completedDrag.context);
        return;
      }
      if (mode === "move") {
        const movingIds = completedDrag.ids || [node.id];
        if (movingIds.length > 1 || completedDrag.groupMove) {
          global.CanvasBridgeClient.intent({
            type: "move_many",
            items: movingIds.map((id) => {
              const item = this.getNode(id);
              return { id: id, x: item.x, y: item.y };
            }),
          });
        } else {
          global.CanvasBridgeClient.intent({ type: "move", id: node.id, x: node.x, y: node.y });
        }
      } else {
        global.CanvasBridgeClient.intent({
          type: "resize",
          id: node.id,
          x: node.x,
          y: node.y,
          width: node.w,
          height: node.h,
        });
      }
    },

    cancelDrag({ restoreGeometry = true } = {}) {
      if (!this.drag) return;
      this._releasePointer(this.drag);
      if (this.drag.mode === "wasm_pointer") global.CanvasApp?.cancelRunPointer();
      if (this.moveRaf) global.cancelAnimationFrame(this.moveRaf);
      this.moveRaf = 0;
      this.pendingPoint = null;
      this.updateHud(null, null);
      if (global.CanvasRenderer && global.CanvasRenderer.updateMarquee) global.CanvasRenderer.updateMarquee(this.roots, null);
      if (global.CanvasRenderer && global.CanvasRenderer.updateLayoutTarget) global.CanvasRenderer.updateLayoutTarget(this.roots, null);
      // An unarmed move or layout reorder never changed any widget geometry.
      if (this.drag.mode === "layout_move" || (this.drag.mode === "move" && !this.drag.armed)) {
        this.drag = null;
        return;
      }
      if (this.drag.id && global.CanvasApp && global.CanvasApp.rollbackTransientEdit) {
        (this.drag.ids || [this.drag.id]).forEach((id) => global.CanvasApp.rollbackTransientEdit(id));
      }
      if (restoreGeometry && this.drag && this.drag.id && this.scene) {
        (this.drag.previewNodes?.map(item => item.id) || this.drag.ids || [this.drag.id]).forEach((id) => {
          const node = this.getNode(id);
          const orig = this.drag.originals && this.drag.originals[id] || this.drag.orig;
          if (node && orig) {
            const previous = { x: node.x, y: node.y, w: node.w, h: node.h };
            Object.assign(node, orig);
            global.CanvasRenderer.updateTransientNode(node, this.roots, orig);
            this.updateSpatialNode(node, previous);
          }
          if (node) global.CanvasRenderer.updateInteraction(this.scene, this.roots, node);
        });
      }
      this.drag = null;
    },

    /** Esc：先退出组件作用域，再逐级选中父容器。 */
    selectParent() {
      const scope = (this.scene && this.scene.edit_scope)
        || (global.CanvasBridgeClient.options && global.CanvasBridgeClient.options.edit_scope);
      if (scope) {
        global.CanvasBridgeClient.intent({ type: "exit_scope" });
        return true;
      }
      if (!this.scene || !(this.scene.selected_ids || []).length) return false;
      const node = this.getNode(this.scene.selected_ids[0]);
      if (!node || !node.parent) return false;
      const ids = [node.parent];
      this.previewSelection(ids, global.CanvasBridgeClient.intent({ type: "select", ids, additive: false }));
      return true;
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
