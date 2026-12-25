"""Shared rules for absolute movement in the editor and offline proposals."""
from __future__ import annotations

from collections.abc import Iterable

from domain.project import locked_widget_holder, widget_parent_id


def absolute_move_targets(ids: Iterable[str], by_id: dict[str, dict]) -> tuple[list[str], list[str]]:
    """Return movable roots and blocked IDs, preserving selection order.

    A child of another moving object inherits its translation. Its coordinates
    relative to that object must stay untouched, regardless of selection order.
    """
    eligible: dict[str, None] = {}
    blocked = []
    for wid in dict.fromkeys(ids):
        widget = by_id.get(wid)
        if widget is None:
            continue
        parent = by_id.get(widget_parent_id(widget)) or {}
        if locked_widget_holder(wid, by_id) or (parent.get("layout") or {}).get("type") in {"flex", "grid"}:
            blocked.append(wid)
        else:
            eligible[wid] = None
    roots = []
    for wid in eligible:
        parent = widget_parent_id(by_id[wid])
        while parent and parent not in eligible:
            parent = widget_parent_id(by_id.get(parent))
        if not parent:
            roots.append(wid)
    return roots, blocked
