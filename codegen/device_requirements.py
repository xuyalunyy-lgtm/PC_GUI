"""Board integration requirements for the projected LVGL export."""
from domain.asset_settings import uses_compressed_fonts
from domain.lvgl_targets import project_target
from domain.widget_schema import LABEL_FEATURE_WIDGET_TYPES, WIDGET_SCHEMAS


_MONTSERRAT_SIZES = frozenset(range(8, 50, 2))

# Features LVGL's lv_conf_template.h turns on (and LV_USE_SNAPSHOT, which boards
# often do) that a generated UI may not need: lv_conf_ui_requirements.h lists the
# unused ones as suggestions.  LV_USE_THEME_DEFAULT stays: the UI is styled on it.
_OPTIONAL_FEATURES = {
    "9": ("ANIMIMG", "ARC", "ARCLABEL", "BAR", "BUTTON", "BUTTONMATRIX", "CALENDAR", "CANVAS", "CHART", "CHECKBOX",
          "DROPDOWN", "IMAGE", "IMAGEBUTTON", "KEYBOARD", "LABEL", "LED", "LINE", "LIST", "MENU", "MSGBOX", "ROLLER",
          "SCALE", "SLIDER", "SPAN", "SPINBOX", "SPINNER", "SWITCH", "TABLE", "TABVIEW", "TEXTAREA", "TILEVIEW", "WIN",
          "THEME_SIMPLE", "THEME_MONO", "FLEX", "GRID", "OBSERVER", "SNAPSHOT"),
    "8": ("ANIMIMG", "ARC", "BAR", "BTN", "BTNMATRIX", "CALENDAR", "CANVAS", "CHART", "CHECKBOX", "COLORWHEEL",
          "DROPDOWN", "IMG", "IMGBTN", "KEYBOARD", "LABEL", "LED", "LINE", "LIST", "MENU", "METER", "MSGBOX", "ROLLER",
          "SLIDER", "SPAN", "SPINBOX", "SPINNER", "SWITCH", "TABLE", "TABVIEW", "TEXTAREA", "TILEVIEW", "WIN",
          "THEME_BASIC", "THEME_MONO", "FLEX", "GRID", "SNAPSHOT"),
}
# Widgets, layouts and core parts other LVGL modules build on: suggested in a
# separate list with a caveat naming those modules (_BUILDING_BLOCK_USERS).
_BUILDING_BLOCKS = frozenset({"IMAGE", "IMG", "LABEL", "BUTTON", "BTN", "BUTTONMATRIX", "BTNMATRIX", "CANVAS", "FLEX",
                              "OBSERVER"})
_BUILDING_BLOCK_USERS = {
    "9": (" * The UI does not use these either, but other LVGL modules build on them:",
          " * LV_USE_GIF on the image widget, LV_USE_QRCODE and LV_USE_BARCODE on the",
          " * canvas, and the system monitor (LV_USE_SYSMON, for the performance and",
          " * memory monitor) on the label and the observer.  Switch them off only if",
          " * lv_conf.h enables nothing that needs them:"),
    "8": (" * The UI does not use these either, but other LVGL modules build on them:",
          " * LV_USE_GIF on the image widget, LV_USE_QRCODE on the canvas, and",
          " * LV_USE_PERF_MONITOR and LV_USE_MEM_MONITOR on the label.  Switch them off",
          " * only if lv_conf.h enables nothing that needs them:"),
}
# What an enabled LVGL widget needs itself (LVGL's own #error checks and calls).
_FEATURE_DEPENDENCIES = {
    "9": {"DROPDOWN": ("LABEL",), "IMAGE": ("LABEL",), "ROLLER": ("LABEL",), "TABLE": ("LABEL",),
          "TEXTAREA": ("LABEL",), "SLIDER": ("BAR",), "SPINNER": ("ARC",), "SPINBOX": ("TEXTAREA",),
          "KEYBOARD": ("BUTTONMATRIX", "TEXTAREA"), "LIST": ("FLEX", "BUTTON", "LABEL"),
          "TABVIEW": ("FLEX", "BUTTON", "LABEL")},
    "8": {"DROPDOWN": ("LABEL",), "IMG": ("LABEL",), "ROLLER": ("LABEL",), "TABLE": ("LABEL",),
          "TEXTAREA": ("LABEL",), "SLIDER": ("BAR",), "SPINNER": ("ARC",), "SPINBOX": ("TEXTAREA",),
          "KEYBOARD": ("BTNMATRIX", "TEXTAREA"), "LIST": ("FLEX", "BTN", "LABEL"), "TABVIEW": ("FLEX", "BTNMATRIX")},
}


def _collect_requested_font_sizes(project: dict) -> set[int]:
    sizes: set[int] = set()
    for scope in (*project.get("pages", ()), *project.get("components", ())):
        for widget in scope.get("widgets", ()):
            style = widget.get("style")
            if isinstance(style, dict):
                if isinstance(style.get("font_size"), (int, float)):
                    sizes.add(int(style["font_size"]))
                for section in ("states", "parts"):
                    sub = style.get(section)
                    if isinstance(sub, dict):
                        for entry in sub.values():
                            if isinstance(entry, dict) and isinstance(entry.get("font_size"), (int, float)):
                                sizes.add(int(entry["font_size"]))
                for rule in style.get("rules") or ():
                    if isinstance(rule, dict) and isinstance(rule.get("font_size"), (int, float)):
                        sizes.add(int(rule["font_size"]))
            for span in widget.get("spans") or ():
                if isinstance(span, dict) and isinstance(span.get("font_size"), (int, float)):
                    sizes.add(int(span["font_size"]))
    return sizes


def required_lvgl_config(project: dict, *, embed_font: bool | None = None) -> list[str]:
    v8 = project_target(project).major == "8"
    button, image = ("BTN", "IMG") if v8 else ("BUTTON", "IMAGE")
    if embed_font is None:
        embed_font = bool(project.get("display_target") or project.get("lvgl_release") or project.get("project_font") or project.get("project_fonts"))
    features = set()
    if project.get("overlays"):
        features.update(("LABEL", button))
    for scope in (*project["pages"], *project.get("components", [])):
        for widget in scope.get("widgets", []):
            kind = widget["type"]
            schema = WIDGET_SCHEMAS.get(kind)
            if schema is not None:
                features.update(schema.lvgl_use_v8 if v8 else schema.lvgl_use_v9)
            else:
                features.add(kind.upper())
            if widget.get("events") and any(event.get("transition") for event in widget["events"].values()):
                features.update(("SNAPSHOT", image))
            if kind in LABEL_FEATURE_WIDGET_TYPES or (
                kind == "button" and ("text" in widget or (project.get("translations") and widget.get("text_key")))
            ):
                features.add("LABEL")
            if kind == "image" and str(widget.get("asset", "")).lower().endswith(".gif"):
                if not v8 or project.get("lvgl8_gif_mode") != "first_frame":
                    features.add("GIF")
            layout = (widget.get("layout") or {}).get("type")
            if layout in {"flex", "grid"}:
                features.add(layout.upper())
            if widget.get("grid"):
                features.add("GRID")
    macros = {f"LV_USE_{name}" for name in features}
    if embed_font and uses_compressed_fonts(project):
        macros.add("LV_USE_FONT_COMPRESSED")
    if not embed_font:
        for size in _collect_requested_font_sizes(project):
            if size in _MONTSERRAT_SIZES:
                macros.add(f"LV_FONT_MONTSERRAT_{size}")
    return sorted(macros)


def device_manifest(design: dict, projected: dict, *, embed_font: bool | None = None) -> dict:
    def dimensions(project: dict) -> dict:
        screen = project.get("screen", {"width": 320, "height": 240})
        return {key: int(screen[key]) for key in ("width", "height")}

    return {
        "lvgl_release": project_target(projected).release,
        "design_screen": dimensions(design),
        "target_screen": dimensions(projected),
        "required_lvgl_config": required_lvgl_config(projected, embed_font=embed_font),
    }


def unused_lvgl_features(device: dict) -> list[str]:
    """LV_USE_* options LVGL enables by default that the generated UI never needs."""
    major = device["lvgl_release"].split(".")[0]
    needed = {option[len("LV_USE_"):] for option in device["required_lvgl_config"] if option.startswith("LV_USE_")}
    dependencies = _FEATURE_DEPENDENCIES.get(major, {})
    pending = list(needed)
    while pending:
        for dependency in dependencies.get(pending.pop(), ()):
            if dependency not in needed:
                needed.add(dependency)
                pending.append(dependency)
    return [f"LV_USE_{name}" for name in _OPTIONAL_FEATURES.get(major, ()) if name not in needed]


def lv_conf_suggestions(device: dict) -> str:
    """Advisory lv_conf.h comment: features the UI leaves unused, to switch off if the firmware agrees."""
    unused = unused_lvgl_features(device)
    leaves = [option for option in unused if option[len("LV_USE_"):] not in _BUILDING_BLOCKS]
    blocks = [option for option in unused if option[len("LV_USE_"):] in _BUILDING_BLOCKS]
    lines = [
        "/*",
        " * Optional flash savings (suggestions only, nothing here is checked)",
        " * The generated UI does not use the LVGL features below.  Switching them off",
        " * in lv_conf.h saves flash (about 10 KB for the bundled control gallery on",
        " * LVGL 9.5), unless other firmware code (your own screens, drivers, libraries)",
        " * uses them.  Keep a theme if the display uses it instead of the default one.",
        " *",
        *(f" *     #define {option} 0" for option in leaves),
    ]
    if blocks:
        lines += [
            " *",
            *_BUILDING_BLOCK_USERS[device["lvgl_release"].split(".")[0]],
            " *",
            *(f" *     #define {option} 0" for option in blocks),
        ]
    lines += [
        " *",
        " * LV_FONT_MONTSERRAT_* sizes not required above can go too, except the one",
        " * LV_FONT_DEFAULT names.  An export with project fonts explains in",
        " * dependencies/fonts/ui_project_font.h how a project font can replace it.",
        " */",
    ]
    return "\n".join(lines) + "\n"


def compile_checks(device: dict) -> str:
    release = device["lvgl_release"]
    major = release.split(".")[0]
    lines = ['#include "lvgl.h"', f"#if LVGL_VERSION_MAJOR != {major}",
             f'#error "UI targets LVGL {release}; incompatible SDK major version"', "#endif"]
    for option in device["required_lvgl_config"]:
        lines.extend([f"#if !{option}", f'#error "UI requires {option}=1 in lv_conf.h"', "#endif"])
    return "\n".join(lines) + "\n\n" + lv_conf_suggestions(device) + "\n"
