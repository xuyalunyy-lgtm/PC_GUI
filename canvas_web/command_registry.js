/* Shared editor actions: buttons, keyboard shortcuts and the command palette. */
(function (global) {
  "use strict";

  function matchesShortcut(event, shortcut) {
    const parts = shortcut.toLowerCase().split("+");
    const key = parts.pop();
    return String(event.key || "").toLowerCase() === key &&
      !!(event.ctrlKey || event.metaKey) === parts.includes("ctrl") &&
      (key === "?" || !!event.shiftKey === parts.includes("shift")) && !!event.altKey === parts.includes("alt");
  }

  function create(definitions, options) {
    const entries = new Map(definitions.map((entry) => [entry.id, entry]));
    const pending = new Map();
    const listeners = new Set();
    const adapter = options || {};
    function notify() { listeners.forEach((listener) => listener()); }
    function get(id) {
      const entry = entries.get(id);
      if (!entry) return null;
      const reason = entry.unavailable ? entry.unavailable() : "";
      return {
        id: id,
        label: typeof entry.label === "function" ? entry.label() : entry.label,
        description: typeof entry.description === "function" ? entry.description() : entry.description || "",
        shortcut: (entry.shortcuts || []).join(" / "),
        keywords: entry.keywords || "",
        busy: pending.has(id),
        enabled: !reason && (entry.repeatable || !pending.has(id)) && (!entry.enabled || !!entry.enabled()),
        reason: reason,
      };
    }
    const registry = {
      get: get,
      list: () => definitions.filter((entry) => entry.palette !== false).map((entry) => get(entry.id)),
      search: (query) => searchEntries(registry.list(), query),
      refresh: notify,
      subscribe: (listener) => { listeners.add(listener); return () => listeners.delete(listener); },
      matchKey: function (event) {
        if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return null;
        const target = event.target;
        const editing = target && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));
        const entry = definitions.find((item) => (!editing || item.allowInInput) &&
          (item.shortcuts || []).some((shortcut) => matchesShortcut(event, shortcut)));
        return entry ? get(entry.id) : null;
      },
      execute: function (id) {
        // Most commands share a duplicate execution. Mode requests must
        // register every intent, including run → design → run.
        const entry = entries.get(id);
        if (pending.has(id) && !entry.repeatable) return pending.get(id);
        if (!entry || !get(id).enabled) return Promise.resolve({ ok: false, blocked: true });
        const operation = Promise.resolve().then(() => entry.run()).then((result) => {
          return result == null ? { ok: true } : result;
        }).catch((error) => ({ ok: false, error: String(error && error.message || error) })).then((result) => {
          if (adapter.onResult) adapter.onResult(result, id);
          return result;
        }).finally(() => {
          if (pending.get(id) === operation) { pending.delete(id); notify(); }
        });
        pending.set(id, operation);
        notify();
        return operation;
      },
    };
    return registry;
  }

  const segmenter = typeof Intl.Segmenter === "function" ? new Intl.Segmenter("zh", { granularity: "word" }) : null;
  const questionWords = new Set(["怎么", "如何", "让", "把", "给", "在", "的", "时", "后", "我", "想", "要", "一个", "可以", "吗"]);

  function searchEntries(entries, query) {
    const normalize = (text) => String(text || "").normalize("NFKC").toLowerCase().trim();
    const phrase = normalize(query);
    if (!phrase) return entries;
    const words = phrase.split(/\s+/);
    const chineseWords = segmenter && /\p{Script=Han}/u.test(phrase)
      ? Array.from(segmenter.segment(phrase)).filter((word) => word.isWordLike && !questionWords.has(word.segment)).map((word) => word.segment)
      : [];
    const matches = [];
    for (const entry of entries) {
      const label = normalize(entry.label);
      const aliases = normalize([entry.id, entry.keywords, entry.shortcut].join(" "));
      const text = [label, aliases, normalize(entry.description)].join(" ");
      let rank = 3;
      if (!words.every((word) => text.includes(word))) {
        if (chineseWords.length < 2 || !chineseWords.every((word) => text.includes(word))) continue;
        rank = chineseWords.every((word) => label.includes(word)) ? 3 : 4;
      }
      if (label === phrase || entry.id === phrase) rank = 0;
      else if (label.includes(phrase)) rank = 1;
      else if (aliases.includes(phrase)) rank = 2;
      matches.push({ entry, rank });
    }
    return matches.sort((a, b) => a.rank - b.rank).map((match) => match.entry);
  }

  function bindPalette(palette, registry) {
    const input = palette.querySelector("input");
    const host = palette.querySelector(".command-items");
    const guidance = palette.querySelector(".command-guidance");
    const doc = palette.ownerDocument;
    let active = 0;
    let previousFocus = null;
    let rows = [];
    let previousResults = "";
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-controls", "command-palette-items");
    host.id = "command-palette-items";
    host.setAttribute("role", "listbox");
    host.setAttribute("aria-label", "功能、控件与命令");

    function select(index) {
      if (!rows.length) { input.removeAttribute("aria-activedescendant"); return; }
      active = Math.max(0, Math.min(rows.length - 1, index));
      rows.forEach((row, position) => {
        row.classList.toggle("active", position === active);
        row.setAttribute("aria-selected", String(position === active));
      });
      input.setAttribute("aria-activedescendant", rows[active].id);
      rows[active].scrollIntoView({ block: "nearest" });
    }

    function close(restoreFocus = true) {
      palette.hidden = true;
      input.setAttribute("aria-expanded", "false");
      if (restoreFocus && previousFocus?.isConnected) previousFocus.focus();
    }

    function render(reset = false) {
      const entries = registry.search(input.value);
      const signature = JSON.stringify(entries);
      if (!reset && previousResults === signature) return;
      previousResults = signature;
      const selectedId = rows[active] && rows[active].dataset.commandId;
      host.replaceChildren();
      const first = entries[0];
      guidance.textContent = input.value.trim() && first?.reason ? first.label + "：" + first.reason : "";
      guidance.hidden = !guidance.textContent;
      rows = entries.filter((entry) => entry.enabled || entry.busy).map((entry) => {
        const button = doc.createElement("button");
        button.type = "button";
        button.id = "command-option-" + entry.id;
        button.dataset.commandId = entry.id;
        button.setAttribute("role", "option");
        button.tabIndex = -1;
        button.disabled = !entry.enabled;
        const name = doc.createElement("span");
        name.textContent = entry.label + (entry.busy ? "（处理中）" : "");
        const shortcut = doc.createElement("kbd");
        shortcut.textContent = entry.shortcut;
        button.append(name, shortcut);
        if (entry.description) {
          const detail = doc.createElement("small");
          detail.textContent = entry.description;
          button.appendChild(detail);
        }
        button.addEventListener("click", () => { close(); void registry.execute(entry.id); });
        host.appendChild(button);
        return button;
      });
      if (!rows.length && guidance.hidden) {
        const empty = doc.createElement("p");
        empty.className = "command-empty";
        empty.textContent = "没有找到相关功能。试试「自动排列」「跳转页面」或控件名；查页面名或控件 ID 请用左侧搜索。";
        host.appendChild(empty);
      }
      const index = rows.findIndex((row) => row.dataset.commandId === selectedId);
      select(index < 0 ? 0 : index);
    }

    function resetResults() { active = 0; rows = []; render(true); }
    input.addEventListener("input", resetResults);
    palette.addEventListener("focusout", (event) => {
      if (!palette.hidden && event.relatedTarget && !palette.contains(event.relatedTarget)) close(false);
    });
    palette.addEventListener("keydown", (event) => {
      if (event.isComposing || event.keyCode === 229) return;
      if (event.key !== "Escape" && event.target !== input) return;
      if (!["ArrowDown", "ArrowUp", "Enter", "Escape"].includes(event.key)) return;
      event.preventDefault();
      event.stopPropagation();
      if (event.key === "Escape") close();
      else if (event.key === "ArrowDown") select((active + 1) % Math.max(1, rows.length));
      else if (event.key === "ArrowUp") select((active + rows.length - 1) % Math.max(1, rows.length));
      else if (rows[active] && !rows[active].disabled) rows[active].click();
    });
    registry.subscribe(() => { if (!palette.hidden) render(); });
    return {
      open: function () {
        if (palette.hidden) previousFocus = doc.activeElement;
        input.value = "";
        palette.hidden = false;
        input.setAttribute("aria-expanded", "true");
        resetResults();
        input.focus();
      },
      close: close,
    };
  }

  global.CommandRegistry = { create: create, bindPalette: bindPalette };
})(window);
