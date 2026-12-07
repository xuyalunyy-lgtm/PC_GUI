#!/usr/bin/env python3
"""从相邻 PreviewProgram 生成 PreviewDelta，供 WASM 热路径增量应用。"""
from __future__ import annotations

import json
from typing import Any

HOT_OPS = frozenset({
    "set_geometry", "set_text", "set_value", "set_state", "apply_style",
    "show", "hide", "set_options", "set_placeholder", "set_scrollable",
    "set_chart_series", "set_tabs", "set_table",
})
LAYOUT_OPS = frozenset({"configure_flex", "configure_grid", "set_grid_cell"})
TREE_OPS = frozenset({"create", "attach", "delete", "begin_page", "end_page", "reset"})
RESOURCE_OPS = frozenset({"load_image", "load_font"})
MARKER_OPS = frozenset({"reset", "commit", "begin_page", "end_page", "register_event"})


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
            structural.append({k: op.get(k) for k in ("op", "handle", "kind", "kind_code", "parent", "plain_root") if k in op or k == "op"})
            reasons.append(f"{name}:{handle}")
        elif name == "set_tabs":
            structural.append({"op": name, "handle": handle, "count": len(op["titles"])})
            reasons.append(f"tabs:{handle}")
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


def _op_identity(op: dict[str, Any]) -> tuple:
    name = op.get("op")
    handle = op.get("handle") or 0
    if name == "apply_style":
        return name, handle, op.get("name"), op.get("part"), op.get("state")
    if name == "load_font":
        return name, op.get("size"), op.get("family")
    if name in {"show", "hide"}:
        return "visibility", handle
    return name, handle, op.get("role")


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

    prev_map = {_op_identity(op): op for op in previous.get("ops") or [] if op["op"] not in MARKER_OPS}
    next_map = {_op_identity(op): op for op in next_ops if op["op"] not in MARKER_OPS}
    if prev_map.keys() - next_map.keys():
        # No sparse opcode means "restore the LVGL default". A new
        # host must clear styles, images and text absent from the new program.
        return {"kind": "full", "generation": generation, "screen": screen,
                "ops": next_ops, "reasons": ["removed_opcode"]}
    changed: list[dict[str, Any]] = []
    reset_selections = set()
    resource_only = True
    hot_only = True
    for key, op in next_map.items():
        prev = prev_map.get(key)
        name = str(op.get("op") or "")
        if prev == op and not (name == "set_value" and op["handle"] in reset_selections):
            continue
        # LVGL resets the selected index when options are replaced. Replay
        # the explicit selection that follows, even if its index didn't move.
        if name == "set_options":
            reset_selections.add(op["handle"])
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
