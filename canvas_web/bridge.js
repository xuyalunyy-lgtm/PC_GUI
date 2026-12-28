/* Python ↔ Web message bridge；传输与消息协议解耦。 */
(function (global) {
  "use strict";

  function takeControlToken() {
    const fromFragment = new URLSearchParams(global.location.hash.slice(1)).get("bridge_token");
    if (fromFragment) {
      try {
        global.sessionStorage.setItem("bridge_token", fromFragment);
        global.history.replaceState(null, "", global.location.pathname + global.location.search);
      } catch (_err) { /* Keep the launch fragment if storage is unavailable. */ }
      return fromFragment;
    }
    try {
      return global.sessionStorage.getItem("bridge_token") || "";
    } catch (_err) {
      return "";
    }
  }

  /** @typedef {{ name: string, start: function(Bridge): void, send: function(object): void }} PreviewTransport */

  function createWebView2Transport() {
    return {
      name: "webview2",
      start: function (bridge) {
        global.chrome.webview.addEventListener("message", function (event) {
          const envelope = typeof event.data === "string" ? JSON.parse(event.data) : event.data || {};
          bridge.handleEnvelope(envelope);
        });
      },
      send: function (payload) {
        global.chrome.webview.postMessage(payload);
      },
    };
  }

  function createHttpLongPollTransport() {
    let token = takeControlToken();
    let pendingPost = Promise.resolve();
    const headers = { "X-Bridge-Token": token };
    const postHeaders = { ...headers, "Content-Type": "application/json" };
    return {
      name: "http",
      async start(bridge) {
        while (token) {
          try {
            const res = await fetch("/api/pull?wait=20", { cache: "no-store", redirect: "error", headers });
            if (res.status === 401 || res.status === 403) break;
            if (!res.ok) throw new Error("Control poll failed: " + res.status);
            bridge.handleEnvelope(await res.json());
          } catch (_err) {
            await new Promise(function (r) { setTimeout(r, 150); });
          }
        }
        token = "";
        const status = global.document.getElementById("status");
        if (status) status.textContent = "本机控制通道未授权，请重新启动浏览器调试窗口。";
      },
      send: function (payload) {
        if (!token) return;
        // Independent HTTP connections can deliver a release or mode command
        // before a preceding press. Wait for the handler, without retrying writes.
        const body = JSON.stringify(payload);
        pendingPost = pendingPost.then(() => fetch("/api/push", {
          method: "POST",
          redirect: "error",
          headers: postHeaders,
          body,
        })).catch(function () {});
      },
    };
  }

  function selectTransport() {
    if (global.chrome && global.chrome.webview && typeof global.chrome.webview.postMessage === "function") {
      return createWebView2Transport();
    }
    return createHttpLongPollTransport();
  }

  const transport = selectTransport();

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
    onPreviewProgram: null,
    previewBase: null,
    onUiState: null,
    onUiDelta: null,
    intentDispatcher: null,
    uiProjection: null,
    uiSyncPending: false,
    sequence: 0,
    transport: transport.name,
    telemetry: {
      inbound_messages: 0,
      inbound_bytes: 0,
      outbound_messages: 0,
      outbound_bytes: 0,
      revision_discontinuities: 0,
    },
    revisionHistory: [],

    _recordMessage: function (direction, message, bytes) {
      const key = direction === "in" ? "inbound" : "outbound";
      this.telemetry[key + "_messages"] += 1;
      try {
        this.telemetry[key + "_bytes"] += bytes ?? new Blob([JSON.stringify(message || {})]).size;
      } catch (_err) { /* Telemetry must never affect the message path. */ }
    },

    getTelemetry: function () {
      return Object.assign({
        transport: this.transport,
        revision: this.revision,
        revision_history: this.revisionHistory.slice(),
      }, this.telemetry);
    },

    PreviewTransport: {
      createWebView2: createWebView2Transport,
      createHttpLongPoll: createHttpLongPollTransport,
      select: selectTransport,
    },

    async pullLoop() {
      transport.start(this);
    },

    handleEnvelope(envelope) {
      const messages = envelope.messages || [];
      const sizes = envelope.message_bytes || [];
      for (let index = 0; index < messages.length; index += 1) {
        this.safeHandleInbound(messages[index], sizes[index]);
      }
    },

    safeHandleInbound(message, bytes) {
      try {
        this.handleInbound(message, bytes);
      } catch (error) {
        this.push({
          type: "client_error",
          message_type: String((message && message.type) || ""),
          error: String((error && error.message) || error || "unknown"),
        });
      }
    },

    requestUiSync() {
      if (this.uiSyncPending) return;
      this.uiSyncPending = true;
      this.push({ type: "request_ui_sync" });
    },

    cancelPreviewFetch() {
      this.pendingPreview?.controller.abort();
      this.pendingPreview = null;
    },

    async fetchPreview(ref) {
      const controller = new AbortController();
      const { page, asset_context_token, lvgl_release, run_epoch } = this.options;
      const current = () => this.pendingPreview?.controller === controller && this.revision === ref.document_revision
        && this.options.page === page && this.options.asset_context_token === asset_context_token
        && this.options.lvgl_release === lvgl_release && this.options.run_epoch === run_epoch;
      this.pendingPreview = { controller, ref };
      const timeout = global.setTimeout(() => controller.abort(), 3000);
      try {
        // Avoid dispatching a large page response while the inspector is
        // waiting for confirmation. A click can also arrive during the fetch,
        // so check again before decoding. Both share the same page deadline.
        const pending = this.beforePreviewDecode?.();
        if (pending) {
          await pending;
          if (!current()) return;
        }
        const response = await global.fetch("/api/preview", {
          headers: { "X-Preview-Ticket": ref.ticket }, cache: "no-store", redirect: "error",
          signal: controller.signal,
        });
        if (!response.ok) throw new Error("Preview HTTP " + response.status);
        const ready = this.beforePreviewDecode?.();
        if (ready) await ready;
        if (!current()) return;
        const frame = await response.json();
        if (!current()) return;
        if (frame.type !== "preview_program" || frame.sequence !== ref.sequence || !frame.program || frame.ticket) {
          throw new Error("Invalid preview response");
        }
        this.pendingPreview = null;
        this.safeHandleInbound(frame, ref.bytes);
      } catch (_error) {
        if (current()) this.push({ type: "request_full_sync", inline_preview: true });
      } finally {
        if (this.pendingPreview?.controller === controller) this.pendingPreview = null;
        global.clearTimeout(timeout);
      }
    },

    handleInbound(message, bytes) {
      if (!message || typeof message !== "object") return;
      const type = String(message.type || "");
      if (type !== "preview_program" || !message.ticket) this._recordMessage("in", message, bytes);
      if (type === "load") {
        this.cancelPreviewFetch();
        const rev = Number(message.revision) || 0;
        this.previewBase = null;
        this.revision = rev;
        this.snapshot = message.snapshot || {};
        this.revisionHistory.push({ type: "load", revision: rev });
        if (this.revisionHistory.length > 2048) this.revisionHistory.shift();
        if (message.options) Object.assign(this.options, message.options);
        if (this.onLoad) this.onLoad(this.snapshot, this.revision, message.scene || null);
        this.ack();
        return;
      }
      if (type === "patch") {
        const rev = Number(message.revision) || 0;
        const base = message.base_revision == null ? this.revision : Number(message.base_revision);
        if (base !== this.revision || rev !== this.revision + 1) {
          this.telemetry.revision_discontinuities += 1;
          this.requestFullSync();
          return;
        }
        this.cancelPreviewFetch();
        this.revision = rev;
        // The bridge owns its snapshot exclusively.  Applying patches in
        // place avoids structured-cloning the complete project on every
        // property edit; callers that need a pure helper still use the
        // exported applyDslOps function below.
        this.snapshot = applyOpsInPlace(this.snapshot || {}, message.operations || []);
        this.revisionHistory.push({ type: "patch", base_revision: base, revision: rev });
        if (this.revisionHistory.length > 2048) this.revisionHistory.shift();
        if (message.options) Object.assign(this.options, message.options);
        if (this.onPatch) this.onPatch(message.operations || [], this.revision, this.snapshot, message.scene || null, message.scene_delta || null);
        this.ack();
        return;
      }
      if (type === "options") {
        Object.assign(this.options, message.options || {});
        if (this.onOptions) this.onOptions(this.options);
        return;
      }
      if (type === "scene") {
        if (message.revision != null && Number(message.revision) !== this.revision) return;
        if (message.scene?.runtime_revision < this.pendingPreview?.ref.runtime_revision) return;
        this.cancelPreviewFetch();
        if (message.options) Object.assign(this.options, message.options);
        if (this.onLoad) this.onLoad(null, this.revision, message.scene);
        return;
      }
      if (type === "preview_program") {
        const revision = Number(message.document_revision);
        if (Number.isFinite(revision) && revision !== this.revision) return;
        const pending = this.pendingPreview?.ref;
        if (pending && (message.runtime_revision < pending.runtime_revision
            || message.sequence < pending.sequence)) return;
        // Older hosts send untagged programs only for the original 9.5 SDK.
        const release = this.options.lvgl_release || "9.5.0";
        if ((message.lvgl_release || message.program?.lvgl_release || "9.5.0") !== release
            || (message.program && (message.program.lvgl_release || "9.5.0") !== release)) return;
        if ((message.page && this.options.page && message.page !== this.options.page)
            || (message.resource_scope != null && message.resource_scope !== (this.options.asset_context_token || ""))
            || (message.program && (message.program.resource_scope || "") !== (this.options.asset_context_token || ""))) return;
        this.cancelPreviewFetch();
        if (message.ticket) {
          void this.fetchPreview(message);
          return;
        }
        if (message.op_edits) {
          const base = this.previewBase;
          if (message.page !== this.options.page || message.resource_scope !== this.options.asset_context_token) return;
          const baseRevision = message.preview_base_revision ?? revision - 1;
          if (!base || base.release !== release || base.revision !== baseRevision || baseRevision >= revision
              || base.program.generation !== message.preview_delta?.base_generation
              || base.program.initial_page !== message.page || base.program.resource_scope !== message.resource_scope) {
            // The document patch is current. Only the preview lost its base
            // (e.g. a superseded fetch). Older hosts still do a full sync.
            this.push({ type: "request_full_sync", preview_only: true, document_revision: revision,
              preview_generation: message.preview_generation, page: message.page,
              resource_scope: message.resource_scope, lvgl_release: release });
            return;
          }
          const ops = base.program.ops.slice();
          for (const [index, op] of message.op_edits) ops[index] = op;
          message = { ...message, program: { ...base.program, generation: message.preview_generation, ops },
            preview_delta: { ...message.preview_delta, indexed: true } };
        }
        if (message.program) this.previewBase = { revision, release, program: message.program };
        if (this.onPreviewProgram) this.onPreviewProgram(message);
        return;
      }
      if (type === "ui_state") {
        this.uiProjection = message;
        this.uiSyncPending = false;
        if (this.onUiState) this.onUiState(message);
        this.onSelectionProjection?.(message);
        return;
      }
      if (type === "ui_delta") {
        const baseRevision = message.base_revision == null ? null : Number(message.base_revision);
        const currentRevision = this.uiProjection && Number(this.uiProjection.revision);
        const baseProjection = message.base_projection_sequence == null ? null : Number(message.base_projection_sequence);
        const currentProjection = this.uiProjection && Number(this.uiProjection.projection_sequence);
        if (!this.uiProjection ||
            (baseRevision != null && Number.isFinite(currentRevision) && baseRevision !== currentRevision) ||
            (baseProjection != null && Number.isFinite(currentProjection) && baseProjection !== currentProjection)) {
          this.requestUiSync();
          return;
        }
        const incomingChanges = Object.assign({}, message.changes || {});
        if (incomingChanges.widgets_patch && Array.isArray(this.uiProjection && this.uiProjection.widgets)) {
          const patch = incomingChanges.widgets_patch;
          const removed = new Set(patch.removed || []);
          const byId = new Map();
          const order = [];
          for (const w of this.uiProjection.widgets) {
            if (!w || !w.id || removed.has(w.id)) continue;
            byId.set(w.id, w);
            order.push(w.id);
          }
          for (const w of (patch.upserted || [])) {
            if (!w || !w.id) continue;
            if (!byId.has(w.id)) order.push(w.id);
            byId.set(w.id, w);
          }
          const finalOrder = Array.isArray(patch.order) ? patch.order : order;
          const nextWidgets = [];
          for (const id of finalOrder) {
            if (byId.has(id)) nextWidgets.push(byId.get(id));
          }
          incomingChanges.widgets = nextWidgets;
          delete incomingChanges.widgets_patch;
        }
        this.uiProjection = Object.assign({}, this.uiProjection || {}, incomingChanges, {
          type: "ui_state", protocol: 2, revision: message.revision,
          projection_sequence: message.projection_sequence,
        });
        if (this.onUiState) this.onUiState(this.uiProjection);
        this.onSelectionProjection?.(incomingChanges);
        if (this.onUiDelta) this.onUiDelta(message);
        return;
      }
      if (type === "command_result") {
        if (this.onCommandResult) this.onCommandResult(message.result || message);
        return;
      }
      if (type === "host_event") {
        if (this.onHostEvent) this.onHostEvent(message);
        return;
      }
      if (type === "host_control") {
        if (this.onHostControl) this.onHostControl(message);
      }
    },

    ack() {
      this.push({ type: "ack", revision: this.revision });
    },

    requestFullSync() {
      this.push({ type: "request_full_sync" });
    },

    ready() {
      this.push({ type: "ready", preview_op_edits: true, omit_property_capabilities: true,
        preview_fetch: typeof global.fetch === "function" && typeof AbortController === "function" });
    },

    selectionContext(options = this.options) {
      // Capture the page at input time. Flushing a property edit may advance
      // the revision before this selection is actually dispatched.
      const { page, run_epoch, asset_context_token, edit_scope } = options;
      if (!page || run_epoch == null) return undefined;
      return { page, run_epoch, asset_context_token, edit_scope: edit_scope || null };
    },

    intent(intent) {
      const payload = Object.assign({}, intent || {});
      if (payload.type === "select") payload.selection_context = this.selectionContext();
      if (this.intentDispatcher) return this.intentDispatcher(payload);
      return this.sendIntent(payload);
    },

    sendIntent(intent) {
      const payload = Object.assign({}, intent || {});
      if (!payload.interaction_id) payload.interaction_id = "web-" + (this.sequence + 1);
      this.push({ type: "intent", intent: payload });
    },

    push(message) {
      if (message.name === "select" || message.intent?.type === "select") {
        this.onSelectionStart?.(message);
      }
      const payload = Object.assign({}, message || {}, {
        sequence: ++this.sequence,
        kind: String(message && message.type || "message"),
        document_revision: this.revision,
      });
      this._recordMessage("out", payload);
      transport.send(payload);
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

  function applyOpsInPlace(doc, operations) {
    let result = doc;
    for (const op of operations || []) {
      const parts = parsePointer(op.path || "");
      if (op.op === "remove") {
        const parent = parts.slice(0, -1).reduce(function (n, k) { return n[k]; }, result);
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

  function applyOps(doc, operations) {
    const clone = typeof structuredClone === "function"
      ? structuredClone(doc)
      : JSON.parse(JSON.stringify(doc));
    return applyOpsInPlace(clone, operations);
  }

  global.CanvasBridgeClient = Bridge;
  global.applyDslOps = applyOps;
  global.PreviewTransport = Bridge.PreviewTransport;
})(window);
