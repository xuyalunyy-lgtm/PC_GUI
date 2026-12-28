"""Generated v3/v4 data runtime: device-side robustness of bindings, commands and the mock port."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ui_productivity import generate


def _spec(points=(), commands=(), widgets=None, pages=None, runtime=None) -> dict:
    spec = {
        "project": "device_data", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": pages or [{"name": "main", "widgets": list(widgets or [
            {"id": "title", "type": "label", "text": "Main", "x": 0, "y": 0, "width": 80, "height": 20},
        ])}],
    }
    if points or commands or runtime:
        spec["data_contract"] = {"version": 2, "points": list(points), "commands": list(commands)}
        if runtime:
            spec["data_contract"]["runtime"] = dict(runtime)
    return spec


def _generate(spec: dict, out: Path, api: int = 4) -> dict[str, str]:
    with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
        generate({**spec, "generator_api_version": api}, out)
    return {
        path.relative_to(out).as_posix(): path.read_text(encoding="utf-8")
        for path in out.rglob("*") if path.suffix in {".c", ".h", ".json"}
    }


def _function(source: str, signature: str) -> str:
    """The definition (not a prototype) that starts with ``signature``."""
    start = source.index(signature)
    while source.find(";", start) < source.find("{", start):
        start = source.index(signature, start + 1)
    return source[start:source.index("\n}\n", start) + 3]


def _c_compiler() -> str | None:
    return shutil.which("gcc") or shutil.which("clang") or shutil.which("cc")


class MockDataPortTests(unittest.TestCase):
    def test_colour_point_defaults_are_numbers_and_the_mock_port_compiles(self) -> None:
        points = [
            {"id": "dev.col", "type": "color", "access": "read", "default": "#FF8000"},
            {"id": "dev.name", "type": "string", "access": "read", "default": "hello"},
            {"id": "dev.num", "type": "number", "access": "read_write", "default": 40},
            {"id": "dev.flag", "type": "boolean", "access": "read_write", "default": True},
        ]
        widgets = [{"id": "name", "type": "label", "x": 0, "y": 0, "width": 80, "height": 20,
                    "binding": {"text": {"point": "dev.name", "mode": "read"},
                                "text_color": {"point": "dev.col", "mode": "read"}}}]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            files = _generate(_spec(points, widgets=widgets), out)
            mock_source = files["test_support/ui_mock_data_port.c"]
            self.assertIn(".value.as.color = 0xFF8000u;", mock_source)
            self.assertNotIn('as.color = "', mock_source)
            compiler = _c_compiler()
            if not compiler:
                self.skipTest("a GCC-compatible C compiler is required")
            result = subprocess.run(
                [compiler, "-std=c99", "-fsyntax-only", "-Wall", "-Wextra", "-Werror",
                 "-I", str(out / "data"), "-I", str(out / "test_support"), str(out / "test_support/ui_mock_data_port.c")],
                capture_output=True, text=True, timeout=60, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)


class DataTimerTests(unittest.TestCase):
    def test_only_projects_with_data_create_the_data_timer(self) -> None:
        level = {"id": "dev.level", "type": "number", "access": "read", "default": 1}
        start = {"id": "dev.start", "payload_type": "none", "requires_confirmation": True}
        for name, spec, expected in (
            ("plain", _spec(), False),
            ("points", _spec([level]), True),
            ("commands", _spec(commands=[start]), True),
        ):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                files = _generate(spec, Path(tmp))
                router = files["router/ui_router.c"]
                header = files["data/ui_data_bindings.h"]
                self.assertEqual("lv_timer_create(" in router, expected)
                self.assertEqual("ui_project_data_timer_cb" in router, expected)
                self.assertEqual("!project->data_timer || !ui_router_load(" in router, expected)
                self.assertNotIn("10u, project)", router, "the period is the overridable macro")
                if expected:
                    self.assertIn("lv_timer_create(ui_project_data_timer_cb, UI_DATA_POLL_PERIOD_MS, project);", router)
                self.assertIn("#ifndef UI_DATA_POLL_PERIOD_MS\n#define UI_DATA_POLL_PERIOD_MS 10u\n#endif", header)
                # Deinit still copes with a project that never created the timer.
                self.assertIn("if (project->data_timer) { lv_timer_delete(project->data_timer);", router)

    def test_timer_and_first_page_failures_unwind_and_allow_retry(self) -> None:
        compiler = _c_compiler()
        if not compiler:
            self.skipTest("a GCC-compatible C compiler is required")
        spec = _spec([_LEVEL])
        spec["overlays"] = [{"name": "menu", "kind": "modal", "text": "Menu", "buttons": [{"text": "Close"}]}]
        for api in (3, 4):
            with self.subTest(api=api), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp)
                router = _generate(spec, out, api)["router/ui_router.c"]
                # Exercise the actual emitted functions with deterministic allocation failures.
                probe = _TIMER_STUBS + "".join(_function(router, signature) for signature in (
                    "static void ui_project_data_timer_cb(",
                    "UI_API bool ui_project_init_with_data(",
                    "UI_API void ui_project_deinit(",
                )) + _TIMER_RETRY
                src, exe = out / "timer.c", out / "timer.exe"
                src.write_text(probe, encoding="utf-8")
                for command in ([compiler, "-std=c99", "-Wall", "-Wextra", "-Werror", str(src), "-o", str(exe)],
                                [str(exe)]):
                    result = subprocess.run(command, capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


_TIMER_STUBS = r"""
#include <stdbool.h>
#include <string.h>
#define UI_API
typedef int lv_obj_t, ui_project_hooks_t, ui_data_port_t;
typedef struct { void *user_data; } lv_timer_t;
typedef struct {
    lv_obj_t *parent;
    const ui_project_hooks_t *hooks;
    void *user_data;
    int active_slot, *data_bindings;
} ui_router_t;
typedef struct {
    ui_router_t router;
    ui_project_hooks_t hooks_storage;
    const ui_project_hooks_t *hooks;
    int data_bindings;
    lv_timer_t *data_timer;
    bool initialized;
} ui_project_t;

static int timers, bindings, overlays, pages, loads, polls;
static bool fail_timer, fail_page;
static lv_timer_t timer;
#define ui_project_hooks_init(h) (*(h) = 0)
#define ui_overlays_mount(r) (++overlays, true)
#define ui_overlays_dispose(r) (--overlays)
#define ui_data_bindings_init(b, r, p) ((void)(p), ++bindings)
#define ui_data_bindings_deinit(b) (--bindings)
#define ui_data_bindings_process_pending(b, now) (++polls)
#define ui_router_load(r, page, action) (++loads, !fail_page && ++pages)
#define ui_router_deinit_active(r) (--pages)
#define lv_timer_get_user_data(t) ((t)->user_data)
#define lv_timer_create(cb, period, user) create_timer(cb, user)
#define lv_timer_delete(t) (--timers)
static lv_timer_t *create_timer(void (*cb)(lv_timer_t *), void *user) {
    if (fail_timer) return NULL;
    ++timers;
    timer.user_data = user;
    cb(&timer); /* Even an immediate tick must not process a partially initialized project. */
    return &timer;
}
"""

_TIMER_RETRY = r"""
int main(void) {
    ui_project_t p = {0};
    lv_obj_t parent = 0;
    fail_timer = true;
    if (ui_project_init_with_data(&p, &parent, NULL, NULL, NULL)) return 1;
    if (loads || timers || bindings || overlays || p.initialized || p.router.parent) return 2;
    fail_timer = false;
    fail_page = true;
    if (ui_project_init_with_data(&p, &parent, NULL, NULL, NULL)) return 3;
    if (loads != 1 || timers || bindings || overlays || p.initialized || p.data_timer) return 4;
    fail_page = false;
    if (!ui_project_init_with_data(&p, &parent, NULL, NULL, NULL)) return 5;
    if (polls || timers != 1 || bindings != 1 || overlays != 1 || pages != 1) return 6;
    ui_project_data_timer_cb(p.data_timer);
    if (polls != 1) return 7;
    ui_project_deinit(&p);
    if (pages || timers || bindings || overlays || p.initialized || p.data_timer) return 8;
    return 0;
}
"""


_START = {"id": "dev.start", "payload_type": "boolean", "requires_confirmation": True, "timeout_ms": 500}
_GO = {"id": "go", "type": "button", "text": "Go", "x": 0, "y": 30, "width": 60, "height": 30,
       "events": {"clicked": {"action": "command", "command": "dev.start", "payload": True}}}


class CommandAckTests(unittest.TestCase):
    def test_late_and_stale_acknowledgements_are_counted_not_delivered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            files = _generate(_spec(commands=[_START], widgets=[_GO]), Path(tmp))
        source = files["data/ui_data_bindings.c"]
        header = files["data/ui_data_bindings.h"]
        on_ack = _function(source, "static void ui_data_bindings_on_command_ack(")
        self.assertIn("request->session_id != bindings->session_id", on_ack)
        self.assertLess(on_ack.index("request->session_id != bindings->session_id"),
                        on_ack.index("ui_data_bindings_enqueue_command_ack("))
        drain = _function(source, "void ui_data_bindings_process_pending(")
        drain = drain[drain.index("while (bindings->command_tail != bindings->command_head)"):]
        drain = drain[:drain.index("bindings->command_tail = ")]
        # The pending command is looked up first; the app hears only about a command still waiting.
        self.assertLess(drain.index("ui_data_bindings_find_pending_command("), drain.index("bindings->command_ack("))
        self.assertIn("if (!pending)", drain)
        self.assertIn("++bindings->late_command_acks;", drain)
        self.assertIn("&pending->request", drain)
        self.assertIn("uint32_t ui_data_bindings_late_command_acks(const ui_data_bindings_t *bindings);", header)


_LEVEL = {"id": "dev.level", "type": "number", "access": "read_write", "default": 40}
_TEMP = {"id": "dev.temp", "type": "number", "access": "read", "default": 21.5}
_SLIDER = {"id": "level", "type": "slider", "x": 0, "y": 0, "width": 200, "height": 20,
           "binding": {"value": {"point": "dev.level", "mode": "two_way"}}}
_TEMP_LABEL = {"id": "temp", "type": "label", "x": 0, "y": 60, "width": 120, "height": 20,
               "binding": {"text": {"point": "dev.temp", "mode": "read", "transform": {"read": [
                   {"op": "round", "step": 0.5}, {"op": "format", "template": "{value} C", "decimals": 1}]}}}}


class DeviceValueValidationTests(unittest.TestCase):
    def test_device_values_are_checked_before_they_are_queued_or_stored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            files = _generate(_spec([_LEVEL, _TEMP], widgets=[_SLIDER, _TEMP_LABEL]), Path(tmp))
        source = files["data/ui_data_bindings.c"]
        header = files["data/ui_data_bindings.h"]
        value_ok = _function(source, "static bool ui_data_bindings_value_ok(")
        self.assertIn("!ui_data_number_is_finite(value->as.number)", value_ok)
        self.assertIn('if (strcmp(point, "dev.level") == 0) return value->type == UI_DATA_VALUE_NUMBER;', value_ok)
        self.assertIn("return number == number && number <= DBL_MAX && number >= -DBL_MAX;", source)
        self.assertIn("#include <float.h>", source)
        for function in ("static bool ui_data_bindings_remember(", "void ui_data_bindings_on_change(",
                         "void ui_data_bindings_on_sample("):
            body = _function(source, function)
            self.assertIn("++bindings->rejected_values;", body, function)
            self.assertIn("ui_data_bindings_value_ok(", body, function)
        on_sample = _function(source, "void ui_data_bindings_on_sample(")
        self.assertLess(on_sample.index("ui_data_bindings_value_ok("), on_sample.index("ui_data_bindings_enqueue("),
                        "a rejected sample never reaches the queue, so its quality is not applied either")
        self.assertIn("uint32_t ui_data_bindings_rejected_values(const ui_data_bindings_t *bindings);", header)
        # Numbers reach LVGL's int32_t setters through a saturating conversion, never a bare cast.
        self.assertNotRegex(source, r"\(int32_t\)\s*\(?[\w&>()-]*as\.number")
        self.assertIn("ui_data_to_i32((value)->as.number)", source)
        self.assertIn("static int32_t ui_data_to_i32(double number)", source)
        self.assertLess(source.index("static int32_t ui_data_to_i32(double number)"), source.index("ui_data_to_i32((value)->as.number)"))
        # Rounding casts only values below 2^53 (larger doubles are whole numbers; casting them is undefined).
        rounding = next(line for line in source.splitlines() if "(long long)" in line)
        self.assertIn("if (scaled > -9007199254740992.0 && scaled < 9007199254740992.0)", rounding)

    def test_projects_without_value_bindings_define_no_unused_conversion(self) -> None:
        name = {"id": "dev.name", "type": "string", "access": "read", "default": "x"}
        label = {"id": "name", "type": "label", "x": 0, "y": 0, "width": 80, "height": 20,
                 "binding": {"text": {"point": "dev.name", "mode": "read"}}}
        with tempfile.TemporaryDirectory() as tmp:
            source = _generate(_spec([name], widgets=[label]), Path(tmp))["data/ui_data_bindings.c"]
        self.assertNotIn("ui_data_to_i32", source)

    def test_set_value_literals_stay_in_the_widget_range(self) -> None:
        widgets = [
            {"id": "level", "type": "slider", "x": 0, "y": 0, "width": 200, "height": 20, "min_value": -10, "max_value": 50},
            {"id": "count", "type": "spinbox", "x": 0, "y": 30, "width": 100, "height": 30},
            {"id": "big", "type": "button", "x": 0, "y": 70, "width": 60, "height": 30, "events": {"clicked": {
                "action": "set", "target": "level", "property": "value", "value": 3e9}}},
            {"id": "small", "type": "button", "x": 70, "y": 70, "width": 60, "height": 30, "events": {"clicked": {
                "action": "set", "target": "level", "property": "value", "value": -3e9}}},
            {"id": "spin", "type": "button", "x": 140, "y": 70, "width": 60, "height": 30, "events": {"clicked": {
                "action": "set", "target": "count", "property": "value", "value": 3e9}}},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            page = _generate(_spec(widgets=widgets), Path(tmp))["pages/ui_page_main.c"]
        self.assertIn("lv_slider_set_value(page->widgets.level, 50, LV_ANIM_OFF);", page)
        self.assertIn("lv_slider_set_value(page->widgets.level, -10, LV_ANIM_OFF);", page)
        self.assertIn("lv_spinbox_set_value(page->widgets.count, 2147483647);", page)
        self.assertNotIn("3000000000", page)


_OPTS = {"id": "dev.opts", "type": "string", "access": "read", "default": "x\ny\nz"}


class DataOptionsSelectionTests(unittest.TestCase):
    def _files(self) -> dict[str, str]:
        widgets = [
            {"id": "dd", "type": "dropdown", "x": 0, "y": 0, "width": 100, "height": 30, "text": "one\ntwo",
             "binding": {"options": {"point": "dev.opts", "mode": "read"}}},
            {"id": "rl", "type": "roller", "x": 110, "y": 0, "width": 60, "height": 50, "text": "a\nb\nc",
             "binding": {"options": {"point": "dev.opts", "mode": "read"}}},
            {"id": "plain", "type": "dropdown", "x": 0, "y": 60, "width": 100, "height": 30, "text": "p\nq"},
        ]
        component = {"name": "picker", "data_ports": [{"id": "choices", "type": "string", "direction": "in"}],
                     "widgets": [{"id": "list", "type": "dropdown", "text": "a\nb",
                                  "binding": {"options": {"port": "choices", "mode": "read"}}}]}
        pages = [{"name": "main", "widgets": [*widgets, {
            "id": "pick", "type": "component", "component": "picker", "x": 0, "y": 100, "width": 120, "height": 40,
            "data_bindings": {"choices": {"point": "dev.opts", "mode": "read"}}}]},
            {"name": "next", "widgets": [{"id": "t", "type": "label", "text": "Next"}]}]
        spec = _spec([_OPTS], pages=pages)
        spec["components"] = [component]
        with tempfile.TemporaryDirectory() as tmp:
            return _generate(spec, Path(tmp))

    def test_identical_options_are_ignored_and_a_change_keeps_the_selection(self) -> None:
        files = self._files()
        page = _function(files["pages/ui_page_main.c"], "bool ui_page_main_set_text(")
        component = _function(files["components/ui_component_picker.c"], "bool ui_component_picker_set_text(")
        for name, body in (("dropdown", page), ("roller", page), ("dropdown", component)):
            with self.subTest(name):
                guard = f"if (!current || strcmp(current, value) != 0)"
                self.assertIn(f"const char *current = lv_{name}_get_options(", body)
                self.assertIn(guard, body)
                setter = body.index(f"lv_{name}_set_options(")
                self.assertLess(body.index(guard), setter)
                self.assertLess(body.index(f"uint32_t selected = lv_{name}_get_selected("), setter)
                self.assertIn(f"if (selected < lv_{name}_get_option_count(", body[setter:])

    def test_returning_to_a_page_selects_the_saved_option_after_data_options(self) -> None:
        router = self._files()["router/ui_router.c"]
        activate = _function(router, "static void ui_router_activate(")
        restore = activate.index("if (page == UI_PAGE_ID_MAIN && router->data_bindings && router->runtime.main.captured)")
        self.assertLess(activate.index("ui_data_bindings_bind_active(router->data_bindings)"), restore)
        self.assertLess(restore, activate.index("ui_router_show_page(router, page, slot);"))
        tail = activate[restore:]
        self.assertIn("lv_dropdown_set_selected(active->widgets.dd, (uint32_t)router->runtime.main.dd_value);", tail)
        self.assertIn("lv_roller_set_selected(active->widgets.rl, (uint32_t)router->runtime.main.rl_value, LV_ANIM_OFF);", tail)
        self.assertNotIn("widgets.plain", tail, "design-only options are restored by the page state")


_FLAG = {"id": "dev.flag", "type": "boolean", "access": "read_write", "default": True}
_NAME = {"id": "dev.name", "type": "string", "access": "read_write", "default": "hello"}


class WriteBeforeLeavingTests(unittest.TestCase):
    def _files(self) -> dict[str, str]:
        widgets = [
            {"id": "sw", "type": "switch", "x": 0, "y": 0, "width": 40, "height": 20,
             "binding": {"checked": {"point": "dev.flag", "mode": "two_way"}},
             "events": {"value_changed": {"action": "navigate", "page": "next"}}},
            {"id": "ta", "type": "textarea", "x": 0, "y": 30, "width": 120, "height": 36,
             "binding": {"text": {"point": "dev.name", "mode": "two_way"}}, "events": {"ready": {"action": "back"}}},
            {"id": "level", "type": "slider", "x": 0, "y": 80, "width": 120, "height": 14,
             "binding": {"value": {"point": "dev.level", "mode": "two_way"}},
             "events": {"released": {"action": "navigate", "page": "next"}}},
            {"id": "go", "type": "button", "text": "Go", "x": 0, "y": 100, "width": 60, "height": 30,
             "events": {"clicked": {"action": "navigate", "page": "next", "transition": "fade", "duration_ms": 100}}},
        ]
        pages = [{"name": "main", "widgets": widgets},
                 {"name": "next", "widgets": [{"id": "back", "type": "button", "text": "Back", "events": {"clicked": {"action": "back"}}}]}]
        with tempfile.TemporaryDirectory() as tmp:
            return _generate(_spec([_FLAG, _NAME, _LEVEL], pages=pages), Path(tmp))

    def test_a_bound_widget_that_leaves_the_page_writes_its_value_first(self) -> None:
        page = self._files()["pages/ui_page_main.c"]
        switch = _function(page, "static void sw_value_changed_event_cb(")
        self.assertLess(switch.index("ui_data_bindings_write_widget(page->widgets.sw, LV_EVENT_VALUE_CHANGED);"),
                        switch.index("ui_router_navigate(page->router, UI_PAGE_ID_NEXT);"))
        text = _function(page, "static void ta_ready_event_cb(")
        self.assertLess(text.index("if (page->router->history_len > 0) ui_data_bindings_write_widget(page->widgets.ta, LV_EVENT_READY);"),
                        text.index("ui_router_back(page->router);"))
        # The slider writes on VALUE_CHANGED, long before it is released; the plain button has nothing to write.
        self.assertNotIn("ui_data_bindings_write_widget", _function(page, "static void level_released_event_cb("))
        self.assertNotIn("ui_data_bindings_write_widget", _function(page, "static void go_clicked_event_cb("))

    def test_writers_also_answer_the_private_write_event_for_their_own_trigger(self) -> None:
        files = self._files()
        source = files["data/ui_data_bindings.c"]
        header = files["data/ui_data_bindings.h"]
        self.assertIn("void ui_data_bindings_write_widget(lv_obj_t *obj, lv_event_code_t trigger);", header)
        self.assertIn("lv_obj_send_event(obj, ui_data_bindings_write_event(), &trigger);", source)
        for writer, trigger in (("ui_data_write_main_sw_checked", "LV_EVENT_VALUE_CHANGED"),
                                ("ui_data_write_main_ta_text", "LV_EVENT_READY")):
            body = _function(source, f"static void {writer}(lv_event_t *event)")
            self.assertIn("if (lv_event_get_code(event) == ui_data_bindings_write_event())", body)
            self.assertIn(f"if (!trigger || *trigger != {trigger}) return;", body)
            self.assertIn(f"lv_obj_add_event_cb(page->widgets.{writer.split('_')[4]}, {writer}, {trigger}, bindings);", source)
            self.assertIn(f"lv_obj_add_event_cb(page->widgets.{writer.split('_')[4]}, {writer}, ui_data_bindings_write_event(), bindings);", source)
        # A second identical write while the first is in flight is not sent again.
        write = _function(source, "bool ui_data_bindings_write(")
        self.assertIn("ui_data_value_equal(&before->value, value)) return true;", write)


class ActionsWriteBoundPointTests(unittest.TestCase):
    def _files(self) -> dict[str, str]:
        widgets = [
            {"id": "sw", "type": "switch", "x": 0, "y": 0, "width": 40, "height": 20,
             "binding": {"checked": {"point": "dev.flag", "mode": "two_way"}}},
            {"id": "level", "type": "slider", "x": 0, "y": 30, "width": 120, "height": 14,
             "binding": {"value": {"point": "dev.level", "mode": "two_way"}}},
            {"id": "gauge", "type": "arc", "x": 130, "y": 0, "width": 80, "height": 80,
             "binding": {"value": {"point": "dev.level", "mode": "read"}}},
            {"id": "titled", "type": "arc", "x": 220, "y": 0, "width": 80, "height": 80, "text": "Speed"},
            {"id": "ta", "type": "textarea", "x": 0, "y": 100, "width": 120, "height": 36,
             "binding": {"text": {"point": "dev.name", "mode": "two_way"}}},
            {"id": "plain", "type": "switch", "x": 0, "y": 150, "width": 40, "height": 20},
            {"id": "tog", "type": "button", "x": 0, "y": 180, "width": 40, "height": 30, "events": {"clicked": {"action": "toggle", "target": "sw"}}},
            {"id": "on", "type": "button", "x": 50, "y": 180, "width": 40, "height": 30, "events": {"clicked": {"action": "set", "target": "sw", "property": "checked", "value": True}}},
            {"id": "setv", "type": "button", "x": 100, "y": 180, "width": 40, "height": 30, "events": {"clicked": {"action": "set", "target": "level", "property": "value", "value": 75}}},
            {"id": "seta", "type": "button", "x": 150, "y": 180, "width": 40, "height": 30, "events": {"clicked": {"action": "set", "target": "gauge", "property": "value", "value": 66}}},
            {"id": "sett", "type": "button", "x": 200, "y": 180, "width": 40, "height": 30, "events": {"clicked": {"action": "set", "target": "titled", "property": "value", "value": 10}}},
            {"id": "text", "type": "button", "x": 250, "y": 180, "width": 40, "height": 30, "events": {"clicked": {"action": "set", "target": "ta", "property": "text", "value": "preset"}}},
            {"id": "togp", "type": "button", "x": 0, "y": 215, "width": 40, "height": 20, "events": {"clicked": {"action": "toggle", "target": "plain"}}},
        ]
        page = {"name": "main", "widgets": widgets, "timelines": [{"name": "intro", "trigger": {"event": "page_enter"}, "tracks": [
            {"widget": "level", "property": "value", "from": 0, "to": 100, "duration_ms": 500},
            {"widget": "gauge", "property": "value", "from": 0, "to": 100, "duration_ms": 500},
            {"widget": "titled", "property": "value", "from": 0, "to": 100, "duration_ms": 500}]}]}
        with tempfile.TemporaryDirectory() as tmp:
            return _generate(_spec([_FLAG, _NAME, _LEVEL], pages=[page]), Path(tmp))

    def test_set_and_toggle_actions_write_two_way_points(self) -> None:
        page = self._files()["pages/ui_page_main.c"]
        expected = {
            "tog_clicked_event_cb": "ui_data_bindings_write_widget(page->widgets.sw, LV_EVENT_VALUE_CHANGED);",
            "on_clicked_event_cb": "ui_data_bindings_write_widget(page->widgets.sw, LV_EVENT_VALUE_CHANGED);",
            "setv_clicked_event_cb": "ui_data_bindings_write_widget(page->widgets.level, LV_EVENT_VALUE_CHANGED);",
            "text_clicked_event_cb": "ui_data_bindings_write_widget(page->widgets.ta, LV_EVENT_READY);",
        }
        for callback, line in expected.items():
            self.assertIn(line, _function(page, f"static void {callback}("), callback)
        for callback in ("seta_clicked_event_cb", "sett_clicked_event_cb", "togp_clicked_event_cb"):
            self.assertNotIn("ui_data_bindings_write_widget", _function(page, f"static void {callback}("), "nothing to write")

    def test_an_arc_label_showing_the_value_follows_drags_actions_and_timelines(self) -> None:
        page = self._files()["pages/ui_page_main.c"]
        self.assertIn("lv_obj_add_event_cb(page->widgets.gauge, ui_arc_value_event, LV_EVENT_VALUE_CHANGED, NULL);", page)
        self.assertNotIn("lv_obj_add_event_cb(page->widgets.titled, ui_arc_value_event", page, "a caption is kept")
        self.assertIn("ui_arc_show_value(page->widgets.gauge);", _function(page, "static void seta_clicked_event_cb("))
        self.assertNotIn("ui_arc_show_value", _function(page, "static void sett_clicked_event_cb("))
        self.assertEqual(page.count("static void ui_arc_show_value(lv_obj_t *arc)"), 1)
        self.assertEqual(page.count("static void ui_arc_value_event(lv_event_t *e)"), 1)
        self.assertLess(page.index("static void ui_arc_value_event("), page.index("ui_arc_value_event, LV_EVENT_VALUE_CHANGED"))
        self.assertIn("ui_timeline_track(timeline, page->widgets.gauge, ui_track_arc_value, 0, 100,", page)
        self.assertIn("ui_timeline_track(timeline, page->widgets.titled, ui_track_arc, 0, 100,", page)

    def test_a_timeline_on_a_bound_value_ends_on_the_point_and_writes_nothing(self) -> None:
        files = self._files()
        page = files["pages/ui_page_main.c"]
        # A page_enter intro must not overwrite the device setpoint: the tracks are plain timeline tracks.
        self.assertIn("ui_timeline_track(timeline, page->widgets.level, ui_track_slider, 0, 100,", page)
        self.assertNotIn("ui_timeline_write_value", page)
        self.assertNotIn("ui_data_bindings_write_widget((lv_obj_t *)lv_anim_get_user_data(a)", page)
        # One track per bound point lasts the whole timeline and is added last: when it completes, after
        # every track has set its final value, the point's cached value is shown again.
        intro = page[page.index("ui_timeline_track(timeline, page->widgets.level"):page.index("ui_timeline_enter_event(), timeline);")]
        self.assertEqual(intro.count("lv_anim_set_completed_cb(&a, ui_timeline_show_data);"), 1, "level and gauge share dev.level")
        self.assertIn('lv_anim_set_user_data(&a, (void *)"dev.level");', intro)
        self.assertIn("lv_anim_set_duration(&a, 500);", intro)
        self.assertLess(intro.index("page->widgets.titled"), intro.index("ui_timeline_show_data"))
        helper = _function(page, "static void ui_timeline_show_data(")
        self.assertIn("ui_data_bindings_show_cached(bindings, (const char *)lv_anim_get_user_data(a))", helper)
        self.assertNotIn("write", helper.split("{", 1)[1])
        source = files["data/ui_data_bindings.c"]
        show = _function(source, "bool ui_data_bindings_show_cached(")
        self.assertIn("entry->valid && ui_data_bindings_show(bindings, entry->point, &entry->value)", show)
        self.assertNotIn("remember", show, "showing the cached value leaves the cache as it is")
        self.assertIn("return ui_data_bindings_show(bindings, entry->point, &entry->value);",
                      _function(source, "static bool ui_data_bindings_apply_internal("))
        self.assertIn("bool ui_data_bindings_show_cached(ui_data_bindings_t *bindings, const char *point);",
                      files["data/ui_data_bindings.h"])

    def test_component_actions_write_through_the_instance_route(self) -> None:
        component = {"name": "card", "data_ports": [{"id": "level", "type": "number", "direction": "inout"}], "widgets": [
            {"id": "val", "type": "slider", "x": 2, "y": 2, "width": 80, "height": 12,
             "binding": {"value": {"port": "level", "mode": "two_way"}}},
            {"id": "btn", "type": "button", "x": 2, "y": 20, "width": 40, "height": 20,
             "events": {"clicked": {"action": "set", "target": "val", "property": "value", "value": 50}}}]}
        pages = [{"name": "main", "widgets": [{"id": "left", "type": "component", "component": "card", "x": 0, "y": 0,
                                                "width": 100, "height": 60,
                                                "data_bindings": {"level": {"point": "dev.level", "mode": "two_way"}}}]}]
        spec = _spec([_LEVEL], pages=pages)
        spec["components"] = [component]
        with tempfile.TemporaryDirectory() as tmp:
            files = _generate(spec, Path(tmp))
        self.assertIn("ui_data_bindings_write_widget(comp->widgets.val, LV_EVENT_VALUE_CHANGED);",
                      _function(files["components/ui_component_card.c"], "static void btn_clicked_event_cb("))
        self.assertIn("ui_data_bindings_write_event(), bindings);", files["data/ui_data_bindings.c"])


class ArcLabelV2Tests(unittest.TestCase):
    def test_v2_arc_value_label_follows_drags_on_lvgl_8_and_9(self) -> None:
        widgets = [{"id": "gauge", "type": "arc", "x": 0, "y": 0, "width": 100, "height": 100, "value": 40},
                   {"id": "titled", "type": "arc", "x": 110, "y": 0, "width": 100, "height": 100, "text": "Speed"}]
        for version in ("8", "9"):
            with self.subTest(version), tempfile.TemporaryDirectory() as tmp:
                spec = {**_spec(widgets=widgets), "lvgl_version": version}
                spec.pop("lvgl_release")
                page = _generate(spec, Path(tmp), api=2)["pages/ui_page_main.c"]
                self.assertIn("lv_obj_add_event_cb(page->gauge, ui_arc_value_event, LV_EVENT_VALUE_CHANGED, NULL);", page)
                self.assertNotIn("page->titled, ui_arc_value_event", page)
                self.assertIn("(lv_obj_t *)lv_event_get_current_target(e)", page)


def _labels_for(points) -> list[dict]:
    return [{"id": f"l{index}", "type": "label", "x": 0, "y": 0, "width": 40, "height": 10, "text": "-",
             "binding": {"text": {"point": point["id"], "mode": "read"}}} for index, point in enumerate(points)]


class EventQueueAndSubscriptionTests(unittest.TestCase):
    def test_the_default_event_queue_holds_one_snapshot_of_every_point(self) -> None:
        from codegen.v3.lower import lower_project
        from codegen.v3.resources import data_binding_layout
        points = [{"id": f"dev.p{index}", "type": "string", "access": "read", "default": "x"} for index in range(40)]
        layout = data_binding_layout(lower_project(_spec(points, widgets=_labels_for(points)), generator_api_version=4))
        self.assertEqual(layout.event_queue, 41)
        few = data_binding_layout(lower_project(_spec(points[:3], widgets=_labels_for(points[:3])), generator_api_version=4))
        self.assertEqual(few.event_queue, 32, "small projects keep the old default")
        configured = data_binding_layout(lower_project(
            _spec(points, widgets=_labels_for(points), runtime={"event_queue_capacity": 8}), generator_api_version=4))
        self.assertEqual(configured.event_queue, 8, "an explicit contract value wins")
        with tempfile.TemporaryDirectory() as tmp:
            header = _generate(_spec(points, widgets=_labels_for(points)), Path(tmp))["data/ui_data_bindings.h"]
        self.assertIn("#ifndef UI_DATA_EVENT_QUEUE_CAPACITY\n#define UI_DATA_EVENT_QUEUE_CAPACITY 41u\n#endif", header)

    def test_a_queue_smaller_than_the_snapshot_is_reported(self) -> None:
        from domain.data_contract import collect_data_contract_issues
        points = [{"id": f"dev.p{index}", "type": "number", "access": "read", "default": 1} for index in range(5)]
        def warnings(runtime):
            spec = _spec(points, widgets=_labels_for(points)[:1], runtime=runtime)
            return [issue for issue in collect_data_contract_issues(spec) if issue.code == "data.runtime.event_queue_small"]
        small = warnings({"event_queue_capacity": 5})
        self.assertEqual(len(small), 1)
        self.assertEqual(small[0].level, "warning")
        self.assertEqual(small[0].dsl_path, "/data_contract/runtime/event_queue_capacity")
        self.assertIn("6", small[0].message)
        self.assertEqual(warnings({"event_queue_capacity": 6}), [])
        self.assertEqual(warnings(None), [])

    def test_a_page_change_does_not_resubscribe_session_points(self) -> None:
        points = [{"id": "dev.a", "type": "string", "access": "read", "default": "a"},
                  {"id": "dev.b", "type": "string", "access": "read", "default": "b", "subscription": "active_page"}]
        pages = [{"name": "main", "widgets": _labels_for(points[:1])},
                 {"name": "second", "widgets": [{**_labels_for(points[1:])[0], "id": "lb"}]}]
        with tempfile.TemporaryDirectory() as tmp:
            source = _generate(_spec(points, pages=pages), Path(tmp))["data/ui_data_bindings.c"]
        bind = _function(source, "void ui_data_bindings_bind_active(")
        self.assertIn("ui_data_bindings_unsubscribe_page(bindings);", bind)
        self.assertNotIn("ui_data_bindings_unsubscribe_active(", bind)
        page_level = _function(source, "static void ui_data_bindings_unsubscribe_page(")
        self.assertIn('"dev.b"', page_level)
        self.assertNotIn('"dev.a"', page_level)
        self.assertNotIn("unsubscribe_sample(bindings->port->context, ui_data_bindings_on_sample", page_level)
        subscribe = _function(source, "static void ui_data_bindings_subscribe_if_active(")
        session = subscribe[subscribe.index("if (!bindings->session_points_subscribed"):subscribe.index("bool page_subscribed")]
        self.assertIn('"dev.a"', session)
        self.assertNotIn('"dev.b"', session)
        self.assertIn("case UI_PAGE_ID_SECOND:", subscribe)
        self.assertNotIn("case UI_PAGE_ID_MAIN:", subscribe, "no page-level work for a page without active_page points")
        # Port changes and deinit still drop every subscription.
        self.assertIn("ui_data_bindings_unsubscribe_active(bindings);", _function(source, "void ui_data_bindings_set_port("))
        self.assertIn("ui_data_bindings_unsubscribe_active(bindings);", _function(source, "void ui_data_bindings_deinit("))
        self.assertIn("bindings->session_points_subscribed = false;", _function(source, "static void ui_data_bindings_unsubscribe_active("))

    def _subscribe(self, points, pages) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            source = _generate(_spec(points, pages=pages), Path(tmp))["data/ui_data_bindings.c"]
        return _function(source, "static void ui_data_bindings_subscribe_if_active(")

    def _mixed(self) -> str:
        points = [{"id": "dev.a", "type": "string", "access": "read", "default": "a"},
                  {"id": "dev.b", "type": "string", "access": "read", "default": "b", "subscription": "active_page"}]
        return self._subscribe(points, [{"name": "main", "widgets": _labels_for(points[:1])},
                                        {"name": "second", "widgets": [{**_labels_for(points[1:])[0], "id": "lb"}]}])

    def test_a_whole_port_only_adapter_renews_its_stream_for_active_page_points(self) -> None:
        # A v1/v2 port with only subscribe()/unsubscribe(): the page's points come with the renewed snapshot,
        # as from a whole-port sample stream (review F2).
        page = self._mixed()
        page = page[page.index("case UI_PAGE_ID_SECOND:"):page.index("default: break;")]
        legacy = page[page.index("if (!page_subscribed && port->subscribe) {"):page.index("break;")]
        self.assertIn("if (bindings->subscribed && port->unsubscribe) port->unsubscribe(port->context, ui_data_bindings_on_change, bindings);", legacy)
        self.assertIn("bindings->subscribed = port->subscribe(port->context, ui_data_bindings_on_change, bindings);", legacy)
        self.assertIn('page_subscribed = port->subscribe_point(port->context, "dev.b", ui_data_bindings_on_change, bindings) || page_subscribed;', page)
        self.assertLess(page.index("port->subscribe_point("), page.index("port->subscribe(port->context"), "per point first")
        # Without session points the stream is subscribed for the page alone.
        alone = [{"id": "dev.b", "type": "string", "access": "read", "default": "b", "subscription": "active_page"}]
        only_page = self._subscribe(alone, [{"name": "main", "widgets": [{**_labels_for(alone)[0], "id": "lb"}]}])
        self.assertIn("bindings->subscribed = port->subscribe(port->context, ui_data_bindings_on_change, bindings);", only_page)
        self.assertNotIn("session_points_subscribed", only_page)

    def test_a_failed_session_subscription_is_tried_again_on_the_next_page_change(self) -> None:
        # Nothing is marked subscribed unless a call succeeded (review F4).
        subscribe = self._mixed()
        session = subscribe[subscribe.index("if (!bindings->session_points_subscribed"):subscribe.index("bool page_subscribed")]
        self.assertIn("if (!bindings->session_points_subscribed && !bindings->sample_stream && !bindings->subscribed) {", session)
        self.assertIn("bindings->session_points_subscribed = sample_subscribed;", session)
        self.assertNotIn("= true;", session)

    def test_a_stream_subscribed_for_the_session_is_not_renewed_by_the_same_call(self) -> None:
        # Its snapshot already carried the page's points; a second one would overflow the queue (review F5).
        subscribe = self._mixed()
        self.assertIn("if (!sample_subscribed && port->subscribe_sample) stream_subscribed = bindings->sample_stream = port->subscribe_sample(", subscribe)
        self.assertIn("if (!sample_subscribed && !bindings->sample_stream && port->subscribe) stream_subscribed = bindings->subscribed = port->subscribe(", subscribe)
        self.assertIn("bool page_subscribed = stream_subscribed;", subscribe)
        page = subscribe[subscribe.index("case UI_PAGE_ID_SECOND:"):]
        for call in ("if (!page_subscribed && port->subscribe_sample_point) {", "if (!page_subscribed && port->subscribe_sample) {",
                     "if (!page_subscribed && port->subscribe_point) {", "if (!page_subscribed && port->subscribe) {"):
            self.assertIn(call, page)


class TextStorageTests(unittest.TestCase):
    def test_only_text_points_own_text_buffers(self) -> None:
        from codegen.v3.lower import lower_project
        from codegen.v3.resources import data_binding_layout
        name = {"id": "dev.name", "type": "string", "access": "read", "default": "probe"}
        label = {"id": "name", "type": "label", "x": 0, "y": 30, "width": 120, "height": 20,
                 "binding": {"text": {"point": "dev.name", "mode": "read"}}}
        numeric = [{"id": f"dev.n{index}", "type": "number", "access": "read", "default": 1} for index in range(10)]
        spec = _spec([*numeric, name], widgets=[label, *(
            {"id": f"n{index}", "type": "bar", "x": 0, "y": 60, "width": 80, "height": 10,
             "binding": {"value": {"point": f"dev.n{index}", "mode": "read"}}} for index in range(10))])
        layout = data_binding_layout(lower_project(spec, generator_api_version=4))
        self.assertEqual((layout.points, layout.text_points, layout.write_text_points, layout.text_event_queue), (11, 1, 0, 2))
        with tempfile.TemporaryDirectory() as tmp:
            files = _generate(spec, Path(tmp))
        header, source = files["data/ui_data_bindings.h"], files["data/ui_data_bindings.c"]
        entry = header[header.index("typedef struct ui_data_binding_cache_entry_t"):header.index("} ui_data_binding_cache_entry_t;")]
        event = header[header.index("typedef struct ui_data_event_t"):header.index("} ui_data_event_t;")]
        self.assertNotRegex(entry, r"char \w+\[", "a cache entry points to its text storage, if any")
        self.assertNotRegex(event, r"char \w+\[", "an event borrows a text slot only for a string")
        self.assertIn("ui_data_point_text_t point_texts[UI_DATA_TEXT_POINTS];", header)
        self.assertNotIn("write_texts[", header, "no writable text point")
        self.assertIn("char event_texts[UI_DATA_TEXT_EVENT_QUEUE_CAPACITY][UI_DATA_POINT_TEXT_CAPACITY];", header)
        lookup = _function(source, "static ui_data_point_text_t *ui_data_bindings_point_text(")
        self.assertIn('if (strcmp(point, "dev.name") == 0) return &bindings->point_texts[0];', lookup)
        self.assertNotIn("dev.n0", lookup)
        self.assertIn("ui_data_bindings_replace_queued_text(bindings, event, value, &owner)", _function(source, "static bool ui_data_bindings_enqueue("))
        replace = _function(source, "static bool ui_data_bindings_replace_queued_text(")
        self.assertIn("if (index == bindings->event_tail) break;", replace, "the event being processed keeps its text")
        self.assertIn("event->device_sequence <= queued->device_sequence) return true;", replace, "an older sample never replaces a newer one")

    def test_a_newer_text_past_a_disconnection_or_an_acknowledgement_reuses_the_waiting_slot(self) -> None:
        # Review F1: with a disconnection or a write acknowledgement of the point between them, the waiting
        # text is skipped and its slot goes to the newer text, queued last; a text change may also take the
        # slot of an acknowledgement's confirmed text, so the newest text is never dropped for want of a slot.
        with tempfile.TemporaryDirectory() as tmp:
            files = _generate(_spec([_NAME], widgets=[{"id": "ta", "type": "textarea", "x": 0, "y": 0, "width": 120, "height": 36,
                                                        "binding": {"text": {"point": "dev.name", "mode": "two_way"}}}]), Path(tmp))
        header, source = files["data/ui_data_bindings.h"], files["data/ui_data_bindings.c"]
        self.assertIn("bool event_text_used[UI_DATA_TEXT_EVENT_QUEUE_CAPACITY];", header)
        self.assertNotIn("event_text_count", header, "slots are released by index, not in queue order")
        self.assertIn("UI_DATA_EVENT_SKIPPED", header)
        replace = _function(source, "static bool ui_data_bindings_replace_queued_text(")
        self.assertIn("if (queued->kind == UI_DATA_EVENT_SKIPPED || queued->point != event->point) continue;", replace)
        self.assertIn("if (queued->kind != UI_DATA_EVENT_CHANGE || !queued->has_text) { passed = true; continue; }", replace)
        self.assertIn("if (passed) { *older = queued; return false; }", replace)
        self.assertLess(replace.index("<= queued->device_sequence) return true;"), replace.index("if (passed)"))
        slot = _function(source, "static int ui_data_bindings_find_text_slot(")
        self.assertIn("if (queued->kind == UI_DATA_EVENT_WRITE_ACK && queued->has_text) { *owner = queued; return queued->text_slot; }", slot)
        enqueue = _function(source, "static bool ui_data_bindings_enqueue(")
        self.assertIn("int slot = owner ? (int)owner->text_slot : ui_data_bindings_find_text_slot(bindings, !value_optional, &owner);", enqueue)
        self.assertIn("if (owner->kind == UI_DATA_EVENT_CHANGE) owner->kind = UI_DATA_EVENT_SKIPPED;", enqueue)
        self.assertLess(enqueue.index("ui_data_bindings_replace_queued_text("), enqueue.index("if (next == bindings->event_tail)"),
                        "a text that takes a waiting one's place needs no queue entry")
        drain = _function(source, "void ui_data_bindings_process_pending(")
        self.assertIn("else if (event.kind == UI_DATA_EVENT_WRITE_ACK) {", drain)
        self.assertIn("if (event.has_text) bindings->event_text_used[event.text_slot] = false;", drain)

    def test_every_capacity_macro_can_be_overridden_by_the_board(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            header = _generate(_spec([_LEVEL, _NAME], commands=[_START], widgets=[_SLIDER]), Path(tmp))["data/ui_data_bindings.h"]
        defined = re.findall(r"^#define (UI_DATA_\w+_CAPACITY) ", header, re.M)
        self.assertGreaterEqual(len(defined), 9)
        for name in defined:
            self.assertIn(f"#ifndef {name}\n#define {name} ", header, name)
        self.assertIn("#define UI_DATA_POINT_TEXT_CAPACITY UI_DATA_STRING_CAPACITY", header)
        self.assertIn("ui_data_write_text_t write_texts[UI_DATA_WRITE_TEXT_POINTS];", header)


class EditorRuntimeCapacityTests(unittest.TestCase):
    def test_the_data_center_sets_and_clears_runtime_capacities(self) -> None:
        from application.editor_service import EditorService
        from domain.data_contract import contract_projection
        service = EditorService()
        self.assertFalse(service._set_data_runtime({"runtime": {"string_capacity": 64}})["ok"], "no contract yet")
        spec = _spec([_LEVEL], widgets=[_SLIDER])
        service._write_spec_to_editor(spec)
        projection = contract_projection(service.read_spec())["runtime"]
        self.assertEqual((projection["string_capacity"], projection["event_queue_capacity"]), (None, None))
        self.assertEqual(projection["defaults"]["event_queue_capacity"], 32)
        result = service.handle_command({"name": "set_data_runtime", "payload": {"runtime": {
            "string_capacity": 64, "event_queue_capacity": 12, "command_queue_capacity": None}}})
        self.assertTrue(result.get("ok", True), result)
        contract = service.read_spec()["data_contract"]
        self.assertEqual(contract["runtime"], {"string_capacity": 64, "event_queue_capacity": 12})
        self.assertEqual(contract["version"], 2, "the contract version is kept")
        self.assertEqual(contract_projection(service.read_spec())["runtime"]["string_capacity"], 64)
        for bad in (1, 2.5, float("inf"), float("nan"), True, "12"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "事件队列必须是 2–4096 的整数"):
                service._set_data_runtime({"runtime": {"event_queue_capacity": bad}})
        service._set_data_runtime({"runtime": {"string_capacity": "", "event_queue_capacity": None}})
        self.assertNotIn("runtime", service.read_spec()["data_contract"])


class CommandResultTests(unittest.TestCase):
    _COMMANDS = [{"id": "dev.say", "payload_type": "none", "requires_confirmation": True},
                 {"id": "dev.count", "payload_type": "none", "requires_confirmation": True, "result_type": "number"},
                 {"id": "dev.go", "payload_type": "boolean", "requires_confirmation": True, "result_type": "none"}]

    def test_result_types_are_part_of_the_contract(self) -> None:
        from domain.data_contract import collect_data_contract_issues, contract_projection, declared_commands
        commands, issues = declared_commands(_spec(commands=[*self._COMMANDS, {"id": "dev.alias", "result_type": "string"}]))
        self.assertEqual(issues, [])
        self.assertEqual([command.result_type for command in commands], ["text", "number", "none", "text"])
        bad = _spec(commands=[{"id": "dev.bad", "result_type": "color"}])
        self.assertIn("data.command.result_type", {issue.code for issue in collect_data_contract_issues(bad)})
        projected = {row["id"]: row["result_type"] for row in contract_projection(_spec(commands=self._COMMANDS))["commands"]}
        self.assertEqual(projected, {"dev.say": "text", "dev.count": "number", "dev.go": "none"})

    def test_the_command_queue_and_result_buffer_follow_the_contract(self) -> None:
        from codegen.v3.lower import lower_project
        from codegen.v3.resources import data_binding_layout
        def layout(commands, runtime=None):
            return data_binding_layout(lower_project(_spec(commands=commands, runtime=runtime), generator_api_version=4))
        self.assertEqual((layout(self._COMMANDS).command_queue, layout(self._COMMANDS).command_result), (8, 256))
        self.assertEqual(layout(self._COMMANDS[1:]).command_result, 1, "no command answers with text")
        self.assertEqual(layout(self._COMMANDS, {"command_queue_capacity": 32}).command_queue, 32)

    def test_acknowledgements_keep_typed_results_and_cut_long_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            files = _generate(_spec(commands=self._COMMANDS), Path(tmp))
        source, header = files["data/ui_data_bindings.c"], files["data/ui_data_bindings.h"]
        self.assertIn("#ifndef UI_DATA_COMMAND_QUEUE_CAPACITY\n#define UI_DATA_COMMAND_QUEUE_CAPACITY 8u\n#endif", header)
        event = header[header.index("typedef struct ui_data_command_event_t"):header.index("} ui_data_command_event_t;")]
        self.assertNotIn("payload", event, "an acknowledgement no longer copies the command it answers")
        result_ok = _function(source, "static bool ui_data_bindings_command_result_ok(")
        self.assertIn('if (strcmp(command, "dev.count") == 0) return result->type == UI_DATA_VALUE_NUMBER;', result_ok)
        self.assertIn('if (strcmp(command, "dev.go") == 0) return false;', result_ok)
        self.assertNotIn("dev.say", result_ok, "text commands take any result")
        enqueue = _function(source, "static bool ui_data_bindings_enqueue_command_ack(")
        self.assertEqual(enqueue.count("return false;"), 2, "only a missing request or a full queue drops an acknowledgement")
        self.assertIn("& 0xC0u) == 0x80u) --length;", enqueue, "text is cut at a UTF-8 character boundary")


class EditorCommandResultTests(unittest.TestCase):
    def test_the_data_center_sets_a_command_result_type(self) -> None:
        from application.editor_service import EditorService
        service = EditorService()
        service._write_spec_to_editor(_spec(commands=CommandResultTests._COMMANDS))
        result = service.handle_command({"name": "set_data_command_result", "payload": {"id": "dev.say", "result_type": "boolean"}})
        self.assertTrue(result.get("ok", True), result)
        commands = {item["id"]: item for item in service.read_spec()["data_contract"]["commands"]}
        self.assertEqual(commands["dev.say"]["result_type"], "boolean")
        service._set_data_command_result({"id": "dev.count", "result_type": "text"})
        commands = {item["id"]: item for item in service.read_spec()["data_contract"]["commands"]}
        self.assertNotIn("result_type", commands["dev.count"], "text is the default")
        with self.assertRaisesRegex(ValueError, "命令结果类型"):
            service._set_data_command_result({"id": "dev.go", "result_type": "color"})
        self.assertFalse(service._set_data_command_result({"id": "dev.missing", "result_type": "none"})["ok"])


class ThreadingContractTests(unittest.TestCase):
    def test_headers_and_readme_agree_that_callbacks_run_on_the_ui_thread(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            files = _generate(_spec([_LEVEL], widgets=[_SLIDER]), Path(tmp))
        bindings, port = files["data/ui_data_bindings.h"], files["data/ui_data_port.h"]
        self.assertNotIn("SPSC", bindings)
        self.assertNotIn("producer thread", bindings)
        self.assertIn("all on the LVGL/UI", bindings)
        self.assertIn("process_pending every", bindings)
        self.assertIn("UI_DATA_POLL_PERIOD_MS", bindings)
        self.assertIn("acknowledgements) on the LVGL/UI thread", port)
        self.assertIn("on the LVGL/UI thread", files["user/ui_device_data_port.c"])
        readme = (Path(__file__).resolve().parents[2] / "README.md").read_text(encoding="utf-8")
        self.assertIn("端口的所有回调（变化推送、采样、写入确认和命令确认）都必须在 LVGL/UI 线程执行", readme)
        self.assertNotIn("生成器不擅自创建轮询节奏", readme)
        self.assertIn("每 `UI_DATA_POLL_PERIOD_MS`", readme)


if __name__ == "__main__":
    unittest.main()
