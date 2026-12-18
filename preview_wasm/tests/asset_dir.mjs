/* Project images for Node harnesses. Node has fetch() but cannot resolve the
 * runtime's relative "/assets/project/..." URLs, and a failed fetch is only a
 * soft warning, so harnesses read one directory and never touch the network. */
import fs from "node:fs";
import path from "node:path";

export function disableFetch(hint) {
  globalThis.fetch = () => {
    throw new Error("network fetch is disabled in this harness; " + hint);
  };
}

export function assetReader(directory) {
  const root = path.resolve(directory);
  return async (ref) => {
    const file = path.resolve(root, String(ref).replace(/\\/g, "/"));
    if (!file.startsWith(root + path.sep)) throw new Error("asset escapes the asset directory: " + ref);
    return fs.promises.readFile(file);
  };
}
