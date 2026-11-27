#!/usr/bin/env python3
"""从相邻 PreviewProgram 生成 PreviewDelta，供 WASM 热路径增量应用。"""
from __future__ import annotations

import json
from typing import Any

HOT_OPS = frozenset({
    "set_geometry", "set_text", "set_value", "set_state", "apply_style",
    "show", "hide", "set_options", "set_placeholder", "set_scrollable",
})
LAYOUT_OPS = frozenset({"configure_flex", "configure_grid", "set_grid_cell"})
TREE_OPS = frozenset({"create", "attach", "delete", "begin_page", "end_page", "reset"})
RESOURCE_OPS = frozenset({"load_image", "load_font"})


def _size_kind(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("kind") or "px")
    return "px"


def _is_expr_size(value: Any) -> bool:
    return _size_kind(value) in {"pct", "percent", "content", "auto"}


def _structure_fingerprint(ops: list[dict[str, Any]], screen: dict[str, Any]) -> tuple[str, list[str]]:
    structural: list[dict[str, Any]] = []
    reasons: list[str] = []
    for op in ops or []:
        name = str(op.get("op") or "")
        handle = int(op.get("handle") or 0)
        if name in {"create", "attach", "delete"}:
            structural.append({k: op.get(k) for k in ("op", "handle", "kind", "kind_code", "parent") if k in op or k == "op"})
            reasons.append(f"{name}:{handle}")
        elif name in LAYOUT_OPS:
            structural.append({k: op.get(k) for k in op if k != "dsl_path"})
            reasons.append(f"{name}:{handle}")
        elif name == "set_geometry":
            if any(_is_expr_size(op.get(axis)) for axis in ("x", "y", "w", "h")):
                structural.append({
                    "op": "set_geometry",
                    "handle": handle,
                    "x": {"kind": _size_kind(op.get("x"))},
                    "y": {"kind": _size_kind(op.get("y"))},
                    "w": {"kind": _size_kind(op.get("w"))},
                    "h": {"kind": _size_kind(op.get("h"))},
                })
                reasons.append(f"geometry_expr:{handle}")
    key = json.dumps(
        {"w": int(screen.get("width") or 320), "h": int(screen.get("height") or 240), "ops": structural},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return key, reasons


def _op_identity(op: dict[str, Any]) -> str:
    name = str(op.get("op") or "")
    handle = int(op.get("handle") or 0)
    if name == "apply_style":
        return json.dumps(
            {"op": name, "handle": handle, "name": op.get("name"), "part": op.get("part"), "state": op.get("state")},
            sort_keys=True,
        )
    if name == "set_geometry":
        return json.dumps({"op": name, "handle": handle}, sort_keys=True)
    if name in {"set_text", "set_value", "set_state", "show", "hide", "set_options", "set_placeholder", "set_scrollable"}:
        return json.dumps({"op": name, "handle": handle, "role": op.get("role")}, sort_keys=True)
    if name == "load_font":
        return json.dumps(
            {"op": name, "size": op.get("size"), "family": op.get("family"), "digest": op.get("digest") or op.get("asset")},
            sort_keys=True,
        )
    if name == "load_image":
        return json.dumps({"op": name, "handle": handle, "asset": op.get("asset")}, sort_keys=True)
    return json.dumps({"op": name, "handle": handle, "payload": op}, sort_keys=True, default=str)


def build_preview_delta(previous: dict[str, Any] | None, program: dict[str, Any]) -> dict[str, Any]:
    """比较相邻两份 PreviewProgram，产出可覆盖热路径或强制重建的 delta。"""
    next_ops = list((program or {}).get("ops") or [])
    screen = dict((program or {}).get("screen") or {})
    generation = int((program or {}).get("generation") or 0)
    if not previous:
        return {
            "kind": "full",
            "generation": generation,
            "screen": screen,
            "ops": next_ops,
            "reasons": ["initial"],
        }

    prev_screen = dict(previous.get("screen") or {})
    if int(prev_screen.get("width") or 0) != int(screen.get("width") or 0) or int(prev_screen.get("height") or 0) != int(screen.get("height") or 0):
        return {
            "kind": "full",
            "generation": generation,
            "screen": screen,
            "ops": next_ops,
            "reasons": ["screen_size"],
        }

    prev_key, _ = _structure_fingerprint(list(previous.get("ops") or []), prev_screen)
    next_key, next_reasons = _structure_fingerprint(next_ops, screen)
    if prev_key != next_key:
        kind = "tree" if any(str(op.get("op")) in TREE_OPS for op in next_ops) else "layout"
        if any(str(op.get("op")) in LAYOUT_OPS for op in next_ops) and kind == "tree":
            # 结构键变化时优先标记 layout，除非确实有 create/attach/delete
            has_tree = any(str(op.get("op")) in {"create", "attach", "delete"} for op in next_ops)
            kind = "tree" if has_tree else "layout"
        return {
            "kind": kind,
            "generation": generation,
            "screen": screen,
            "ops": next_ops,
            "reasons": next_reasons or ["structure_changed"],
            "structure_key": next_key,
        }

    prev_map = {_op_identity(op): op for op in previous.get("ops") or [] if isinstance(op, dict)}
    next_map = {_op_identity(op): op for op in next_ops if isinstance(op, dict)}
    changed: list[dict[str, Any]] = []
    resource_only = True
    hot_only = True
    for key, op in next_map.items():
        prev = prev_map.get(key)
        if prev is not None and json.dumps(prev, sort_keys=True, default=str) == json.dumps(op, sort_keys=True, default=str):
            continue
        name = str(op.get("op") or "")
        if name in TREE_OPS or name in LAYOUT_OPS:
            hot_only = False
            resource_only = False
        elif name in RESOURCE_OPS:
            hot_only = False
        elif name in HOT_OPS:
            resource_only = False
            if name == "set_geometry" and any(_is_expr_size(op.get(axis)) for axis in ("x", "y", "w", "h")):
                hot_only = False
                resource_only = False
        elif name in {"commit", "begin_page", "end_page", "register_event"}:
            continue
        else:
            hot_only = False
            resource_only = False
        changed.append(op)

    if not changed:
        return {
            "kind": "hot",
            "generation": generation,
            "base_generation": previous.get("generation"),
            "screen": screen,
            "ops": [],
            "reasons": ["noop"],
            "structure_key": next_key,
        }

    if resource_only:
        kind = "resource"
    elif hot_only:
        kind = "hot"
    else:
        kind = "layout"
    return {
        "kind": kind,
        "generation": generation,
        "base_generation": previous.get("generation"),
        "screen": screen,
        "ops": changed,
        "reasons": [str(op.get("op") or "") for op in changed[:12]],
        "structure_key": next_key,
    }
