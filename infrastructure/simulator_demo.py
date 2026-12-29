"""Select native-only demonstration targets without changing the user's project."""
from __future__ import annotations

from codegen.c_support import c_utf8_string
from codegen.preview_hooks import DemoSeries, PreviewHooks
from domain.project import widget_parent_id
from domain.simulator_data import valid_series
from domain.widget_content import DEFAULT_SAMPLES, DEFAULT_TABLE
from infrastructure.font_subset import _glyphs


_KEYS = ("状态", "负载", "温度", "转速", "电流")
_SCENES = (
    ("平稳运行", "34 °C", "1200 rpm", "1.8 A", 0x08786B, (28, 32, 30, 36, 38, 34, 29, 31, 37, 40, 33, 36)),
    ("高负载", "57 °C", "2450 rpm", "4.2 A", 0xAD5800, (36, 40, 47, 42, 54, 65, 61, 72, 68, 79, 83, 78)),
    ("异常告警", "88 °C", "3120 rpm", "6.8 A", 0xC02F35, (78, 84, 65, 92, 75, 80, 97, 68, 83, 99, 89, 96)),
)
_VALUES = tuple((state, f"{history[-1]} %", temp, speed, current)
                for state, temp, speed, current, _, history in _SCENES)


def _frame(channel: str, value) -> str:
    if channel == "chart":
        samples = ", ".join(map(str, value))
        return f"{{ .count = {len(value)}, .samples = (const int16_t[]){{{samples}}} }}"
    if channel == "table":
        rows = [row.split("|") for row in value.split("\n")]
        columns = max(map(len, rows))
        cells = ", ".join(c_utf8_string(cell) for row in rows for cell in row + [""] * (columns - len(row)))
        return (f"{{ .count = {len(rows)}, .columns = {columns}, "
                f".cells = (const char *const[]){{{cells}}} }}")
    if channel == "list":
        rows = value.split("\n")
        cells = ", ".join(c_utf8_string(row.replace("|", "   ")) for row in rows)
        return f"{{ .count = {len(rows)}, .cells = (const char *const[]){{{cells}}} }}"
    if channel in ("bg_color", "text_color"):
        return f"{{ .number = 0x{int(value[1:], 16):06X} }}"
    if isinstance(value, str):
        return f"{{ .text = {c_utf8_string(value)} }}"
    return f"{{ .number = {int(value)} }}"


def _series_header(series: tuple[DemoSeries, ...]) -> str:
    if not series:
        return ""
    lines = ["#define UI_SIM_HAS_SERIES 1", "static const ui_demo_series_t ui_demo_series[] = {"]
    for item in series:
        channel = item.kind if item.prop in {"value", "display", "text", "options"} else item.prop
        low, high = 0, 100
        if channel == "chart":
            # Keep the axis fixed across all frames, including negative samples.
            low = min(low, min(min(row) for row in item.values))
            high = max(high, max(max(row) for row in item.values))
        lines.append(f"    {{ UI_SERIES_{channel.upper()}, {item.interval_ms}, {len(item.values)}, "
                     f"{low}, {high}, (const ui_demo_frame_t[]){{")
        lines.extend("        " + _frame(channel, value) + "," for value in item.values)
        lines.append("    } },")
    return "\n".join([*lines, "};", ""])


def demo_data_header(hooks: PreviewHooks | None = None) -> str:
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
""" + (_series_header(hooks.series) if hooks else "")


def _series_text(item: DemoSeries) -> str:
    if item.prop == "display" and item.kind in {"list", "table"}:
        return "".join(item.values).replace("|", " ")
    if item.prop in {"text", "options"}:
        return "".join(item.values)
    if item.prop == "value" and item.kind in {"arc", "spinbox"}:
        return "0123456789-"
    return ""


def demo_font_spec(project: dict, hooks: PreviewHooks | None) -> dict:
    """Attribute mock text to the right font sizes in the simulator's font conversion only."""
    if not hooks or not hooks.series:
        return project
    text = {item.target: value for item in hooks.series if (value := _series_text(item))}
    if not text:
        return project
    result = dict(project)
    for collection in ("pages", "components"):
        if collection not in project:
            continue
        result[collection] = []
        for scope in project[collection]:
            widgets = []
            for widget in scope.get("widgets", ()):
                value = text.get((collection, scope["name"], widget["id"]))
                widgets.append({**widget, "_simulation": {"text": value}} if value else widget)
            result[collection].append({**scope, "widgets": widgets})

    def expanded(font):
        # A font restricted to explicit characters bypasses ordinary text collection.
        if not font.get("characters"):
            return font
        extra = "".join(f" U+{ord(ch):04X}" for ch in hooks.default_glyphs)
        return {**font, "characters": font["characters"] + extra}

    if "project_font" in project:
        result["project_font"] = expanded(project["project_font"])
    if "project_fonts" in project:
        result["project_fonts"] = [expanded(font) for font in project["project_fonts"]]
    return result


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
    series = []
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
                target = (collection, scope["name"], widget["id"])
                configured = widget.get("simulator_data")
                if configured:
                    if not isinstance(configured, dict):
                        continue
                    for prop, row in configured.items():
                        if prop == "display" and widget["type"] == "list" and widget["id"] in occupied:
                            continue
                        if valid_series(widget, prop, row):
                            values = tuple(tuple(v) if isinstance(v, list) else v for v in row["values"])
                            series.append(DemoSeries(target, widget["type"], prop, row["interval_ms"], values))
                    continue
                if (widget["id"] in occupied or widget["id"] in driven or widget.get("binding")
                        or widget.get("external_control") or widget.get("events") or widget.get("animation")
                        or (widget["type"] != "table" and widget.get("text"))):
                    continue
                if _uses_default_data(widget):
                    targets.add(target)
    if not targets and not series:
        return None
    glyphs = _glyphs(_series_text(item) for item in series)
    if targets:
        glyphs.update("".join(_KEYS) + "".join("".join(row) for row in _VALUES) + "0123456789-")
    targets.update(item.target for item in series)
    series.sort(key=lambda item: (item.target, item.prop))
    return PreviewHooks(frozenset(targets), "".join(sorted(glyphs)), tuple(series))
