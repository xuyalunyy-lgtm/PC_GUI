/* PreviewProgram's typed bridge into the same LVGL top-layer and timeline implementation. */
/* Keep the same style addresses across page hosts and palette changes. As on
 * the MCU, local instance overrides stay above these attached const styles. */
EXPORT int js_preview_palette_init(preview_host_t *h, preview_host_t *previous, unsigned slots, unsigned themes)
{
    if (!slots || !themes || slots > SIZE_MAX / themes / sizeof(lv_color_t) || h->palette) return -5;
    if (previous && previous->palette) {
        h->palette = previous->palette;
        h->palette->refs++;
        return 0;
    }
    preview_palette_t *p = calloc(1, sizeof(*p));
    if (!p) return -4;
    h->palette = p;
    p->refs = 1;
    p->count = slots;
    p->themes = themes;
    p->slots = calloc(slots, sizeof(*p->slots));
    p->colors = calloc((size_t)slots * themes, sizeof(*p->colors));
    return p->slots && p->colors ? 0 : -4;
}

EXPORT int js_preview_palette_color(preview_host_t *h, unsigned theme, unsigned index, unsigned code, uint32_t rgb)
{
    static const lv_style_prop_t properties[] = {
        [PREVIEW_STYLE_BG_COLOR] = LV_STYLE_BG_COLOR, [PREVIEW_STYLE_TEXT_COLOR] = LV_STYLE_TEXT_COLOR,
        [PREVIEW_STYLE_BORDER_COLOR] = LV_STYLE_BORDER_COLOR, [PREVIEW_STYLE_OUTLINE_COLOR] = LV_STYLE_OUTLINE_COLOR,
        [PREVIEW_STYLE_SHADOW_COLOR] = LV_STYLE_SHADOW_COLOR, [PREVIEW_STYLE_BG_GRAD_COLOR] = LV_STYLE_BG_GRAD_COLOR,
        [PREVIEW_STYLE_LINE_COLOR] = LV_STYLE_LINE_COLOR
    };
    preview_palette_t *p = h->palette;
    if (!p || index >= p->count || theme >= p->themes || code >= sizeof(properties)/sizeof(*properties) || !properties[code]) return -5;
    p->colors[theme*p->count + index] = lv_color_hex(rgb);
    if (theme == 0) {
        preview_color_slot_t *slot = &p->slots[index];
        LV_STYLE_CONST_INIT(style, slot->props);
        slot->style = style;
        slot->props[0].prop = properties[code];
    }
    return 0;
}

EXPORT int js_preview_palette_select(preview_host_t *h, unsigned theme)
{
    preview_palette_t *p = h->palette;
    if (!p || theme >= p->themes) return -5;
    for (unsigned i = 0; i < p->count; ++i) p->slots[i].props[0].value.color = p->colors[theme*p->count + i];
    for (unsigned i = 0; i < h->object_count; ++i) {
        preview_object_t *w = &h->objects[i];
        if (w->alive && w->chart_color_slot)
            lv_chart_set_series_color(w->obj, lv_chart_get_series_next(w->obj, NULL), p->slots[w->chart_color_slot-1].props[0].value.color);
    }
    lv_obj_invalidate(h->screen);
    lv_obj_invalidate(lv_display_get_layer_top(h->display));
    return 0;
}

EXPORT int js_preview_palette_attach(preview_host_t *h, unsigned id, unsigned slot, int part, int state)
{
    if (!h->palette || slot >= h->palette->count) return -5;
    lv_obj_t *obj = token_target(find_object(h, id), part, h->palette->slots[slot].props[0].prop);
    if (!obj) return -5;
    lv_obj_add_style(obj, &h->palette->slots[slot].style, selector_from_ids(part, state));
    return 0;
}

EXPORT int preview_host_spinbox(preview_host_t *h, uint32_t g, unsigned id, int digits, int sep, int step, int low, int high)
{
    preview_object_t *w = current_generation(h, g) ? find_object(h, id) : NULL;
    if (!w || w->kind != PREVIEW_WIDGET_SPINBOX) return -5;
    lv_spinbox_set_digit_format(w->obj, digits, sep);
    lv_spinbox_set_range(w->obj, low, high);
    lv_spinbox_set_step(w->obj, step);
    return 0;
}

EXPORT int preview_host_line(preview_host_t *h, uint32_t g, unsigned id, const int32_t *xy, unsigned count)
{
    preview_object_t *w = current_generation(h, g) ? find_object(h, id) : NULL;
    if (!w || w->kind != PREVIEW_WIDGET_LINE || !xy || count < 2 || count > 65535) return -5;
    lv_point_precise_t *points = malloc(count * sizeof(*points));
    if (!points) return -4;
    for (unsigned i = 0; i < count; ++i) {
        points[i].x = xy[2*i];
        points[i].y = xy[2*i + 1];
    }
    lv_line_set_points(w->obj, points, count);
    free(w->points);
    w->points = points;
    return 0;
}

EXPORT int preview_host_span(preview_host_t *h, uint32_t g, unsigned id, const char *text, int color, int size)
{
    preview_object_t *w = current_generation(h, g) ? find_object(h, id) : NULL;
    if (!w || w->kind != PREVIEW_WIDGET_SPANGROUP || !text) return -5;
    lv_spangroup_set_mode(w->obj, LV_SPAN_MODE_FIXED);
    lv_span_t *span = lv_spangroup_add_span(w->obj);
    if (!span) return -4;
    lv_span_set_text(span, text);
    if (color >= 0) lv_style_set_text_color(lv_span_get_style(span), lv_color_hex(color));
    if (size) lv_style_set_text_font(lv_span_get_style(span), font_for_size(h, size, h->font_count ? 1 : 0));
    lv_spangroup_refresh(w->obj);
    return 0;
}

EXPORT int preview_host_scroll_policy(preview_host_t *h, uint32_t g, unsigned id, int x, int y, int mode)
{
    preview_object_t *w = current_generation(h, g) ? find_object(h, id) : NULL;
    if (!w) return -5;
    if (x >= 0) lv_obj_set_scroll_snap_x(w->obj, (lv_scroll_snap_t)x);
    if (y >= 0) lv_obj_set_scroll_snap_y(w->obj, (lv_scroll_snap_t)y);
    if (mode >= 0) lv_obj_set_scrollbar_mode(w->obj, (lv_scrollbar_mode_t)mode);
    return 0;
}

EXPORT lv_anim_timeline_t *js_preview_timeline(preview_host_t *h, unsigned trigger, unsigned event)
{
    preview_object_t *w = find_object(h, trigger);
    if (event > 2 || (event && !w)) return NULL;
    lv_anim_timeline_t *timeline = lv_anim_timeline_create();
    if (!timeline) return NULL;
    lv_event_code_t codes[] = {ui_timeline_enter_event(), LV_EVENT_CLICKED, ui_timeline_data_event()};
    lv_obj_add_event_cb(h->screen, ui_timeline_dispose, LV_EVENT_DELETE, timeline);
    lv_obj_add_event_cb(w ? w->obj : h->screen, ui_timeline_play, codes[event], timeline);
    return timeline;
}

EXPORT int js_preview_track(preview_host_t *h, lv_anim_timeline_t *timeline, unsigned id, unsigned prop,
                            int start, int end, unsigned delay, unsigned duration, unsigned easing)
{
    static const lv_anim_exec_xcb_t tracks[] = {ui_track_x, ui_track_y, ui_track_opa, ui_track_width, ui_track_height, ui_track_scale};
    static const lv_anim_path_cb_t curves[] = {lv_anim_path_linear, lv_anim_path_ease_out, lv_anim_path_overshoot};
    preview_object_t *w = find_object(h, id);
    if (!w || !timeline || prop > 6 || easing > 2) return -5;
    lv_anim_exec_xcb_t exec;
    if (prop < 6) exec = tracks[prop];
    else {
        switch (w->kind) {
            case PREVIEW_WIDGET_BAR: exec = ui_track_bar; break;
            case PREVIEW_WIDGET_SLIDER: exec = ui_track_slider; break;
            case PREVIEW_WIDGET_ARC: exec = ui_track_arc; break;
            case PREVIEW_WIDGET_SPINBOX: exec = ui_track_spinbox; break;
            default: return -5;
        }
    }
    ui_timeline_track(timeline, w->obj, exec, start, end, delay, duration, curves[easing]);
    if (w->visual) ui_timeline_track(timeline, w->visual, exec, start, end, delay, duration, curves[easing]);
    return 0;
}

EXPORT void js_preview_signal(preview_host_t *h, unsigned id)
{
    if (!id) ui_presentation_event(h->screen, ui_timeline_enter_event());
    else {
        preview_object_t *w = find_object(h, id);
        if (w) ui_presentation_event(w->obj, ui_timeline_data_event());
    }
}

EXPORT int js_preview_overlay_storage(preview_host_t *h, unsigned count)
{
    if (!count || h->overlays) return -5;
    h->overlays = calloc(count, sizeof(*h->overlays));
    if (!h->overlays) return -4;
    h->overlay_count = count;
    return 0;
}

EXPORT int js_preview_overlay_mount(preview_host_t *h, unsigned index, int blocking, unsigned align, int width,
                                    int height, unsigned timeout, const char *text, int font_size)
{
    static const lv_align_t positions[] = {LV_ALIGN_TOP_MID, LV_ALIGN_CENTER, LV_ALIGN_BOTTOM_MID};
    if (index >= h->overlay_count || align > 2) return -5;
    ui_overlay_t *o = &h->overlays[index];
    h->overlay_font_size = font_size > 0 ? font_size : 14;
    if (!ui_overlay_mount(o, &h->overlay_top, h->screen, blocking, positions[align], width, height, timeout,
                          text, h->font_count ? font_for_size(h, h->overlay_font_size, 1) : LV_FONT_DEFAULT)) return -4;
    return blocking || ui_overlay_show(o) ? 0 : -4;
}

static void preview_overlay_route(lv_event_t *e)
{
    lv_display_t *display = lv_obj_get_display(lv_event_get_current_target_obj(e));
    push_event(lv_display_get_user_data(display), UINT32_MAX, LV_EVENT_CLICKED, (intptr_t)lv_event_get_user_data(e));
}

EXPORT int js_preview_overlay_button(preview_host_t *h, unsigned index, unsigned i, unsigned count, const char *text, int page)
{
    if (index >= h->overlay_count || i >= count) return -5;
    ui_overlay_t *o = &h->overlays[index];
    return ui_overlay_button(o, i, count, text, page < 0 ? ui_overlay_close_event : preview_overlay_route,
                             page < 0 ? (void *)o : (void *)(intptr_t)page) ? 0 : -4;
}

EXPORT int js_preview_overlay_color(preview_host_t *h, unsigned i, int foreground, int slot, uint32_t rgb)
{
    if (i >= h->overlay_count) return -5;
    lv_obj_t *obj = h->overlays[i].panel;
    if (slot >= 0) {
        if (!h->palette || (unsigned)slot >= h->palette->count) return -5;
        lv_obj_add_style(obj, &h->palette->slots[slot].style, 0);
    }
    else if (foreground) lv_obj_set_style_text_color(obj, lv_color_hex(rgb), 0);
    else lv_obj_set_style_bg_color(obj, lv_color_hex(rgb), 0);
    return 0;
}

EXPORT int js_preview_overlay_trigger(preview_host_t *h, unsigned index, unsigned id)
{
    preview_object_t *w = find_object(h, id);
    if (index >= h->overlay_count || !w) return -5;
    lv_obj_add_event_cb(w->obj, ui_overlay_show_event, LV_EVENT_CLICKED, &h->overlays[index]);
    return 0;
}

EXPORT int js_preview_overlay_visible(preview_host_t *h, unsigned i, int visible)
{
    if (i >= h->overlay_count) return -5;
    if (visible >= 0) {
        if (visible && !ui_overlay_show(&h->overlays[i])) return -4;
        if (!visible) ui_overlay_hide(&h->overlays[i]);
    }
    return h->overlays[i].visible;
}

EXPORT void js_preview_overlay_finish_route(preview_host_t *h)
{
    while (h->overlay_top) ui_overlay_hide(h->overlay_top);
}

EXPORT void js_preview_overlay_transfer(preview_host_t *dest, preview_host_t *src, bool closing)
{
    dest->overlay_top = src->overlay_top;
    src->overlay_top = NULL;
    dest->overlays = src->overlays;
    dest->overlay_count = src->overlay_count;
    dest->overlay_font_size = src->overlay_font_size;
    src->overlays = NULL;
    src->overlay_count = 0;
    for (unsigned i = 0; i < dest->overlay_count; ++i) {
        ui_overlay_t *o = &dest->overlays[i];
        o->top = &dest->overlay_top;
        lv_obj_set_parent(o->root, lv_display_get_layer_top(dest->display));
        lv_obj_set_style_text_font(o->panel, dest->font_count ? font_for_size(dest, dest->overlay_font_size, 1) : LV_FONT_DEFAULT, 0);
        if (o->group && o->visible) {
            /* Hide only visually until the candidate commits. A failed route
             * can transfer the same modal stack, remaining timeout and focus back. */
            if (closing) lv_obj_add_flag(o->root, LV_OBJ_FLAG_HIDDEN);
            else lv_obj_remove_flag(o->root, LV_OBJ_FLAG_HIDDEN);
        }
        for (ui_overlay_focus_t *p = o->saved; p; p = p->next) {
            p->device = p->device == src->keypad_indev ? dest->keypad_indev : dest->encoder_indev;
            if (p->group == src->input_group) {
                p->group = dest->input_group;
                p->focused = lv_group_get_focused(dest->input_group);
            }
        }
    }
    if (dest->overlay_top) {
        lv_indev_set_group(src->keypad_indev, src->input_group);
        lv_indev_set_group(src->encoder_indev, src->input_group);
        lv_indev_set_group(dest->keypad_indev, dest->overlay_top->group);
        lv_indev_set_group(dest->encoder_indev, dest->overlay_top->group);
        /* Put the stack back above bars in its original nesting order. */
        unsigned index = lv_obj_get_child_count(lv_display_get_layer_top(dest->display));
        for (ui_overlay_t *o = dest->overlay_top; o; o = o->below)
            lv_obj_move_to_index(o->root, --index);
    }
}
