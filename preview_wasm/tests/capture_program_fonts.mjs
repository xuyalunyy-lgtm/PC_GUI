/* PreviewProgram + load_font → 固定帧 RGBA（供字库 e2e；本地目录用 fs，不依赖 file:// fetch）。 */
// Keep the historical positional arguments while sharing the version checks.
const [source, out, fonts] = process.argv.slice(2);
process.argv.splice(2, 3, source, out, "--font-dir", fonts || ".");
await import("./capture_program.mjs");
