"""Attribution, switch peaks and comparisons with the last confirmed firmware sync."""
from __future__ import annotations

from collections import defaultdict

from application.component_locations import ComponentLocations
from codegen.resource_layout import resident_layout
from domain.lvgl_targets import project_target
from domain.project import (_normalize_font_size, project_default_font_size, project_named_fonts,
                            resolve_named_font, widget_style_groups)
from infrastructure.project_assets import iter_asset_refs


_TOTALS = ("flash", "static_ram", "ram", "peak_ram", "switch_ram", "transition_ram")
_PROFILE = ("estimator", "lvgl_release", "api", "color_depth", "keep_page")
_CATEGORY = {
    "router": "路由与工程状态", "snapshots": "页面状态快照", "page_slots": "页面上下文槽",
    "controls": "外部控制缓存", "bindings": "数据绑定与队列", "hooks": "页面回调表", "overlays": "常驻浮层",
}


def resource_baseline(report: dict) -> dict:
    """Compact, JSON-safe sync snapshot, with no source paths or live references."""
    baseline = {key: report[key] for key in (*_PROFILE, *_TOTALS, "estimates_partial")}
    baseline["rankings"] = {
        group: [{k: r[k] for k in ("kind", "key", "name", "bytes")} for r in rows if not r.get("removed")]
        for group, rows in report["rankings"].items()
    }
    return baseline


def _compare(report: dict, baseline: dict | None) -> None:
    report["delta"] = None
    if not baseline:
        report["baseline_note"] = "暂无成功同步记录"
        return
    if not isinstance(baseline, dict) or any(report[k] != baseline.get(k) for k in _PROFILE):
        report["baseline_note"] = "上次同步的目标、色深、切页策略或估算方式不同，暂不比较"
        return
    if report["estimates_partial"] or baseline.get("estimates_partial"):
        report["baseline_note"] = "资源信息不完整，暂不比较"
        return
    rankings = baseline.get("rankings")
    if (not isinstance(rankings, dict) or any(type(baseline.get(k)) is not int for k in _TOTALS)
            or any(not isinstance(rankings.get(g), list) for g in report["rankings"])
            or any(not isinstance(r, dict) or type(r.get("bytes")) is not int or
                   any(not isinstance(r.get(k), str) for k in ("name", "key", "kind"))
                   for g in report["rankings"] for r in rankings[g])):
        report["baseline_note"] = "上次同步的资源记录不完整，暂不比较"
        return
    report["baseline_note"] = "与上次成功同步到固件的版本相比"
    report["delta"] = {k: report[k] - baseline[k] for k in _TOTALS}
    for group, rows in report["rankings"].items():
        old = {r["key"]: r for r in rankings[group] if not r.get("removed")}
        for row in rows:
            previous = old.pop(row["key"], None)
            row["delta"] = row["bytes"] - previous["bytes"] if previous else row["bytes"]
            row["added"] = previous is None
        for previous in old.values():
            rows.append(dict(kind=previous["kind"], key=previous["key"], name=previous["name"],
                             bytes=0, delta=-previous["bytes"], removed=True, refs=[]))


def _transitions(widget):
    return {e["page"] for e in (widget.get("events") or {}).values()
            if e.get("action") == "navigate" and e.get("transition") and e.get("page")}


def _transition_edges(project):
    """Only explicit navigation animations allocate ui_motion.h's screen snapshot."""
    for page in project["pages"]:
        for widget in page.get("widgets", []):
            for target in _transitions(widget):
                yield page["name"], target
    for component in project.get("components", []):
        targets = {t for w in component.get("widgets", []) for t in _transitions(w)}
        if targets:
            locations = ComponentLocations(project, component["name"])
            for page in {page for page, _, _ in locations.pages}:
                for target in targets:
                    yield page, target


def _rankings(report, project, scopes, widget_costs):
    flash, ram = [], []
    assets = defaultdict(list)
    fonts = defaultdict(list)
    styles = []
    motion = []
    default = project_default_font_size(project)
    registry = project_named_fonts(project)
    instances = {}
    animated = {a["name"] for a in report["assets"] if a.get("animated")}

    def row(group, kind, key, name, cost, refs=(), **extra):
        # Converting a GIF to its first frame changes rendering, not the
        # identity of its widget. Keep deltas and trial savings comparable.
        family = ("image" if group is flash else "widget") if kind == "gif" else kind
        group.append(dict(kind=kind, key=f"{family}:{key}", name=name, bytes=cost, refs=list(refs), delta=None, **extra))

    for comp in project.get("components", []):
        name = comp["name"]
        scope = "component:" + name
        locations = ComponentLocations(project, name).batch()
        instances[scope] = [dict(page=r["page"], id=r["widget"], path=r["path"]) for r in locations["rows"]]
        row(ram, "component", name, name, scopes[scope]["ram"], instances[scope],
            component=name, instances=locations["instance_count"])

    def links(scope, wid):
        if scope not in instances:
            return [dict(page=scope, id=wid, path=[wid] if wid else [])]
        return [dict(page=r["page"], id=r["id"], path=[*r["path"], wid]) for r in instances[scope]]

    props = {("component:" + c["name"], key): binding["widget"] for c in project.get("components", [])
             for key, binding in c.get("prop_bindings", {}).items() if binding.get("type") == "asset"}
    for scope, wid, name in iter_asset_refs(project):
        assets[name.replace("\\", "/")].extend(links(scope, props.get((scope, wid), wid)))
    for p in report["pages"]:
        name = p["name"]
        row(ram, "page", name, name, p["ram"], links(name, ""), page=name)
    for scope, items in (("", project["pages"]), ("component:", project.get("components", []))):
        for item in items:
            owner = scope + item["name"]
            for w in item.get("widgets", []):
                wid = w["id"]
                refs = links(owner, wid)
                if report["transition_ram"] and _transitions(w):
                    motion.extend(refs)
                groups = widget_style_groups(w)
                if groups:
                    styles.extend(refs)
                used = set()
                for props in groups.values():
                    named = resolve_named_font(props, default_size=default, registered=registry)
                    if named or props.get("font_size"):
                        used.add(named or ("default", _normalize_font_size(props["font_size"])))
                for span in w.get("spans", []):
                    if span.get("font_size"):
                        used.add(("default", _normalize_font_size(span["font_size"])))
                if not used and (w.get("text") or w["type"] in {"textarea", "keyboard", "arc", "scale"}):
                    used.add(("default", default))
                for pair in used:
                    fonts[pair].extend(refs)
                extra = {"component": item["name"]} if scope else {}
                if w.get("component"):
                    extra["component"] = w["component"]
                asset = str(w.get("asset", "")).replace("\\", "/")
                gif = asset in animated
                if asset:
                    extra["asset"] = asset
                row(ram, "gif" if gif else "widget", f"{owner}/{wid}", f"{item['name']} / {wid}",
                    widget_costs[owner, wid], refs, widget=wid, **extra)
    for image in report["assets"]:
        name = image["name"]
        unique = {(r["page"], *r["path"]): r for r in assets[name]}
        row(flash, "gif" if image.get("animated") else "image", name, name, image["bytes"], unique.values(),
            asset=name, format=image["format"])
    for font in report["fonts"]:
        fid, size = font["font_id"], font["size"]
        label = font.get("label") or "默认字体"
        row(flash, "font", f"{fid}/{size}", f"{label} · {size} px", font["bytes"], fonts[fid, size],
            font_id=fid, size=size, bpp=font["bpp"], glyphs=font["glyphs"],
            embedded=font["embedded"], origins=font["origins"], estimated_bytes=font["estimated_bytes"])
    if report["styles"]["flash"]:
        row(flash, "style", "shared", "共享样式表", report["styles"]["flash"], styles)
    for key, value in report["resident"].items():
        if value:
            row(ram, "static", key, _CATEGORY[key], value)
    if report["transition_ram"]:
        row(ram, "transition", "screen", "转场全屏快照", report["transition_ram"], motion)
    return {"flash": flash, "ram": ram}


def complete_report(report, project, ir, scopes, widget_costs, scratch, *,
                    api, color_depth, keep_page, baseline, widget_heap):
    keep_page = keep_page and api >= 3
    layout = resident_layout(ir, keep_page=keep_page) if ir else dict(parts={}, pages={}, snapshots={}, slots=0)
    parts = layout["parts"]
    # Owned snapshots keep overflow strings on the LVGL heap, outside sizeof(ui_project_t).
    for name, size in layout.get("snapshot_overflow", {}).items():
        layout["snapshots"][name] += size
        parts["snapshots"] += size
    if ir and ir.overlays:
        parts["overlays"] = sum(2 * widget_heap["container"] + widget_heap["label"] +
                                len(o["buttons"]) * widget_heap["button+text"] for o in ir.overlays)
    static = sum(parts.values())
    for p in report["pages"]:
        name = p["name"]
        p.update(context_ram=layout["pages"].get(name, 0), snapshot_ram=layout["snapshots"].get(name, 0),
                 scratch_ram=scratch[name], peak_ram=static + p["ram"] + scratch[name])
    pages = sorted(report["pages"], key=lambda p: -p["peak_ram"])
    peak = pages[0]["peak_ram"] if pages else static
    largest = max(pages, key=lambda p: p["ram"])["name"] if pages else ""
    switch = peak + (pages[1]["ram"] if keep_page and len(pages) > 1 else 0)
    switch_pages = [p["name"] for p in reversed(pages[:2])]
    transition = 0
    # ui_motion_capture snapshots the active screen before route teardown.
    # These pixels survive until the destination is displayed, even when
    # the router itself uses a single page slot. Board buffers are separate.
    by_name = {p["name"]: p for p in pages}
    for src, dst in sorted(set(_transition_edges(project))):
        if src not in by_name or dst not in by_name:
            continue
        pixel = 3 if project_target(project).major == "8" and color_depth == 16 else 4
        transition = project["screen"]["width"] * project["screen"]["height"] * pixel
        before, after = by_name[src], by_name[dst]
        candidate = max(before["peak_ram"], after["peak_ram"])
        if keep_page:
            candidate = max(candidate, before["ram"] + after["peak_ram"])
        if candidate + transition > switch:
            switch = candidate + transition
            switch_pages = [src, dst]
    missing = sorted({a["name"] for a in report["assets"] if a["bytes"] is None} |
                     {f["missing"] for f in report["fonts"] if f.get("missing")})
    notes = [
        "Flash 含图片有效数据、估算字库与共享样式。未计程序指令、链接对齐和 LVGL 库本身。",
        "字库按导出字符集、字号、位深及压缩率估算，实际字形和字距会影响结果。",
        "RAM 按 32 位 MCU 估算生成界面的常驻状态、控件堆与解码开销。未计板级缓冲、系统堆栈和内存碎片。",
        "页面已包含组件与控件。组件和控件按单个实例列出，排行各行不宜相加。",
    ]
    if api >= 2:
        notes.append("状态快照按遍历各页后的设计文本估算，运行时输入可能增大快照。")
    elif api == 1:
        notes.append("旧版 API v1 无可核算的路由上下文，常驻项未计。")
    if any(not f["embedded"] for f in report["fonts"]):
        notes.append("当前导出使用系统字体，字符数为设计需求，随包新增字库按 0 B 计。")
    else:
        notes.append("字符按静态、翻译、运行时及额外字符依次去重。命名字库缺字核对仅覆盖直接指定该字体的控件与翻译，外部输入未知。")
    if any(scratch.values()):
        notes.append("8.4 的 GIF 临时解码字典按单次解码容量上界计入峰值，同时播放只计一份。")
    notes.append("普通切页保留旧页，按最大两个不同页面同时存在估算。" if keep_page else "普通切页先释放旧页，峰值按最大单页估算。")
    if transition:
        notes.append("动画转场按挂载于活动屏估算，计入整屏快照像素，未计额外图层对象和对齐。挂载于子容器时不创建快照。")
    if missing:
        notes.append("资源缺失或无法解码，总计只含已知开销。")
    report.update(estimator=2, lvgl_release=project_target(project).release, api=api, color_depth=color_depth,
                  keep_page=keep_page, resident=parts, slots=layout["slots"], static_ram=static, switch_ram=switch,
                  peak_ram=max(peak, switch), peak_page=largest,
                  switch_pages=switch_pages, transition_ram=transition, assumptions=notes,
                  missing=missing, estimates_partial=bool(missing))
    report["rankings"] = _rankings(report, project, scopes, widget_costs)
    if any(r.get("instances", 0) > ComponentLocations.PAGE_SIZE for r in report["rankings"]["ram"]):
        notes.append(f"组件位置最多展示前 {ComponentLocations.PAGE_SIZE} 个实例，页面开销包含所有实例。")
    _compare(report, baseline)
    for rows in report["rankings"].values():
        rows.sort(key=lambda r: (r["bytes"] is None, -(r["bytes"] or 0), r["key"]))
