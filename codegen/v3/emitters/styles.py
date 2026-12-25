"""Project-wide, immutable LVGL styles for generator API v3/v4."""
from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field

from codegen.cwriter import CWriter
from codegen.framed import FRAME_CONTENT_PROPS, split_frame_props
from codegen.motion import emit_entry
from codegen.pipeline import CENTER_STYLE, CENTER_STYLE_POOL, emit_const_style_tables
from codegen.v3.emitters._util import style_obj_target, widget_access
from codegen.v3.ir import ComponentIR, PageIR, WidgetIR
from codegen.v3.types import Color
from codegen.theme_tokens import is_token, mark_style
from codegen.widget_emit_shared import THEME_FONT_WIDGETS, emit_dropdown_list_font, emit_parent_font_follow
from domain.project import named_font_symbol, resolve_named_font


_FONT_PROPS = frozenset({"font_size", "font_symbol"})


def _property_names(name: str) -> tuple[str, ...]:
    if name == "pad_all":
        return ("pad_top", "pad_bottom", "pad_left", "pad_right")
    if name == "transform_scale":
        return ("transform_scale_x", "transform_scale_y")
    return (name,)


@dataclass
class StylePoolPlan:
    pools: dict[str, dict] = field(default_factory=dict)
    # One reference per object/selector; LVGL's per-object style list is separate.
    references: dict[str, list[tuple[str, str, str]]] = field(default_factory=dict)
    origins: dict[str, tuple[str, str]] = field(default_factory=dict)
    inline: dict[str, int] = field(default_factory=dict)
    tokens: dict[str, list[tuple[str, str, str, str]]] = field(default_factory=dict)
    # Indexes into ``references`` of the main-part pools a framed container attaches to
    # its content object, not its frame.  An index, not a pool key: a group of shared
    # properties alone (opacity, transforms) is the same pool on both objects.
    content_refs: dict[str, set[int]] = field(default_factory=dict)

    def object_ram(self, refs, inline):
        """32-bit estimate: local property 16 B, attached selector + pointer 8 B."""
        entries = sum(len(self.pools[key]) for _, _, key in refs)
        return inline * 16 + len(refs) * 8, entries * 16 - len(refs) * 8

    def budget(self, project=None) -> dict:
        uses = Counter(key for refs in self.references.values() for _, _, key in refs)
        # 32-bit LVGL 9: style header, terminating entry, then 8 bytes per entry.
        sizes = {key: 12 + 8 * (len(props) + 1) for key, props in self.pools.items()}
        flash = sum(sizes.values())
        unshared = sum(size * uses[key] for key, size in sizes.items())
        report = dict(pool_count=len(sizes), references=sum(uses.values()), flash=flash,
                      flash_before_dedup=unshared, dynamic_inline=sum(self.inline.values()),
                      flash_dedup_percent=round(100 * (1 - flash / unshared), 1) if unshared else 0,
                      const_heap=0)
        if project is not None:
            def scope_ram(scope):
                return sum(self.object_ram(self.references.get(w.dsl_path, ()), 0)[1] +
                           component_ram.get(w.component_name, 0) for w in scope.widgets)
            component_ram = {}
            for component in project.components:
                component_ram[component.name] = scope_ram(component)
            report["page_ram_saved"] = {p.name: scope_ram(p) if self.references else 0 for p in project.pages}
            report["ram_saved"] = max(report["page_ram_saved"].values(), default=0)
        return report


def _style_groups(widget: WidgetIR) -> dict[tuple[str, str, bool], list[tuple[str, object]]]:
    """DSL-ordered declarations per (part, state, on_content); a framed container splits its main part."""
    raw: dict[tuple[str, str], list[tuple[str, object]]] = {}
    for prop in widget.style_props:
        if prop.name == "font_family":  # family is resolved during font subsetting
            continue
        value = prop.value.as_hex_c() if isinstance(prop.value, Color) else prop.value
        raw.setdefault((prop.part.value, prop.state.value), []).append((prop.name, value))
    groups: dict[tuple[str, str, bool], list[tuple[str, object]]] = {}
    for (part, state), items in raw.items():
        if widget.visual_ident and part == "main":
            frame, content = split_frame_props(items)
            groups[part, state, False] = list(frame.items())
            groups[part, state, True] = list(content.items())
        else:
            groups[part, state, False] = items
    return groups


def frame_follows_state(plan: StylePoolPlan, widget: WidgetIR) -> bool:
    """True if a framed container's frame has state styles, so it must take the content object's state."""
    if not widget.visual_ident:
        return False
    content = plan.content_refs.get(widget.dsl_path, ())
    return (any(part == "main" and state != "default" and index not in content
                for index, (part, state, _key) in enumerate(plan.references.get(widget.dsl_path, ())))
            or any(part == "main" and state != "default" and prop not in FRAME_CONTENT_PROPS
                   for part, state, prop, _token in plan.tokens.get(widget.dsl_path, ())))


def sets_main_font(plan: StylePoolPlan, widget: WidgetIR) -> bool:
    """True if the widget's own default-state main style selects a font."""
    return any(part == "main" and state == "default" and _FONT_PROPS & set(plan.pools[key])
               for part, state, key in plan.references.get(widget.dsl_path, ()))


def build_style_pool_plan(*scopes: PageIR | ComponentIR, embed_font: bool = False,
                          default_font_size: int = 14, named_fonts=None) -> StylePoolPlan:
    plan = StylePoolPlan()
    keys = {}
    for scope in scopes:
        opacity_targets = {event.payload.target for w in scope.widgets for event in w.events
                           if getattr(event.payload, "property", None) == "opa"}
        for widget in scope.widgets:
            origins = {}
            for prop in widget.style_props:
                origins.setdefault((prop.part.value, prop.state.value), prop.dsl_path)
            groups = {}
            for (part, state, on_content), items in _style_groups(widget).items():
                props = groups[part, state, on_content] = {}
                for raw_name, value in items:
                    for name in _property_names(raw_name):
                        props[name] = value  # later DSL assignments override earlier ones
            if groups:
                refs = plan.references[widget.dsl_path] = []
                for (part, state, on_content), props in groups.items():
                    for name in list(props):
                        if is_token(props[name]):
                            plan.tokens.setdefault(widget.dsl_path, []).append((part, state, name, props.pop(name)))
                    if not props:
                        continue
                    if "font_id" in props:  # an empty id ("no named font") is dropped as well
                        named = (resolve_named_font(props, default_size=default_font_size, registered=named_fonts)
                                 if embed_font else None)
                        props.pop("font_id")
                        if named is not None:
                            props.pop("font_size", None)
                            props["font_symbol"] = named_font_symbol(*named)
                    if not props:
                        continue
                    identity = (part, state, tuple(sorted(props.items())))
                    key = keys.get(identity)
                    if key is None:
                        key = hashlib.sha256(repr(identity).encode("utf-8")).hexdigest()[:16]
                        keys[identity] = key
                        plan.pools[key] = dict(identity[2])
                        plan.origins[key] = (origins[part, state].rsplit("/", 1)[0], widget.object_id)
                    if on_content:
                        plan.content_refs.setdefault(widget.dsl_path, set()).add(len(refs))
                    refs.append((part, state, key))
            inline = sum(b.kind.value in ("bg_color", "text_color") for b in widget.bindings)
            inline += int(bool(widget.value_ms)) + int(widget.object_id in opacity_targets or widget.entry == "fade")
            inline += int(embed_font and widget.kind.value != "keyboard" and
                          not any(p.name == "font_size" for p in widget.style_props))
            if inline:
                plan.inline[widget.dsl_path] = inline
    return plan


def emit_style_files(plan: StylePoolPlan, *, embed_font: bool) -> tuple[str, str]:
    header, source = CWriter(), CWriter()
    header.line("#pragma once")
    header.include_local("lvgl.h")
    source.include_local("ui_styles.h")
    if embed_font:
        source.include_local("ui_project_font.h")
    with header.cpp_guard():
        for key in plan.pools:
            header.line(f"extern const lv_style_t ui_style_{key};")
        header.line(f"extern const lv_style_t {CENTER_STYLE};")
    emit_const_style_tables(source, plan.pools, external=True, embed_font=embed_font, origins=plan.origins)
    emit_const_style_tables(source, CENTER_STYLE_POOL, external=True)
    return header.text(), source.text()


def emit_widget_styles(source: CWriter, widget: WidgetIR, plan: StylePoolPlan, *,
                       embed_font: bool, obj: str | None = None, control: str | None = None) -> None:
    obj = obj or style_obj_target(widget)
    control = control or widget_access(widget)
    # ``obj`` is the frame of a framed widget; inherited text styles and other parts
    # belong to ``control``, the object that holds the children and draws content.
    for part, state, prop, token in plan.tokens.get(widget.dsl_path, ()):
        mark_style(source, obj if part == "main" and prop not in FRAME_CONTENT_PROPS else control, prop, token,
                   f"LV_PART_{part.upper()} | LV_STATE_{state.upper()}")
    if widget.value_ms:
        source.line(f"lv_obj_set_style_anim_duration({control}, {widget.value_ms}, LV_PART_MAIN);")
    content = plan.content_refs.get(widget.dsl_path, ())
    for index, (part, state, key) in enumerate(plan.references.get(widget.dsl_path, ())):
        target = obj if part == "main" and index not in content else control
        selector = f"LV_PART_{part.upper()}"
        if state != "default":
            selector += f" | LV_STATE_{state.upper()}"
        source.line(f"lv_obj_add_style({target}, &ui_style_{key}, {selector});")
    if embed_font and widget.kind.value in THEME_FONT_WIDGETS and not sets_main_font(plan, widget):
        emit_parent_font_follow(source, control)
    if widget.kind.value == "dropdown" and (embed_font or sets_main_font(plan, widget)):
        emit_dropdown_list_font(source, control)
    emit_entry(source, control, widget.entry, widget.entry_ms, obj, delay_ms=widget.entry_delay_ms, easing=widget.entry_easing)
