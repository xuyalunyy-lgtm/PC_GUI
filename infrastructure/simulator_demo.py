"""Select native-only demonstration targets without changing the user's project."""
from __future__ import annotations

from codegen.c_support import c_utf8_string
from codegen.preview_hooks import PreviewHooks
from domain.project import widget_parent_id
from domain.widget_content import DEFAULT_SAMPLES, DEFAULT_TABLE


_KEYS = ("状态", "负载", "温度", "转速", "电流")
_SCENES = (
    ("平稳运行", "34 °C", "1200 rpm", "1.8 A", 0x08786B, (28, 32, 30, 36, 38, 34, 29, 31, 37, 40, 33, 36)),
    ("高负载", "57 °C", "2450 rpm", "4.2 A", 0xAD5800, (36, 40, 47, 42, 54, 65, 61, 72, 68, 79, 83, 78)),
    ("异常告警", "88 °C", "3120 rpm", "6.8 A", 0xC02F35, (78, 84, 65, 92, 75, 80, 97, 68, 83, 99, 89, 96)),
)
_VALUES = tuple((state, f"{history[-1]} %", temp, speed, current)
                for state, temp, speed, current, _, history in _SCENES)


def demo_data_header() -> str:
    """Keep the curve's last sample, the readouts and their subset font in sync."""
    def strings(row):
        return "{" + ", ".join(map(c_utf8_string, row)) + "}"

    values = ",\n    ".join(strings(row) for row in _VALUES)
    colors = ", ".join(f"0x{color:06X}" for *_, color, _history in _SCENES)
    samples = ",\n    ".join("{" + ", ".join(map(str, history)) + "}" for *_, history in _SCENES)
    return f"""enum {{ UI_DEMO_ROWS = {len(_KEYS)}, UI_DEMO_GROUPS = {len(_SCENES)}, UI_DEMO_POINTS = {len(_SCENES[0][-1])} }};
static const char *const ui_demo_keys[UI_DEMO_ROWS] = {strings(_KEYS)};
static const char *const ui_demo_values[UI_DEMO_GROUPS][UI_DEMO_ROWS] = {{
    {values}
}};
static const uint32_t ui_demo_colors[UI_DEMO_GROUPS] = {{{colors}}};
static const uint8_t ui_demo_history[UI_DEMO_GROUPS][UI_DEMO_POINTS] = {{
    {samples}
}};
"""


def _uses_default_data(widget: dict) -> bool:
    kind = widget["type"]
    if kind == "chart":
        return not widget.get("samples") or tuple(widget["samples"]) == DEFAULT_SAMPLES
    if kind == "table":
        return not (widget.get("text") or "").strip() or widget["text"] == DEFAULT_TABLE
    if kind in {"bar", "arc"}:
        return "value" not in widget or widget["value"] == (65 if kind == "arc" else 50)
    if kind == "led":
        return "value" not in widget and widget.get("checked", True)
    return kind in {"list", "meter", "scale"} and "value" not in widget


def demo_hooks(project: dict) -> PreviewHooks | None:
    targets = set()
    for collection in ("pages", "components"):
        for scope in project.get(collection, ()):
            widgets = scope.get("widgets", ())
            occupied = {widget_parent_id(widget) for widget in widgets}
            driven = {track["widget"] for timeline in scope.get("timelines", ())
                      for track in timeline["tracks"] if track.get("property") == "value"}
            driven.update(binding["widget"] for binding in scope.get("prop_bindings", {}).values())
            driven.update(event.get("target") for widget in widgets for event in (widget.get("events") or {}).values()
                          if isinstance(event, dict) and event.get("action") in {"set", "toggle"})
            for widget in widgets:
                if (widget["id"] in occupied or widget["id"] in driven or widget.get("binding")
                        or widget.get("external_control") or widget.get("events") or widget.get("animation")
                        or (widget["type"] != "table" and widget.get("text"))):
                    continue
                if _uses_default_data(widget):
                    targets.add((collection, scope["name"], widget["id"]))
    if not targets:
        return None
    glyphs = "".join(_KEYS) + "".join("".join(row) for row in _VALUES) + "0123456789-"
    return PreviewHooks(frozenset(targets), "".join(sorted(set(glyphs))))
