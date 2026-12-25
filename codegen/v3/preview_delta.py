#!/usr/bin/env python3
"""从相邻 PreviewProgram 生成 PreviewDelta，供 WASM 热路径增量应用。"""
from __future__ import annotations

import hashlib
import json
from typing import Any

HOT_OPS = frozenset({
    "set_geometry", "set_text", "set_value", "set_state", "apply_style",
    "show", "hide", "set_options", "set_placeholder", "set_scrollable",
    "set_chart_series", "set_tabs", "set_table", "set_scroll_policy", "set_spinbox", "set_line",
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


_EXPR_KINDS = frozenset({"pct", "percent", "content", "auto"})


def _structure_entries(ops: list[dict[str, Any]]) -> tuple[list[tuple], list[str]]:
    tuples: list[tuple] = []
    reasons: list[str] = []
    for op in ops or []:
        name = op.get("op")
        if name in {"create", "attach", "delete"}:
            handle = int(op.get("handle") or 0)
            tuples.append((
                name,
                handle,
                op.get("kind"),
                op.get("kind_code"),
                op.get("parent"),
                op.get("plain_root"),
            ))
            reasons.append(f"{name}:{handle}")
        elif name == "apply_style" and "token_slot" in op:
            tuples.append((name, op["handle"], op["part"], op["state"], op["token_slot"]))
        elif name in ("presentation", "set_spans", "set_scroll_policy"):
            tuples.append((name, json.dumps(op, sort_keys=True)))
            reasons.append(name)
        elif name == "set_tabs":
            handle = int(op.get("handle") or 0)
            tuples.append((name, handle, len(op["titles"])))
            reasons.append(f"tabs:{handle}")
        elif name in LAYOUT_OPS:
            handle = int(op.get("handle") or 0)
            item = {k: v for k, v in op.items() if k != "dsl_path"}
            tuples.append((name, handle, json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))))
            reasons.append(f"{name}:{handle}")
        elif name == "set_geometry":
            x_kind = _size_kind(op.get("x"))
            y_kind = _size_kind(op.get("y"))
            w_kind = _size_kind(op.get("w"))
            h_kind = _size_kind(op.get("h"))
            if x_kind in _EXPR_KINDS or y_kind in _EXPR_KINDS or w_kind in _EXPR_KINDS or h_kind in _EXPR_KINDS:
                handle = int(op.get("handle") or 0)
                tuples.append(("set_geometry", handle, x_kind, y_kind, w_kind, h_kind))
                reasons.append(f"geometry_expr:{handle}")
    return tuples, reasons


def _structure_fingerprint(ops: list[dict[str, Any]], screen: dict[str, Any]) -> tuple[str, list[str]]:
    tuples, reasons = _structure_entries(ops)
    key = json.dumps(
        {"w": int(screen.get("width") or 320), "h": int(screen.get("height") or 240), "ops": tuples},
        ensure_ascii=False,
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


def index_edit_ops(program: dict) -> dict:
    """Index the marker and editable op slots of a single emitted program layout."""
    slots = {}
    for index, op in enumerate(program["ops"]):
        name = op["op"]
        if name in ("reset", "begin_page", "set_geometry", "set_text"):
            key = (name, op.get("handle"))
            # A multi-page or compound role must go through normal lowering.
            slots[key] = index if key not in slots else None
    return slots


def update_indexed_ops(program: dict, edits: dict, generation: int, slots: dict) -> tuple[dict, dict, list] | None:
    """Patch immutable design ops and return their exact wire offsets for the bridge."""
    handles = program["handles"]
    if not edits or not edits.keys() <= handles.keys():
        return None
    ops = list(program["ops"])
    replaced = {}
    for marker in ("reset", "begin_page"):
        index = slots.get((marker, None))
        if index is None:
            return None
        replaced[index] = {**ops[index], "generation": generation}
    for wid, values in edits.items():
        handle = handles[wid]
        if "text" in values:
            index = slots.get(("set_text", handle))
            if index is None or not isinstance(values["text"], str):
                return None
            replaced[index] = {**ops[index], "text": values["text"]}
        axes = {axis: n for axis, n in values.items() if axis != "text"}
        if axes:
            index = slots.get(("set_geometry", handle))
            if index is None or not axes.keys() <= {"x", "y", "w", "h"}:
                return None
            op = ops[index]
            if any(op[axis]["kind"] != "px" for axis in ("x", "y", "w", "h")):
                return None
            replaced[index] = {**op, **{axis: {"kind": "px", "value": n} for axis, n in axes.items()}}
    wire = sorted(replaced.items())
    for index, op in wire:
        ops[index] = op
    changed = [op for _, op in wire if op["op"] not in MARKER_OPS]
    return ({**program, "ops": ops, "generation": generation},
            {"kind": "hot", "generation": generation, "base_generation": program["generation"],
             "screen": program["screen"], "ops": changed, "reasons": sorted({op["op"] for op in changed})}, wire)


def update_pixel_geometry(program: dict, edits: dict, generation: int) -> tuple[dict, dict] | None:
    """Reuse a complete design program for absolute pixel edits; keep the base immutable."""
    result = update_indexed_ops(program, edits, generation, index_edit_ops(program))
    return result[:2] if result else None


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

    prev_tuples, _ = _structure_entries(previous.get("ops") or [])
    next_tuples, next_reasons = _structure_entries(next_ops)
    next_key = hashlib.sha256(
        repr((int(screen.get("width") or 320), int(screen.get("height") or 240), next_tuples)).encode("utf-8")
    ).hexdigest()[:16]
    if prev_tuples != next_tuples:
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
