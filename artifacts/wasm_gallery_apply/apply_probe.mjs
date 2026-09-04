
import fs from "node:fs";
import path from "node:path";
import http from "node:http";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "../..");
const dist = path.join(root, "preview_wasm", "dist");
const programPath = process.argv[2];
const fontDir = process.argv[3];
const imageDir = process.argv[4];

const require = createRequire(import.meta.url);
const createLvglPreview = require(path.join(dist, "lvgl_preview.js"));
globalThis.createLvglPreview = createLvglPreview;
require(path.join(dist, "lvgl_preview_runtime.js"));

function contentType(file) {
  if (file.endsWith(".bin")) return "application/octet-stream";
  if (file.endsWith(".png")) return "image/png";
  if (file.endsWith(".gif")) return "image/gif";
  return "application/octet-stream";
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, "http://127.0.0.1");
  let file = null;
  if (url.pathname.startsWith("/assets/preview_fonts/")) {
    file = path.join(fontDir, decodeURIComponent(url.pathname.slice("/assets/preview_fonts/".length)));
  } else if (url.pathname.startsWith("/assets/project/")) {
    file = path.join(imageDir, decodeURIComponent(url.pathname.slice("/assets/project/".length)));
  } else {
    res.writeHead(404); res.end("missing"); return;
  }
  if (!fs.existsSync(file)) { res.writeHead(404); res.end("not found"); return; }
  const body = fs.readFileSync(file);
  res.writeHead(200, { "Content-Type": contentType(file), "Content-Length": body.length });
  res.end(body);
});

await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const port = server.address().port;
const base = `http://127.0.0.1:${port}`;
const program = JSON.parse(fs.readFileSync(programPath, "utf8"));
const runtime = new globalThis.LvglPreviewRuntime({
  fontRoot: base + "/assets/preview_fonts/",
  assetRoot: base + "/assets/project/",
});
runtime.module = await createLvglPreview({ locateFile: (name) => path.join(dist, name) });
try {
  const result = await runtime.applyProgram(program);
  console.log("RESULT", JSON.stringify(result));
  if (result.mode === "error" || (result.warnings || []).some((w) => /set_text|\(-6\)/.test(String(w.message || "")))) {
    process.exitCode = 3;
  }
} catch (err) {
  console.error("APPLY_FAILED", err && err.stack || err);
  process.exitCode = 2;
} finally {
  runtime.destroy();
  server.close();
}
