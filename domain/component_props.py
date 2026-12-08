"""Public visual props bind an instance value to a named child of its definition."""
from dataclasses import dataclass
from pathlib import PurePosixPath
import re

from infrastructure.project_assets import IMAGE_SUFFIXES, normalize_asset_name


@dataclass(frozen=True)
class VisualProp:
    key: str
    kind: str
    widget: str
    field: str
    default: str


def visual_props(component):
    return tuple(VisualProp(key, binding["type"], binding["widget"], binding["property"], component["props"][key])
                 for key, binding in component.get("prop_bindings", {}).items())


def validate_visual_value(kind, value):
    if kind == "color":
        if not isinstance(value, str) or not re.fullmatch("#[a-fA-F0-9]{6}", value):
            raise ValueError("颜色属性必须是 #RRGGBB")
    elif normalize_asset_name(value) != value or PurePosixPath(value).suffix.lower() not in IMAGE_SUFFIXES - {".gif"}:
        raise ValueError("图标属性必须引用 images/ 中的静态图片")


def validate_visual_props(component):
    bindings = component.get("prop_bindings", {})
    if not isinstance(bindings, dict):
        raise ValueError("prop_bindings 必须是公开属性名到控件属性的映射")
    widgets = {w["id"]: w for w in component.get("widgets", ()) if isinstance(w, dict) and "id" in w}
    targets = set()
    for key, binding in bindings.items():
        if key not in component.get("props", {}) or not isinstance(binding, dict):
            raise ValueError(f"未声明的公开属性：{key}")
        kind, wid, field = (binding.get(k) for k in ("type", "widget", "property"))
        if not isinstance(wid, str) or not isinstance(field, str) or kind not in ("asset", "color"):
            raise ValueError(f"无效的公开属性：{key}")
        if (kind == "asset" and field != "asset") or (kind == "color" and field not in ("bg_color", "text_color")):
            raise ValueError(f"公开属性 {key} 的类型与目标不匹配")
        if "widgets" in component:
            w = widgets.get(wid)
            if w is None or (kind == "asset" and (w["type"] != "image" or str(w.get("asset", "")).lower().endswith(".gif"))):
                raise ValueError(f"公开属性 {key} 的目标控件无效：{wid}")
            if any(w.get("text") == "{{" + key + "}}" for w in widgets.values()):
                raise ValueError(f"视觉属性 {key} 不可同时用于文本")
        if (wid, field) in targets:
            raise ValueError(f"重复的公开属性目标：{wid}.{field}")
        targets.add((wid, field))
        validate_visual_value(kind, component["props"][key])
