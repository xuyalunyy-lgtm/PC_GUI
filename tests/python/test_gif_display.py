"""Regression coverage for wide GIFs and Native/WASM image fitting."""
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen

from desktop.canvas_http import CanvasHttpBridge
from infrastructure.project_assets import ProjectAssets
from infrastructure.lvgl_assets import Image, convert_image_to_lvgl, prepare_gif_for_lvgl
from ui_productivity import generate


ROOT = Path(__file__).resolve().parents[2]


@unittest.skipIf(Image is None, "Pillow is required")
class GifDisplayTests(unittest.TestCase):
    def make_gif(self, path, size=(800, 200)):
        with Image.new("RGBA", size, "red") as first, Image.new("RGBA", size, "blue") as second:
            first.save(path, save_all=True, append_images=[second], duration=[80, 120], loop=0)

    def test_small_gif_keeps_size_timing_and_frames(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "small.gif"
            self.make_gif(source, (80, 20))
            data = source.read_bytes()
            with Image.open(BytesIO(prepare_gif_for_lvgl(data))) as decoded:
                self.assertEqual(decoded.size, (80, 20))
                self.assertEqual(decoded.n_frames, 2)
                self.assertEqual(decoded.info["duration"], 80)
                decoded.seek(1)
                self.assertEqual(decoded.info["duration"], 120)

    def test_http_and_c_asset_use_identical_playable_wide_gif_without_changing_source(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "wide.GIF"
            self.make_gif(source)
            original = source.read_bytes()
            bridge = CanvasHttpBridge(root)
            resources = ProjectAssets(root, bundled_dir=None, legacy_dir=None)
            bridge.set_project_assets(resources)
            bridge.start()
            self.addCleanup(bridge.stop)
            with urlopen(bridge.base_url.rstrip("/") + resources.url(source.name)) as response:
                self.assertEqual(response.headers.get_content_type(), "image/gif")
                served = response.read()
            result = convert_image_to_lvgl(source, root / "converted")
            generated = result.output.read_text(encoding="utf-8").split("_map[] = {", 1)[1].split("};", 1)[0]
            embedded = bytes(int(v, 16) for v in re.findall(r"0x([0-9A-F]{2})", generated))
            self.assertEqual(embedded, served)
            self.assertEqual(source.read_bytes(), original)
            with Image.open(BytesIO(served)) as decoded:
                self.assertEqual(decoded.size, (480, 120))
                self.assertEqual(decoded.n_frames, 2)
                self.assertEqual(decoded.info["loop"], 0)
                self.assertEqual(decoded.info["duration"], 80)
                self.assertEqual(decoded.convert("RGB").getpixel((240, 60)), (255, 0, 0))
                decoded.seek(1)
                self.assertEqual(decoded.info["duration"], 120)
                self.assertEqual(decoded.convert("RGB").getpixel((240, 60)), (0, 0, 255))

    def test_invalid_gif_returns_http_error(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "broken.gif").write_bytes(b"invalid")
            bridge = CanvasHttpBridge(root)
            resources = ProjectAssets(root, bundled_dir=None, legacy_dir=None)
            bridge.set_project_assets(resources)
            bridge.start()
            self.addCleanup(bridge.stop)
            with self.assertRaises(HTTPError) as error:
                urlopen(bridge.base_url.rstrip("/") + resources.url("broken.gif"))
            self.assertEqual(error.exception.code, 422)

    def test_gif_fit_modes_are_emitted_for_all_generator_versions(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "fit.gif"
            self.make_gif(source, (80, 20))
            resources = ProjectAssets(root, bundled_dir=None, legacy_dir=None)
            for align in ("contain", "stretch", "cover", "center"):
                widget = {"id": "picture", "type": "image", "asset": source.name,
                          "width": 100, "height": 100, "image_align": align}
                spec = {"project": "gif_fit", "framework": "lvgl", "lvgl_version": "9",
                        "screen": {"width": 120, "height": 120}, "initial_page": "main",
                        "pages": [{"name": "main", "widgets": [widget]}]}
                for version in (2, 3, 4):
                    with self.subTest(version=version, align=align):
                        out = root / str(version)
                        generate(spec, out, generator_api_version=version, resources=resources)
                        c = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
                        obj = "page->picture" if version == 2 else "page->widgets.picture"
                        self.assertIn(f"lv_gif_set_src({obj},", c)
                        self.assertIn(f"lv_image_set_inner_align({obj}, LV_IMAGE_ALIGN_{align.upper()});", c)

    TEST_SUITES = {"test_wide_gif_loads_fits_and_animates_in_real_wasm": "integration",
                   "test_scoped_png_replacement_and_repeated_apply_in_real_wasm": "integration"}

    def test_scoped_png_replacement_and_repeated_apply_in_real_wasm(self):
        from codegen.v3.lower import lower_project
        from codegen.v3.preview_program import emit_preview_program
        from tests.python.test_editor_transport import _find_node

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for scope, color in (("a", "red"), ("b", "blue")):
                (root / scope).mkdir()
                with Image.new("RGB", (20, 20), color) as image:
                    image.putpixel((0, 0), (0, 255, 0))
                    image.save(root / scope / "tile.png")
            spec = {"project": "reused_png", "framework": "lvgl", "lvgl_version": "9", "initial_page": "main",
                    "screen": {"width": 40, "height": 32}, "pages": [{"name": "main", "widgets": [
                        {"id": "picture", "type": "image", "asset": "tile.png", "x": 4, "y": 4, "width": 20, "height": 20}]}]}
            (root / "program.json").write_text(emit_preview_program(lower_project(spec)).to_json(), encoding="utf-8")
            node = _find_node()
            self.assertIsNotNone(node, "Node.js is required to verify the real LVGL frame")
            result = subprocess.run([node, ROOT / "preview_wasm/tests/project_image_lifecycle.mjs", root],
                                    cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_wide_gif_loads_fits_and_animates_in_real_wasm(self):
        from codegen.v3.lower import lower_project
        from codegen.v3.preview_program import emit_preview_program
        from tests.python.test_editor_transport import _find_node

        node = _find_node()
        if node is None or not (ROOT / "preview_wasm/dist/lvgl_preview.wasm").is_file():
            self.skipTest("WASM and Node runtime required")
        artifacts = ROOT / "artifacts"
        artifacts.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=artifacts) as folder:
            root = Path(folder)
            self.make_gif(root / "wide.gif")
            bridge = CanvasHttpBridge(root)
            resources = ProjectAssets(root, bundled_dir=None, legacy_dir=None)
            bridge.set_project_assets(resources)
            bridge.start()
            self.addCleanup(bridge.stop)
            spec = {"project": "gif_wasm", "framework": "lvgl", "lvgl_version": "9",
                    "screen": {"width": 120, "height": 120}, "initial_page": "main",
                    "pages": [{"name": "main", "widgets": [{"id": "picture", "type": "image",
                              "asset": "wide.gif", "x": 10, "y": 10, "width": 100, "height": 100}]}]}
            program = emit_preview_program(lower_project(spec)).to_dict()
            program_file = root / "program.json"
            program_file.write_text(json.dumps(program), encoding="utf-8")
            script = root / "capture.cjs"
            script.write_text('''
const fs = require('node:fs');
const path = require('node:path');
const dist = process.argv[2];
const createModule = require(path.join(dist, 'lvgl_preview.js'));
require(path.join(dist, 'lvgl_preview_runtime.js'));
(async () => {
  const runtime = new globalThis.LvglPreviewRuntime({ assetRoot: process.argv[4] });
  runtime.module = await createModule({ locateFile: name => path.join(dist, name) });
  const program = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
  const result = await runtime.applyProgram(program);
  if (result.warnings.length) throw new Error(JSON.stringify(result.warnings));
  const frame = name => {
    runtime.module._js_preview_host_commit(runtime.host, runtime.generation);
    fs.writeFileSync(path.join(process.argv[5], name), Buffer.from(runtime.copyFrame()));
  };
  frame('first.rgba');
  runtime.module._js_preview_host_tick(runtime.host, 90);
  frame('second.rgba');
  runtime.destroy();
})().catch(error => { console.error(error); process.exitCode = 1; });
''', encoding="utf-8")
            completed = subprocess.run([str(node), str(script), str(ROOT / "preview_wasm/dist"),
                                        str(program_file), f"{bridge.base_url}assets/project/{resources.token}/", str(root)],
                                       capture_output=True, text=True, timeout=30)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            frames = [Image.frombytes("RGBA", (120, 120), (root / name).read_bytes())
                      for name in ("first.rgba", "second.rgba")]
            self.assertEqual(frames[0].getpixel((60, 60))[:3], (255, 0, 0))
            self.assertEqual(frames[1].getpixel((60, 60))[:3], (0, 0, 255))
            # contain fits 4:1 artwork into a 100x100 widget with vertical margins.
            self.assertNotEqual(frames[0].getpixel((60, 20))[:3], (255, 0, 0))
            self.assertEqual(frames[0].getpixel((12, 60))[:3], (255, 0, 0))


if __name__ == "__main__":
    unittest.main()
