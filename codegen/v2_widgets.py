"""Stable API v2 widget and component emission for LVGL 8/9."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from codegen.binding_emit import emit_options_update
from codegen.preview_hooks import LivePreview, emit_demo_call
from codegen.c_support import c_utf8_string
from codegen.component_props import emit_visual_prop, field_type
from codegen.cwriter import CWriter
from codegen.framed import FRAME_CONTENT_PROPS, FRAME_SHARED_PROPS, frame_objects, sides_before_pad_all, split_frame_props
from codegen.pipeline import (
    LVGL8_STYLE_SETTERS, center_in_parent, emit_const_style_tables, emit_gif_source, include_styles_header,
    text_align_token,
)
from codegen.theme_tokens import is_token, mark_style
from codegen.i18n import LocaleCatalog, v2_component_locale_override
from codegen.ir import PercentSize, PixelSize, SizeExpr, WidgetIR
from codegen.motion import emit_entry
from codegen.widget_content import content_parent, emit_content, emit_initial_state, emit_scroll_policy
from codegen.widget_emit_shared import (
    emit_range_widget,
    THEME_FONT_WIDGETS, emit_dropdown_list_font, emit_parent_font_follow, emit_text_options_widget, include_font_helpers,
)
from domain.identifiers import image_safe_identifiers, image_symbol
from domain.project import named_font_symbol, resolve_named_font
from domain.widget_schema import WIDGET_SCHEMAS


def _size_expr(size: SizeExpr) -> str:
    if isinstance(size, PixelSize):
        return str(size.value)
    if isinstance(size, PercentSize):
        return f"LV_PCT({int(size.value)})"
    return "LV_SIZE_CONTENT"


_POOLED_STYLE_KEYS = ("bg_color", "text_color", "border_color", "border_width", "radius", "opa", "pad_all")


def _style_fingerprint(props: dict[str, Any]) -> str:
    payload = json.dumps(props, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def register_pooled_style(pooled: dict[str, dict[str, Any]], props: dict[str, Any]) -> str:
    base = _style_fingerprint(props)
    candidate = base
    suffix = 2
    while candidate in pooled and pooled[candidate] != props:
        candidate = f"{base}_{suffix}"
        suffix += 1
    pooled[candidate] = props
    return candidate


def resolve_pooled_style(pooled: dict[str, dict[str, Any]], props: dict[str, Any]) -> str:
    base = _style_fingerprint(props)
    candidate = base
    suffix = 2
    while candidate in pooled:
        if pooled[candidate] == props:
            return candidate
        candidate = f"{base}_{suffix}"
        suffix += 1
    return base


def _creator(widget: WidgetIR, lvgl_version: str) -> str:
    if lvgl_version != "8" and widget.type == "image" and str(widget.props.get("asset", "")).lower().endswith(".gif"):
        return "lv_gif_create"
    if widget.props.get("component"):
        return f"comp_{widget.props['component']}_create"
    schema = WIDGET_SCHEMAS.get(widget.type)
    if schema is None:
        raise ValueError(f"unsupported widget type '{widget.type}' at {widget.dsl_path}")
    return schema.creator_v8 if lvgl_version == "8" else schema.creator_v9


def _widget_creation(widget: WidgetIR, parent: str, version: str) -> str:
    args = parent
    if version == "8":
        if widget.type == "tabview":
            args += ", LV_DIR_TOP, 40"
        elif widget.type == "spinner":
            args += ", 1000, 60"
    return f"{_creator(widget, version)}({args})"


def _emit_image_source(source: CWriter, widget: WidgetIR, obj: str, version: str, *, on_failure: str,
                       bound_init: str | None = None) -> None:
    asset = str(widget.props["asset"])
    symbol = image_symbol(asset)
    if version == "8":
        align = widget.props.get("image_align", "contain")
        if align == "center":
            scale = min(65535, int(widget.props.get("image_scale", 256)))
            source.line(f"lv_img_set_zoom(lv_obj_get_child({obj}, 0), {scale});")
        else:
            cover = "(void *)(uintptr_t)1" if align == "cover" else "NULL"
            source.line(f"lv_obj_add_event_cb({obj}, ui_image_fit, LV_EVENT_SIZE_CHANGED, {cover});")
            source.line(f"lv_obj_add_event_cb({obj}, ui_image_fit, LV_EVENT_REFRESH, {cover});")
        load = f"{bound_init}(page, {obj}, &{symbol})" if bound_init else f"ui_image_set_src({obj}, &{symbol})"
        source.begin_block(f"if (!{load})")
        if bound_init:
            source.line(f'LV_LOG_ERROR("Cannot initialize image %s (design asset: %s)", {c_utf8_string(widget.user_id)}, {c_utf8_string(asset)});')
        else:
            source.line(f'LV_LOG_ERROR("Cannot load image: %s", {c_utf8_string(asset)});')
        source.line(on_failure)
        source.end_block()
        return
    if asset.lower().endswith(".gif"):
        emit_gif_source(source, obj, symbol)
    else:
        source.line(f"lv_image_set_src({obj}, &{symbol});")
    align = {
        "contain": "LV_IMAGE_ALIGN_CONTAIN",
        "stretch": "LV_IMAGE_ALIGN_STRETCH",
        "cover": "LV_IMAGE_ALIGN_COVER",
        "center": "LV_IMAGE_ALIGN_CENTER",
    }.get(str(widget.props.get("image_align", "contain")), "LV_IMAGE_ALIGN_CONTAIN")
    source.line(f"lv_image_set_inner_align({obj}, {align});")
    scale = int(widget.props.get("image_scale", 256))
    if scale != 256:
        source.line(f"lv_image_set_scale({obj}, {scale});")


def _emit_motion(source, widget, obj, version, visual=None):
    animation = widget.props.get("animation") or {}
    if animation.get("value_ms"):
        prop = "anim_time" if version == "8" else "anim_duration"
        source.line(f"lv_obj_set_style_{prop}({obj}, {animation['value_ms']}, LV_PART_MAIN);")
    emit_entry(source, obj, animation.get("entry"), animation.get("duration_ms", 250), visual, delay_ms=animation.get("delay_ms", 0), easing=animation.get("easing", "ease_out"))


def _style_groups(widget) -> list[tuple[str, str, dict[str, Any]]]:
    """``(part, state, props)``: the main style, then every state rule, in DSL order."""
    if not widget.style:
        return []
    groups = [("main", "default", widget.style.props)]
    groups.extend((rule.part, rule.state, rule.props) for rule in widget.style.rules)
    return groups


def _object_groups(widget, part: str, props: dict[str, Any]) -> list[tuple[dict[str, Any], bool]]:
    """``(props, on_frame)``; a framed container splits its main part between frame and content."""
    if widget.visual_ident and part == "main":
        frame, content = split_frame_props(props)
        return [(frame, True), (content, False)]
    return [(props, False)]


def pooled_style_sets(widget) -> list[tuple[str, str, bool, dict[str, Any]]]:
    """Every pooled const style of a widget: ``(part, state, on_frame, props)``."""
    result = []
    for part, state, props in _style_groups(widget):
        for subset, on_frame in _object_groups(widget, part, props):
            pooled = {k: subset[k] for k in _POOLED_STYLE_KEYS if k in subset and not is_token(subset[k])}
            if pooled:
                result.append((part, state, on_frame, pooled))
    return result


def frame_follows_state(widget) -> bool:
    """True if a framed container's frame has state styles, so it must take the content object's state."""
    return any(state != "default" and part == "main" and split_frame_props(props)[0]
               for part, state, props in _style_groups(widget)[1:]) if widget.visual_ident else False


def _style_selectors(groups, version):
    """LVGL 8's keyboard theme outranks FOCUSED unless the combined state is explicit."""
    for part, state, *values in groups:
        selector = f"LV_PART_{part.upper()}"
        if state != "default":
            selector += f" | LV_STATE_{state.upper()}"
        yield part, selector, *values
        if version == "8" and state == "focused":
            yield part, selector + " | LV_STATE_FOCUS_KEY", *values


def _emit_widget_style_rules(source, widget, obj, embed_font, *, pooled=False, style_pool=None, version="9",
                             default_font_size=14, named_fonts=None, frame=None):
    """Emit a widget's style and state rules; ``frame`` is a framed container's frame object."""
    groups = _style_groups(widget)
    if pooled:
        for part, selector, on_frame, props in _style_selectors(pooled_style_sets(widget), version):
            key = resolve_pooled_style(style_pool, props) if style_pool is not None else _style_fingerprint(props)
            style_ref = f"&ui_style_{key}"
            if version == "8":
                # v8 supports const styles but its attachment API lacks const.
                style_ref = f"(lv_style_t *){style_ref}"
            source.line(f"lv_obj_add_style({frame if on_frame and frame else obj}, {style_ref}, {selector});")
    for part, selector, props in _style_selectors(groups, version):

        def targets(key: str) -> tuple[str, ...]:
            if not (frame and part == "main") or key in FRAME_CONTENT_PROPS:
                return (obj,)
            return frame_objects(obj, frame) if key in FRAME_SHARED_PROPS else (frame,)

        named = resolve_named_font(props, default_size=default_font_size, registered=named_fonts) if embed_font else None
        # pad_all is pooled but per-side padding is set locally, and a local style wins
        # whatever the order: skip the sides a later pad_all overrides, as v4 and the
        # preview do (and split_frame_props for a framed container's content object).
        overridden = sides_before_pad_all(list(props)) if pooled else frozenset()
        for index, (key, value) in enumerate(props.items()):
            if index in overridden:
                continue
            if is_token(value):
                if key in ("indicator_color", "knob_color"):
                    mark_style(source, obj, "bg_color", value, "LV_PART_" + key.split("_")[0].upper())
                else:
                    for target in targets(key):
                        mark_style(source, target, key, value, selector)
                continue
            if key == "font_family" or (pooled and key in _POOLED_STYLE_KEYS):
                continue
            if key == "font_id":
                if named is not None:
                    source.line(f"lv_obj_set_style_text_font({obj}, &{named_font_symbol(*named)}, {selector});")
                continue
            if key == "font_size":
                if named is not None:
                    continue
                size = int(value)
                if embed_font:
                    source.line(f"lv_obj_set_style_text_font({obj}, &ui_project_font_{size}, {selector});")
                else:
                    source.line(f"#if defined(LV_FONT_MONTSERRAT_{size}) && LV_FONT_MONTSERRAT_{size}")
                    source.line(f"lv_obj_set_style_text_font({obj}, &lv_font_montserrat_{size}, {selector});")
                    source.line("#endif")
            elif key in {"indicator_color", "knob_color"}:
                target = "LV_PART_INDICATOR" if key == "indicator_color" else "LV_PART_KNOB"
                source.line(f"lv_obj_set_style_bg_color({obj}, lv_color_hex(0x{value[1:]}), {target});")
            else:
                if key.endswith("_color"):
                    expr = f"lv_color_hex(0x{value[1:]})"
                elif key == "text_align":
                    expr = text_align_token(value)
                elif key == "bg_grad_dir":
                    expr = f"LV_GRAD_DIR_{value.upper()}"
                else:
                    expr = str(int(value))
                setter = key
                if version == "8":
                    if key in {"transform_scale_x", "transform_scale_y"}:
                        if props.get("transform_scale_x", 256) != props.get("transform_scale_y", 256):
                            raise ValueError("LVGL 8 仅支持等比缩放，请使用 transform_scale")
                        if key == "transform_scale_y":
                            continue
                        setter = "transform_scale"
                    setter = LVGL8_STYLE_SETTERS.get(setter, setter)
                for target in targets(key):
                    source.line(f"lv_obj_set_style_{setter}({target}, {expr}, {selector});")


def _sets_main_font(widget, embed_font, *, default_font_size=14, named_fonts=None) -> bool:
    """True if _emit_widget_style_rules gives the widget a default-state main font."""
    props = widget.style.props if widget.style else {}
    if "font_size" in props:
        return True
    return embed_font and resolve_named_font(props, default_size=default_font_size, registered=named_fonts) is not None


def _emit_font_fixups(source, widget, obj, embed_font, version, *, default_font_size=14, named_fonts=None):
    """Fonts the widget would not get by inheritance; emit after its own style rules."""
    own_font = _sets_main_font(widget, embed_font, default_font_size=default_font_size, named_fonts=named_fonts)
    if embed_font and version != "8" and widget.type in THEME_FONT_WIDGETS and not own_font:
        emit_parent_font_follow(source, obj)
    if widget.type == "dropdown" and (embed_font or own_font):
        emit_dropdown_list_font(source, obj)


def _grid_track(value: Any) -> str:
    text = str(value).strip().lower()
    if text in {"content", "auto"}:
        return "LV_GRID_CONTENT"
    if text.endswith("fr"):
        return f"LV_GRID_FR({max(1, int(float(text[:-2] or 1)))})"
    return str(int(float(text)))


def _emit_layout(source: CWriter, widget: WidgetIR, obj: str, version: str) -> None:
    emit_scroll_policy(source, obj, ((k, widget.props[k]) for k in ("scroll_snap_x", "scroll_snap_y", "scrollbar_mode") if k in widget.props))
    if widget.layout:
        props = widget.layout.props
        if widget.layout.type == "flex":
            flow = str(props.get("flow", "row_wrap")).upper()
            source.line(f"lv_obj_set_layout({obj}, LV_LAYOUT_FLEX);")
            source.line(f"lv_obj_set_flex_flow({obj}, LV_FLEX_FLOW_{flow});")
            aligns = [f"LV_FLEX_ALIGN_{props.get(key, 'start').upper()}" for key in ("main_place", "cross_place", "track_place")]
            source.line(f"lv_obj_set_flex_align({obj}, {', '.join(aligns)});")
        elif widget.layout.type == "grid":
            source.line(f"lv_obj_set_layout({obj}, LV_LAYOUT_GRID);")
            names = []
            for axis, alias in (("columns", "col_dsc"), ("rows", "row_dsc")):
                tracks = props.get(axis) or props.get(alias)
                name = "NULL"
                if tracks:
                    name = f"{widget.c_ident}_{alias}"
                    values = ", ".join(_grid_track(track) for track in tracks)
                    coord = "lv_coord_t" if version == "8" else "int32_t"
                    source.line(f"static const {coord} {name}[] = {{ {values}, LV_GRID_TEMPLATE_LAST }};")
                names.append(name)
            if names != ["NULL", "NULL"]:
                source.line(f"lv_obj_set_grid_dsc_array({obj}, {', '.join(names)});")
        for axis in ("row", "column"):
            if f"{axis}_gap" in props:
                source.line(f"lv_obj_set_style_pad_{axis}({obj}, {int(props[f'{axis}_gap'])}, LV_PART_MAIN);")
    if widget.grid:
        cell = widget.grid
        source.line(f"lv_obj_set_grid_cell({obj}, LV_GRID_ALIGN_{cell.x_align.upper()}, {cell.column}, {cell.column_span}, "
                    f"LV_GRID_ALIGN_{cell.y_align.upper()}, {cell.row}, {cell.row_span});")


def emit_component_files(component, *, embed_font: bool = False, version: str = "9",
                         live_preview: LivePreview = False,
                         catalog: LocaleCatalog | None = None,
                         style_pool: dict[str, dict[str, Any]] | None = None,
                         default_font_size: int = 14, named_fonts: Any = None) -> tuple[str, str]:
    name = component.name
    external_bindings = [
        (widget, binding)
        for widget in component.widgets
        for binding in widget.bindings
        if "/external_control/" in binding.dsl_path
    ]

    def component_widget_expr(widget: WidgetIR) -> str:
        """Resolve a generated child without storing business/data identifiers."""
        by_id = {item.user_id: item for item in component.widgets}
        path: list[WidgetIR] = []
        current: WidgetIR | None = widget
        while current is not None:
            path.append(current)
            current = by_id.get(current.parent_id) if current.parent_id else None
        expr = "component"
        for child in reversed(path):
            if child.parent_id:
                expr = content_parent(expr, by_id[child.parent_id].content)
            expr = f"lv_obj_get_child({expr}, {child.sibling_index})"
        return expr

    header = CWriter()
    header.line("#pragma once")
    header.include_local("lvgl.h")
    header.include_sys("stdbool.h")
    header.include_sys("stdint.h")
    header.begin_cpp_guard()
    props_type = f"ui_component_{name}_props_t"
    if catalog and any(v2_component_locale_override(widget) for widget in component.widgets):
        header.comment("V2 component handles are LVGL objects. Reserve one flag on externally writable text widgets.")
        header.line("#ifndef UI_V2_COMPONENT_TEXT_OVERRIDE_FLAG")
        header.line("#define UI_V2_COMPONENT_TEXT_OVERRIDE_FLAG LV_OBJ_FLAG_USER_4")
        header.line("#endif")
    header.begin_block(f"typedef struct")
    if component.props:
        for key in component.props:
            header.line(f"{field_type(component, key)}{key};")
    else:
        header.line("uint8_t _unused;")
    header.end_block(f" {props_type};")
    header.line(f"lv_obj_t *ui_component_{name}_create(lv_obj_t *parent, int w, int h);")
    header.line(f"lv_obj_t *ui_component_{name}_create_with_props(lv_obj_t *parent, int w, int h, const {props_type} *props);")
    value_types = {
        "text": "const char *", "options": "const char *", "value": "int32_t",
        "checked": "bool", "visible": "bool", "enabled": "bool", "asset": "const void *",
        "bg_color": "uint32_t", "text_color": "uint32_t",
    }
    for widget, binding in external_bindings:
        value_type = value_types.get(binding.prop)
        if value_type:
            header.line(f"bool ui_component_{name}_{widget.c_ident}_set_{binding.prop}(lv_obj_t *component, {value_type} value);")
    # alias for emitter creator names used above
    header.line(f"#define comp_{name}_create ui_component_{name}_create")
    header.line(f"#define comp_{name}_create_with_props ui_component_{name}_create_with_props")

    source = CWriter()
    source.include_local(f"ui_component_{name}.h")
    if any(w.type in {"dropdown", "roller"} and b.prop in {"text", "options"} for w, b in external_bindings):
        source.include_sys("string.h")
    if catalog:
        source.include_local("ui_i18n.h")
    if any(w.props.get("animation") for w in component.widgets):
        source.include_local("ui_motion.h")
    if version == "8":
        source.include_local("ui_lvgl8.h")
    if embed_font:
        source.include_local("ui_project_font.h")
    image_assets = sorted({image_symbol(str(widget.props["asset"])) for widget in component.widgets
                           if widget.type == "image" and widget.props.get("asset")}
                          | {image_symbol(p.default) for p in component.visual_props if p.kind == "asset"})
    label_names = {
        widget.c_ident: widget.button_label_ident or f"{widget.c_ident}_label"
        for widget in component.widgets if widget.type == "button" and "text" in widget.props
    }
    local_names = image_safe_identifiers(
        [*(widget.c_ident for widget in component.widgets), *label_names.values()], image_assets,
        reserved=("w", "h", "props", "chart_series", "chart_samples", "sample_index"),
    )
    uses_pooled_styles = False
    local_pooled: dict[str, dict[str, Any]] = {}
    for widget in component.widgets:
        for *_selector, props in pooled_style_sets(widget):
            uses_pooled_styles = True
            if style_pool is None:
                register_pooled_style(local_pooled, props)
    # ui_styles.h goes here once the body shows it is needed (pooled or centering styles).
    styles_include = source.mark()
    for symbol in image_assets:
        source.line(f"LV_IMAGE_DECLARE({symbol});")
    comp_pooled = style_pool if style_pool is not None else local_pooled
    if local_pooled:
        emit_const_style_tables(source, local_pooled, lvgl_version=version)
    source.blank()
    source.begin_block(f"lv_obj_t *ui_component_{name}_create_with_props(lv_obj_t *parent, int w, int h, const {props_type} *props)")
    source.line("(void)props;")
    source.line("if (!parent) return NULL;")
    source.line("lv_obj_t *root = lv_obj_create(parent);")
    source.line("if (!root) return NULL;")
    if component.plain_root:
        source.line("lv_obj_remove_style_all(root);")
    source.line("lv_obj_set_size(root, w, h);")
    source.line("lv_obj_remove_flag(root, LV_OBJ_FLAG_SCROLLABLE);")
    if embed_font:
        # Children inherit text_font from here, also when the firmware creates
        # the component on its own screen instead of a generated page.
        source.line("lv_obj_set_style_text_font(root, &ui_project_font, LV_PART_MAIN);")
    parents: dict[str | None, str] = {None: "root"}
    has_fail = bool(component.widgets or component.visual_props)
    for widget in component.widgets:
        obj = local_names.get(widget.c_ident, widget.c_ident)
        source.source_marker(widget.dsl_path, entity="component_widget", object_id=widget.user_id)
        parent_c = parents.get(widget.parent_id, "root")
        source.line(f"lv_obj_t *{obj} = {_widget_creation(widget, parent_c, version)};")
        source.line(f"if (!{obj}) goto fail;")
        source.line(f"lv_obj_set_pos({obj}, {_size_expr(widget.x)}, {_size_expr(widget.y)});")
        source.line(f"lv_obj_set_size({obj}, {_size_expr(widget.width)}, {_size_expr(widget.height)});")
        parents[widget.user_id] = content_parent(obj, widget.content)
        emit_content(source, obj, widget.content, version=version, value=widget.props.get("value"), embed_font=embed_font,
                     failure="goto fail;")
        _emit_layout(source, widget, obj, version)
        if widget.type in {"slider", "bar", "arc"}:
            low, high = int(widget.props.get("min_value", 0)), int(widget.props.get("max_value", 100))
            value = int(widget.props.get("value", low))
            emit_range_widget(source, widget.type, obj, min_value=low, max_value=high,
                              value=value, lvgl_version=version)
        emit_initial_state(source, obj, widget.type, widget.props.get("checked"), widget.props.get("value"))
        _emit_widget_style_rules(source, widget, obj, embed_font, pooled=True, style_pool=comp_pooled, version=version,
                                 default_font_size=default_font_size, named_fonts=named_fonts)
        _emit_font_fixups(source, widget, obj, embed_font, version, default_font_size=default_font_size, named_fonts=named_fonts)
        _emit_motion(source, widget, obj, version)
        emit_demo_call(source, live_preview, "components", name, widget.user_id, obj)
        if widget.type == "image" and widget.props.get("asset"):
            _emit_image_source(source, widget, obj, version, on_failure="goto fail;")
        if widget.type == "label" and "text" in widget.props:
            text = str(widget.props["text"])
            if text.startswith("{{") and text.endswith("}}") and text[2:-2] in component.props:
                key = text[2:-2]
                source.line(f"lv_label_set_text({obj}, (props && props->{key}) ? props->{key} : {c_utf8_string(component.props.get(key, ''))});")
            else:
                source.line(f"lv_label_set_text_static({obj}, {c_utf8_string(text)});")
        if widget.type == "button" and "text" in widget.props:
            label_ident = label_names[widget.c_ident]
            label_ident = local_names.get(label_ident, label_ident)
            source.line(f"lv_obj_t *{label_ident} = lv_label_create({obj});")
            source.line(f"if (!{label_ident}) goto fail;")
            source.line(f"lv_label_set_text_static({label_ident}, {c_utf8_string(str(widget.props['text']))});")
            center_in_parent(source, label_ident)
        if "text" in widget.props:
            emit_text_options_widget(source, widget.type, obj, text=str(widget.props["text"]))
    if component.visual_props:
        source.line(f"if (!ui_component_{name}_apply_props(root, props)) goto fail;")
    source.line("return root;")
    if has_fail:
        source._indent -= 1
        source.line("fail:")
        source._indent += 1
        source.line("lv_obj_delete(root);")
        source.line("return NULL;")
    source.end_block()
    source.blank()
    source.begin_block(f"lv_obj_t *ui_component_{name}_create(lv_obj_t *parent, int w, int h)")
    source.line(f"return ui_component_{name}_create_with_props(parent, w, h, NULL);")
    source.end_block()
    if component.visual_props:
        signature = f"bool ui_component_{name}_apply_props(lv_obj_t *component, const {props_type} *props)"
        header.line(signature + ";")
        source.begin_block(signature)
        source.line("if (!component) return false;")
        for prop in component.visual_props:
            target = next(w for w in component.widgets if w.user_id == prop.widget)
            emit_visual_prop(source, prop, component_widget_expr(target), version)
        for widget in component.widgets:
            text = str(widget.props.get("text", ""))
            if widget.type == "label" and text.startswith("{{") and text.endswith("}}") and text[2:-2] in component.props:
                key = text[2:-2]
                source.line(f"lv_label_set_text({component_widget_expr(widget)}, (props && props->{key}) ? props->{key} : {c_utf8_string(component.props[key])});")
        source.line("return true;")
        source.end_block()
    for widget, binding in external_bindings:
        prop = binding.prop
        value_type = value_types.get(prop)
        if not value_type:
            continue
        source.blank()
        source.begin_block(f"bool ui_component_{name}_{widget.c_ident}_set_{prop}(lv_obj_t *component, {value_type} value)")
        if prop in {"text", "options"}:
            source.line("if (!component || !value) return false;")
        else:
            source.line("if (!component) return false;")
        source.line(f"lv_obj_t *widget = {component_widget_expr(widget)};")
        source.line("if (!widget) return false;")
        if prop in {"text", "options"}:
            if widget.type == "button":
                source.line("lv_obj_t *label = lv_obj_get_child(widget, 0);")
                source.line("if (!label) return false;")
                source.line("lv_label_set_text(label, value);")
            elif widget.type in {"dropdown", "roller"}:
                emit_options_update(source, widget.type, "widget", version=version)
            else:
                setter = {
                    "label": "lv_label_set_text", "checkbox": "lv_checkbox_set_text",
                    "textarea": "lv_textarea_set_text",
                }.get(widget.type)
                if setter:
                    source.line(f"{setter}(widget, value);")
                else:
                    source.line("return false;")
            if catalog and v2_component_locale_override(widget):
                source.line("lv_obj_add_flag(widget, UI_V2_COMPONENT_TEXT_OVERRIDE_FLAG);")
        elif prop == "value":
            if widget.type in {"arc", "spinbox"}:
                if widget.type == "arc" and version == "8":
                    source.line("if (value < INT16_MIN || value > INT16_MAX) return false;")
                source.line(f"lv_{widget.type}_set_value(widget, value);")
            else:
                ease = "LV_ANIM_ON" if (widget.props.get("animation") or {}).get("value_ms") else "LV_ANIM_OFF"
                source.line(f"lv_{widget.type}_set_value(widget, value, {ease});")
        elif prop == "checked":
            source.line("if (value) lv_obj_add_state(widget, LV_STATE_CHECKED); else lv_obj_remove_state(widget, LV_STATE_CHECKED);")
        elif prop == "visible":
            source.line("if (value) lv_obj_remove_flag(widget, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(widget, LV_OBJ_FLAG_HIDDEN);")
        elif prop == "enabled":
            source.line("if (value) lv_obj_remove_state(widget, LV_STATE_DISABLED); else lv_obj_add_state(widget, LV_STATE_DISABLED);")
        elif prop == "asset":
            if version == "8":
                source.line("if (!ui_image_set_src(widget, value)) return false;")
            else:
                source.line("lv_image_set_src(widget, value);")
        elif prop == "bg_color":
            source.line("lv_obj_set_style_bg_color(widget, lv_color_hex(value), LV_PART_MAIN | LV_STATE_DEFAULT);")
        elif prop == "text_color":
            source.line("lv_obj_set_style_text_color(widget, lv_color_hex(value), LV_PART_MAIN | LV_STATE_DEFAULT);")
        source.line("return true;")
        source.end_block()
    if catalog:
        catalog.component_function(header, source, component, version, v2_access=component_widget_expr)
    header.end_cpp_guard()
    include_font_helpers(source, styles_include)
    include_styles_header(source, styles_include, pooled=uses_pooled_styles and style_pool is not None)
    return header.text(), source.text()
