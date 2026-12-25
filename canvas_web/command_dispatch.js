(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.EditorCommandDispatch = api;
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";

  function createCommandDispatch(deps) {
    const commandClient = deps.commandClient;
    const getDesktopFileIo = deps.getDesktopFileIo || (() => false);
    const getLastUiState = deps.getLastUiState || (() => null);
    const getAppElement = deps.getAppElement || (() => null);
    let fileDialogActive = false;

    function isFileDialogCommand(name, payload) {
      if (!getDesktopFileIo() && name !== "pick_output_folder") return false;
      if (name === "pick_firmware_target" || name === "pick_firmware_receipt") return true;
      if (name === "pick_output_folder" || name === "pack_project" || name === "unpack_project"
          || name === "import_video" || name === "add_project_font" || name === "install_native_sdk") return true;
      if (name === "open_file") return !(payload && payload.path);
      if (name === "save_as") return !(payload && payload._picked_save_path);
      const lastUiState = getLastUiState();
      if (name === "save") return !(lastUiState && lastUiState.document_path) && !(payload && payload._picked_save_path);
      if (name === "set_asset_settings") return !!(payload && payload.import_font);
      return false;
    }

    // Start native pickers next to the open project instead of the last folder Windows used.
    function withDialogHints(name, payload) {
      const state = getLastUiState();
      const docPath = state && state.document_path ? String(state.document_path).replace(/\\/g, "/") : "";
      if (!docPath) return payload;
      const parts = docPath.split("/");
      const fileName = parts.pop() || "";
      const hinted = Object.assign({}, payload || {});
      if (!hinted.initial_dir) hinted.initial_dir = parts.join("/");
      if (name === "pack_project" && !hinted.initial_file) {
        hinted.initial_file = (fileName.replace(/\.json$/i, "") || "project") + ".lvglproj.zip";
      }
      return hinted;
    }

    function commandAsync(name, payload) {
      if (!isFileDialogCommand(name, payload)) {
        if (name === "firmware_commit") return commandClient.commandAsync(name, payload, { timeoutMs: 0 });
        if (/^(resource_(overview|trial|preview)|firmware_preview)$/.test(name)) {
          return commandClient.commandAsync(name, payload, { timeoutMs: 180000 });
        }
        return commandClient.commandAsync(name, payload);
      }
      payload = withDialogHints(name, payload);
      if (fileDialogActive) {
        return Promise.resolve({ ok: false, busy: true, cancelled: true, error: "已有文件对话框打开，请先完成或取消当前操作" });
      }
      fileDialogActive = true;
      const appEl = getAppElement();
      const prevInert = appEl ? !!appEl.inert : false;
      if (appEl) appEl.inert = true;
      // Native dialogs stay open as long as the user needs: wait for the host's
      // reply instead of reporting a spurious timeout while the dialog is still up.
      return Promise.resolve(commandClient.commandAsync(name, payload, { timeoutMs: 0 })).finally(() => {
        fileDialogActive = false;
        if (appEl) appEl.inert = prevInert;
      });
    }

    return {
      isFileDialogCommand,
      commandAsync,
      isFileDialogActive: () => fileDialogActive,
    };
  }

  return { createCommandDispatch };
});
