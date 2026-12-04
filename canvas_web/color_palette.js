/* The palette edits a local draft. Only Apply hands a value back to the inspector. */
(function (global) {
  "use strict";
  const byId = (id) => document.getElementById(id);
  const dialog = byId("color-palette");
  const tone = byId("color-tone");
  const marker = byId("color-marker");
  const hueSlider = byId("color-hue");
  const presets = byId("color-presets");
  const hexInput = byId("color-custom");
  const sample = byId("color-sample");
  const apply = byId("color-apply");
  let hue = 0, saturation = 0, brightness = 0;
  let draft = null; // null: no choice yet; "": explicitly restore the theme.
  let onApply;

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
    draft = color;
    apply.disabled = color === null;
    if (!keepTypedText) hexInput.value = color || "";
    hexInput.setAttribute("aria-invalid", String(color === null && !!hexInput.value));
    if (color) sample.style.setProperty("--swatch", color);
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
    const hex = hexInput.value.toUpperCase();
    const valid = /^#[0-9A-F]{6}$/.test(hex);
    if (valid) positionSpectrum(hex);
    render(valid ? hex : null, true);
  });

  for (const [name, color] of [
    ["白", "#FFFFFF"], ["浅灰", "#CBD5E1"], ["深灰", "#475569"], ["黑", "#000000"],
    ["红", "#EF4444"], ["橙", "#F97316"], ["琥珀", "#F59E0B"], ["黄", "#FACC15"],
    ["草绿", "#84CC16"], ["绿", "#22C55E"], ["青绿", "#14B8A6"], ["青", "#06B6D4"],
    ["蓝", "#3478C9"], ["靛蓝", "#6366F1"], ["紫", "#A855F7"], ["粉", "#EC4899"],
  ]) {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.color = color;
    button.style.setProperty("--swatch", color);
    button.title = name + " " + color;
    button.setAttribute("aria-label", button.title);
    button.addEventListener("click", () => {
      positionSpectrum(color);
      render(color);
    });
    presets.appendChild(button);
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
    open({ title, context, current, color }, commit) {
      onApply = commit;
      byId("color-palette-title").textContent = title + " · 色盘";
      byId("color-palette-context").textContent = context + " · 当前：" + current;
      byId("color-default").hidden = current === "主题默认";
      hexInput.placeholder = color ? "#RRGGBB" : current;
      hue = 0;
      positionSpectrum(color || "#3478C9");
      render(color);
      dialog.showModal();
      (presets.querySelector('[aria-pressed="true"]') || tone).focus();
    },
  };
})(window);
