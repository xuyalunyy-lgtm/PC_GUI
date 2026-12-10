(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.EditorPreviewMode = api;
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";

  function createPreviewModeController(deps) {
    const $ = deps.$;
    const flushPendingEdits = deps.flushPendingEdits;
    const commandAsync = deps.commandAsync;
    const showToast = deps.showToast || (() => {});
    const openBottomDrawer = deps.openBottomDrawer || (() => {});
    const showProperties = deps.showProperties || (() => {});
    const onDslFlushed = deps.onDslFlushed || (() => {});
    const onRefresh = deps.onRefresh || (() => {});

    let desiredPreviewMode = null;
    let previewModeAction = null;
    let nativePreviewActionPending = false;
    let nativeValidationPending = false;
    let simulatorStage = "idle";

    function reportEditFailure(result) {
      const message = result.error || "属性提交失败";
      if ($("status")) $("status").textContent = message;
      if (result.severity === "error" || result.dsl_error || result.conflict) showToast(message, "error");
      if (result.dsl_error) {
        void openBottomDrawer("dsl");
        if ($("dsl")) $("dsl").focus();
        return;
      }
      const propsForm = $("props");
      const invalid = propsForm && propsForm.querySelector ? propsForm.querySelector('[aria-invalid="true"]') : null;
      if (invalid) {
        showProperties();
        for (let parent = invalid.parentElement; parent; parent = parent.parentElement) {
          if (parent.tagName === "DETAILS") parent.open = true;
        }
        invalid.focus();
        invalid.scrollIntoView({ block: "nearest" });
      }
    }

    function showPreviewFeedback(state, message) {
      const label = $("preview-operation-status");
      if (label) {
        label.hidden = false;
        label.dataset.state = state;
        label.textContent = message;
        label.title = message;
      }
    }

    function updatePreviewOperation(next) {
      if (!("simulator_stage" in next)) return;
      simulatorStage = next.simulator_stage || "idle";
      const active = !["idle", "failed"].includes(simulatorStage);
      if ($("btn-sim")) {
        $("btn-sim").textContent = simulatorStage === "running" ? "停止原生验证" : active ? "取消原生验证" : "原生验证";
      }
      if (!nativeValidationPending) return;
      if (simulatorStage === "failed") {
        nativeValidationPending = false;
        showPreviewFeedback("error", "原生验证失败，请查看日志");
      } else if (simulatorStage === "running") {
        nativeValidationPending = false;
        showPreviewFeedback("success", "原生验证窗口已启动");
      } else if (active) {
        showPreviewFeedback("pending", simulatorStage === "building" ? "正在编译原生验证…" : "正在准备原生验证…");
      }
    }

    async function preparePreviewEdits() {
      const flushed = await flushPendingEdits();
      if (!flushed.ok) return flushed;
      if (!flushed.payload.dsl_user_edited) return flushed;
      const text = flushed.payload.dsl_text;
      if (!String(text || "").trim()) return { ok: false, dsl_error: true, error: "DSL 不能为空" };
      const result = await commandAsync("flush_edits", flushed.payload);
      if (result.ok) {
        if ($("dsl") && $("dsl").value !== text) return { ok: false, dsl_error: true, error: "DSL 已继续修改，请重新预览" };
        onDslFlushed();
      }
      return result;
    }

    async function applyPreviewMode() {
      showPreviewFeedback("pending", "正在应用编辑…");
      try {
        let result;
        while (true) {
          const prepared = await preparePreviewEdits();
          if (!prepared.ok) {
            reportEditFailure(prepared);
            showPreviewFeedback("error", prepared.error || "请先修正输入");
            return prepared;
          }
          const kind = desiredPreviewMode;
          result = await commandAsync("set_run_mode", { run: kind === "run" });
          // Do not display completion for a mode the user has already left.
          if (kind !== desiredPreviewMode) continue;
          if (!result.ok) {
            reportEditFailure(result);
            showPreviewFeedback("error", result.error || "操作失败，请重试");
          } else {
            showPreviewFeedback("success", kind === "run" ? "交互预览已开启，可操作画布控件" : "已返回编辑，可选择和调整控件");
          }
          return result;
        }
      } catch (error) {
        const result = { ok: false, error: String(error && error.message || error) };
        showPreviewFeedback("error", result.error);
        return result;
      }
    }

    async function performNativePreviewAction() {
      if (previewModeAction || nativePreviewActionPending) return { ok: false, blocked: true };
      nativePreviewActionPending = true;
      onRefresh();
      const stopping = !["idle", "failed"].includes(simulatorStage);
      showPreviewFeedback("pending", stopping ? "正在停止原生验证…" : "正在应用编辑…");
      try {
        // Stopping a build must remain possible even with an invalid edit.
        const prepared = stopping ? { ok: true } : await preparePreviewEdits();
        if (!prepared.ok) {
          reportEditFailure(prepared);
          showPreviewFeedback("error", prepared.error || "请先修正输入");
          return prepared;
        }
        if (!stopping) nativeValidationPending = true;
        const result = await commandAsync(stopping ? "stop_simulator" : "start_simulator", {});
        if (!result.ok) {
          nativeValidationPending = false;
          reportEditFailure(result);
          showPreviewFeedback("error", result.error || "操作失败，请重试");
          showToast(result.error || "原生验证启动失败", "error");
        } else if (stopping) {
          nativeValidationPending = false;
          showPreviewFeedback("success", "原生验证已停止");
        }
        return result;
      } catch (error) {
        nativeValidationPending = false;
        const result = { ok: false, error: String(error && error.message || error) };
        showPreviewFeedback("error", result.error);
        return result;
      } finally {
        nativePreviewActionPending = false;
        onRefresh();
      }
    }

    function performPreviewAction(kind) {
      if (kind === "native") return performNativePreviewAction();
      if (nativePreviewActionPending) return { ok: false, blocked: true };
      desiredPreviewMode = kind;
      if (!previewModeAction) {
        previewModeAction = applyPreviewMode().finally(() => {
          previewModeAction = null;
          onRefresh();
        });
        onRefresh();
      }
      return previewModeAction;
    }

    function canSwitchMode() {
      return !nativePreviewActionPending;
    }

    return {
      reportEditFailure,
      showPreviewFeedback,
      updatePreviewOperation,
      preparePreviewEdits,
      performPreviewAction,
      performNativePreviewAction,
      canSwitchMode,
      isPreviewModePending: () => !!previewModeAction,
      getSimulatorStage: () => simulatorStage,
    };
  }

  return { createPreviewModeController };
});
