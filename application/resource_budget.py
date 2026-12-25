"""Static estimates for a 32-bit MCU. No simulator timings or host sizeofs."""
from __future__ import annotations

from collections import Counter

from application.resource_assets import font_costs, image_cost
from application.resource_details import complete_report, resource_baseline
from domain.display_profile import project_for_display
from domain.asset_settings import selected_image_format
from domain.generation import resolve_generation_target
from domain.lvgl_targets import project_target
from domain.project import normalize_project, ordered_widgets
from infrastructure.project_assets import ProjectAssets, iter_asset_refs

__all__ = ["resource_report", "detailed_resource_report", "resource_baseline"]

# LVGL heap per widget as the generator creates it (position and size set,
# button and arc labels centered with the shared const style, default theme),
# measured on a 32-bit build with LVGL's built-in allocator, 20 of each type.
# User style properties and copied text come on top of these.
_WIDGET_HEAP = {
    "9": {"container": 123, "label": 213, "button": 219, "button+text": 410, "switch": 198, "checkbox": 182,
          "slider": 349, "bar": 213, "arc": 421, "led": 156, "spinner": 447, "dropdown": 565, "roller": 449,
          "textarea": 562, "spinbox": 562, "chart": 308, "table": 434, "tabview": 1677, "tileview": 424,
          "list": 1406, "line": 164, "spangroup": 180, "image": 157, "scale": 255, "keyboard": 1116},
    "8": {"container": 113, "label": 161, "button": 190, "button+text": 320, "switch": 203, "checkbox": 173,
          "slider": 281, "bar": 195, "arc": 310, "led": 125, "spinner": 331, "dropdown": 460, "roller": 345,
          "textarea": 414, "spinbox": 414, "chart": 309, "table": 380, "tabview": 784, "tileview": 366,
          "list": 1095, "line": 143, "spangroup": 163, "image": 124, "scale": 113, "keyboard": 657},
}
_WIDGET_ALIASES = {"custom_container": "container", "meter": "scale"}
# The page root (styles removed, project font set).
_PAGE_ROOT_HEAP = {"9": 168, "8": 148}
# Decoder state on top of the version-specific frame and temporary allocations.
_GIF_DECODER_HEAP = {"9": 24_404, "8": 1_788}
# One running lv_anim_t (entry animations, animated value changes).
_ANIMATION_HEAP = {"9": 144, "8": 108}
# Widgets whose text the generator copies into the heap (set_text, not set_text_static).
_COPIED_TEXT = {"textarea", "roller"}


def _widget_heap(kind: str, text: str, version: str) -> int:
    table = _WIDGET_HEAP[version]
    if kind == "button" and text:
        return table["button+text"]
    if kind == "tabview":
        # Measured with two tabs; each further tab adds a content page and its tab button.
        tabs = 1 + text.count("\n")
        return table["tabview"] + max(0, tabs - 2) * (table["container"] + table["button"])
    return table.get(_WIDGET_ALIASES.get(kind, kind), table["container"])


def _extent(value, available: float) -> float:
    if isinstance(value, str) and value.endswith("%"):
        try:
            return available * float(value[:-1]) / 100
        except ValueError:
            return 0
    return max(0, value) if isinstance(value, (int, float)) else 0


def resource_report(spec: dict, resources: ProjectAssets) -> dict:
    """Keep diagnostics lightweight and retain their legacy RAM scope."""
    return _report(spec, resources, detailed=False, color_depth=16, keep_page=False, baseline=None)


def detailed_resource_report(spec: dict, resources: ProjectAssets, *, color_depth: int = 16,
                             baseline: dict | None = None, keep_page: bool = False) -> dict:
    """Compare a device build with a supplied successful delivery, without writing either."""
    if type(color_depth) is not int or color_depth not in (16, 32):
        raise ValueError("色深需要选择 16 或 32 位")
    if type(keep_page) is not bool:
        raise ValueError("保留旧页需要布尔值")
    return _report(spec, resources, detailed=True, color_depth=color_depth, keep_page=keep_page, baseline=baseline)


def _report(spec, resources, *, detailed, color_depth, keep_page, baseline):
    project = normalize_project(project_for_display(spec), copy_data=False)
    embed_font = bool(spec.get("display_target") or project.get("lvgl_release") or
                      project.get("project_font") or project.get("project_fonts"))
    fonts = font_costs(project, resources, detailed=detailed, embedded=embed_font)
    screen = project["screen"]
    v8 = project_target(project).major == "8"
    lvgl = "8" if v8 else "9"
    assets = {}
    first_frame = v8 and project.get("lvgl8_gif_mode") == "first_frame"
    for _, _, name in iter_asset_refs(project):
        name = name.replace("\\", "/")
        if name not in assets:
            assets[name] = image_cost(name, resources, v8, first_frame, selected_image_format(project, name), color_depth)
    warnings = []
    components = {c["name"]: c for c in project.get("components", [])}
    pages = []
    cache = {}
    from codegen.v3.emitters.styles import StylePoolPlan, build_style_pool_plan
    plan = StylePoolPlan()
    refs = {}
    inline_by_widget = {}
    api = resolve_generation_target(spec)
    ir = None
    widget_costs = {}
    scratch = {}
    static_ram = 0
    if api >= 3:
        from codegen.v3.lower import lower_project
        ir = lower_project(project, generator_api_version=api)
        plan = build_style_pool_plan(*ir.pages, *ir.components, embed_font=embed_font,
                                     default_font_size=ir.default_font_size, named_fonts=frozenset(ir.named_font_ids))
        if not detailed:
            from codegen.v3.resources import data_binding_layout, data_bindings_bytes, estimate_context_bytes
            largest_page = max((int(p["pointer_fields"]) for p in estimate_context_bytes(ir)["pages"].values()), default=0)
            static_ram = data_bindings_bytes(data_binding_layout(ir)) + 4 * largest_page
        for prefix, scopes in (("", ir.pages), ("component:", ir.components)):
            for scope in scopes:
                for w in scope.widgets:
                    refs[prefix + scope.name, w.object_id] = plan.references.get(w.dsl_path, ())
                    inline_by_widget[prefix + scope.name, w.object_id] = plan.inline.get(w.dsl_path, 0)
    elif api == 2:
        from codegen.generate_v2 import _POOLED_STYLE_KEYS, _style_fingerprint
        if detailed:
            from codegen.lower import lower_project
            ir = lower_project(project, generator_api_version=api)
            from codegen.v2_widgets import pooled_style_sets, register_pooled_style
            for prefix, scopes in (("", ir.pages), ("component:", ir.components)):
                for scope in scopes:
                    for w in scope.widgets:
                        attached = [(part, state, register_pooled_style(plan.pools, props))
                                    for part, state, _, props in pooled_style_sets(w)]
                        plan.references[w.dsl_path] = refs[prefix + scope.name, w.user_id] = attached
        else:
            # Diagnostics avoid lowering the entire v2 project.
            for page in project["pages"]:
                for w in page["widgets"]:
                    props = {k: w["style"][k] for k in _POOLED_STYLE_KEYS if k in w.get("style", {})}
                    if props:
                        key = page["name"] + ":" + _style_fingerprint(props)
                        plan.pools[key] = props
                        ref = [("main", "default", key)]
                        plan.references[key + ":" + w["id"]] = refs[page["name"], w["id"]] = ref
    style_budget = plan.budget()
    inline_count = 0

    def measure(scope: dict, prefix: str, visiting: set[str]) -> Counter:
        nonlocal inline_count
        if prefix in cache:
            return cache[prefix]
        root = _WIDGET_HEAP[lvgl]["container"] if prefix.startswith("component:") else _PAGE_ROOT_HEAP[lvgl]
        totals = Counter(objects=1, ram=root, saved_style_ram=0)
        scratch[prefix] = 0
        width, height = (scope.get(k, screen[k]) for k in ("width", "height"))
        sizes = {}
        for w in ordered_widgets(list(scope.get("widgets", []))):
            kind, wid = w["type"], w["id"]
            path = dict(page_id=prefix, widget_id=wid)
            pw, ph = sizes.get(w.get("parent"), (width, height))
            ww, wh = sizes[wid] = _extent(w.get("width"), pw), _extent(w.get("height"), ph)
            area = ww * wh / max(1, screen["width"] * screen["height"])
            styles = [w.get("style", {}), *(r.get("props", {}) for r in w.get("styles", []))]
            if area >= .20 and any(p.get("shadow_width", 0) > 0 and p.get("shadow_opa", 255) for p in styles):
                warnings.append(dict(**path, code="budget.shadow", message="大面积阴影：减小阴影宽度，或改用边框。"))
            if area >= .90 and any(0 < p.get("opa", 255) < 255 for p in styles):
                warnings.append(dict(**path, code="budget.opacity", message="近全屏半透明叠加：缩小覆盖区域，或改用不透明背景。"))
            name = w.get("asset") if kind == "image" else None
            animated = bool(w.get("animation") or kind == "spinner" or
                            (name and name.lower().endswith(".gif") and not first_frame))
            totals["animations"] += int(animated)
            text = str(w.get("text") or "")
            count = 1 + int(kind in {"arc", "container", "textarea"} or (kind == "button" and bool(text)))
            if kind == "tabview":
                count += 2 + 2 * (1 + text.count("\n"))
            child_ram = 0
            if kind == "component" and w.get("component") in components and w["component"] not in visiting:
                child_name = w["component"]
                child = "component:" + child_name
                child_totals = measure(components[child_name], child, visiting | {child_name})
                totals.update(child_totals)
                child_ram = child_totals["ram"]
                scratch[prefix] = max(scratch[prefix], scratch[child])
                count -= 1  # instance root already counted in its definition
            totals["objects"] += count
            attached = refs.get((prefix, wid), ())
            prop_count = sum(len(s) for s in styles)
            if api >= 3:
                inline = inline_by_widget[prefix, wid]
            else:
                inline = max(0, prop_count - sum(len(plan.pools[key]) for _, _, key in attached))
                inline += int(bool((w.get("animation") or {}).get("value_ms")))
                external = w.get("external_control") or {}
                dynamic = set((w.get("binding") or {}).keys())
                if isinstance(external, dict):
                    dynamic.update(external.get("properties", ()))
                inline += len({"bg_color", "text_color"}.intersection(dynamic))
            inline_count += inline
            style_ram, saved = plan.object_ram(attached, inline)
            totals["saved_style_ram"] += saved
            heap = 0 if kind == "component" else _widget_heap(kind, text, lvgl)
            gif = assets.get(str(name).replace("\\", "/")) if name and name.lower().endswith(".gif") else None
            if gif and gif.get("animated"):
                heap += _GIF_DECODER_HEAP[lvgl] + gif["frame_ram"]
                scratch[prefix] = max(scratch[prefix], gif.get("scratch_ram", 0))
            if w.get("animation"):
                heap += _ANIMATION_HEAP[lvgl]
            if kind in _COPIED_TEXT:
                heap += len(text.encode("utf-8")) + 1
            totals["ram"] += heap + style_ram
            if detailed:
                widget_costs[prefix, wid] = heap + style_ram + child_ram
        cache[prefix] = totals
        return totals

    for page in project["pages"]:
        total = measure(page, page["name"], set())
        pages.append(dict(name=page["name"], **total))
        if total["animations"] > 6:
            warnings.append(dict(page_id=page["name"], widget_id="", code="budget.animations",
                                 message=f"本页有 {total['animations']} 个动画控件（含组件实例）；减少同时入场的控件或用静态图替代 GIF。"))
    # Uninstantiated components are exported too, so count their assets in Flash.
    for name, definition in components.items():
        measure(definition, "component:" + name, {name})
    style_budget["dynamic_inline"] = inline_count
    flash = sum(row["bytes"] or 0 for row in fonts) + sum(row["bytes"] or 0 for row in assets.values()) + style_budget["flash"]
    ram = max((p["ram"] for p in pages), default=0)
    # Routers delete the current page before building the next one, so a
    # page change never holds two pages (a v3/v4 device build can opt back
    # into the build-first order with UI_ROUTER_KEEP_PAGE_DURING_SWITCH=1).
    peak_ram = static_ram + ram
    style_budget["page_ram_saved"] = {p["name"]: p["saved_style_ram"] for p in pages}
    style_budget["ram_saved"] = max(style_budget["page_ram_saved"].values(), default=0)
    style_budget["peak_ram_reduction"] = max((p["ram"] + p["saved_style_ram"] for p in pages), default=0) - ram
    limits = project.get("resource_budget") or {}
    report = dict(fonts=fonts, assets=list(assets.values()), pages=pages, flash=flash, ram=ram,
                  static_ram=static_ram, peak_ram=peak_ram,
                  styles=style_budget, limits=limits, warnings=warnings, image_format=spec.get("image_format", "ARGB8888"),
                  image_formats=spec.get("image_formats", {}), project_font=spec.get("project_font", {}),
                  project_fonts=list(spec.get("project_fonts") or []),
                  image_saved_bytes=sum(a.get("saved_bytes", 0) for a in assets.values()))
    if detailed:
        complete_report(report, project, ir, cache, widget_costs, scratch, api=api, color_depth=color_depth,
                        keep_page=keep_page, baseline=baseline, widget_heap=_WIDGET_HEAP[lvgl])
        peak_ram = report["peak_ram"]
    for field, value, tip in (("flash", flash, "合并字号、裁切图片或缩小 GIF。"),
                              ("ram", peak_ram, "减少同页对象、拆分页面或复用控件；GIF 每个实例要占整帧画布。")):
        limit = limits.get(field + "_kb")
        if limit and value > limit * 1024:
            warnings.append(dict(page_id="", widget_id="", code="budget." + field,
                                 message=f"{'RAM 峰值' if field == 'ram' else 'FLASH'} 估算 {value / 1024:.1f} KiB，超过 {limit} KiB 预算；{tip}"))
    return report
