/* Shared editor actions: buttons, keyboard shortcuts and the command palette. */
(function (global) {
  "use strict";

  function matchesShortcut(event, shortcut) {
    const parts = shortcut.toLowerCase().split("+");
    const key = parts.pop();
    return String(event.key || "").toLowerCase() === key &&
      !!(event.ctrlKey || event.metaKey) === parts.includes("ctrl") &&
      !!event.shiftKey === parts.includes("shift") && !!event.altKey === parts.includes("alt");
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
      return {
        id: id,
        label: typeof entry.label === "function" ? entry.label() : entry.label,
        shortcut: (entry.shortcuts || []).join(" / "),
        keywords: entry.keywords || "",
        busy: pending.has(id),
        enabled: (!!entry.repeatable || !pending.has(id)) && (!entry.enabled || !!entry.enabled()),
      };
    }
    const registry = {
      get: get,
      list: () => definitions.filter((entry) => entry.palette !== false).map((entry) => get(entry.id)),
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

  function bindPalette(palette, registry) {
    const input = palette.querySelector("input");
    const host = palette.querySelector(".command-items");
    const doc = palette.ownerDocument;
    let active = 0;
    let previousFocus = null;
    let rows = [];
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-controls", "command-palette-items");
    host.id = "command-palette-items";
    host.setAttribute("role", "listbox");
    host.setAttribute("aria-label", "编辑器命令");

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

    function close() {
      palette.hidden = true;
      input.setAttribute("aria-expanded", "false");
      if (previousFocus && previousFocus.isConnected && previousFocus.focus) previousFocus.focus();
    }

    function render() {
      const selectedId = rows[active] && rows[active].dataset.commandId;
      const query = String(input.value || "").trim().toLowerCase();
      host.replaceChildren();
      rows = registry.list().filter((entry) =>
        !query || (entry.label + " " + entry.id + " " + entry.keywords).toLowerCase().includes(query)
      ).map((entry) => {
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
        button.addEventListener("click", () => { close(); void registry.execute(entry.id); });
        host.appendChild(button);
        return button;
      });
      if (!rows.length) {
        const empty = doc.createElement("p");
        empty.className = "command-empty";
        empty.textContent = "没有匹配的命令";
        host.appendChild(empty);
      }
      const index = rows.findIndex((row) => row.dataset.commandId === selectedId);
      select(index < 0 ? 0 : index);
    }

    input.addEventListener("input", () => { active = 0; rows = []; render(); });
    palette.addEventListener("keydown", (event) => {
      if (event.isComposing || event.keyCode === 229) return;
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
        active = 0;
        rows = [];
        palette.hidden = false;
        input.setAttribute("aria-expanded", "true");
        render();
        input.focus();
      },
      close: close,
    };
  }

  global.CommandRegistry = { create: create, bindPalette: bindPalette };
})(window);
