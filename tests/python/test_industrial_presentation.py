import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from infrastructure.lvgl_simulator import find_embedded_runtime
from codegen.v3.lower import lower_project
from codegen.v3.preview_program import emit_preview_program
from PIL import Image
from preview_wasm.ssim import structural_similarity
from ui_productivity import generate


ROOT = Path(__file__).resolve().parents[2]


def build_probe(root, profile, major):
    spec = json.loads((ROOT / "examples/industrial_panel.json").read_text("utf-8"))
    generate({**spec, "lvgl_version": major, "generator_api_version": 2 if major == "8" else 4}, root / "ui")
    sdk = Path(profile["lvgl_root"])
    eight = major == "8"
    impl = "src/misc/lv_mem.c" if eight else "src/stdlib/builtin/lv_mem_core_builtin.c"
    alloc = "lv_mem_alloc" if eight else "lv_malloc_core"
    realloc = "lv_mem_realloc" if eight else "lv_realloc_core"
    config = root / "lv_conf.h"
    config.write_text("#define LV_COLOR_DEPTH 16\n#define LV_MEM_SIZE (2*1024*1024)\n#define LV_USE_SNAPSHOT 1\n#define LV_FONT_MONTSERRAT_28 1\n"
                      + ("" if eight else "#define LV_FONT_SOURCE_HAN_SANS_SC_14_CJK 1\n"
                           "#define LV_FONT_DEFAULT &lv_font_source_han_sans_sc_14_cjk\n"))
    (root / "CMakeLists.txt").write_text(f"""cmake_minimum_required(VERSION 3.20)
project(presentation C CXX)
add_subdirectory("{sdk.as_posix()}" sdk)
set_property(SOURCE "{(sdk / impl).as_posix()}" TARGET_DIRECTORY lvgl APPEND PROPERTY
    COMPILE_DEFINITIONS {alloc}=probe_malloc {realloc}=probe_realloc)
add_subdirectory(ui)
add_executable(probe "{(ROOT / 'tests/fixtures/industrial_presentation.c').as_posix()}")
target_link_libraries(probe PRIVATE ui_generated)
""")
    for command in ([profile["cmake"], "-S", ".", "-B", "out", "-G", "Ninja", f"-DCMAKE_MAKE_PROGRAM={profile['ninja']}",
                     f"-DCMAKE_C_COMPILER={profile['compiler']}", f"-DCMAKE_CXX_COMPILER={Path(profile['compiler']).with_name('clang++.exe')}",
                     f"-D{'LV_CONF_PATH' if eight else 'LV_BUILD_CONF_PATH'}={config.as_posix()}",
                     "-DCONFIG_LV_BUILD_EXAMPLES=OFF", "-DCONFIG_LV_BUILD_DEMOS=OFF"],
                    [profile["cmake"], "--build", "out", "--target", "probe", "--parallel", "8"],
                    [root / "out/probe.exe", root / "setup.rgba", root / "process.rgba"]):
        result = subprocess.run(command, cwd=root, capture_output=True, timeout=300)
        if result.returncode:
            raise AssertionError((result.stdout + result.stderr).decode(errors="replace")[-4000:])


def compare_wasm(root, profile):
    spec = json.loads((ROOT / "examples/industrial_panel.json").read_text("utf-8"))
    files = []
    for page, generation in (("process", 1), ("setup", 4)):
        program = emit_preview_program(lower_project(spec, preview_page=page), page_name=page, generation=generation)
        files.append(root / (page + ".json"))
        files[-1].write_text(json.dumps(program.to_dict()), encoding="utf-8")
    subprocess.run([profile["font_node"], ROOT / "preview_wasm/tests/industrial_presentation.mjs", *files, root],
                   check=True, timeout=60)
    scores = []
    for page in ("process", "setup"):
        native, wasm = [Image.frombytes("RGBA", (320, 240), (root / (prefix + page + ".rgba")).read_bytes())
                        for prefix in ("", "wasm-")]
        scores.append(structural_similarity(native, wasm))
        print(f"industrial_{page}: SSIM {scores[-1]:.6f}", flush=True)
    return min(scores)


class IndustrialPresentationTests(unittest.TestCase):
    TEST_SUITE = "e2e"

    def test_live_project_on_both_sdks(self):
        for release in ("8.4.0", "9.5.0"):
            with self.subTest(release=release), tempfile.TemporaryDirectory() as tmp:
                profile = find_embedded_runtime(release)
                if not profile:
                    self.skipTest(f"LVGL {release} toolchain not installed")
                build_probe(Path(tmp), profile, release[0])
                if release == "9.5.0":
                    self.assertGreaterEqual(compare_wasm(Path(tmp), profile), 0.99)
