(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.EditorStagePan = api;
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";

  function attachStagePan(options) {
    const stageWrap = options && options.stageWrap;
    const win = (options && options.targetWindow) || (typeof window !== "undefined" ? window : null);
    if (!stageWrap) return { isSpaceHeld: () => false };
    let spaceHeld = false;
    let canvasPan = null;
    if (win && typeof win.addEventListener === "function") {
      win.addEventListener("keydown", (ev) => { if (ev.code === "Space" && !ev.repeat) spaceHeld = true; });
      win.addEventListener("keyup", (ev) => { if (ev.code === "Space") spaceHeld = false; });
    }
    stageWrap.addEventListener("pointerdown", (ev) => {
      if (ev.button !== 1 && !(ev.button === 0 && spaceHeld)) return;
      // Synthetic events have no active browser pointer to capture. Real
      // input still uses capture, and capture failures remain observable.
      if (ev.isTrusted) stageWrap.setPointerCapture(ev.pointerId);
      canvasPan = { x: ev.clientX, y: ev.clientY, left: stageWrap.scrollLeft, top: stageWrap.scrollTop };
      stageWrap.classList.add("is-panning");
      ev.preventDefault();
      ev.stopPropagation();
    }, true);
    stageWrap.addEventListener("pointermove", (ev) => {
      if (!canvasPan) return;
      stageWrap.scrollLeft = canvasPan.left - (ev.clientX - canvasPan.x);
      stageWrap.scrollTop = canvasPan.top - (ev.clientY - canvasPan.y);
      ev.preventDefault();
    });
    stageWrap.addEventListener("pointerup", () => {
      canvasPan = null;
      stageWrap.classList.remove("is-panning");
    });
    return {
      isSpaceHeld: () => spaceHeld,
      isPanning: () => !!canvasPan,
    };
  }

  return { attachStagePan };
});
