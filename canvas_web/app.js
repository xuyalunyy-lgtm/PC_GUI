/* Instant canvas application entry */
(function () {
  "use strict";

  const roots = {
    stage: document.getElementById("stage"),
    screen: document.getElementById("screen"),
    assist: document.getElementById("assist"),
    selection: document.getElementById("selection"),
    banner: document.getElementById("banner"),
  };

  let scene = null;

  function refreshFromSnapshot() {
    const bridge = window.CanvasBridgeClient;
    if (!bridge.snapshot) return;
    scene = window.CanvasRenderer.buildSceneFromSnapshot(bridge.snapshot, bridge.options);
    window.CanvasInteract.setScene(scene);
    window.CanvasRenderer.paintScene(scene, roots);
  }

  window.CanvasBridgeClient.onLoad = function (_snapshot, _rev, maybeScene) {
    if (maybeScene) {
      scene = maybeScene;
      window.CanvasInteract.setScene(scene);
      window.CanvasRenderer.paintScene(scene, roots);
      return;
    }
    refreshFromSnapshot();
  };
  window.CanvasBridgeClient.onPatch = function () {
    refreshFromSnapshot();
  };
  window.CanvasBridgeClient.onOptions = function () {
    refreshFromSnapshot();
  };

  window.CanvasInteract.bind(roots);
  window.addEventListener("resize", function () {
    if (scene) window.CanvasRenderer.paintScene(scene, roots);
  });

  window.CanvasBridgeClient.ready();
  window.CanvasBridgeClient.pullLoop();
})();
