(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.EditorExportDialog = api;
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";

  function createExportDialog(deps) {
    const $ = deps.$;
    const doc = deps.document || (typeof document !== "undefined" ? document : null);
    const OptionCtor = deps.Option || (typeof Option !== "undefined" ? Option : function (label, value) { return { label, value, text: label }; });
    const getLastUiState = deps.getLastUiState || (() => null);
    const getDslUserEdited = deps.getDslUserEdited || (() => false);
    const onDslSaved = deps.onDslSaved || (() => {});
    const flushPendingEdits = deps.flushPendingEdits || (async () => ({ ok: true, payload: {} }));
    const commandAsync = deps.commandAsync;
    const askConfirm = deps.askConfirm;
    const showToast = deps.showToast || (() => {});
    const openIssuesPanel = deps.openIssuesPanel || (() => {});
    const renderIssues = deps.renderIssues || (() => {});
    const getCompileFindings = deps.getCompileFindings || (() => []);
    const setCompileFindings = deps.setCompileFindings || (() => {});
    let preflightId = 0;

    function sdkOptions() {
      const lastUiState = getLastUiState();
      return (lastUiState?.lvgl_targets || []).map((release) => new OptionCtor(`LVGL ${release}`, release));
    }

    function checkSummary(result) {
      const scope = result.compile_scope?.summary;
      if (!scope) return "";
      const state = { passed: "预检通过", failed: "预检失败", unavailable: "预检不可用" }[result.compile_check] || "预检范围";
      return " · " + state + " · " + scope;
    }

    function reportSuccess(result, folder, quick = false) {
      const override = result.project_lvgl_release && result.project_lvgl_release !== result.lvgl_release
        ? `（工程为 ${result.project_lvgl_release}）` : "";
      let message = `已生成 LVGL ${result.lvgl_release} 源文件到 ${result.path || folder}${override}`;
      if (result.delivery_path) message += " · 复制目录 " + result.delivery_path;
      if (result.delivery_error) message += " · 复制目录未更新：" + result.delivery_error;
      message += checkSummary(result);
      if ($("status")) $("status").title = $("status").textContent = message;
      if (result.delivery_error) showToast(message, "error");
      else if (quick || result.delivery_path || result.compile_scope) showToast(message, "success");
    }

    async function generateProject() {
      const lastUiState = getLastUiState();
      const dialog = $("generate-target");
      if (dialog.open) return;
      if (!lastUiState?.lvgl_targets?.length) {
        const error = "正在加载工程版本，请稍后再生成";
        if ($("status")) $("status").textContent = error;
        return { ok: false, error };
      }
      const select = $("generate-lvgl");
      const boardSelect = $("generate-board");
      const boardHint = $("generate-board-hint");
      const dslUserEdited = getDslUserEdited();
      const current = dslUserEdited ? "沿用 DSL 草稿的版本" : `沿用工程版本（LVGL ${lastUiState.lvgl_release}）`;
      const remembered = (lastUiState && lastUiState.last_export_settings) || {};
      select.replaceChildren(new OptionCtor(current, ""), ...sdkOptions());
      select.value = lastUiState.lvgl_targets.includes(remembered.lvgl_release) ? remembered.lvgl_release : "";
      if ($("generate-compile")) $("generate-compile").checked = remembered.compile_check === true;
      const boardTargets = (lastUiState && lastUiState.board_targets) || [];
      if (boardSelect) {
        const prevBoard = [remembered.board_target, lastUiState.board_target, "generic_cmake"]
          .find(id => boardTargets.some(item => item.id === id));
        boardSelect.replaceChildren(...boardTargets.map((item) => new OptionCtor(item.label, item.id)));
        boardSelect.value = prevBoard || "";
      }
      const syncBoardHint = () => {
        if (!boardHint || !boardSelect) return;
        const found = boardTargets.find((item) => item.id === boardSelect.value);
        boardHint.textContent = found ? found.summary : "选择设备使用的 LVGL 版本与目标板集成脚手架。此选择仅用于本次生成，不修改工程或预览。";
      };
      syncBoardHint();
      if (boardSelect) boardSelect.addEventListener("change", syncBoardHint);
      dialog.returnValue = "";
      const closed = new Promise((resolve) => dialog.addEventListener("close", resolve, { once: true }));
      const proceed = $("generate-continue");
      const summary = $("generate-check");
      const findings = $("generate-findings");
      const changedProject = () => getLastUiState()?.document_open_revision !== lastUiState.document_open_revision;
      let sequence = 0;
      let checkedChoice = null;
      let checkedRevision;
      let compiling = null;
      function cancelCompilation() {
        if (compiling == null) return;
        // Never hold up dialog close, editing or a new check on clang.
        void commandAsync("cancel_preflight_export", { preflight_id: compiling });
        compiling = null;
      }
      async function checkTarget(compile = false) {
        cancelCompilation();
        const request = ++sequence;
        const choice = select.value;
        checkedChoice = null;
        proceed.disabled = true;
        summary.textContent = compile === true ? "正在用随包 clang 检查设备源码，可关闭此窗口继续编辑…" : "正在检查当前设计…";
        findings.replaceChildren();
        const flushed = await flushPendingEdits();
        if (request !== sequence || !dialog.open || changedProject()) return;
        const revision = getLastUiState()?.revision;
        const target = choice ? { lvgl_release: choice } : {};
        target.document_open_revision = lastUiState.document_open_revision;
        if (boardSelect?.value) target.board_target = boardSelect.value;
        if (compile === true && flushed.ok) {
          target.compile_check = true;
          target.preflight_id = compiling = ++preflightId;
        }
        const result = flushed.ok ? await commandAsync("preflight_export", { ...flushed.payload, ...target }) : flushed;
        if (request !== sequence || !dialog.open) return;
        compiling = null;
        if (changedProject()) return;
        const checked = result.revision ?? revision;
        if (result.cancelled || getLastUiState()?.revision > checked) {
          summary.textContent = "工程已修改或本次检查已取消，请重新检查";
          return;
        }
        if (!result.ok) {
          summary.textContent = "暂不能生成：" + result.error;
          return;
        }
        const errors = result.issues.filter((item) => item.level === "error");
        const warnings = result.issues.filter((item) => item.level === "warning");
        summary.textContent = `LVGL ${result.lvgl_release}：${errors.length ? "不能生成" : "可以生成"}（${errors.length} 个错误，${warnings.length} 个提醒）`;
        summary.textContent += checkSummary(result);
        if (result.compile_message) summary.textContent += " · " + result.compile_message;
        if (compile === true) {
          const cf = errors.filter((item) => item.stage === "compile");
          setCompileFindings(cf);
          if (cf.length) openIssuesPanel();
          renderIssues(result.issues);
        }
        for (const item of [...errors, ...warnings]) {
          const row = doc.createElement("li");
          const location = [item.page_id, item.widget_id].filter(Boolean).join(" / ");
          row.textContent = `${item.level === "error" ? "错误" : "提醒"}：${location ? location + "： " : ""}${item.message} `;
          if (location) {
            const locate = doc.createElement("button");
            locate.type = "button";
            locate.textContent = getDslUserEdited() ? "查看草稿" : "定位";
            locate.onclick = () => {
              dialog.close("locate");
              if (getDslUserEdited()) {
                doc.querySelector('.side-tabs[data-group="bottom"] [data-panel="dsl"]')?.click();
                $("dsl").focus();
              } else {
                commandAsync("focus_issue", item);
              }
            };
            row.appendChild(locate);
          }
          findings.appendChild(row);
        }
        if (!errors.length) {
          checkedChoice = choice;
          checkedRevision = checked;
          proceed.disabled = false;
        }
      }
      select.addEventListener("change", checkTarget);
      $("compile-preflight").onclick = () => checkTarget(true);
      boardSelect?.addEventListener("change", checkTarget);
      dialog.showModal();
      checkTarget();
      await closed;
      sequence++;
      cancelCompilation();
      $("compile-preflight").onclick = null;
      select.removeEventListener("change", checkTarget);
      boardSelect?.removeEventListener("change", checkTarget);
      if (boardSelect) boardSelect.removeEventListener("change", syncBoardHint);
      if (dialog.returnValue !== "continue" || checkedChoice !== select.value) return { ok: false, cancelled: true };
      const target = {
        ...($("generate-compile").checked ? { compile_check: true } : {}),
        ...(select.value ? { lvgl_release: select.value } : {}),
        ...(boardSelect?.value ? { board_target: boardSelect.value } : {}),
      };
      if (changedProject() || getLastUiState()?.revision > checkedRevision) return { ok: false, cancelled: true };
      const initialFolder = remembered.folder || lastUiState.last_generated_dir || "";
      const picked = await commandAsync("pick_output_folder", { initial_folder: initialFolder });
      if (!picked || picked.cancelled) {
        if ($("status")) $("status").textContent = "已取消生成";
        return { ok: false, cancelled: true };
      }
      if (picked.ok === false || !picked.folder) {
        if ($("status")) $("status").textContent = picked.error || "无法选择生成目录";
        return picked;
      }
      const flushed = await flushPendingEdits();
      if (!flushed.ok) return flushed;
      if (changedProject()) return { ok: false, cancelled: true };
      const exportRevision = getLastUiState()?.document_open_revision;
      if ($("status")) $("status").textContent = "正在生成到 " + picked.folder + "…";
      let result = await commandAsync("generate", { ...flushed.payload, ...target, folder: picked.folder });
      if (result && result.project_mismatch && typeof askConfirm === "function") {
        const owner = result.owner_project || "其他工程";
        const choice = await askConfirm(
          "确认接管输出目录",
          `目录 ${result.output_folder || picked.folder} 当前属于工程「${owner}」。是否接管该目录并覆盖生成？`,
          [
            { label: "取消", value: "cancel" },
            { label: "另选目录", value: "repick" },
            { label: "接管并生成", value: "takeover", primary: true },
          ],
        );
        if (changedProject()) return { ok: false, cancelled: true };
        if (choice === "takeover") {
          if ($("status")) $("status").textContent = "正在接管并生成到 " + picked.folder + "…";
          result = await commandAsync("generate", { ...flushed.payload, ...target, folder: picked.folder, takeover_output: true });
        } else if (choice === "repick") {
          return generateProject();
        } else {
          if ($("status")) $("status").textContent = "已取消生成";
          return { ok: false, cancelled: true };
        }
      }
      if (result && result.ok) {
        if (getCompileFindings().length) {
          setCompileFindings([]);
          renderIssues(getLastUiState()?.issues);
        }
        if (flushed.payload.dsl_text != null && $("dsl") && $("dsl").value === flushed.payload.dsl_text) {
          onDslSaved();
        }
        reportSuccess(result, picked.folder);
      } else if (result && result.error) {
        const failure = "生成失败：" + result.error + checkSummary(result);
        if ($("status")) $("status").title = $("status").textContent = failure;
        showToast(failure, "error");
      }
      if (result && result.open_issues && getLastUiState()?.document_open_revision === exportRevision) {
        openIssuesPanel();
        if (result.issues) {
          setCompileFindings(result.issues.filter((item) => item.stage === "compile"));
          renderIssues(result.issues);
        }
      }
      return result;
    }

    async function regenerateLast() {
      const lastUiState = getLastUiState();
      const remembered = (lastUiState && lastUiState.last_export_settings) || {};
      const folder = remembered.folder || "";
      if (!folder) return generateProject();
      const flushed = await flushPendingEdits();
      if (!flushed.ok) return flushed;
      const exportRevision = getLastUiState()?.document_open_revision;
      if (exportRevision !== lastUiState.document_open_revision) return { ok: false, cancelled: true };
      if ($("status")) $("status").textContent = "正在按上次设置生成到 " + folder + "…";
      let result = await commandAsync("regenerate_last", { ...flushed.payload });
      if (result && result.project_mismatch && typeof askConfirm === "function") {
        const owner = result.owner_project || "其他工程";
        const choice = await askConfirm(
          "确认接管输出目录",
          `目录 ${result.output_folder || folder} 当前属于工程「${owner}」。是否接管该目录并覆盖生成？`,
          [
            { label: "取消", value: "cancel" },
            { label: "另选目录", value: "repick" },
            { label: "接管并生成", value: "takeover", primary: true },
          ],
        );
        if (exportRevision !== getLastUiState()?.document_open_revision) return { ok: false, cancelled: true };
        if (choice === "takeover") {
          if ($("status")) $("status").textContent = "正在接管并生成到 " + folder + "…";
          result = await commandAsync("regenerate_last", { ...flushed.payload, takeover_output: true });
        } else if (choice === "repick") {
          return generateProject();
        } else {
          if ($("status")) $("status").textContent = "已取消生成";
          return { ok: false, cancelled: true };
        }
      } else if (result && result.needs_export_dialog) {
        if (result.project_mismatch && result.error) showToast(result.error, "error");
        return generateProject();
      }
      if (result && result.ok) {
        if (getCompileFindings().length) {
          setCompileFindings([]);
          renderIssues(getLastUiState()?.issues);
        }
        reportSuccess(result, folder, true);
      } else if (result && result.error) {
        const failure = "生成失败：" + result.error + checkSummary(result);
        if ($("status")) $("status").title = $("status").textContent = failure;
        showToast(failure, "error");
      }
      if (result && result.open_issues && getLastUiState()?.document_open_revision === exportRevision) {
        openIssuesPanel();
        if (result.issues) {
          setCompileFindings(result.issues.filter((item) => item.stage === "compile"));
          renderIssues(result.issues);
        }
      }
      return result;
    }

    return { sdkOptions, generateProject, regenerateLast };
  }

  /**
   * The generated file to show first: the source of the page being edited, else
   * the first page source, else the first hand-readable C file. Image and font
   * data under dependencies/ and the test support files come last.
   */
  function preferredCodeFile(names, page) {
    const list = Array.from(names || []);
    const readable = (name) => !name.startsWith("dependencies/") && !name.startsWith("test_support/");
    const pageSource = "pages/ui_page_" + String(page || "") + ".c";
    return (page && list.includes(pageSource) && pageSource)
      || list.find((name) => name.startsWith("pages/") && name.endsWith(".c"))
      || list.find((name) => readable(name) && name.endsWith(".c"))
      || list.find(readable)
      || list[0]
      || "";
  }

  return { createExportDialog, preferredCodeFile };
});
