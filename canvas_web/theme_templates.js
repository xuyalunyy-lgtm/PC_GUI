/* LVGL project themes and reusable widget groups shown in the editor. */
"use strict";
window.createThemeTemplates = function ({
  $, commandAsync, preparePreviewEdits, closeAddWidget, workbenchIcon, WIDGET_ICONS, getState,
}) {

  let themeApplyScope = "page";
  let cachedThemePresets = [];
  let cachedCompositeTemplates = [];

  function setThemeApplyScope(scope) {
    themeApplyScope = scope === "project" ? "project" : "page";
    document.querySelectorAll("[data-theme-scope]").forEach((btn) => {
      const active = btn.dataset.themeScope === themeApplyScope;
      btn.classList.toggle("on", active);
      btn.setAttribute("aria-pressed", String(active));
    });
  }

  // One switch, shown in both theme dialogs: replace manual colours too, or keep them (default).
  function overwriteCustomColors() {
    return !!document.querySelector("[data-theme-overwrite]:checked");
  }

  async function applyLvglTheme(themeId, scope) {
    const targetScope = scope || themeApplyScope;
    const prepared = await preparePreviewEdits();
    if (!prepared.ok) return prepared;
    return commandAsync("apply_theme", { theme_id: themeId, scope: targetScope, overwrite_custom: overwriteCustomColors() });
  }

  async function insertCompositeTemplate(templateId) {
    const prepared = await preparePreviewEdits();
    if (!prepared.ok) return prepared;
    closeAddWidget(false);
    return commandAsync("insert_template", { template_id: templateId });
  }

  function renderThemePresets(next) {
    if (Array.isArray(next.theme_presets) && next.theme_presets.length) {
      cachedThemePresets = next.theme_presets;
    }
    const activeId = String(next.active_theme || "");
    const hosts = [$("page-theme-list"), $("theme-presets-dialog-list")].filter(Boolean);
    hosts.forEach((host) => {
      if (!host.dataset.ready && cachedThemePresets.length) {
        host.textContent = "";
        cachedThemePresets.forEach((preset) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "theme-card";
          btn.dataset.themeId = preset.id;
          const swatches = document.createElement("span");
          swatches.className = "theme-swatches";
          swatches.setAttribute("aria-hidden", "true");
          (preset.swatches || []).forEach((hex) => {
            const dot = document.createElement("i");
            dot.style.background = hex;
            swatches.appendChild(dot);
          });
          const body = document.createElement("span");
          body.className = "theme-card-body";
          const title = document.createElement("strong");
          title.textContent = preset.name;
          const desc = document.createElement("small");
          desc.textContent = preset.summary;
          body.append(title, desc);
          btn.append(swatches, body);
          btn.addEventListener("click", () => { void applyLvglTheme(preset.id); });
          host.appendChild(btn);
        });
        host.dataset.ready = "1";
      }
      host.querySelectorAll("button.theme-card").forEach((btn) => {
        const isActive = !!activeId && btn.dataset.themeId === activeId;
        btn.classList.toggle("is-active", isActive);
        btn.setAttribute("aria-pressed", String(isActive));
      });
    });
  }

  function renderCompositeTemplates(next) {
    if (Array.isArray(next.composite_templates) && next.composite_templates.length) {
      cachedCompositeTemplates = next.composite_templates;
    }
    const host = $("template-bar");
    if (!host || host.dataset.ready || !cachedCompositeTemplates.length) return;
    host.textContent = "";
    const group = document.createElement("div");
    group.className = "type-group template-group";
    const heading = document.createElement("h3");
    heading.textContent = "组合模板";
    group.appendChild(heading);
    const chips = document.createElement("div");
    chips.className = "template-chips";
    cachedCompositeTemplates.forEach((item) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.dataset.template = item.id;
      btn.dataset.category = item.category || "layout";
      btn.title = item.summary || item.name;
      btn.append(workbenchIcon(WIDGET_ICONS[item.icon] || "container"));
      const textWrap = document.createElement("span");
      textWrap.className = "template-chip-text";
      const label = document.createElement("strong");
      label.textContent = item.name;
      const summary = document.createElement("small");
      summary.textContent = item.summary;
      textWrap.append(label, summary);
      btn.appendChild(textWrap);
      btn.addEventListener("click", () => { void insertCompositeTemplate(item.id); });
      chips.appendChild(btn);
    });
    group.appendChild(chips);
    host.appendChild(group);
    host.dataset.ready = "1";
  }

  function openThemePresetsDialog() {
    const dialog = $("theme-presets-dialog");
    if (!dialog) return;
    renderThemePresets(getState() || {});
    if (!dialog.open) dialog.showModal();
  }

  document.querySelectorAll("[data-theme-scope]").forEach((btn) => {
    btn.addEventListener("click", () => setThemeApplyScope(btn.dataset.themeScope));
  });
  document.querySelectorAll("[data-theme-overwrite]").forEach((box) => {
    box.addEventListener("change", () => {
      document.querySelectorAll("[data-theme-overwrite]").forEach((other) => { other.checked = box.checked; });
    });
  });
  $("theme-presets-open")?.addEventListener("click", () => openThemePresetsDialog());
  $("theme-presets-close")?.addEventListener("click", () => $("theme-presets-dialog")?.close());
  $("theme-presets-done")?.addEventListener("click", () => $("theme-presets-dialog")?.close());

  return {
    renderThemePresets, renderCompositeTemplates, openThemePresetsDialog, applyLvglTheme, insertCompositeTemplate,
  };
};
