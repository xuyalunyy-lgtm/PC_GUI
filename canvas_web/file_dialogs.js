(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.EditorFileDialogs = api;
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";

  function createFileDialogs(deps) {
    const $ = deps.$;
    const doc = deps.document || (typeof document !== "undefined" ? document : null);
    const getDesktopFileIo = deps.getDesktopFileIo || (() => true);
    const getLastUiState = deps.getLastUiState || (() => null);
    const flushPendingEdits = deps.flushPendingEdits || (async () => ({ ok: true, payload: {} }));
    const commandAsync = deps.commandAsync;
    const showToast = deps.showToast || (() => {});
    const onDslSaved = deps.onDslSaved || (() => {});
    let confirmResolver = null;

    function askConfirm(title, hint, buttons) {
      return new Promise((resolve) => {
        const modal = $("confirm-modal");
        const actions = $("confirm-modal-actions");
        if (!modal || !actions) {
          resolve(null);
          return;
        }
        confirmResolver = resolve;
        $("confirm-modal-title").textContent = title || "确认";
        $("confirm-modal-hint").textContent = hint || "";
        actions.innerHTML = "";
        (buttons || []).forEach((btn) => {
          const el = doc.createElement("button");
          el.type = "button";
          el.textContent = btn.label;
          if (btn.primary) el.className = "primary";
          el.addEventListener("click", () => {
            modal.hidden = true;
            const resolver = confirmResolver;
            confirmResolver = null;
            if (resolver) resolver(btn.value);
          });
          actions.appendChild(el);
        });
        modal.hidden = false;
      });
    }

    function cancelConfirm() {
      const modal = $("confirm-modal");
      if (modal) modal.hidden = true;
      const resolver = confirmResolver;
      confirmResolver = null;
      if (resolver) resolver(null);
    }

    async function handleExternalConflict() {
      const choice = await askConfirm(
        "外部文件已变化",
        "磁盘上的文件自打开/上次保存后已被修改。",
        [
          { label: "取消", value: "cancel" },
          { label: "另存为", value: "save_as" },
          { label: "覆盖", value: "overwrite", primary: true },
        ]
      );
      if (choice === "overwrite") return saveProject(false, { force_overwrite: true });
      if (choice === "save_as") return saveProject(true);
      return { ok: false, cancelled: true };
    }

    async function saveProject(saveAs, extra) {
      const flushed = await flushPendingEdits();
      if (!flushed.ok) return flushed;
      const payload = Object.assign({}, flushed.payload, extra || {});
      if (!getDesktopFileIo()) {
        const result = await commandAsync("export_download", payload);
        if (result && result.ok && result.text != null) {
          const blob = new Blob([result.text], { type: "application/json" });
          const url = URL.createObjectURL(blob);
          const a = $("file-save");
          a.href = url;
          a.download = result.filename || "project.json";
          a.click();
          URL.revokeObjectURL(url);
          $("status").textContent = "已导出（浏览器下载，未确认写盘）";
        }
        if (result && result.ok && payload.dsl_text != null && $("dsl") && $("dsl").value === payload.dsl_text) {
          onDslSaved();
        }
        return result;
      }
      const state = getLastUiState();
      const docPath = (state && state.document_path) || "";
      if (saveAs || !docPath) {
        payload.need_file_dialog = true;
        if (docPath) {
          const parts = String(docPath).replace(/\\/g, "/").split("/");
          payload.initial_file = parts.pop() || "project.json";
          payload.initial_dir = parts.join("/");
        }
      }
      const result = await commandAsync(saveAs ? "save_as" : "save", payload);
      if (result && result.conflict && !result.asset_conflict) {
        return handleExternalConflict();
      }
      if (result && result.ok === false && !result.cancelled) {
        const msg = result.error || result.message || (saveAs ? "另存为失败" : "保存失败");
        $("status").textContent = msg;
        showToast(msg, "error");
      }
      if (result && result.ok && payload.dsl_text != null && $("dsl") && $("dsl").value === payload.dsl_text) {
        onDslSaved();
      }
      return result;
    }

    return {
      askConfirm,
      cancelConfirm,
      isConfirmOpen: () => !!confirmResolver,
      handleExternalConflict,
      saveProject,
    };
  }

  return { createFileDialogs };
});
