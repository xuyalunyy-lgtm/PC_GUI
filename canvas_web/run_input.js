/* Run-mode input for the LVGL WASM preview.
 *
 * Pointer, keyboard and encoder input goes to the preview runtime; the widget
 * events LVGL reports back are batched into run intents for the editor kernel.
 * app.js owns the preview frames and decides when input is allowed; this
 * module owns the input state between a press and its release.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.CanvasRunInput = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // Widgets whose value the encoder edits in place after Enter.
  const ENCODER_EDIT_KINDS = ["slider", "arc", "spinbox", "dropdown", "roller"];

  function mapDomKeyToLvgl(ev, KEY) {
    if (!KEY) return 0;
    if (ev.key === "ArrowUp") return KEY.UP;
    if (ev.key === "ArrowDown") return KEY.DOWN;
    if (ev.key === "ArrowLeft") return KEY.LEFT;
    if (ev.key === "ArrowRight") return KEY.RIGHT;
    if (ev.key === "Enter") return KEY.ENTER;
    if (ev.key === "Backspace") return KEY.BACKSPACE;
    if (ev.key === "Escape") return KEY.ESC;
    if (ev.key === "Tab") return ev.shiftKey ? KEY.PREV : KEY.NEXT;
    if (ev.key === "Home") return KEY.HOME;
    if (ev.key === "End") return KEY.END;
    if (ev.key === "Delete") return KEY.DEL;
    if (ev.key && ev.key.length === 1) return ev.key.charCodeAt(0);
    return 0;
  }

  /**
   * host supplies what only the preview owner knows:
   *   runtime()        the LvglPreviewRuntime instance, or null before start
   *   lvgl()           the LvglPreviewRuntime class (LV_EVENT, LV_KEY), if loaded
   *   paintedFrame()   the frame on screen, or null
   *   canUseInput()    whether that frame may receive run input now
   *   resume()         apply a program that was held back during input
   *   bridge()         CanvasBridgeClient
   *   encoderToggle    the "encoder mode" checkbox, or null
   *   setFocusedWidget(id, editing)
   *   dialogOpen()     whether a modal dialog has the keyboard
   */
  function create(host) {
    let pointer = null;
    let inputSequence = 0;
    let valueSequence = 0;
    let pressedKey = 0;
    let encoderHost = null, encoderId = "", encoderEdit = null;
    const toggle = host.encoderToggle;

    function highlightEncoder() {
      encoderId = host.runtime()?.focusedId() || "";
      host.setFocusedWidget(encoderId, encoderEdit !== null);
    }

    function syncEncoder(frame) {
      const runtime = host.runtime();
      if (!toggle?.checked || !frame?.target.runMode || !runtime?.host) return;
      if (encoderHost !== runtime.host) {
        runtime.setFocusChain(frame.program, encoderId);
        encoderHost = runtime.host;
      }
      highlightEncoder();
    }

    function finishEncoderEdit(commit) {
      if (!encoderEdit) return;
      const { id, value, host: editedHost } = encoderEdit;
      encoderEdit = null;
      const runtime = host.runtime();
      if (editedHost !== runtime?.host) return;
      const current = runtime.getValue(id);
      runtime.setEncoderEditing(false, commit ? null : value);
      if (commit && current !== value && host.canUseInput()) {
        sendBatch([{ id, event: "value_changed", value: current }], host.paintedFrame().target);
      }
      highlightEncoder();
      host.resume();
    }

    function sendBatch(batch, target) {
      if (!batch.length) return;
      const bridge = host.bridge();
      inputSequence = Math.max(inputSequence, bridge.options.run_input_sequence ?? 0) + 1;
      if (batch.some((event) => event.event === "value_changed")) valueSequence = inputSequence;
      bridge.intent({
        type: "event", source: "wasm", events: batch, sequence: inputSequence,
        page: target.page, document_revision: target.documentRevision,
        lvgl_release: target.release,
        resource_scope: target.resourceScope, run_epoch: target.runEpoch,
      });
    }

    function dispatchEvents(events, frame) {
      const bridge = host.bridge();
      // LVGL also emits focus/value events while constructing or updating its
      // preview objects. Design-mode rendering must not become a run intent.
      if (!bridge || !bridge.options || !bridge.options.run_mode) return;
      const lvgl = host.lvgl();
      const LV = lvgl && lvgl.LV_EVENT;
      if (!LV || !events || !events.length) return;
      const eventNames = {
        [LV.PRESSED]: "pressed",
        [LV.CLICKED]: "clicked",
        [LV.RELEASED]: "released",
        [LV.FOCUSED]: "focused",
        [LV.DEFOCUSED]: "defocused",
        [LV.VALUE_CHANGED]: "value_changed",
      };
      const runtime = host.runtime();
      const batch = [];
      for (const event of events) {
        if (event.generation !== frame.generation) continue;
        if (event.overlayRoute) { batch.push({event: "overlay_route", page: event.overlayRoute}); continue; }
        const id = String(event.id || "");
        if (!id) continue;
        const code = Number(event.code);
        const eventName = eventNames[code];
        if (!eventName) continue;
        // Numeric LVGL events carry their value directly. Textarea edits need
        // one bounded read from the active WASM object; otherwise the next
        // PreviewProgram refresh would restore the document's initial text.
        let value = Number(event.value) || 0;
        if (eventName === "value_changed" && runtime && typeof runtime.getText === "function") {
          const text = runtime.getText(id);
          if (text != null) value = text;
        }
        const row = { id, event: eventName, value };
        if (toggle?.checked && (eventName === "focused" || eventName === "defocused")) highlightEncoder();
        if (encoderEdit?.id === id && eventName === "value_changed") continue;
        if (pointer && eventName === "value_changed" && typeof value === "number") {
          pointer.pendingValues.set(id, row);
          continue;
        }
        if (pointer && (eventName === "released" || eventName === "clicked")) {
          batch.push(...pointer.pendingValues.values());
          pointer.pendingValues.clear();
        }
        batch.push(row);
      }
      sendBatch(batch, frame.target);
    }

    function cancel(pointerOnly = false) {
      pointer = null;
      if (!pointerOnly && encoderEdit) finishEncoderEdit(false);
      if (!pointerOnly) pressedKey = 0;
      host.runtime()?.cancelInput(pointerOnly);
    }

    function cancelPointer() {
      cancel(true);
      host.resume();
    }

    /** The page, document or run session changed: drop all input state. */
    function resetContext(sequence) {
      cancel();
      encoderHost = null;
      encoderId = "";
      host.setFocusedWidget("", false);
      inputSequence = sequence;
      valueSequence = 0;
    }

    function forwardPointer(ev, phase, pt) {
      if (phase === "down") {
        if (pointer || !host.canUseInput()) return false;
        if (encoderEdit) finishEncoderEdit(false);
        pointer = { id: ev.pointerId, host: host.runtime().host, moved: false, pendingValues: new Map() };
      } else if (!pointer || (ev && ev.pointerId !== pointer.id)) {
        return false;
      }
      const runtime = host.runtime();
      if (!host.canUseInput() || runtime.host !== pointer.host) {
        cancelPointer();
        return false;
      }
      // The frame loop samples moves. Read the last move before release even
      // when the browser delivers both between two animation frames.
      if (phase === "up" && pointer.moved) runtime.flushInput();
      runtime.setPointer(Math.round(pt.x), Math.round(pt.y), phase !== "up");
      if (phase === "move") {
        pointer.moved = true;
        return true;
      }
      runtime.flushInput();
      if (phase === "up") {
        sendBatch(Array.from(pointer.pendingValues.values()), host.paintedFrame().target);
        pointer = null;
        host.resume();
      }
      return true;
    }

    function onKeyDown(ev) {
      if (!host.canUseInput()) return;
      if (ev.isComposing || ev.ctrlKey || ev.altKey || ev.metaKey || host.dialogOpen() ||
          (ev.target !== toggle && (ev.target?.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(ev.target?.tagName)))) return;
      const runtime = host.runtime();
      const KEY = host.lvgl()?.LV_KEY;
      let key = mapDomKeyToLvgl(ev, KEY);
      if (toggle?.checked) {
        const frame = host.paintedFrame();
        syncEncoder(frame);
        const activate = ev.key === "Enter" || ev.key === " ";
        if (activate && ev.repeat) { ev.preventDefault(); return; }
        if (encoderEdit && (activate || ev.key === "Escape" || ev.key === "Tab")) {
          finishEncoderEdit(activate);
          if (ev.key !== "Tab") { ev.preventDefault(); return; }
        } else if (activate) {
          const kind = frame.program.ops.find(op => op.op === "create" && op.object_id === encoderId)?.kind;
          if (ENCODER_EDIT_KINDS.includes(kind)) {
            encoderEdit = { id: encoderId, value: runtime.getValue(encoderId), host: runtime.host };
            runtime.setEncoderEditing(true);
            highlightEncoder();
            ev.preventDefault();
            return;
          }
          key = KEY.ENTER;
        }
        if (!encoderEdit && (ev.key === "ArrowLeft" || ev.key === "ArrowRight")) {
          key = ev.key === "ArrowLeft" ? KEY.PREV : KEY.NEXT;
        }
      }
      if (!key) return;
      runtime.setKey(key, true);
      pressedKey = key;
      runtime.flushInput();
      if (toggle?.checked) highlightEncoder();
      ev.preventDefault();
    }

    function onKeyUp(ev) {
      if (!host.canUseInput()) return;
      const runtime = host.runtime();
      let key = mapDomKeyToLvgl(ev, host.lvgl()?.LV_KEY);
      if (toggle?.checked && [" ", "ArrowLeft", "ArrowRight"].includes(ev.key)) key = pressedKey;
      if (!key || key !== pressedKey) return;
      runtime.setKey(key, false);
      pressedKey = 0;
      runtime.flushInput();
      host.resume();
    }

    function onEncoderToggle() {
      if (toggle.checked) syncEncoder(host.paintedFrame());
      else {
        finishEncoderEdit(false);
        encoderHost = null;
        host.setFocusedWidget("", false);
      }
    }

    /** Listen for keys on `target` (the window) and for the encoder toggle. */
    function bind(target) {
      if (toggle) toggle.onchange = onEncoderToggle;
      target.addEventListener("keydown", onKeyDown);
      target.addEventListener("keyup", onKeyUp);
    }

    return {
      bind,
      dispatchEvents,
      forwardPointer,
      cancel,
      cancelPointer,
      resetContext,
      syncEncoder,
      /** True between a press and its release, or while the encoder edits a value. */
      busy: () => !!(pointer || encoderEdit),
      /** Sequence of the last value the user changed in LVGL; older programs must not overwrite it. */
      valueSequence: () => valueSequence,
    };
  }

  return { create, mapDomKeyToLvgl };
});
