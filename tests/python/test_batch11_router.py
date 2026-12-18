"""Router history, batch 11: in the generated v3/v4 router a failed page change keeps the current page and the
history; both back functions remove the history entry in one place, after the new page is built and before it is
shown (SHOW hooks and data callbacks); an invalid page id is rejected before the current page is touched; modals
close before the leaving page's hooks run, so input devices never keep a group those hooks deleted."""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ui_productivity import generate

ROOT = Path(__file__).resolve().parents[2]

# preview_wasm/tests/generated_v4_router.c relies on these page and overlay names.
_SPEC = {
    "project": "router_history", "framework": "lvgl", "lvgl_version": "9", "generator_api_version": 4,
    "screen": {"width": 160, "height": 120}, "initial_page": "home",
    "pages": [
        {"name": "home", "widgets": [
            {"id": "go", "type": "button", "text": "Next",
             "events": {"clicked": {"action": "navigate", "page": "middle"}}}]},
        {"name": "middle", "widgets": [
            {"id": "back", "type": "button", "text": "Back", "events": {"clicked": {"action": "back"}}}]},
        {"name": "last", "widgets": [{"id": "caption", "type": "label", "text": "Last"}]},
    ],
    "overlays": [{"name": "menu", "kind": "modal", "text": "Menu",
                  "buttons": [{"text": "Last", "page": "last"}, {"text": "Close"}],
                  "show_on": [{"page": "middle", "widget": "back"}]}],
}


def _generate(out: Path) -> None:
    with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
        generate(_SPEC, out)


def _function(source: str, signature: str) -> str:
    body = source[source.index(signature):]
    return body[:body.index("\n}\n")]


class RouterHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _generate(Path(tmp))
            cls.source = (Path(tmp) / "router" / "ui_router.c").read_text(encoding="utf-8")
        cls.load = _function(cls.source, "static bool ui_router_load(")

    def test_both_back_functions_go_through_one_load(self) -> None:
        project_back = _function(self.source, "UI_API bool ui_project_back(")
        self.assertIn("return ui_router_back(&project->router);", project_back)
        self.assertNotIn("history", project_back)
        router_back = _function(self.source, "UI_API bool ui_router_back(")
        self.assertIn("return ui_router_load(router, page, UI_ROUTE_BACK);", router_back)
        self.assertNotIn("history_len--", router_back)

    def test_history_changes_after_the_build_and_before_activation(self) -> None:
        build, after_build = self.load.split("#endif")
        self.assertNotIn("history_len", build, "a failed build in either mode returns with the history untouched")
        back = after_build.index("if (action == UI_ROUTE_BACK) router->history_len--;")
        push = after_build.index("router->history[router->history_len++] = previous;")
        activate = after_build.index("ui_router_activate(router, page, slot);")
        self.assertLess(back, activate)
        self.assertLess(push, activate)

    def test_an_invalid_page_id_is_rejected_first(self) -> None:
        self.assertEqual(self.load.splitlines()[1].strip(), "if (!router || (unsigned)page >= 3u) return false;")

    def test_modals_close_before_the_leaving_page_hooks_run(self) -> None:
        # The modal hands input devices back the page's group while that group still exists.
        release = _function(self.source, "static void ui_router_release_active(")
        close = release.index("while (router->overlay_top) ui_overlay_hide(router->overlay_top);")
        self.assertLess(close, release.index("ui_page_home_hide("))
        self.assertLess(close, release.index("ui_router_deinit_active(router);"))
        self.assertNotIn("ui_overlay_hide", self.load.split("#endif")[1])

    def test_a_page_presented_by_a_nested_change_is_not_presented_again(self) -> None:
        activate = _function(self.source, "static void ui_router_activate(")
        guard = activate.index("if (!router->has_page || router->current != page || router->active_slot != slot) return;")
        self.assertLess(activate.index("ui_router_show_page(router, page, slot);"), guard)
        self.assertLess(guard, activate.index("ui_overlay_show_event"))

    def test_every_page_change_names_its_route_action(self) -> None:
        actions = re.findall(r"ui_router_load\([^;\n]*?, (\w+)\)", self.source)
        self.assertEqual(sorted(actions), sorted(["UI_ROUTE_REPLACE"] * 3 + ["UI_ROUTE_PUSH"] * 2 + ["UI_ROUTE_BACK"]))


class RouterHistoryNativeTests(unittest.TestCase):
    TEST_SUITE = "e2e"

    def test_failed_page_changes_in_both_page_change_orders(self) -> None:
        from infrastructure.lvgl_simulator import find_embedded_runtime

        profile = find_embedded_runtime()
        if not profile:
            self.skipTest("Native LVGL runtime required; run bootstrap_runtime.ps1")
        with tempfile.TemporaryDirectory(prefix="lvgl-v4-router-") as folder:
            root = Path(folder)
            generated, build = root / "generated", root / "build"
            _generate(generated)
            cmake = profile["cmake"]
            configure = [cmake, "-S", ROOT / "preview_wasm" / "tests", "-B", build, "-G", "Ninja",
                         f"-DCMAKE_MAKE_PROGRAM={profile['ninja']}", f"-DCMAKE_C_COMPILER={profile['compiler']}",
                         f"-DLVGL_DIR={profile['lvgl_root']}", f"-DGENERATED_V4_DIR={generated}",
                         "-DCMAKE_BUILD_TYPE=Release"]
            for keep_page in (0, 1):
                with self.subTest(UI_ROUTER_KEEP_PAGE_DURING_SWITCH=keep_page):
                    for command in (
                        [*configure, f"-DUI_ROUTER_KEEP_PAGE_DURING_SWITCH={keep_page}"],
                        [cmake, "--build", build, "--target", "test_generated_v4_router", "--parallel", "4"],
                        [build / "test_generated_v4_router.exe"],
                    ):
                        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                                errors="replace", timeout=180)
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
