"""Project-owned color palettes, top-layer panels and page-local LVGL timelines."""
from __future__ import annotations

import re

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
HEX = re.compile(r"#[0-9a-fA-F]{6}\Z")
TRACKS = ("x", "y", "opa", "width", "height", "scale", "value")
CURVES = ("linear", "ease_out", "overshoot")
SNAP = ("none", "start", "end", "center")
SCROLLBARS = ("off", "on", "active", "auto")
GRADIENTS = ("none", "ver", "hor")


def identifier(value, path):
    if not isinstance(value, str) or not IDENT.fullmatch(value):
        raise ValueError(f"{path}: expected an identifier")
    return value


def integer(value, lo, hi, path):
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"{path}: expected an integer from {lo} to {hi}")
    return value


def color_ref(value):
    return isinstance(value, str) and (HEX.fullmatch(value) or
                                       value.startswith("$") and IDENT.fullmatch(value[1:]))


def palettes(project):
    base = project.get("design_tokens", {})
    themes = project.get("themes", {})
    if not isinstance(base, dict) or not isinstance(themes, dict):
        raise ValueError("design_tokens and themes must be objects")
    if not base and not themes and "default_theme" not in project:
        return {}
    for key, value in base.items():
        identifier(key, "design_tokens")
        if not isinstance(value, str) or not HEX.fullmatch(value):
            raise ValueError(f"design_tokens.{key}: expected #RRGGBB")
    result = {}
    for name, overrides in (themes or {"light": {}}).items():
        identifier(name, "themes")
        if not isinstance(overrides, dict) or set(overrides) - base.keys():
            raise ValueError(f"themes.{name}: define the tokens in design_tokens first")
        if any(not isinstance(v, str) or not HEX.fullmatch(v) for v in overrides.values()):
            raise ValueError(f"themes.{name}: expected #RRGGBB colors")
        result[name] = {**base, **overrides}
    if len({n.upper() for n in result} | {"COUNT"}) != len(result) + 1:
        raise ValueError("theme names must have distinct C enum constants")
    default = project.get("default_theme", next(iter(result)))
    if default not in result:
        raise ValueError(f"default_theme: unknown theme {default}")
    return {default: result[default], **result}


def theme_slots(project):
    """Canonical (property, token) slots, shared across instances and selectors."""
    slots = set()
    def collect(props):
        for key, val in props.items():
            if key.endswith("_color") and isinstance(val, str) and val.startswith("$"):
                slots.add(("bg_color" if key in ("indicator_color", "knob_color") else key, val[1:]))
    collect(project.get("screen", {}))
    collect(project.get("style", {}))
    for overlay in project.get("overlays", ()):
        collect(overlay)
    for scope in (*project.get("pages", ()), *project.get("components", ())):
        collect(scope.get("style", {}))
        for w in scope.get("widgets", ()):
            collect(w.get("style", {}))
            for rule in w.get("styles", ()):
                collect(rule.get("props", {}))
    return sorted(slots)


def validate_presentation(project):
    colors = palettes(project)
    tokens = next(iter(colors.values()), {})
    pages = {p["name"]: {w["id"]: w for w in p.get("widgets", ())} for p in project["pages"]}
    overlays = project.get("overlays", [])
    if not isinstance(overlays, list):
        raise ValueError("overlays must be an array")
    names = set()
    for overlay in overlays:
        if not isinstance(overlay, dict):
            raise ValueError("overlays: expected an object")
        name = identifier(overlay.get("name"), "overlays.name")
        if name in names or overlay.get("kind") not in ("bar", "modal", "toast"):
            raise ValueError(f"overlays.{name}: duplicate name or invalid kind")
        names.add(name)
        if overlay.get("align", "top") not in ("top", "center", "bottom"):
            raise ValueError(f"overlays.{name}.align: expected top, center or bottom")
        for field in ("width", "height", "timeout_ms"):
            if field in overlay:
                integer(overlay[field], 1, 32767 if field != "timeout_ms" else 3600000, field)
        if "text" in overlay and not isinstance(overlay["text"], str):
            raise ValueError(f"overlays.{name}.text: expected a string")
        for field in ("bg_color", "text_color"):
            val = overlay.get(field)
            if val is not None and (not color_ref(val) or val.startswith("$") and val[1:] not in tokens):
                raise ValueError(f"overlays.{name}.{field}: invalid color or token")
        buttons = overlay.get("buttons", [])
        if not isinstance(buttons, list):
            raise ValueError(f"overlays.{name}.buttons: expected an array")
        for b in buttons:
            if not isinstance(b, dict) or not isinstance(b.get("text"), str) or ("page" in b and b["page"] not in pages):
                raise ValueError(f"overlays.{name}.buttons: expected text and an optional destination page")
        refs = overlay.get("show_on", [])
        if not isinstance(refs, list):
            raise ValueError(f"overlays.{name}.show_on: expected an array")
        for ref in refs:
            if not isinstance(ref, dict) or ref.get("widget") not in pages.get(ref.get("page"), {}):
                raise ValueError(f"overlays.{name}.show_on: unknown page/widget")
    for _, token in theme_slots(project):
        if token not in tokens:
            raise ValueError(f"unknown design token: ${token}")
    for p in project["pages"]:
        timelines = p.get("timelines", [])
        if not isinstance(timelines, list):
            raise ValueError(f"{p['name']}.timelines must be an array")
        known = set()
        widgets = pages[p["name"]]
        for timeline in timelines:
            if not isinstance(timeline, dict):
                raise ValueError("timelines: expected an object")
            name = identifier(timeline.get("name"), "timelines.name")
            trigger = timeline.get("trigger")
            if not isinstance(trigger, dict) or name in known:
                raise ValueError(f"timelines.{name}: duplicate name or missing trigger")
            known.add(name)
            event = trigger.get("event")
            if event not in ("page_enter", "clicked", "data_changed"):
                raise ValueError(f"timelines.{name}: invalid trigger event")
            if event != "page_enter" and trigger.get("widget") not in widgets:
                raise ValueError(f"timelines.{name}.trigger.widget: unknown widget")
            if event == "page_enter" and "widget" in trigger:
                raise ValueError(f"timelines.{name}: page_enter targets the page root")
            tracks = timeline.get("tracks")
            if not isinstance(tracks, list) or not tracks:
                raise ValueError(f"timelines.{name}: expected at least one track")
            for t in tracks:
                if not isinstance(t, dict) or t.get("widget") not in widgets or t.get("property") not in TRACKS:
                    raise ValueError(f"timelines.{name}: invalid track target/property")
                prop = t["property"]
                if prop == "value" and widgets[t["widget"]]["type"] not in ("bar", "slider", "arc", "spinbox"):
                    raise ValueError(f"timelines.{name}: value needs a numeric control")
                if t.get("easing", "linear") not in CURVES:
                    raise ValueError(f"timelines.{name}: invalid easing")
                lo, hi = {"opa": (0, 255), "scale": (1, 4096), "width": (0, 32767),
                          "height": (0, 32767), "value": (-2147483647, 2147483647)}.get(prop, (-32768, 32767))
                for k in ("from", "to"):
                    integer(t.get(k), lo, hi, f"timelines.{name}.{k}")
                integer(t.get("duration_ms", 250), 1, 60000, "duration_ms")
                integer(t.get("delay_ms", 0), 0, 60000, "delay_ms")


def overlay_specs(project):
    width, height = (int(project["screen"][k]) for k in ("width", "height"))
    return tuple({
        "name": o["name"], "kind": o["kind"], "text": o.get("text", ""),
        "font_size": int(project["screen"].get("font_size", 14)),
        "align": o.get("align", {"bar": "top", "modal": "center", "toast": "bottom"}[o["kind"]]),
        "width": o.get("width", width if o["kind"] == "bar" else max(1, width * 3 // 4)),
        "height": o.get("height", min(height, 96 if o["kind"] == "modal" else 40)),
        "timeout_ms": o.get("timeout_ms", 2000 if o["kind"] == "toast" else 0),
        "bg_color": o.get("bg_color", "#263238"), "text_color": o.get("text_color", "#FFFFFF"),
        "buttons": o.get("buttons", []), "show_on": o.get("show_on", []),
    } for o in project.get("overlays", ()))
