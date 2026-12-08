"""Emit motion only for designs that use it; existing device APIs stay stable."""
from pathlib import Path


KINDS = {"fade": "UI_FADE", "slide_left": "UI_MOVE_LEFT", "slide_right": "UI_MOVE_RIGHT",
         "move_left": "UI_MOVE_LEFT", "move_right": "UI_MOVE_RIGHT",
         "over_left": "UI_OVER_LEFT", "over_right": "UI_OVER_RIGHT"}


def uses_motion(project):
    return any(w.get("animation") or any(e.get("transition") for e in (w.get("events") or {}).values())
               for scopes in ("pages", "components") for scope in project.get(scopes, []) for w in scope.get("widgets", []))


def motion_header():
    return Path(__file__).with_name("ui_motion.h").read_text(encoding="utf-8")


def emit_entry(source, obj, entry, duration, visual=None):
    if entry:
        source.line(f"ui_object_enter({obj}, {KINDS[entry]}, {duration}, 24);")
        if visual and visual != obj:
            source.line(f"ui_object_enter({visual}, {KINDS[entry]}, {duration}, 24);")


def emit_navigation(source, owner, target, transition, duration):
    navigate = f"ui_router_navigate({owner}->router, UI_PAGE_ID_{target.upper()})"
    if not transition:
        source.line(navigate + ";")
        return
    # The router owns a child of the caller's parent, not the display screen.
    # Preserve a sub-container mount; only a screen mount may be screen-loaded.
    source.line(f"lv_obj_t *old = ui_router_current_root({owner}->router);")
    source.line("lv_obj_t *pixels = old ? ui_motion_capture(lv_obj_get_parent(old)) : NULL;")
    source.line(f"ui_router_t *router = {owner}->router;")
    source.line(f"bool loaded = {navigate};")
    source.line(f"ui_motion_present(pixels, loaded ? ui_router_current_root(router) : NULL, {KINDS[transition]}, {duration});")
