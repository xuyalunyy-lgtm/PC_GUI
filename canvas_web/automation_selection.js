/* Real-window coverage for rendered selection geometry and inspector scrubbing. */
(function (global) {
  "use strict";
  if (new URLSearchParams(global.location.search).get("automation") !== "1") return;

  global.verifySelectionTools = async function ({ bridge, command, selectWidgets, waitFor, requireWorkflow, sceneNode, pointer, keyboard }) {
    const item = (id, x, y, width, height, extra = {}) => ({ id, type: "label", x, y, width, height, ...extra });
    const fixture = { project: "selection_tools", framework: "lvgl", lvgl_version: "8", initial_page: "main",
      screen: { width: 320, height: 240 }, pages: [{ name: "main", widgets: [
        item("a", 10, 8, 30, 10), item("b", 50, 27, 20, 20), item("c", 170, 70, 20, 10),
        item("frame", 35, 100, 140, 70, { type: "container" }), item("child", 7, 4, "50%", 14, { parent: "frame" }),
        item("fixed", 120, 80, 30, 10, { locked: true }),
        item("row", 0, 170, 200, 40, { type: "container", layout: { type: "flex", flow: "row" } }),
        item("managed", 35, 8, 100, 32, { type: "container", parent: "row" }),
        item("free", "10%", 0, 12, 12, { parent: "managed" }),
      ] }] };
    await command("open_text", { text: JSON.stringify(fixture), discard: true });
    const widget = (id) => bridge.snapshot.pages[0].widgets.find((entry) => entry.id === id);
    const action = (mode) => document.querySelector(`#selection-arrange [data-arrange="${mode}"]`);
    for (const [mode, axis, expected] of [
      ["left", "x", 10], ["hcenter", "x", 90], ["right", "x", 170], ["hspace", "x", 95],
      ["top", "y", 8], ["vcenter", "y", 34], ["bottom", "y", 60], ["vspace", "y", 34],
      ["width", "width", 30], ["height", "height", 10],
    ]) {
      await selectWidgets(["a", "b", "c"]);
      await waitFor(() => !action(mode).disabled, "available " + mode);
      action(mode).click();
      await waitFor(() => widget("b")[axis] === expected, "selection arrangement: " + mode);
      await command("undo");
      await waitFor(() => widget("b").x === 50 && widget("b").y === 27 &&
        widget("b").width === 20 && widget("b").height === 20, "one-step arrangement undo");
    }
    await selectWidgets(["a", "frame", "child"]);
    requireWorkflow(!action("left").disabled && action("hspace").disabled, "A selected descendant counted twice");
    await selectWidgets(["a", "fixed"]);
    requireWorkflow(action("right").disabled, "Cannot arrange locked selections");
    await selectWidgets(["a", "managed"]);
    requireWorkflow(action("top").disabled, "Cannot overwrite a Flex position");
    await selectWidgets(["a", "free"]);
    action("left").click();
    await waitFor(() => sceneNode("free")?.x === 10, "alignment within a positioned ancestor");
    await command("undo");
    await selectWidgets(["child"]);
    const form = document.getElementById("props");
    form.querySelector('[data-group="geometry"]').open = true;
    const prefix = (name) => form.elements[name].closest("label").querySelector(".scrub-prefix");
    const x = prefix("x");
    const revision = bridge.revision;
    pointer(x, "pointerdown", 90, 10);
    pointer(x, "pointermove", 99, 10);
    await waitFor(() => sceneNode("child")?.x === 51, "relative child scrub on the canvas");
    keyboard(form.elements.x, "Escape");
    requireWorkflow(widget("child").x === 7 && form.elements.x.value === "7" && sceneNode("child").x === 42 &&
      bridge.revision === revision, "Cancelling a scrub changed the child or its history");
    const width = prefix("width");
    pointer(width, "pointerdown", 50, 10);
    pointer(width, "pointermove", 60, 10);
    await waitFor(() => form.elements.width.value === "60%" && sceneNode("child").w === 84, "proportional width scrub");
    pointer(width, "pointerup", 60, 10);
    await waitFor(() => widget("child").width === "60%", "committed scrub preserving percent units");
    await command("undo");
    await waitFor(() => widget("child").width === "50%", "one-step scrub undo");
    return { ok: true, alignments: 6, distributions: 2, equal_sizes: 2, percent_scrub: true };
  };
})(window);
