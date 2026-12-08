"""Board integration requirements for the projected LVGL export."""
from domain.lvgl_targets import project_target


def required_lvgl_config(project: dict) -> list[str]:
    v8 = project_target(project).major == "8"
    button, matrix, image = ("BTN", "BTNMATRIX", "IMG") if v8 else ("BUTTON", "BUTTONMATRIX", "IMAGE")
    widget_features = {
        "button": (button,), "image": (image,), "meter": ("METER" if v8 else "SCALE",),
        "slider": ("SLIDER", "BAR"), "spinner": ("SPINNER", "ARC"),
        "keyboard": ("KEYBOARD", matrix, "TEXTAREA", "LABEL"),
        "tabview": ("TABVIEW", "FLEX", matrix) if v8 else ("TABVIEW", "FLEX", button, "LABEL"),
        "list": ("LIST", "FLEX", button, "LABEL"),
        "spinbox": ("SPINBOX", "TEXTAREA", "LABEL"), "spangroup": ("SPAN",),
        "container": (), "custom_container": (), "component": (),
    }
    features = set()
    if project.get("overlays"):
        features.update(("LABEL", button))
    for scope in (*project["pages"], *project.get("components", [])):
        for widget in scope.get("widgets", []):
            kind = widget["type"]
            features.update(widget_features.get(kind, (kind.upper(),)))
            if widget.get("events") and any(event.get("transition") for event in widget["events"].values()):
                features.update(("SNAPSHOT", image))
            if kind in {"arc", "dropdown", "image", "roller", "textarea", "table"} or (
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
    return sorted(f"LV_USE_{name}" for name in features)


def device_manifest(design: dict, projected: dict) -> dict:
    def dimensions(project: dict) -> dict:
        screen = project.get("screen", {"width": 320, "height": 240})
        return {key: int(screen[key]) for key in ("width", "height")}

    return {
        "lvgl_release": project_target(projected).release,
        "design_screen": dimensions(design),
        "target_screen": dimensions(projected),
        "required_lvgl_config": required_lvgl_config(projected),
    }


def compile_checks(device: dict) -> str:
    release = device["lvgl_release"]
    major = release.split(".")[0]
    lines = ['#include "lvgl.h"', f"#if LVGL_VERSION_MAJOR != {major}",
             f'#error "UI targets LVGL {release}; incompatible SDK major version"', "#endif"]
    for option in device["required_lvgl_config"]:
        lines.extend([f"#if !{option}", f'#error "UI requires {option}=1 in lv_conf.h"', "#endif"])
    return "\n".join(lines) + "\n\n"
