/* Real LVGL framebuffer: the same image widget survives repeated confirmations,
 * but must not inherit decoder/cache state when the project is replaced. */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const dist = fileURLToPath(new URL('../dist/', import.meta.url));
const [folder] = process.argv.slice(2);
const template = JSON.parse(fs.readFileSync(path.join(folder, 'program.json')));
const createModule = require(path.join(dist, 'lvgl_preview.js'));
require(path.join(dist, 'lvgl_preview_runtime.js'));
const runtime = new globalThis.LvglPreviewRuntime({
  readAssetBytes: ref => fs.promises.readFile(path.join(folder, ref)),
});
runtime.module = await createModule({locateFile: name => path.join(dist, name)});
const red = [255, 0, 0, 255], blue = [0, 0, 255, 255];
function pixel(x, y) {
  const offset = y * runtime.stride + x * 4;
  return Array.from(runtime.copyFrame().subarray(offset, offset + 4));
}
try {
  for (const [generation, scope, expected] of [[1, 'a', red], [2, 'b', blue], [3, 'missing', null],
                                                [3, 'missing', null], [4, 'a', red], [4, 'a', red]]) {
    const program = structuredClone(template);
    program.generation = generation;
    program.resource_scope = scope;
    program.ops.find(op => op.op === 'load_image').asset = `${scope}/tile.png`;
    const result = await runtime.applyProgram(program);
    runtime.module._js_preview_host_tick(runtime.host, 32);
    runtime.module._js_preview_host_commit(runtime.host, generation);
    if (!expected) {
      assert.ok(result.warnings.length, 'missing resource must be reported');
      assert.notDeepEqual(pixel(10, 10), blue, 'missing image inherited previous project pixels');
      continue;
    }
    assert.equal(result.warnings.length, 0);
    assert.deepEqual(pixel(10, 10), expected, `wrong image on generation ${generation}`);
    // First pixel of the decoded raster is deliberately different. Sampling
    // only the center of a solid PNG can mistake draw-buffer metadata for RGBA.
    assert.deepEqual(pixel(4, 4), [0, 255, 0, 255]);
  }
} finally {
  runtime.destroy();
}
