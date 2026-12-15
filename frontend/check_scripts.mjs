// Static check of every script the editor page loads: a name nothing declares,
// or a const/let read before its declaration, throws when the page starts (or
// when the code path first runs) and no DOM-free test would notice.
import { readdirSync } from "node:fs";
import { createRequire } from "node:module";
import { basename, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL(".", import.meta.url));
const ts = createRequire(import.meta.url)(join(root, "node_modules/typescript"));

const CODES = new Map([
  [2304, "unknown name"], [2552, "unknown name"],
  [2448, "used before its declaration"], [2449, "used before its declaration"], [2450, "used before its declaration"],
]);

/** Returns one "file:line: problem" string per finding in the .js files of `dir`. */
export function checkScripts(dir = join(root, "../canvas_web")) {
  const findings = [];
  for (const name of readdirSync(dir).filter((file) => file.endsWith(".js")).sort()) {
    // One program per file: page scripts share no scope, so another file's
    // declarations must not hide a missing name.
    const program = ts.createProgram([join(dir, name)], {
      allowJs: true, checkJs: true, noEmit: true, target: ts.ScriptTarget.ES2022,
      lib: ["lib.es2022.d.ts", "lib.dom.d.ts"], types: [],
    });
    for (const diagnostic of ts.getPreEmitDiagnostics(program)) {
      if (!CODES.has(diagnostic.code) || !diagnostic.file) continue;
      const { line } = diagnostic.file.getLineAndCharacterOfPosition(diagnostic.start);
      const message = ts.flattenDiagnosticMessageText(diagnostic.messageText, " ").replace(/ Did you mean.*/, "");
      findings.push(`${basename(diagnostic.file.fileName)}:${line + 1}: ${message}`);
    }
  }
  return findings;
}
