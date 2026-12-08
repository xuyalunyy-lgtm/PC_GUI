"""The explicit keypad/encoder group in the device DSL."""
DEFAULT_FOCUSABLE = frozenset({
    "button", "switch", "checkbox", "slider", "dropdown", "roller", "textarea",
    "keyboard", "list", "table", "tabview", "tileview", "spinbox",
})


def is_focusable(widget: dict) -> bool:
    return widget.get("focusable", widget.get("type") in DEFAULT_FOCUSABLE or widget.get("focus_order") is not None)


def focus_issues(scope):
    widgets = scope.get("widgets", [])
    by_id = {w["id"]: w for w in widgets}
    textareas = {w["id"] for w in widgets if w.get("type") == "textarea"}
    page_keyboard = next((w for w in widgets if w.get("type") == "keyboard"), None) if textareas else None
    explicit = any(is_focusable(w) and w.get("focus_order") is not None for w in widgets)
    ranks = {}
    # Only report provable occlusion: later opaque siblings, fixed geometry,
    # and a rectangle entirely inside the covering widget.
    cells = {}
    large = {}
    for index in reversed(range(len(widgets))):
        w = widgets[index]
        parent = w.get("parent")
        # Bound keyboards start folded and move to the foreground when a textarea gets focus.
        keyboard = w.get("type") == "keyboard"
        popup = keyboard and (w is page_keyboard or w.get("target") in textareas)
        hidden = keyboard and not popup
        ancestor = w
        visited = set()
        while ancestor and ancestor["id"] not in visited:
            hidden |= (ancestor.get("visible") is False or bool(ancestor.get("hidden"))
                       or (ancestor.get("style") or {}).get("opa") == 0)
            visited.add(ancestor["id"])
            ancestor = by_id.get(ancestor.get("parent"))
        box = tuple(w.get(k, 0) for k in ("x", "y", "width", "height"))
        fixed = all(isinstance(v, (float, int)) for v in box) and box[2] > 0 and box[3] > 0
        fixed = fixed and (by_id.get(parent, {}).get("layout") or {}).get("type") not in ("flex", "grid")
        if fixed:
            x, y, width, height = box
            right, bottom = x + width, y + height
            cell = (parent, int(x // 64), int(y // 64))
        if is_focusable(w):
            order = w.get("focus_order")
            if order is not None:
                if order in ranks:
                    yield index, "duplicate", f"焦点顺序 {order} 与 {ranks[order]} 重复"
                ranks[order] = w["id"]
            elif explicit:
                yield index, "missing", "交互控件未指定顺序，将排在显式焦点链之后"
            if hidden:
                yield index, "hidden", "焦点控件或其父容器已隐藏"
            elif fixed and not popup:
                for a, b, c, d, blocker in (*cells.get(cell, ()), *large.get(parent, ())):
                    if a <= x and b <= y and c >= right and d >= bottom:
                        yield index, "covered", f"焦点控件被 {blocker} 完全遮挡"
                        break
        if not fixed or hidden or w.get("type") not in ("button", "container", "custom_container", "textarea", "dropdown", "roller", "table"):
            continue
        style = w.get("style") or {}
        if style.get("opa", 255) != 255 or style.get("bg_opa", 255) != 255:
            continue
        rect = (x, y, right, bottom, w["id"])
        xs = range(int(x // 64), int(right // 64) + 1)
        ys = range(int(y // 64), int(bottom // 64) + 1)
        if len(xs) * len(ys) > 256:
            large.setdefault(parent, []).append(rect)
        else:
            for col in xs:
                for row in ys:
                    cells.setdefault((parent, col, row), []).append(rect)
