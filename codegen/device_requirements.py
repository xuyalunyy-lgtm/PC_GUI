"""Board integration requirements for the projected LVGL export."""
from domain.lvgl_targets import project_target
from domain.widget_schema import LABEL_FEATURE_WIDGET_TYPES, WIDGET_SCHEMAS


_MONTSERRAT_SIZES = frozenset(range(8, 50, 2))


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


def compile_checks(device: dict) -> str:
    release = device["lvgl_release"]
    major = release.split(".")[0]
    lines = ['#include "lvgl.h"', f"#if LVGL_VERSION_MAJOR != {major}",
             f'#error "UI targets LVGL {release}; incompatible SDK major version"', "#endif"]
    for option in device["required_lvgl_config"]:
        lines.extend([f"#if !{option}", f'#error "UI requires {option}=1 in lv_conf.h"', "#endif"])
    return "\n".join(lines) + "\n\n"
