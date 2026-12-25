// Definition references and the optional first-project walkthrough share the
// normal editor commands. Neither path writes project data directly.
(function (global) {
  "use strict";

  function step(guide, state, widget) {
    if (!guide || state.document_open_revision !== guide.document_open_revision || !widget) return null;
    if (state.run_mode || state.edit_scope || state.current_page !== guide.page) return { hidden: true };
    if (widget.x === guide.x && widget.y === guide.y) {
      return { action: "select", label: "重新选中按钮", hint: "2/4 拖动「保存参数」按钮，或用方向键移动它。" };
    }
    if (!state.document_path || state.dirty) {
      return { action: "save", label: "保存工程", hint: "3/4 保存为自己的 JSON 工程，内置示例会保留。" };
    }
    if (guide.exported === state.revision) {
      return { action: "done", label: "完成", hint: "4/4 已生成 C 源文件。可在输出目录查看页面代码和接入说明。" };
    }
    return { action: "generate", label: "导出 C", hint: "4/4 选择输出目录，再确认生成。此步骤无需 Native SDK。" };
  }

  function create({ $, state, snapshot, send, execute, flush, notify }) {
    const dialog = $("component-locations");
    const list = $("component-location-list");
    const more = $("component-location-more");
    const info = $("component-location-info");
    const next = $("starter-next");
    let guide = null, context = null, offset = 0;

    function syncGuide(current) {
      if (!guide) return;
      const widget = current.selected_widget?.id === guide.id && current.current_page === guide.page && !current.edit_scope
        ? current.selected_widget
        : snapshot()?.pages?.find(p => p.name === guide.page)?.widgets?.find(w => w.id === guide.id);
      const result = current.command_result;
      if (result?.command === "generate" && result.ok && !result.cancelled &&
          result.revision === current.revision && !current.dirty) guide.exported = current.revision;
      const item = step(guide, current, widget);
      if (!item) return finish();
      $("starter-guide").hidden = !!item.hidden;
      if (item.hidden) return;
      if (next.dataset.action !== item.action) {
        next.dataset.action = item.action;
        next.textContent = item.label;
        $("starter-hint").textContent = item.hint;
      }
    }

    function finish() {
      guide = null;
      $("starter-guide").hidden = true;
    }
    $("starter-close").addEventListener("click", finish);
    next.addEventListener("click", async () => {
      if (!guide || next.disabled) return;
      const action = next.dataset.action;
      if (action === "done") return finish();
      next.disabled = true;
      try {
        if (action === "select") {
          await send("focus_issue", { page_id: guide.page, widget_id: guide.id });
        } else {
          const active = guide;
          const result = await execute(action);
          if (action === "generate" && result?.ok && !result.cancelled && guide === active &&
              result.revision === state().revision && !state().dirty) {
            guide.exported = state().revision;
          }
        }
        syncGuide(state());
      } finally {
        next.disabled = false;
      }
    });

    async function locations() {
      const request = context;
      const start = offset;
      more.disabled = true;
      const result = await send("component_locations", { ...request, offset: start });
      if (!dialog.open || context !== request) return;
      more.disabled = false;
      if (!result?.ok) {
        info.textContent = result?.error || "无法读取引用位置。请重新打开列表。";
        return;
      }
      info.textContent = "选择位置会退出定义编辑，选中页面上的最外层实例。" +
        (result.cycle ? "已跳过循环引用，请检查组件定义。" : "");
      const buttons = result.rows.map((row, index) => {
        const li = document.createElement("li");
        const button = document.createElement("button");
        const page = document.createElement("strong");
        const path = document.createElement("span");
        page.textContent = row.page;
        path.textContent = row.path.join(" › ");
        button.type = "button";
        button.dataset.page = row.page;
        button.dataset.widget = row.widget;
        button.append(page, path);
        button.addEventListener("click", async () => {
          if (request !== context || button.disabled) return;
          button.disabled = true;
          const focus = await send("focus_issue", { ...request, offset: start + index,
            page_id: row.page, widget_id: row.widget, path: row.path });
          button.disabled = false;
          if (!focus?.ok) info.textContent = focus?.error || "无法定位此实例。";
          else {
            dialog.close();
            await execute("focus");
            notify("已定位 " + [row.page, ...row.path].join(" › "), "success");
          }
        });
        li.append(button);
        list.append(li);
        return button;
      });
      offset = result.next_offset;
      more.hidden = offset == null;
      buttons[0]?.focus();
    }

    $("component-impact").addEventListener("click", async () => {
      if (!(await flush())?.ok) return;
      const current = state();
      if (!current.component_impact || current.run_mode || dialog.open) return;
      context = { definition: current.component_impact.definition, revision: current.revision,
        document_open_revision: current.document_open_revision };
      offset = 0;
      list.replaceChildren();
      info.textContent = "正在查找引用位置…";
      $("component-location-title").textContent = context.definition + " · " + $("component-impact").textContent;
      more.hidden = true;
      dialog.showModal();
      await locations();
    });
    more.addEventListener("click", locations);
    dialog.addEventListener("close", () => { context = null; });

    return {
      start(data) { guide = { ...data }; syncGuide(state()); },
      welcome(current) {
        const desktop = current.desktop_file_io !== false;
        const source = current.editor_edition === "source";
        const edition = source ? "源码版" : current.editor_edition === "full" ? "完整版" : "Windows 基础版";
        $("welcome-edition").textContent = edition + " · LVGL 8.4 / 9.5 · 本机离线预览";
        $("welcome-guide").disabled = !desktop;
        $("welcome-guide-note").textContent = desktop ? "无需安装 Native SDK。可随时结束引导，保留修改。" :
          "浏览器调试模式仅支持下载 JSON。请用桌面编辑器完成 C 导出。";
        $("welcome-sdk").hidden = !desktop || current.editor_edition === "full";
        $("welcome-sdk-description").textContent = source
          ? "源码轻量启动使用 -EditorOnly。需要在本机编译模拟器时，再准备原生工具链。"
          : current.editor_edition === "full" ? "已包含本机编译模拟器所需的 Native SDK。"
            : "只有本机编译模拟器需要 Native SDK。请使用与基础版配套的 ZIP 离线包。";
      },
      sync(current, previous) {
        syncGuide(current);
        const usage = current.component_impact;
        if (previous && !usage && !previous.component_impact) return;
        const button = $("component-impact");
        button.hidden = !usage || current.run_mode;
        if (dialog.open && (!usage || context?.definition !== usage.definition ||
            current.document_open_revision !== context?.document_open_revision || current.run_mode)) dialog.close();
        if (button.hidden) return;
        const text = "影响 " + usage.page_count + " 个页面 · " + usage.instance_count + " 个实例";
        if (button.textContent !== text) button.textContent = text;
        button.disabled = !usage.instance_count;
        button.title = button.disabled ? "当前没有页面使用这个组件" : "查看引用位置，定位到页面实例";
      },
    };
  }

  global.WorkspaceGuidance = { create, step };
})(typeof window === "undefined" ? module.exports : window);
