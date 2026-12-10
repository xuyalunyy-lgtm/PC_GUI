/* Built-in LVGL LV_SYMBOL_* icon catalog & searchable inspector picker. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.EditorSymbolPicker = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const LVGL_SYMBOLS = [
    { macro: "LV_SYMBOL_OK", char: "\uf00c", glyph: "✓", label: "确认 / 勾选", category: "status" },
    { macro: "LV_SYMBOL_CLOSE", char: "\uf00d", glyph: "✕", label: "关闭 / 取消", category: "status" },
    { macro: "LV_SYMBOL_WARNING", char: "\uf071", glyph: "⚠", label: "警告", category: "status" },
    { macro: "LV_SYMBOL_BELL", char: "\uf0f3", glyph: "🔔", label: "通知 / 提醒", category: "status" },
    { macro: "LV_SYMBOL_POWER", char: "\uf011", glyph: "⏻", label: "电源", category: "power" },
    { macro: "LV_SYMBOL_CHARGE", char: "\uf0e7", glyph: "⚡", label: "充电", category: "power" },
    { macro: "LV_SYMBOL_BATTERY_FULL", char: "\uf240", glyph: "🔋", label: "满电", category: "power" },
    { macro: "LV_SYMBOL_BATTERY_3", char: "\uf241", glyph: "75%", label: "电量 75%", category: "power" },
    { macro: "LV_SYMBOL_BATTERY_2", char: "\uf242", glyph: "50%", label: "电量 50%", category: "power" },
    { macro: "LV_SYMBOL_BATTERY_1", char: "\uf243", glyph: "25%", label: "电量 25%", category: "power" },
    { macro: "LV_SYMBOL_BATTERY_EMPTY", char: "\uf244", glyph: "🪫", label: "低电量", category: "power" },
    { macro: "LV_SYMBOL_WIFI", char: "\uf1eb", glyph: "WiFi", label: "Wi-Fi", category: "connect" },
    { macro: "LV_SYMBOL_BLUETOOTH", char: "\uf293", glyph: "BT", label: "蓝牙", category: "connect" },
    { macro: "LV_SYMBOL_USB", char: "\uf287", glyph: "USB", label: "USB", category: "connect" },
    { macro: "LV_SYMBOL_GPS", char: "\uf124", glyph: "GPS", label: "定位 / GPS", category: "connect" },
    { macro: "LV_SYMBOL_SD_CARD", char: "\uf7c2", glyph: "SD", label: "SD 卡", category: "connect" },
    { macro: "LV_SYMBOL_HOME", char: "\uf015", glyph: "⌂", label: "主页", category: "nav" },
    { macro: "LV_SYMBOL_SETTINGS", char: "\uf013", glyph: "⚙", label: "设置", category: "nav" },
    { macro: "LV_SYMBOL_LEFT", char: "\uf053", glyph: "‹", label: "返回 / 左", category: "nav" },
    { macro: "LV_SYMBOL_RIGHT", char: "\uf054", glyph: "›", label: "前进 / 右", category: "nav" },
    { macro: "LV_SYMBOL_UP", char: "\uf077", glyph: "⌃", label: "向上", category: "nav" },
    { macro: "LV_SYMBOL_DOWN", char: "\uf078", glyph: "⌄", label: "向下", category: "nav" },
    { macro: "LV_SYMBOL_REFRESH", char: "\uf021", glyph: "↻", label: "刷新", category: "action" },
    { macro: "LV_SYMBOL_PLUS", char: "\uf067", glyph: "+", label: "增加 / +", category: "action" },
    { macro: "LV_SYMBOL_MINUS", char: "\uf068", glyph: "−", label: "减少 / -", category: "action" },
    { macro: "LV_SYMBOL_EDIT", char: "\uf304", glyph: "✎", label: "编辑", category: "action" },
    { macro: "LV_SYMBOL_TRASH", char: "\uf2ed", glyph: "🗑", label: "删除", category: "action" },
    { macro: "LV_SYMBOL_SAVE", char: "\uf0c7", glyph: "💾", label: "保存", category: "action" },
    { macro: "LV_SYMBOL_DOWNLOAD", char: "\uf019", glyph: "↓", label: "下载", category: "action" },
    { macro: "LV_SYMBOL_EYE_OPEN", char: "\uf06e", glyph: "👁", label: "显示", category: "action" },
    { macro: "LV_SYMBOL_EYE_CLOSE", char: "\uf070", glyph: "⊘", label: "隐藏", category: "action" },
    { macro: "LV_SYMBOL_PLAY", char: "\uf04b", glyph: "▶", label: "播放", category: "media" },
    { macro: "LV_SYMBOL_PAUSE", char: "\uf04c", glyph: "⏸", label: "暂停", category: "media" },
    { macro: "LV_SYMBOL_STOP", char: "\uf04d", glyph: "■", label: "停止", category: "media" },
    { macro: "LV_SYMBOL_PREV", char: "\uf048", glyph: "⏮", label: "上一曲", category: "media" },
    { macro: "LV_SYMBOL_NEXT", char: "\uf051", glyph: "⏭", label: "下一曲", category: "media" },
    { macro: "LV_SYMBOL_LOOP", char: "\uf079", glyph: "🔁", label: "循环", category: "media" },
    { macro: "LV_SYMBOL_VOLUME_MAX", char: "\uf028", glyph: "🔊", label: "音量大", category: "media" },
    { macro: "LV_SYMBOL_VOLUME_MID", char: "\uf027", glyph: "🔉", label: "音量中", category: "media" },
    { macro: "LV_SYMBOL_MUTE", char: "\uf026", glyph: "🔇", label: "静音", category: "media" },
  ];

  function filterSymbols(query) {
    const q = String(query || "").trim().toLowerCase();
    if (!q) return LVGL_SYMBOLS.slice();
    return LVGL_SYMBOLS.filter((item) =>
      `${item.macro} ${item.label} ${item.category}`.toLowerCase().includes(q)
    );
  }

  function insertSymbolIntoText(text, symbolChar, selStart, selEnd) {
    const raw = String(text || "");
    const start = Number.isInteger(selStart) && selStart >= 0 ? Math.min(selStart, raw.length) : raw.length;
    const end = Number.isInteger(selEnd) && selEnd >= start ? Math.min(selEnd, raw.length) : start;
    const next = raw.slice(0, start) + symbolChar + raw.slice(end);
    return { text: next, cursor: start + symbolChar.length };
  }

  function mountSymbolPicker({ button, popover, searchInput, grid, textInput }) {
    if (!button || !popover || !grid || !textInput) return;

    function render(q) {
      const items = filterSymbols(q);
      const frag = document.createDocumentFragment();
      items.forEach((item) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "symbol-picker-item";
        btn.title = `${item.label} (${item.macro})`;
        btn.dataset.macro = item.macro;
        btn.innerHTML = `<span class="sym-glyph">${item.glyph}</span><span class="sym-name">${item.label}</span>`;
        btn.addEventListener("click", () => {
          const res = insertSymbolIntoText(textInput.value, item.char, textInput.selectionStart, textInput.selectionEnd);
          textInput.value = res.text;
          try { textInput.setSelectionRange(res.cursor, res.cursor); } catch (_err) { /* ignore */ }
          textInput.dispatchEvent(new Event("input", { bubbles: true }));
          textInput.dispatchEvent(new Event("change", { bubbles: true }));
          popover.hidden = true;
          textInput.focus();
        });
        frag.appendChild(btn);
      });
      grid.replaceChildren(frag);
    }

    button.addEventListener("click", (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      popover.hidden = !popover.hidden;
      if (!popover.hidden) {
        if (searchInput) searchInput.value = "";
        render("");
        if (searchInput) searchInput.focus();
      }
    });

    if (searchInput) {
      searchInput.addEventListener("input", () => render(searchInput.value));
    }

    document.addEventListener("click", (ev) => {
      if (!popover.hidden && !popover.contains(ev.target) && ev.target !== button) {
        popover.hidden = true;
      }
    });
  }

  return {
    LVGL_SYMBOLS,
    filterSymbols,
    insertSymbolIntoText,
    mountSymbolPicker,
  };
});
