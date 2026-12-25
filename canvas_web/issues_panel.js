(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.EditorIssuesPanel = api;
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";

  function createIssuesPanel(deps) {
    const $ = deps.$;
    const doc = deps.document || (typeof document !== "undefined" ? document : null);
    const getLastUiState = deps.getLastUiState || (() => null);
    const isConfirmOpen = deps.isConfirmOpen || (() => false);
    const askConfirm = deps.askConfirm;
    const commandAsync = deps.commandAsync;
    const normalizeIssueLevel = deps.normalizeIssueLevel || ((item) => String((item && item.level) || "info").toLowerCase());
    const getIssueFilter = deps.getIssueFilter || (() => ({ error: true, warning: true, info: true }));
    const openIssuesPanel = deps.openIssuesPanel || (() => {});
    const onLatestIssues = deps.onLatestIssues || (() => {});
    let legacyAssetMigrationPending = false;
    // The list the #issues rows were drawn from by the latest renderIssues call;
    // null when that call drew no rows (drawer hidden, or rendering failed).
    let renderedIssues = null;

    function renderLegacyAssets(state) {
      const panel = $("legacy-assets");
      const list = $("legacy-assets-list");
      const button = $("btn-migrate-legacy-assets");
      const assets = (state && state.legacy_assets) || [];
      panel.hidden = !assets.length;
      button.hidden = !state || state.desktop_file_io !== true || !state.asset_context_token;
      button.disabled = legacyAssetMigrationPending;
      list.replaceChildren(...assets.map(({ asset, source, locations }) => {
        const row = doc.createElement("li");
        const name = doc.createElement("strong");
        name.textContent = asset;
        const detail = doc.createElement("div");
        detail.className = "issue-meta";
        const refs = (locations || []).map(({ scope, widget_id }) => `${scope} / ${widget_id}`);
        detail.textContent = source + (refs.length ? " · " + refs.join("、") : "");
        row.append(name, detail);
        return row;
      }));
    }

    async function migrateLegacyAssets() {
      const state = getLastUiState();
      if (legacyAssetMigrationPending || isConfirmOpen() || !state || state.desktop_file_io !== true
          || !state.asset_context_token || !state.legacy_assets?.length) return;
      const token = state.asset_context_token;
      const base_revision = state.revision;
      const confirmed = state.legacy_assets.map(({ asset, source, digest }) => ({ asset, source, digest }));
      legacyAssetMigrationPending = true;
      $("btn-migrate-legacy-assets").disabled = true;
      try {
        const choice = await askConfirm(
          "迁入共享资源",
          "将以下资源复制到当前工程，不会修改共享目录中的原文件：\n" + confirmed.map(({ asset, source }) => `${asset} ← ${source}`).join("\n"),
          [{ label: "取消", value: "cancel" }, { label: "确认迁入", value: "migrate", primary: true }]
        );
        if (choice !== "migrate") return;
        const result = await commandAsync("migrate_legacy_assets", { base_revision, token, confirmed });
        if (!result.ok) $("status").textContent = "资源迁入失败：" + (result.error || result.message || "请检查当前工程后重试");
      } finally {
        legacyAssetMigrationPending = false;
        $("btn-migrate-legacy-assets").disabled = false;
      }
    }

    function renderIssues(list) {
      const latestIssues = Array.isArray(list) ? list : [];
      onLatestIssues(latestIssues);
      renderedIssues = null;
      const host = $("issues");
      try {
        const counts = { error: 0, warning: 0, info: 0 };
        latestIssues.forEach((item) => {
          const level = normalizeIssueLevel(item);
          if (counts[level] != null) counts[level] += 1;
        });
        if ($("issue-count-error")) $("issue-count-error").textContent = String(counts.error);
        if ($("issue-count-warning")) $("issue-count-warning").textContent = String(counts.warning);
        if ($("issue-count-info")) $("issue-count-info").textContent = String(counts.info);
        const total = counts.error + counts.warning + counts.info;
        const severity = counts.error ? "error" : counts.warning ? "warning" : "info";
        const breakdown = `错误 ${counts.error}，警告 ${counts.warning}，信息 ${counts.info}`;
        for (const badge of doc.querySelectorAll(".issue-count")) {
          badge.textContent = String(total);
          badge.dataset.severity = severity;
          badge.title = breakdown;
          badge.parentElement.setAttribute("aria-label", `问题 ${total}：${breakdown}`);
        }
        const drawer = $("bottom-drawer");
        if (!host || (drawer && drawer.hidden)) return;
        host.innerHTML = "";
        const issueFilter = getIssueFilter();
        latestIssues.forEach((item) => {
          const level = normalizeIssueLevel(item);
          if (!issueFilter[level]) return;
          const li = doc.createElement("li");
          li.className = "level-" + level;
          const title = doc.createElement("div");
          title.textContent = (item.level_zh || level) + ": " + (item.message || "");
          li.appendChild(title);
          const meta = doc.createElement("span");
          meta.className = "issue-meta";
          const bits = [];
          if (item.page_id) bits.push("页面 " + item.page_id);
          if (item.widget_id) bits.push("控件 " + item.widget_id);
          if (item.property) bits.push("属性 " + item.property);
          if (item.dsl_path) bits.push(item.dsl_path);
          if (item.code) bits.push(item.code);
          meta.textContent = bits.join(" · ");
          li.appendChild(meta);
          li.addEventListener("click", () => {
            commandAsync("focus_issue", {
              page_id: item.page_id || "",
              widget_id: item.widget_id || "",
              property: item.property || "",
              dsl_path: item.dsl_path || "",
            }).then((result) => {
              openIssuesPanel();
              if (result && result.focus_property) {
                const input = $("props") && $("props").elements[result.focus_property];
                if (input) {
                  input.focus();
                  input.scrollIntoView({ block: "nearest" });
                }
              } else if (item.dsl_path && !(result && result.widget_id)) {
                const tab = doc.querySelector('.side-tabs[data-group="bottom"] [data-panel="dsl"]');
                if (tab) tab.click();
              }
            });
          });
          host.appendChild(li);
        });
        renderedIssues = latestIssues;
      } catch (err) {
        host.innerHTML = "";
        const li = doc.createElement("li");
        li.textContent = "问题列表渲染失败: " + (err && err.message ? err.message : err);
        host.appendChild(li);
      }
    }

    // Rebuilds the rows unless they already show exactly this list, so a new
    // revision with an unchanged list costs nothing. Extra rows (compile
    // findings) always rebuild.
    function refreshIssues(issues, extra) {
      if (!Array.isArray(issues)) return;
      if (extra && extra.length) renderIssues([...issues, ...extra]);
      else if (renderedIssues !== issues) renderIssues(issues);
    }

    return { renderLegacyAssets, migrateLegacyAssets, renderIssues, refreshIssues };
  }

  return { createIssuesPanel };
});
