"""Editable DSL proposals from local sketch regions, templates and text rules."""
from __future__ import annotations

import base64
import copy
import io
import re
from collections import Counter, deque

from PIL import Image

from application.dsl_patch import diff_docs, get_value, make_pointer, parse_pointer
from application.geometry_targets import absolute_move_targets
from domain.lvgl_themes import apply_theme_to_widget, get_theme_preset
from domain.project import locked_widget_holder, validate_spec, widgets_by_id


def _sketch(encoded: str) -> Image.Image:
    if len(encoded) > 8_000_000:
        raise ValueError("草图请小于 6 MB")
    with Image.open(io.BytesIO(base64.b64decode(encoded, validate=True))) as image:
        if image.format not in {"PNG", "JPEG"} or max(image.size) > 4096:
            raise ValueError("请选择边长不超过 4096 的 PNG/JPEG")
        return image.convert("RGB")


def _regions(image: Image.Image, width: int, height: int) -> tuple[str, list[dict]]:
    """Connected ink regions on a coarse grid; map bounds back to design pixels."""
    thumb = image.copy()
    thumb.thumbnail((160, 160), Image.Resampling.BOX)
    pixels = thumb.load()
    bg = max(thumb.getcolors(thumb.width * thumb.height))[1]
    ink = {(x, y) for y in range(thumb.height) for x in range(thumb.width)
           if max(abs(a - b) for a, b in zip(pixels[x, y], bg)) > 38}
    boxes = []
    while ink:
        queue = deque([ink.pop()])
        region = []
        while queue:
            x, y = queue.popleft()
            region.append((x, y))
            for xy in ((x-1, y), (x+1, y), (x, y-1), (x, y+1)):
                if xy in ink:
                    ink.remove(xy)
                    queue.append(xy)
        if len(region) < 6:
            continue
        xs, ys = zip(*region)
        left, top = min(xs), min(ys)
        right, bottom = max(xs) + 1, max(ys) + 1
        color = Counter(pixels[xy] for xy in region).most_common(1)[0][0]
        boxes.append(dict(x=round(left * width / thumb.width), y=round(top * height / thumb.height),
                          width=max(1, round((right-left) * width / thumb.width)),
                          height=max(1, round((bottom-top) * height / thumb.height)),
                          style={"bg_color": "#%02X%02X%02X" % color, "radius": 0, "border_width": 0, "pad_all": 0}))
    boxes.sort(key=lambda b: (-b["width"] * b["height"], b["y"], b["x"]))
    return "#%02X%02X%02X" % bg, boxes[:64]


def _hvac(width, height):
    theme = get_theme_preset("automotive_navy")
    rows = [("title", "label", "空调控制", 24, 14, 234, 40),
            ("power", "switch", None, 384, 18, 64, 32),
            ("temperature", "label", "设定温度 · 24 °C", 28, 74, 202, 40),
            ("setpoint", "slider", None, 44, 140, 170, 16),
            ("fan_title", "label", "风速", 262, 74, 118, 36),
            ("fan", "roller", "低速\n中速\n高速", 264, 118, 162, 94),
            ("mode", "dropdown", "自动模式\n制冷模式\n暖风模式", 28, 238, 196, 46),
            ("recirc", "checkbox", "内循环", 268, 244, 168, 40)]
    widgets = []
    for wid, kind, text, x, y, w, h in rows:
        item = dict(id=wid, type=kind, x=round(x*width/480), y=round(y*height/320),
                    width=max(1, round(w*width/480)), height=max(1, round(h*height/320)))
        if text is not None:
            item["text"] = text
        if kind == "slider":
            item.update(min_value=16, max_value=30, value=24)
        if kind == "switch":
            item["checked"] = True
        apply_theme_to_widget(item, theme)
        widgets.append(item)
    return {"widgets": widgets, "background": theme.screen_bg, "new_page": "hvac", "theme": theme.id}


_SIZE = r"(\d{1,5})\s*[×xX*]\s*(\d{1,5})"
_EDIT = re.compile(
    r"(?:(?:尺寸|大小|宽高)\s*)?(?:调整为|改为|设为|设置为|改成|设成)?\s*"
    r"(?P<size>\d{1,5}\s*[×xX*]\s*\d{1,5})(?:\s*(?:像素|px))?"
    r"|(?:向)?(?P<direction>[左右上下])(?:移动|移)?\s*(?P<distance>-?\d+)(?:\s*(?:像素|px))?"
    r"|(?P<color_kind>背景颜色|背景色|背景|文字颜色|文字色|文字|文本颜色|字体颜色|颜色)?\s*"
    r"(?:调整为|改为|设为|设置为|改成|设成)?\s*(?P<color>#[\da-fA-F]{6})"
)
_LINK = re.compile(r"[\s，、,。；;]*(?:(?:然后|并且|再|并|和|同时)\s*)?")


def _local_edits(current: dict, selected: list[str], prompt: str) -> list[dict]:
    """Parse a single target set and consume every clause before proposing changes."""
    actions = list(_EDIT.finditer(prompt))
    if not actions:
        raise ValueError("请选择控件并指定尺寸、位移或颜色，例如“按钮改为 140×48，右移 8”")
    subject = re.sub(r"^(?:请)?(?:将|把|给)?\s*", "", prompt[:actions[0].start()].strip())
    subject = subject.strip(" \t，、,：:的")
    by_id = widgets_by_id(current["widgets"])
    button = "按钮" in subject
    subject = re.sub(r"当前|选中的?|控件|按钮", "", subject).strip()
    names = [name.removeprefix("@") for name in re.split(r"[\s、，,和及]+", subject) if name]
    if names and selected and set(names) != set(selected):
        raise ValueError(f"指令指定的对象（{'、'.join(names)}）与当前选区（{'、'.join(selected)}）冲突，请重新选择")
    targets = list(dict.fromkeys(names or selected))
    if not targets and button:
        targets = [wid for wid, w in by_id.items() if w["type"] == "button"]
        if len(targets) != 1:
            raise ValueError("无法确定目标按钮，请选中按钮或指定控件 ID")
    if not targets or any(wid not in by_id for wid in targets):
        raise ValueError("无法确定当前页面的改稿对象，请选中控件或指定有效的控件 ID")
    if button and any(by_id[wid]["type"] != "button" for wid in targets):
        raise ValueError("指令要求修改按钮，与当前选区中的控件类型冲突")

    dimensions = None
    style, offsets = {}, {}
    for index, action in enumerate(actions):
        stop = actions[index + 1].start() if index + 1 < len(actions) else len(prompt)
        gap = prompt[action.end():stop]
        if not _LINK.fullmatch(gap) or (stop == len(prompt) and gap.strip(" \t\n，、,。；;")):
            raise ValueError("无法完整识别指令，请只指定同一组控件的尺寸、位移和颜色")
        if action["size"]:
            if dimensions is not None:
                raise ValueError("请只指定一组控件尺寸")
            dimensions = tuple(map(int, re.fullmatch(_SIZE, action["size"]).groups()))
            if not (1 <= min(dimensions) and max(dimensions) <= 32767):
                raise ValueError("控件宽高应在 1–32767 像素之间")
        elif action["direction"]:
            direction = action["direction"]
            axis = "x" if direction in "左右" else "y"
            offsets[axis] = offsets.get(axis, 0) + int(action["distance"]) * (-1 if direction in "左上" else 1)
        else:
            key = "text_color" if (action["color_kind"] or "").startswith(("文字", "文本", "字体")) else "bg_color"
            if key in style:
                raise ValueError("请为同一属性只指定一种颜色")
            style[key] = action["color"]

    roots, blocked = absolute_move_targets(targets, by_id)
    if any(locked_widget_holder(wid, by_id) for wid in targets):
        raise ValueError("目标控件或父容器已锁定，请先解锁")
    if blocked and (dimensions or offsets):
        raise ValueError("Flex/Grid 子控件由父布局管理，请调整父布局")
    edits = []
    for wid in targets:
        widget = by_id[wid]
        edit = {"id": wid}
        if dimensions:
            edit.update(width=dimensions[0], height=dimensions[1])
        if style:
            edit["style"] = style
        if wid in roots:
            for axis, amount in offsets.items():
                if not isinstance(widget.get(axis, 0), (int, float)):
                    raise ValueError("偏移微调需要像素坐标")
                if amount:
                    edit[axis] = widget.get(axis, 0) + amount
        edits.append(edit)
    return edits


def describe_changes(project: dict, ops: list[dict], page: str) -> list[dict]:
    """Use the draft's immutable source, including when a style is first added."""
    rows = []
    for op in ops:
        parts = parse_pointer(op["path"])
        value = op.get("value")
        if parts == ["pages", "-"]:
            rows.append(dict(page=page, widget=None, property="page", before=None, after=len(value["widgets"])))
            continue
        screen = parts[0] == "screen"
        widget = None
        if not screen and parts[2] == "widgets":
            if parts[3] == "-":
                rows.append(dict(page=page, widget=value["id"], property="widget", before=None, after=value["type"]))
                continue
            widget = get_value(project, make_pointer(parts[:4]))["id"]
        before = get_value(project, op["path"]) if op["op"] != "add" else None
        if parts[-1] == "style":
            for key, color in value.items():
                rows.append(dict(page=page, widget=widget, property=key, before=None, after=color))
        else:
            rows.append(dict(page=None if screen else page, widget=widget, property=parts[-1], before=before, after=value))
    return rows


def propose(project: dict, page_name: str, selected: list[str], payload: dict) -> tuple[list[dict], str]:
    page_index = next(i for i, p in enumerate(project["pages"]) if p["name"] == page_name)
    current = project["pages"][page_index]
    prompt = str(payload.get("prompt") or "").strip()
    image_data = payload.get("image") or ""
    image = _sketch(image_data) if image_data else None
    model = payload.get("model")
    width, height = (int(project["screen"][key]) for key in ("width", "height"))
    size = None
    if model:
        raise ValueError("纯离线草图和规则改稿不接受 model 参数；请选择草图色块、空调模板或位移/配色规则")
    if image:
        if prompt:
            raise ValueError("草图和文字指令请分开预览，以免遗漏改动")
        bg, boxes = _regions(image, width, height)
        if not boxes:
            raise ValueError("未识别到独立色块，请使用轮廓和对比度更清晰的草图")
        targets = [w for w in current["widgets"] if w["id"] in selected]
        if len(targets) != len(set(selected)) or len(targets) > len(boxes):
            raise ValueError("无法为每个选中控件匹配草图色块，请检查选区")
        if targets:
            widgets = []
            for w in targets:
                if w.get("locked"):
                    raise ValueError("选区含有已锁定的控件，请先解锁")
                if w.get("parent") or not all(isinstance(w.get(k, 0), (int, float)) for k in ("x", "y", "width", "height")):
                    raise ValueError("离线草图对齐需要绝对坐标的顶层选区")
                box = min(boxes, key=lambda b: sum(abs(b[k] - w.get(k, 0)) for k in ("x", "y", "width", "height")))
                boxes.remove(box)
                widgets.append({**box, "id": w["id"], "style": {"bg_color": box["style"]["bg_color"]}})
            proposal = {"widgets": widgets}
        else:
            proposal = {"widgets": [dict(b, id=f"region_{i+1}", type="custom_container") for i, b in enumerate(boxes)],
                        "background": bg, "new_page": "sketch"}
    elif re.search(r"空调|HVAC|air[ ._-]?condition", prompt, re.I) and re.search(r"生成|创建|新建|模板|界面|页", prompt):
        size = re.search(_SIZE, prompt)
        template = re.sub(r"空调|HVAC|air[ ._-]?condition", "", prompt, count=1, flags=re.I)
        template = re.sub(_SIZE, "", template, count=1)
        if re.sub(r"生成|创建|新建|车载深蓝|主题|控制|界面|页面|模板|分辨率|画布|像素|一个|请|在|下|页|[\s，。]", "", template):
            raise ValueError("无法完整识别模板指令，请单独生成空调控制页")
        if size:
            width, height = map(int, size.groups())
            if not (16 <= min(width, height) and max(width, height) <= 4096):
                raise ValueError("画布宽高应在 16–4096 像素之间")
        proposal = _hvac(width, height)
    else:
        proposal = {"widgets": _local_edits(current, selected, prompt)}
    if not isinstance(proposal, dict) or not isinstance(proposal.get("widgets"), list) or len(proposal["widgets"]) > 512:
        raise ValueError("生成结果缺少有效的 widgets 数组")
    candidate = copy.deepcopy(project)
    page = candidate["pages"][page_index]
    if proposal.get("new_page") and page.get("widgets"):
        names = {p["name"] for p in candidate["pages"]}
        base = proposal["new_page"]
        name = base
        for i in range(2, len(names) + 3):
            if name not in names:
                break
            name = f"{base}_{i}"
        page = {"name": name, "widgets": []}
        candidate["pages"].append(page)
    if proposal.get("new_page") == "hvac" and size:
        candidate["screen"].update(width=width, height=height)
    if "background" in proposal:
        page.setdefault("style", {})["bg_color"] = proposal["background"]
    if proposal.get("theme"):
        page["theme"] = proposal["theme"]
    existing = {w["id"]: w for w in page["widgets"]}
    allowed = {"id", "type", "parent", "x", "y", "width", "height", "text", "style", "styles", "checked",
               "min_value", "max_value", "value", "animation", "samples", "layout", "grid", "placeholder"}
    for edit in proposal["widgets"]:
        if not isinstance(edit, dict) or not isinstance(edit.get("id"), str) or set(edit) - allowed:
            raise ValueError("生成结果包含无效的控件属性")
        widget = existing.get(edit["id"])
        if widget is None:
            widget = {"id": edit["id"]}
            page["widgets"].append(widget)
            existing[edit["id"]] = widget
        elif "type" in edit and edit["type"] != widget["type"]:
            raise ValueError("改稿不能替换已有控件的类型")
        if "style" in edit:
            edit = {**edit, "style": {**widget.get("style", {}), **edit["style"]}}
        widget.update(edit)
    validate_spec(candidate)
    # Keep list additions small and reviewable even for a large existing page.
    ops = diff_docs(project["screen"], candidate["screen"])
    for op in ops:
        op["path"] = "/screen" + op["path"]
    if len(candidate["pages"]) != len(project["pages"]):
        ops.append({"op": "add", "path": "/pages/-", "value": page})
    else:
        prefix = make_pointer(["pages", page_index])
        old_count = len(current["widgets"])
        prior = {**page, "widgets": page["widgets"][:old_count]}
        for op in diff_docs(current, prior):
            ops.append({**op, "path": prefix + op["path"]})
        for w in page["widgets"][old_count:]:
            ops.append({"op": "add", "path": prefix + "/widgets/-", "value": w})
    return ops, page["name"]
