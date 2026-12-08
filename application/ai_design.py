"""Local design proposals. All output is editable DSL, never executable code."""
from __future__ import annotations

import base64
import copy
import io
import json
import re
from collections import Counter, deque
from http.client import HTTPConnection

from PIL import Image

from application.dsl_patch import diff_docs, make_pointer
from domain.lvgl_themes import apply_theme_to_widget, get_theme_preset
from domain.project import WIDGET_TYPES, validate_spec


def _ollama(path: str, body: dict | None = None) -> dict:
    conn = HTTPConnection("127.0.0.1", 11434, timeout=85 if body else 2)
    try:
        data = json.dumps(body, ensure_ascii=False).encode() if body else None
        conn.request("POST" if body else "GET", path, body=data, headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        text = response.read(2_000_001)
        if response.status != 200 or len(text) > 2_000_000:
            raise ValueError(f"Ollama 返回 {response.status}：{text[:240].decode(errors='replace')}")
        return json.loads(text)
    finally:
        conn.close()


def local_models() -> list[str]:
    try:
        return [m["name"] for m in _ollama("/api/tags").get("models", []) if m.get("name")]
    except (OSError, ValueError):
        return []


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


def propose(project: dict, page_name: str, selected: list[str], payload: dict) -> tuple[list[dict], str]:
    page_index = next(i for i, p in enumerate(project["pages"]) if p["name"] == page_name)
    current = project["pages"][page_index]
    prompt = str(payload.get("prompt") or "").strip()
    image_data = payload.get("image") or ""
    image = _sketch(image_data) if image_data else None
    model = payload.get("model")
    width, height = (int(project["screen"][key]) for key in ("width", "height"))
    size = re.search(r"(\d{2,4})\s*[×xX*]\s*(\d{2,4})", prompt)
    if size:
        width, height = map(int, size.groups())
        if not (16 <= min(width, height) and max(width, height) <= 4096):
            raise ValueError("画布宽高应在 16–4096 像素之间")
    if model:
        if model not in local_models():
            raise ValueError("本机 Ollama 未安装该模型")
        instruction = ("以 JSON 对象返回 {widgets:[{id,type,x,y,width,height,text,style}],background?:'#RRGGBB'}。"
                       "新 ID 添加控件，已有 ID 只给出需修改的字段。坐标相对父级。不要重复输出未改控件。"
                       "支持控件：" + ", ".join(sorted(WIDGET_TYPES - {"component", "image"})))
        message = {"role": "user", "content": json.dumps({"request": prompt, "screen": [width, height],
                   "page": current, "selected": selected}, ensure_ascii=False)}
        if image:
            message["images"] = [image_data]
        answer = _ollama("/api/chat", {"model": model, "stream": False, "format": "json",
                         "messages": [{"role": "system", "content": instruction}, message]})
        proposal = json.loads(answer["message"]["content"])
    elif image:
        bg, boxes = _regions(image, width, height)
        if not boxes:
            raise ValueError("未识别到独立色块，请使用轮廓清晰的草图或视觉模型")
        targets = [w for w in current["widgets"] if w["id"] in selected]
        if targets:
            widgets = []
            for w in targets:
                if not boxes:
                    break
                if w.get("parent") or not all(isinstance(w.get(k, 0), (int, float)) for k in ("x", "y", "width", "height")):
                    raise ValueError("离线草图对齐需要绝对坐标的顶层选区")
                box = min(boxes, key=lambda b: sum(abs(b[k] - w.get(k, 0)) for k in ("x", "y", "width", "height")))
                boxes.remove(box)
                widgets.append({**box, "id": w["id"], "style": {"bg_color": box["style"]["bg_color"]}})
            proposal = {"widgets": widgets}
        else:
            proposal = {"widgets": [dict(b, id=f"region_{i+1}", type="custom_container") for i, b in enumerate(boxes)],
                        "background": bg, "new_page": "sketch"}
    elif re.search(r"空调|HVAC|air.condition", prompt, re.I):
        proposal = _hvac(width, height)
    else:
        color = re.search(r"#[\da-fA-F]{6}\b", prompt)
        moves = re.findall(r"(左|右|上|下)(?:移|移动)?\s*(-?\d+)", prompt)
        targets = [w for w in current["widgets"] if w["id"] in selected or re.search(r"(?<!\w)" + re.escape(w["id"]) + r"(?!\w)", prompt)]
        if not targets or not (color or moves):
            raise ValueError("离线助手支持生成空调页或草图布局。微调时请选择控件并指定偏移或 #RRGGBB；其他需求请选择本机模型。")
        widgets = []
        for w in targets:
            edit = {"id": w["id"]}
            if color:
                edit["style"] = {"text_color" if "文字" in prompt else "bg_color": color[0]}
            for direction, distance in moves:
                axis = "x" if direction in "左右" else "y"
                if not isinstance(w.get(axis, 0), (int, float)):
                    raise ValueError("偏移微调需要像素坐标")
                edit[axis] = edit.get(axis, w.get(axis, 0)) + int(distance) * (-1 if direction in "左上" else 1)
            widgets.append(edit)
        proposal = {"widgets": widgets}
    if not isinstance(proposal, dict) or not isinstance(proposal.get("widgets"), list) or len(proposal["widgets"]) > 512:
        raise ValueError("生成结果缺少有效的 widgets 数组")
    candidate = copy.deepcopy(project)
    page = candidate["pages"][page_index]
    if not model and proposal.get("new_page") and page.get("widgets"):
        names = {p["name"] for p in candidate["pages"]}
        base = proposal["new_page"]
        name = base
        for i in range(2, len(names) + 3):
            if name not in names:
                break
            name = f"{base}_{i}"
        page = {"name": name, "widgets": []}
        candidate["pages"].append(page)
    candidate["screen"].update(width=width, height=height)
    if "background" in proposal:
        page.setdefault("style", {})["bg_color"] = proposal["background"]
    if not model and proposal.get("theme"):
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
