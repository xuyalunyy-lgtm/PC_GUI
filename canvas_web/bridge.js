/* Python ↔ Web message bridge over local HTTP */
(function (global) {
  "use strict";

  const Bridge = {
    revision: 0,
    snapshot: null,
    options: {
      page: null,
      selected_ids: [],
      layout_assist: false,
      grid_enabled: true,
      grid_size: 8,
    },
    onLoad: null,
    onPatch: null,
    onOptions: null,

    async pullLoop() {
      for (;;) {
        try {
          const res = await fetch("/api/pull", { cache: "no-store" });
          const data = await res.json();
          for (const message of data.messages || []) {
            this.handleInbound(message);
          }
        } catch (_err) {
          /* offline local server briefly restarting */
        }
        await new Promise((r) => setTimeout(r, 50));
      }
    },

    handleInbound(message) {
      if (!message || typeof message !== "object") return;
      const type = String(message.type || "");
      if (type === "load") {
        const rev = Number(message.revision) || 0;
        this.revision = rev;
        this.snapshot = message.snapshot || {};
        if (message.options) Object.assign(this.options, message.options);
        if (this.onLoad) this.onLoad(this.snapshot, this.revision, message.scene || null);
        this.ack();
        return;
      }
      if (type === "patch") {
        const rev = Number(message.revision) || 0;
        if (rev !== this.revision + 1) {
          this.requestFullSync();
          return;
        }
        this.revision = rev;
        this.snapshot = applyOps(this.snapshot || {}, message.operations || []);
        if (this.onPatch) this.onPatch(message.operations || [], this.revision, this.snapshot, message.scene || null);
        this.ack();
        return;
      }
      if (type === "options") {
        Object.assign(this.options, message.options || {});
        if (this.onOptions) this.onOptions(this.options);
        return;
      }
      if (type === "scene") {
        if (this.onLoad) this.onLoad(null, this.revision, message.scene);
        return;
      }
      if (type === "ui_state") {
        if (message.options) Object.assign(this.options, message.options);
        if (this.onUiState) this.onUiState(message);
      }
    },

    ack() {
      this.push({ type: "ack", revision: this.revision });
    },

    requestFullSync() {
      this.push({ type: "request_full_sync" });
    },

    ready() {
      this.push({ type: "ready" });
    },

    intent(intent) {
      this.push({ type: "intent", intent });
    },

    push(message) {
      fetch("/api/push", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(message),
      }).catch(() => {});
    },
  };

  function decodeToken(token) {
    return String(token).replace(/~1/g, "/").replace(/~0/g, "~");
  }

  function parsePointer(pointer) {
    if (!pointer) return [];
    if (!pointer.startsWith("/")) throw new Error("bad pointer");
    return pointer.slice(1).split("/").map(decodeToken);
  }

  function applyOps(doc, operations) {
    let result = structuredClone ? structuredClone(doc) : JSON.parse(JSON.stringify(doc));
    for (const op of operations || []) {
      const parts = parsePointer(op.path || "");
      if (op.op === "remove") {
        const parent = parts.slice(0, -1).reduce((n, k) => n[k], result);
        const key = parts[parts.length - 1];
        if (Array.isArray(parent)) parent.splice(Number(key), 1);
        else delete parent[key];
        continue;
      }
      if (!parts.length) {
        if (op.op === "replace") result = op.value;
        continue;
      }
      let parent = result;
      for (let i = 0; i < parts.length - 1; i++) parent = parent[parts[i]];
      const key = parts[parts.length - 1];
      if (Array.isArray(parent)) {
        const index = key === "-" ? parent.length : Number(key);
        if (op.op === "add") parent.splice(index, 0, op.value);
        else parent[index] = op.value;
      } else {
        parent[key] = op.value;
      }
    }
    return result;
  }

  global.CanvasBridgeClient = Bridge;
  global.applyDslOps = applyOps;
})(window);
