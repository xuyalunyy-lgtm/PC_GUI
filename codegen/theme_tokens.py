"""ROM palette tables and router-local style handles, shared by both generators."""
from codegen.pipeline import emit_const_style_tables
from domain.widget_content import ChartSeries


def is_token(value):
    return isinstance(value, str) and value.startswith("$")


def mark_style(source, obj, prop, token, selector):
    # Local declaration also works inside independently built component factories.
    symbol = f"ui_style_token_{prop}__{token[1:]}"
    source.line(f"extern const lv_style_t {symbol};")
    source.line(f"lv_obj_remove_local_style_prop({obj}, LV_STYLE_{prop.upper()}, {selector});")
    source.line(f"lv_obj_add_style({obj}, (lv_style_t *)&{symbol}, {selector});")


def theme_interface(header, project):
    if not project.palettes:
        return
    header.begin_block("typedef enum")
    for name in project.palettes:
        header.line(f"UI_THEME_{name.upper()},")
    header.line("UI_THEME_COUNT")
    header.end_block(" ui_theme_t;")
    header.line("void ui_router_set_theme(ui_router_t *router, ui_theme_t theme);")
    header.line("ui_theme_t ui_router_get_theme(const ui_router_t *router);")


def theme_state(writer, project):
    if project.palettes:
        writer.line("ui_theme_t theme;")
    if project.theme_slots:
        writer.line(f"lv_style_t theme_styles[{len(project.theme_slots)}];")


def theme_functions(source, project):
    if not project.palettes:
        return
    slots = project.theme_slots
    charts = any(isinstance(w.content, ChartSeries) and is_token(w.content.color)
                 for scope in (*project.pages, *project.components) for w in scope.widgets)
    if slots:
        pools, rows = {}, []
        for index, palette in enumerate(project.palettes.values()):
            row = []
            for i, (prop, token) in enumerate(slots):
                key = f"palette_{index}_{i}" if index else f"token_{prop}__{token}"
                pools[key] = {prop: palette[token]}
                row.append("&ui_style_" + key)
            rows.append(row)
        emit_const_style_tables(source, pools, lvgl_version=project.lvgl_version, external=True)
        source.line(f"static const lv_style_t *const ui_palettes[UI_THEME_COUNT][{len(slots)}] = {{")
        for row in rows:
            source.line("    { " + ", ".join(row) + " },")
        source.line("};")
        count = "lv_obj_get_child_cnt" if project.lvgl_version == "8" else "lv_obj_get_child_count"
        if charts:
            # Series colors are values on the series itself, not LVGL styles.
            send = "lv_event_send" if project.lvgl_version == "8" else "lv_obj_send_event"
            source.line("static lv_event_code_t ui_chart_theme_event;")
            source.begin_block("static void ui_chart_recolor(lv_event_t *e)")
            source.line("lv_obj_t *chart = lv_event_get_current_target(e);")
            source.line("lv_chart_set_series_color(chart, lv_event_get_user_data(e), lv_obj_get_style_bg_color(chart, LV_PART_INDICATOR));")
            source.end_block()
            source.begin_block("void ui_theme_bind_chart(lv_obj_t *chart, lv_chart_series_t *series)")
            source.line("if (!ui_chart_theme_event) ui_chart_theme_event = (lv_event_code_t)lv_event_register_id();")
            source.line("lv_obj_add_event_cb(chart, ui_chart_recolor, ui_chart_theme_event, series);")
            source.end_block()
            source.begin_block("static void ui_theme_update_charts(lv_obj_t *obj)")
            source.line("if (!obj || !ui_chart_theme_event) return;")
            source.line(f"if (lv_obj_check_type(obj, &lv_chart_class)) {send}(obj, ui_chart_theme_event, NULL);")
            source.line(f"for (uint32_t j = 0; j < {count}(obj); ++j) ui_theme_update_charts(lv_obj_get_child(obj, j));")
            source.end_block()
        source.begin_block("static void ui_theme_attach(ui_router_t *router, lv_obj_t *obj)")
        source.line("if (!obj) return;")
        source.begin_block(f"for (unsigned i = 0; i < {len(slots)}; ++i)")
        if project.lvgl_version == "8":
            # 8.4 has no replace_style API. Substitution preserves cascade order
            # without removing/re-adding the entry (and reallocating its list).
            source.begin_block("for (unsigned j = 0; j < obj->style_cnt; ++j)")
            source.line("if (obj->styles[j].style == ui_palettes[0][i]) obj->styles[j].style = &router->theme_styles[i];")
            source.end_block()
        else:
            # 9.5 writes the supplied selector into each replacement. Passing
            # ANY would turn e.g. a pressed indicator into an unmatched style.
            selectors = {("main", "default")}
            for scope in (*project.pages, *project.components):
                for widget in scope.widgets:
                    if hasattr(widget, "style_props"):
                        selectors.update((p.part.value, p.state.value) for p in widget.style_props if is_token(p.value))
                    elif widget.style:
                        selectors.update((r.part, r.state) for r in widget.style.rules if any(is_token(v) for v in r.props.values()))
                        selectors.update((k.split("_")[0], "default") for k in ("indicator_color", "knob_color") if is_token(widget.style.props.get(k)))
            for part, state in sorted(selectors):
                source.line(f"lv_obj_replace_style(obj, ui_palettes[0][i], &router->theme_styles[i], LV_PART_{part.upper()} | LV_STATE_{state.upper()});")
        source.end_block()
        if charts:
            source.line(f"if (ui_chart_theme_event && lv_obj_check_type(obj, &lv_chart_class)) {send}(obj, ui_chart_theme_event, NULL);")
        source.line(f"for (uint32_t j = 0; j < {count}(obj); ++j) ui_theme_attach(router, lv_obj_get_child(obj, j));")
        source.end_block()
    source.begin_block("void ui_router_set_theme(ui_router_t *router, ui_theme_t theme)")
    source.line("if (!router || (unsigned)theme >= UI_THEME_COUNT) return;")
    source.line("router->theme = theme;")
    if slots:
        source.line(f"for (unsigned i = 0; i < {len(slots)}; ++i) router->theme_styles[i] = *ui_palettes[theme][i];")
        source.line("lv_obj_t *root = ui_router_current_root(router);")
        if charts:
            source.line("ui_theme_update_charts(root);")
        source.line("if (root) lv_obj_invalidate(root);")
        if project.overlays:
            source.line(f"for (unsigned i = 0; i < {len(project.overlays)}; ++i)")
            source.line("    if (router->overlays[i].root) lv_obj_invalidate(router->overlays[i].root);")
    source.end_block()
    source.begin_block("ui_theme_t ui_router_get_theme(const ui_router_t *router)")
    source.line("return router ? router->theme : (ui_theme_t)0;")
    source.end_block()
