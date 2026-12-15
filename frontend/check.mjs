// Compare the shipped scripts with a clean compilation without rewriting them.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { checkScripts } from "./check_scripts.mjs";

const root = fileURLToPath(new URL(".", import.meta.url));
const out = mkdtempSync(join(tmpdir(), "agent-gui-frontend-"));
try {
  execFileSync(process.execPath, [join(root, "node_modules/typescript/bin/tsc"), "--project", join(root, "tsconfig.json"), "--outDir", out], { stdio: "inherit" });
  for (const file of ["command_client.js", "edit_session.js"]) {
    const shipped = join(root, "../canvas_web", file);
    if (!readFileSync(shipped).equals(readFileSync(join(out, file)))) {
      throw new Error(`${file} is stale; run npm run --prefix frontend build and include the generated scripts.`);
    }
  }
  console.log("Frontend publishables match the pinned TypeScript build");
  const findings = checkScripts();
  if (findings.length) {
    throw new Error("Page scripts reference names that do not exist yet or at all:\n  " + findings.join("\n  "));
  }
  console.log("Page scripts: no unknown names, nothing used before its declaration");
} finally {
  rmSync(out, { recursive: true, force: true });
}
