/* The palette edits a local draft. Only Apply hands a value back to the inspector. */
(function (global) {
  "use strict";
  const byId = (id) => document.getElementById(id);
  const dialog = byId("color-palette");
  const tone = byId("color-tone");
  const marker = byId("color-marker");
  const hueSlider = byId("color-hue");
  const presets = byId("color-presets");
  const projectList = byId("color-project-list");
  const more = byId("color-project-more");
  const projectButtons = new Map();
  let projectColors = [];
  const hexInput = byId("color-custom");
  const sample = byId("color-sample");
  const apply = byId("color-apply");
  let hue = 0, saturation = 0, brightness = 0;
  let draft = null; // null: no choice yet; "": explicitly restore the theme.
  let onApply;
  let currentProject;

  function resolveColor(color, project) {
    if (!color) return null;
    if (/^#[\da-f]{6}$/i.test(color)) return color.toUpperCase();
    if (!color.startsWith("$") || !Object.hasOwn(project?.design_tokens || {}, color.slice(1))) return null;
    const key = color.slice(1), theme = project.default_theme || Object.keys(project.themes || {})[0];
    return project.themes?.[theme]?.[key] ?? project.design_tokens[key];
  }

  function positionSpectrum(hex) {
    const [red, green, blue] = hex.slice(1).match(/../g).map((part) => parseInt(part, 16) / 255);
    brightness = Math.max(red, green, blue);
    const chroma = brightness - Math.min(red, green, blue);
    saturation = brightness ? chroma / brightness : 0;
    if (chroma) {
      let sector;
      if (brightness === red) sector = (green - blue) / chroma;
      else if (brightness === green) sector = (blue - red) / chroma + 2;
      else sector = (red - green) / chroma + 4;
      hue = (sector * 60 + 360) % 360;
    }
  }

  function spectrumHex() {
    const chroma = brightness * saturation;
    const middle = chroma * (1 - Math.abs(hue / 60 % 2 - 1));
    const sectors = [[chroma, middle, 0], [middle, chroma, 0], [0, chroma, middle],
      [0, middle, chroma], [middle, 0, chroma], [chroma, 0, middle]];
    const rgb = sectors[Math.floor(hue / 60) % 6];
    return "#" + rgb.map((channel) => Math.round((brightness - chroma + channel) * 255)
      .toString(16).padStart(2, "0")).join("").toUpperCase();
  }

  function render(color, keepTypedText = false) {
    projectButtons.get(draft)?.setAttribute("aria-pressed", "false");
    draft = color;
    projectButtons.get(color)?.setAttribute("aria-pressed", "true");
    apply.disabled = color === null;
    if (!keepTypedText) hexInput.value = color || "";
    hexInput.setAttribute("aria-invalid", String(color === null && !!hexInput.value));
    if (color) sample.style.setProperty("--swatch", resolveColor(color, currentProject));
    else sample.style.removeProperty("--swatch");
    for (const button of presets.children) {
      button.setAttribute("aria-pressed", String(button.dataset.color === color));
    }
    dialog.style.setProperty("--hue", String(hue));
    hueSlider.value = hue;
    hueSlider.setAttribute("aria-valuetext", Math.round(hue) + "°");
    marker.style.left = saturation * 100 + "%";
    marker.style.top = (1 - brightness) * 100 + "%";
    marker.hidden = !color;
    tone.setAttribute("aria-valuenow", Math.round(saturation * 100));
    tone.setAttribute("aria-valuetext", `饱和度 ${Math.round(saturation * 100)}%，亮度 ${Math.round(brightness * 100)}%`);
  }

  const clamp = (value) => Math.max(0, Math.min(1, value));
  function pickTone(event) {
    const bounds = tone.getBoundingClientRect();
    saturation = clamp((event.clientX - bounds.left) / bounds.width);
    brightness = clamp(1 - (event.clientY - bounds.top) / bounds.height);
    render(spectrumHex());
  }
  tone.addEventListener("pointerdown", (event) => {
    if (!event.isPrimary || event.button !== 0) return;
    tone.setPointerCapture(event.pointerId);
    pickTone(event);
  });
  tone.addEventListener("pointermove", (event) => {
    if (tone.hasPointerCapture(event.pointerId)) pickTone(event);
  });
  tone.addEventListener("keydown", (event) => {
    const step = event.shiftKey ? 0.1 : 0.01;
    switch (event.key) {
      case "ArrowLeft": saturation = clamp(saturation - step); break;
      case "ArrowRight": saturation = clamp(saturation + step); break;
      case "ArrowUp": brightness = clamp(brightness + step); break;
      case "ArrowDown": brightness = clamp(brightness - step); break;
      case "Home": saturation = 0; break;
      case "End": saturation = 1; break;
      default: return;
    }
    event.preventDefault();
    render(spectrumHex());
  });
  hueSlider.addEventListener("input", () => {
    hue = hueSlider.valueAsNumber;
    render(spectrumHex());
  });
  hexInput.addEventListener("input", () => {
    const value = hexInput.value.trim(), hex = resolveColor(value, currentProject);
    if (hex) positionSpectrum(hex);
    render(hex ? (value.startsWith("$") ? value : hex) : null, true);
  });

  function makeSwatch(color, label) {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.color = color;
    button.style.setProperty("--swatch", resolveColor(color, currentProject));
    button.title = label + " " + color;
    button.setAttribute("aria-label", button.title);
    return button;
  }

  function collectProjectColors(project, recent) {
    if (!project) return [];
    const used = new Set(Object.keys(project.design_tokens || {}).map(key => "$" + key));
    function collectStyle(style) {
      for (const [key, value] of Object.entries(style || {})) {
        if (key.endsWith("_color") && typeof value === "string" && /^#[0-9a-f]{6}$/i.test(value)) {
          used.add(value.toUpperCase());
        }
      }
    }
    collectStyle(project.screen);
    collectStyle(project.style);
    for (const scope of [...(project.pages || [project]), ...(project.components || [])]) {
      collectStyle(scope.style);
      for (const widget of scope.widgets || []) {
        collectStyle(widget.style);
        if (Array.isArray(widget.styles)) {
          for (const rule of widget.styles) collectStyle(rule?.props);
        }
      }
    }
    return [...new Set([...recent.filter((color) => used.has(color)), ...used])];
  }

  function showProjectSwatches(expanded) {
    byId("color-project-section").hidden = projectColors.length === 0;
    more.hidden = projectColors.length <= 8;
    more.textContent = expanded ? "收起" : `全部 ${projectColors.length} 色`;
    more.setAttribute("aria-expanded", String(expanded));
    projectButtons.clear();
    const fragment = document.createDocumentFragment();
    for (const color of expanded ? projectColors : projectColors.slice(0, 8)) {
      const button = makeSwatch(color, "本工程用色");
      button.setAttribute("aria-pressed", String(color === draft));
      projectButtons.set(color, button);
      fragment.appendChild(button);
    }
    projectList.replaceChildren(fragment);
    projectList.scrollTop = 0;
  }
  more.addEventListener("click", () => showProjectSwatches(more.getAttribute("aria-expanded") !== "true"));
  dialog.addEventListener("click", (event) => {
    const swatch = event.target.closest("button[data-color]");
    if (!swatch) return;
    positionSpectrum(resolveColor(swatch.dataset.color, currentProject));
    render(swatch.dataset.color);
  });

  for (const [name, color] of [
    ["白", "#FFFFFF"], ["浅灰", "#CBD5E1"], ["深灰", "#475569"], ["黑", "#000000"],
    ["红", "#EF4444"], ["橙", "#F97316"], ["琥珀", "#F59E0B"], ["黄", "#FACC15"],
    ["草绿", "#84CC16"], ["绿", "#22C55E"], ["青绿", "#14B8A6"], ["青", "#06B6D4"],
    ["蓝", "#3478C9"], ["靛蓝", "#6366F1"], ["紫", "#A855F7"], ["粉", "#EC4899"],
  ]) {
    presets.appendChild(makeSwatch(color, name));
  }
  byId("color-default").addEventListener("click", () => {
    hexInput.placeholder = "主题默认";
    render("");
  });
  byId("color-cancel").addEventListener("click", () => dialog.close());
  apply.addEventListener("click", () => {
    if (!dialog.open || draft === null) return;
    dialog.close();
    onApply(draft);
  });

  global.EditorColorPalette = {
    resolveColor,
    open({ title, context, current, color, project, recentColors }, commit) {
      onApply = commit;
      currentProject = project;
      byId("color-palette-title").textContent = title + " · 色盘";
      byId("color-palette-context").textContent = context + " · 当前：" + current;
      byId("color-default").hidden = current === "主题默认";
      hexInput.placeholder = color ? "#RRGGBB / $令牌" : current;
      hue = 0;
      positionSpectrum(resolveColor(color, project) || "#3478C9");
      projectColors = collectProjectColors(project, recentColors);
      showProjectSwatches(false);
      render(color);
      dialog.showModal();
      (projectButtons.get(color) || presets.querySelector('[aria-pressed="true"]') || tone).focus();
    },
  };
})(window);
