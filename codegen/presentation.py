"""Emit router-owned overlays and attach LVGL event timelines to a page's lifetime."""
from pathlib import Path

from codegen.c_support import c_utf8_string
from codegen.theme_tokens import is_token, mark_style, theme_functions, theme_interface, theme_state


def runtime_headers(delivery, project):
    for name, used in (("ui_overlay.h", project.overlays), ("ui_timeline.h", any(p.timelines for p in project.pages))):
        if used:
            delivery.write(name, Path(__file__).with_name(name).read_text(encoding="utf-8"))


def router_interface(header, project):
    theme_interface(header, project)
    for o in project.overlays:
        header.line(f"bool ui_overlay_{o['name']}_show(ui_router_t *router);")
        header.line(f"void ui_overlay_{o['name']}_hide(ui_router_t *router);")


def router_state(writer, project):
    theme_state(writer, project)
    if project.overlays:
        writer.line(f"ui_overlay_t overlays[{len(project.overlays)}];")
        writer.line("ui_overlay_t *overlay_top;")


def router_functions(source, project, embed_font):
    theme_functions(source, project)
    if not project.overlays:
        return
    if embed_font:
        source.include_local("ui_project_font.h")
    buttons = [(i, j, b) for i, o in enumerate(project.overlays) for j, b in enumerate(o["buttons"]) if "page" in b]
    for i, j, b in buttons:
        source.begin_block(f"static void ui_overlay_route_{i}_{j}(lv_event_t *event)")
        source.line("ui_router_t *router = lv_event_get_user_data(event);")
        source.line(f"(void)ui_router_navigate(router, UI_PAGE_ID_{b['page'].upper()});")
        source.end_block()
    source.begin_block("static void ui_overlays_dispose(ui_router_t *router)")
    source.line(f"for (unsigned i = 0; i < {len(project.overlays)}; ++i) ui_overlay_dispose(&router->overlays[i]);")
    source.end_block()
    source.begin_block("static bool ui_overlays_mount(ui_router_t *router)")
    for i, o in enumerate(project.overlays):
        obj = f"&router->overlays[{i}]"
        panel = f"router->overlays[{i}].panel"
        align = {"center": "CENTER", "top": "TOP_MID", "bottom": "BOTTOM_MID"}[o["align"]]
        blocking = "false" if o["kind"] == "bar" else "true"
        font = "&ui_project_font" if embed_font else "LV_FONT_DEFAULT"
        source.line(f"if (!ui_overlay_mount({obj}, &router->overlay_top, router->parent, {blocking}, LV_ALIGN_{align}, "
                    f"{o['width']}, {o['height']}, {o['timeout_ms']}, {c_utf8_string(o['text'])}, {font})) goto failed;")
        for prop in ("bg_color", "text_color"):
            color = o[prop]
            if is_token(color):
                mark_style(source, panel, prop, color, "LV_PART_MAIN")
            else:
                source.line(f"lv_obj_set_style_{prop}({panel}, lv_color_hex(0x{color[1:]}), 0);")
        for j, b in enumerate(o["buttons"]):
            cb, ctx = (f"ui_overlay_route_{i}_{j}", "router") if "page" in b else ("ui_overlay_close_event", obj)
            source.line(f"if (!ui_overlay_button({obj}, {j}, {len(o['buttons'])}, {c_utf8_string(b['text'])}, {cb}, {ctx})) goto failed;")
        if project.theme_slots:
            source.line(f"ui_theme_attach(router, {panel});")
        if o["kind"] == "bar":
            source.line(f"if (!ui_overlay_show({obj})) goto failed;")
    source.line("return true;")
    source.line("failed: ui_overlays_dispose(router); return false;")
    source.end_block()
    for i, o in enumerate(project.overlays):
        source.begin_block(f"bool ui_overlay_{o['name']}_show(ui_router_t *router)")
        source.line(f"return router && ui_overlay_show(&router->overlays[{i}]);")
        source.end_block()
        source.begin_block(f"void ui_overlay_{o['name']}_hide(ui_router_t *router)")
        source.line(f"if (router) ui_overlay_hide(&router->overlays[{i}]);")
        source.end_block()


def timeline_objects(page, track):
    """A framed container consists of two siblings; both must move/resize/fade."""
    for w in page.widgets:
        v2 = hasattr(w, "user_id")
        if (w.user_id if v2 else w.object_id) == track["widget"]:
            obj = "page->" + ("" if v2 else "widgets.") + w.c_ident
            visual = "page->" + ("" if v2 else "internal.") + w.visual_ident if w.visual_ident else None
            prop = track["property"]
            return [obj, visual] if visual else [obj], (w.type if v2 else w.kind.value) if prop == "value" else prop
    raise ValueError(f"unknown timeline widget {track['widget']}")


def _v3_track_target(page, track):
    """The Generator API v3/v4 widget a value track animates, or None (v2 pages, other properties)."""
    if track.get("property") != "value":
        return None
    for w in page.widgets:
        if not hasattr(w, "user_id") and w.object_id == track["widget"]:
            return w
    return None


def _bound_value_point(widget):
    """The data point a v3/v4 widget's value is bound to (any binding mode), or None."""
    return next((b.point for b in widget.bindings if b.kind.value == "value" and b.point), None)


def _emit_show_data_track(source, point, playtime):
    """A track without effect that lasts the whole timeline; when it completes, after every track has
    set its final value, the data-bound value shows its point's current value again."""
    source.line("{")
    source._indent += 1
    source.line("lv_anim_t a;")
    source.line("lv_anim_init(&a);")
    source.line("lv_anim_set_var(&a, page->router);")
    source.line(f"lv_anim_set_duration(&a, {playtime});")
    source.line(f"lv_anim_set_user_data(&a, (void *){c_utf8_string(point)});")
    source.line("lv_anim_set_completed_cb(&a, ui_timeline_show_data);")
    source.line("lv_anim_timeline_add(timeline, 0, &a);")
    source._indent -= 1
    source.line("}")


def page_timeline_init(source, page):
    for timeline in page.timelines:
        source.line("{")
        source._indent += 1
        source.line("lv_anim_timeline_t *timeline = lv_anim_timeline_create();")
        source.line(f"if (!timeline) {{ ui_page_{page.name}_deinit(page); return false; }}")
        source.line("lv_obj_add_event_cb(page->root, ui_timeline_dispose, LV_EVENT_DELETE, timeline);")
        bound_points = []
        for t in timeline["tracks"]:
            objs, prop = timeline_objects(page, t)
            target = _v3_track_target(page, t)
            point = _bound_value_point(target) if target is not None else None
            if point and point not in bound_points:
                bound_points.append(point)
            for index, obj in enumerate(objs):
                exec_cb = f"ui_track_{prop}"
                if index == 0 and target is not None and prop == "arc" and target.arc_label_ident and target.text is None:
                    exec_cb = "ui_track_arc_value"  # the centre label shows the animated value
                source.line(f"ui_timeline_track(timeline, {obj}, {exec_cb}, {t['from']}, {t['to']}, "
                            f"{t.get('delay_ms', 0)}, {t.get('duration_ms', 250)}, lv_anim_path_{t.get('easing', 'linear')});")
        # The data stays the source of truth: a timeline neither writes the value it animates to the
        # device nor leaves it showing something else than the point (v3/v4 data bindings only).
        playtime = max((t.get("delay_ms", 0) + t.get("duration_ms", 250) for t in timeline["tracks"]), default=0)
        for point in bound_points:
            _emit_show_data_track(source, point, playtime)
        trigger = timeline["trigger"]
        code = {"page_enter": "ui_timeline_enter_event()", "clicked": "LV_EVENT_CLICKED", "data_changed": "ui_timeline_data_event()"}[trigger["event"]]
        obj = "page->root" if trigger["event"] == "page_enter" else timeline_objects(page, {**trigger, "property": ""})[0][0]
        source.line(f"lv_obj_add_event_cb({obj}, ui_timeline_play, {code}, timeline);")
        source._indent -= 1
        source.line("}")


def data_trigger(page, widget):
    wid = widget.user_id if hasattr(widget, "user_id") else widget.object_id
    return any(t["trigger"].get("widget") == wid and t["trigger"]["event"] == "data_changed" for t in page.timelines)


def bound_update(source, page, widget, kind, obj, body):
    """Send a private LVGL event only for an actual device-to-UI value change."""
    typ = widget.type if hasattr(widget, "user_id") else widget.kind.value
    compare = None
    if data_trigger(page, widget):
        if kind == "value":
            compare = f"lv_{typ}_get_value({obj}) != value"
        elif kind == "checked":
            compare = f"lv_obj_has_state({obj}, LV_STATE_CHECKED) != value"
        elif kind == "text" and typ in ("label", "textarea", "checkbox", "button", "roller", "dropdown"):
            text_obj = f"lv_obj_get_child({obj}, 0)" if typ == "button" else obj
            getter = "label_get_text" if typ == "button" else typ + ("_get_options" if typ in ("roller", "dropdown") else "_get_text")
            compare = f"value && strcmp(lv_{getter}({text_obj}), value) != 0"
        elif kind == "visible":
            compare = f"lv_obj_has_flag({obj}, LV_OBJ_FLAG_HIDDEN) == value"
        elif kind == "enabled":
            compare = f"lv_obj_has_state({obj}, LV_STATE_DISABLED) == value"
    if compare:
        source.begin_block("")
        source.line(f"bool changed = {compare};")
    body()
    if compare:
        source.line(f"if (changed) ui_presentation_event({obj}, ui_timeline_data_event());")
        source.end_block()


def page_presented(source, project, router="router"):
    if project.theme_slots:
        source.line(f"ui_theme_attach({router}, ui_router_current_root({router}));")
    for page in project.pages:
        triggers = [(i, ref["widget"]) for i, o in enumerate(project.overlays) for ref in o["show_on"] if ref["page"] == page.name]
        enter = any(t["trigger"]["event"] == "page_enter" for t in page.timelines)
        if not enter and not triggers:
            continue
        source.begin_block(f"if ({router}->current == UI_PAGE_ID_{page.name.upper()})")
        source.line(f"ui_page_{page.name}_t *page = ui_router_page_{page.name}({router});")
        for i, widget in triggers:
            obj = timeline_objects(page, {"widget": widget, "property": ""})[0][0]
            source.line(f"lv_obj_add_event_cb({obj}, ui_overlay_show_event, LV_EVENT_CLICKED, &{router}->overlays[{i}]);")
        if enter:
            source.line("ui_presentation_event(page->root, ui_timeline_enter_event());")
        source.end_block()
