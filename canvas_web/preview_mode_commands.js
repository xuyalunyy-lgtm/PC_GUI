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
    const askConfirm = deps.askConfirm || (async () => null);

    async function installNativeSdk(options) {
      const result = await commandAsync("install_native_sdk", options || {});
      if (result && result.checksum_missing) {
        const choice = await askConfirm(
          "未找到校验文件",
          "压缩包旁边没有同名的 .sha256 文件，无法确认它没有被改动。包内每个文件仍会按清单逐一校验。是否继续安装？",
          [{ label: "取消", value: "cancel" }, { label: "继续安装", value: "install", primary: true }],
        );
        if (choice !== "install") return { ok: false, cancelled: true };
        // Only the kernel's one-time grant for the archive it checked allows this.
        return installNativeSdk({ unverified_token: result.unverified_token });
      }
      if (result && result.ok) showToast("Native SDK 已安装，可以重新点击“原生验证”", "success");
      else if (result && result.error && !result.cancelled) showToast("安装 Native SDK 失败：" + result.error, "error");
      return result;
    }

    async function offerNativeSdkInstall() {
      const choice = await askConfirm(
        "需要安装 Native SDK",
        "基础版不带原生编译工具链。请选择与本版本配套的 Native SDK 离线包（LVGLGui-native-sdk-windows-x64.zip），安装到用户目录后即可原生验证。",
        [{ label: "以后再说", value: "later" }, { label: "选择离线包并安装…", value: "install", primary: true }],
      );
      return choice === "install" ? installNativeSdk() : { ok: false, cancelled: true };
    }

    let desiredPreviewMode = null;
    let previewModeAction = null;
    let nativePreviewActionPending = false;
    let nativeValidationPending = false;
    let simulatorStage = "idle";
    let simulatorSequence = null;
    let simulatorProject = null;
    let simulatorSnapshot = null;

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

    function showPreviewFeedback(state, message, native = false) {
      const label = $("preview-operation-status");
      if (label) {
        label.hidden = false;
        label.dataset.state = state;
        label.dataset.origin = native ? "native" : "canvas";
        label.textContent = message;
        label.title = message;
      }
    }

    function updatePreviewOperation(next) {
      if (!("simulator_stage" in next)) return;
      if (next.simulator_sequence != null && simulatorSequence != null && next.simulator_sequence < simulatorSequence) return;
      const snapshot = next.simulator_snapshot;
      if (snapshot && snapshot.document_open_revision !== next.document_open_revision) return;
      const switched = simulatorProject != null && simulatorProject !== next.document_open_revision;
      const ended = simulatorStage !== "idle" && next.simulator_stage === "idle";
      simulatorSequence = next.simulator_sequence ?? null;
      simulatorProject = next.document_open_revision;
      simulatorSnapshot = snapshot || null;
      simulatorStage = next.simulator_stage || "idle";
      const active = !["idle", "failed"].includes(simulatorStage);
      const button = $("btn-sim");
      if (button) {
        button.classList?.toggle("on", !!next.simulator_running);
        if (button.dataset) button.dataset.running = next.simulator_running ? "1" : "0";
        button.textContent = simulatorStage === "running" ? "停止原生验证" : active ? "取消原生验证" : "原生验证";
      }
      const version = $("native-validation-version");
      if (version) {
        version.hidden = !snapshot;
        version.dataset.stale = snapshot?.stale ? "1" : "0";
        const checked = snapshot ? `验证稿 r${snapshot.revision} · LVGL ${snapshot.lvgl_release}` : "";
        const message = snapshot?.stale ? `工程已修改，需重新验证 · ${checked} · 当前 r${next.revision}` : checked;
        if (version.textContent !== message) version.textContent = version.title = message;
      }
      if ($("btn-revalidate")) $("btn-revalidate").hidden = !snapshot?.stale;
      if (switched || ended) {
        nativeValidationPending = false;
        const label = $("preview-operation-status");
        if (label?.dataset.origin === "native") label.hidden = true;
      }
      if (!nativeValidationPending) return;
      if (simulatorStage === "failed") {
        nativeValidationPending = false;
        if (next.native_sdk_missing) {
          showPreviewFeedback("error", "原生验证需要先安装 Native SDK", true);
          void offerNativeSdkInstall();
        } else {
          showPreviewFeedback("error", "原生验证失败，请查看日志", true);
        }
      } else if (simulatorStage === "running") {
        nativeValidationPending = false;
        showPreviewFeedback("success", snapshot?.stale ? "旧稿验证窗口已启动" : "原生验证窗口已启动", true);
      } else if (active) {
        showPreviewFeedback("pending", simulatorStage === "building" ? "正在编译原生验证…" : "正在准备原生验证…", true);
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

    async function performNativePreviewAction(revalidate = false) {
      if (previewModeAction || nativePreviewActionPending) return { ok: false, blocked: true };
      if (revalidate && !simulatorSnapshot?.stale) return { ok: false, cancelled: true };
      const project = simulatorProject;
      const sequence = simulatorSequence;
      nativePreviewActionPending = true;
      onRefresh();
      const stopping = !revalidate && !["idle", "failed"].includes(simulatorStage);
      showPreviewFeedback("pending", stopping ? "正在停止原生验证…" : "正在应用编辑…", true);
      try {
        // Stopping a build must remain possible even with an invalid edit.
        const prepared = stopping ? { ok: true } : await preparePreviewEdits();
        if (project !== simulatorProject || sequence !== simulatorSequence) return { ok: false, cancelled: true };
        if (!prepared.ok) {
          reportEditFailure(prepared);
          showPreviewFeedback("error", prepared.error || "请先修正输入", true);
          return prepared;
        }
        if (!stopping) nativeValidationPending = true;
        const payload = {};
        if (project != null) payload.document_open_revision = project;
        if (sequence != null) payload.simulator_sequence = sequence;
        if (revalidate) payload.revalidate = true;
        if (!stopping && $("native-demo-data")?.checked === false) payload.demo_data = false;
        const result = await commandAsync(stopping ? "stop_simulator" : "start_simulator", payload);
        if (project !== simulatorProject || result.cancelled) {
          nativeValidationPending = false;
          return { ok: false, cancelled: true };
        }
        if (!result.ok) {
          nativeValidationPending = false;
          reportEditFailure(result);
          showPreviewFeedback("error", result.error || "操作失败，请重试", true);
          showToast(result.error || "原生验证启动失败", "error");
        } else if (stopping) {
          nativeValidationPending = false;
          showPreviewFeedback("success", "原生验证已停止", true);
        }
        return result;
      } catch (error) {
        nativeValidationPending = false;
        const result = { ok: false, error: String(error && error.message || error) };
        showPreviewFeedback("error", result.error, true);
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
      canRevalidate: () => !!simulatorSnapshot?.stale && !nativePreviewActionPending && !previewModeAction,
      installNativeSdk,
      offerNativeSdkInstall,
      canSwitchMode,
      isPreviewModePending: () => !!previewModeAction,
      getSimulatorStage: () => simulatorStage,
    };
  }

  /**
   * What the status bar does with the preview feedback shown next to the status line.
   * The same sentence is shown once. A finished (success) feedback is dropped when a
   * newer, different status line arrives, but not before it was readable for
   * minVisibleMs. Errors and progress stay until the next action replaces them.
   */
  function feedbackDisplay({ hidden, state, sameText, statusIsNewer, ageMs, minVisibleMs = 4000 }) {
    const keep = { duplicate: false, hide: false, recheckInMs: 0 };
    if (hidden) return keep;
    if (sameText) return { ...keep, duplicate: true };
    if (state !== "success" || !statusIsNewer) return keep;
    const remaining = minVisibleMs - ageMs;
    return remaining <= 0 ? { ...keep, hide: true } : { ...keep, recheckInMs: remaining };
  }

  return { createPreviewModeController, feedbackDisplay };
});
