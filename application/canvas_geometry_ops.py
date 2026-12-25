"""Canvas geometry, snapping, alignment, nudge, and pointer interaction operations."""
from __future__ import annotations

import copy
import time
from typing import Any

from application.dsl_patch import diff_docs
from application.geometry_targets import absolute_move_targets
from application.dummy_ui import DummyEntry
try:
    from PIL import Image
except ImportError:
    Image = None
from application.editor_core import aligned_widget_xy, image_has_visible_pixels, localized_text
from domain.project import (
    CONTAINER_TYPES,
    descendant_ids,
    locked_widget_holder,
    ordered_widgets,
    validate_spec,
    widget_abs_xy,
    widget_parent_id,
    widgets_by_id,
)


class CanvasGeometryOpsMixin:
    def _grid_size(self) -> int:
        try:
            return max(1, int(self.grid_size_var.get()))
        except (TypeError, ValueError):
            return 8

    def _snap(self, value: int) -> int:
        if not self.grid_enabled.get():
            return value
        size = self._grid_size()
        return int(round(value / size) * size)

    def _layout_dimension(self, value: object, available: float, *, content: float = 24.0) -> float:
        from domain.layout_engine import resolve_dimension
        px, _mode = resolve_dimension(value, int(available), content_fallback=int(content))
        return float(px)

    def _layout_widget_size(self, widget: dict, widgets: list, seen: set[str] | None = None) -> tuple[float, float]:
        from domain.layout_engine import resolve_page_layout
        screen_w, screen_h = getattr(self, "_layout_screen_size", (320.0, 240.0))
        page = {"name": self.current_page or "main", "widgets": widgets}
        project = {
            "framework": "lvgl",
            "screen": {"width": int(screen_w), "height": int(screen_h)},
            "pages": [page],
            "initial_page": page["name"],
        }
        snap = resolve_page_layout(project, page)
        geom = snap.widgets.get(str(widget.get("id", "")))
        if geom is None:
            return 24.0, 24.0
        return float(geom.w), float(geom.h)

    @staticmethod
    def _intersect_rect(first: tuple[float, float, float, float], second: tuple[float, float, float, float]):
        left = max(first[0], second[0])
        top = max(first[1], second[1])
        right = min(first[2], second[2])
        bottom = min(first[3], second[3])
        if left >= right or top >= bottom:
            return None
        return (left, top, right, bottom)

    def _widget_clip_rect(self, widget: dict, widgets: list):
        ax, ay = widget_abs_xy(widget, widgets)
        width, height = self._layout_widget_size(widget, widgets)
        box = (float(ax), float(ay), float(ax) + width, float(ay) + height)
        parent = widget_parent_id(widget)
        by_id = widgets_by_id(widgets)
        while parent:
            node = by_id.get(parent)
            if node is None:
                break
            px, py = widget_abs_xy(node, widgets)
            parent_width, parent_height = self._layout_widget_size(node, widgets)
            clipped = self._intersect_rect(box, (float(px), float(py), float(px) + parent_width, float(py) + parent_height))
            if clipped is None:
                return None
            box = clipped
            parent = widget_parent_id(node)
        return box

    def _set_abs_xy(self, widget: dict, widgets: list, abs_x: float, abs_y: float) -> None:
        parent = widget_parent_id(widget)
        if parent:
            node = widgets_by_id(widgets).get(parent)
            px, py = widget_abs_xy(node, widgets) if node else (0, 0)
            widget["x"] = int(round(abs_x - px))
            widget["y"] = int(round(abs_y - py))
        else:
            widget["x"] = int(round(abs_x))
            widget["y"] = int(round(abs_y))

    def _set_parent_keeping_abs(self, widget: dict, widgets: list, parent_id: str | None) -> None:
        ax, ay = widget_abs_xy(widget, widgets)
        if parent_id:
            widget["parent"] = parent_id
        else:
            widget.pop("parent", None)
        self._set_abs_xy(widget, widgets, ax, ay)

    def _deepest_container_at(self, widgets: list, x: float, y: float, exclude: set[str] | None = None):
        exclude = exclude or set()
        hit = None
        for widget in ordered_widgets(widgets):
            if widget.get("type") not in CONTAINER_TYPES:
                continue
            wid = str(widget.get("id", ""))
            if wid in exclude:
                continue
            clip = self._widget_clip_rect(widget, widgets)
            if clip and clip[0] <= x <= clip[2] and clip[1] <= y <= clip[3]:
                hit = widget
        return hit

    def _parent_bounds(self, widget: dict, spec: dict) -> tuple[int, int]:
        widgets = self._active_widgets(spec)
        parent = widgets_by_id(widgets).get(widget_parent_id(widget))
        if parent:
            return int(parent.get("width", 0)), int(parent.get("height", 0))
        screen = spec["screen"]
        return int(screen["width"]), int(screen["height"])

    def _selected_widgets(self, spec: dict) -> list:
        widgets = self._active_widgets(spec)
        by_id = self._active_widget_by_id if widgets is getattr(self, "_active_widget_cache", None) else widgets_by_id(widgets)
        if self.selected_ids:
            found = [by_id[item] for item in self.selected_ids if item in by_id]
            if found:
                return found
        if self.selected_widget and self.selected_widget in by_id:
            return [by_id[self.selected_widget]]
        indexes = getattr(self.widget_list, "_selection", ())
        return [widgets[index] for index in indexes if isinstance(index, int) and index < len(widgets)]

    def _align_mode_key(self, label: str) -> str:
        mapping = {
            "放到右侧": "outside_right", "放到左侧": "outside_left", "放到下方": "outside_bottom",
            "放到上方": "outside_top", "左对齐": "left", "水平居中": "hcenter", "右对齐": "right",
            "顶对齐": "top", "垂直居中": "vcenter", "底对齐": "bottom",
        }
        return mapping.get(label, label)

    def _align_offset(self, entry: DummyEntry) -> int:
        try:
            return int(entry.get() or 0)
        except ValueError:
            return 0

    def _scrollable_key(self, label: str) -> str:
        return "on" if label in {"开启", "On", "on", True, "True"} else "off"

    def _image_align_key(self, label: str) -> str:
        return {"包含": "contain", "铺满": "stretch", "裁切": "cover", "居中": "center"}.get(label, label)

    def _arrange_roots(self, by_id: dict[str, dict]) -> list[str]:
        """Move selected ancestors as units; never move a locked or layout-managed root."""
        if len(self.selected_ids) < 2 or self.run_mode:
            return []
        selected = set(self.selected_ids)
        roots = []
        for wid in self.selected_ids:
            widget = by_id.get(wid)
            if not widget or widget.get("locked"):
                return []
            parent = by_id.get(widget_parent_id(widget))
            ancestor = parent
            while ancestor and ancestor["id"] not in selected:
                if ancestor.get("locked"):
                    return []
                ancestor = by_id.get(widget_parent_id(ancestor))
            if ancestor:
                continue
            if parent and (parent.get("layout") or {}).get("type") in ("flex", "grid"):
                return []
            roots.append(wid)
        return roots

    def _arrange_selection(self, payload: dict) -> None:
        from domain.project import validate_editable_widget_values
        if self.run_mode:
            raise ValueError("请先返回编辑模式")
        if (payload.get("revision", self._document.revision) != self._document.revision
                or payload.get("asset_context_token", self._resources.token) != self._resources.token):
            raise ValueError("工程已改变，请重新打开设置")
        if (payload.get("target_ids") != self.selected_ids or payload.get("target_page") != self.current_page
                or payload.get("target_scope") != (self._edit_scope or {}).get("name", "")):
            raise ValueError("选区已改变，请重新选择对齐对象")
        spec = self._document.spec
        self._active_widgets(spec)
        collection_path = self._active_collection_path(spec)
        if collection_path is None:
            raise ValueError("当前页面不存在")
        index_by_id = self._active_widget_indices
        by_id = self._active_widget_by_id
        roots = self._arrange_roots(by_id)
        design_tokens = spec.get("design_tokens", {})
        if "edits" in payload:
            field, edits = payload.get("field"), payload["edits"]
            if (field not in ("x", "y", "width", "height") or len(roots) < 2 or not isinstance(edits, dict)
                    or not edits.keys() <= set(roots) or any(type(v) is not int for v in edits.values())):
                raise ValueError("排版目标已改变或几何值无效")
            ops: list[dict[str, Any]] = []
            affected_ids: list[str] = []
            affected_indices: list[int] = []
            for wid, value in edits.items():
                widget = by_id[wid]
                if widget.get(field) == value:
                    continue
                candidate = {**widget, field: value}
                validate_editable_widget_values(candidate, design_tokens=design_tokens)
                idx = index_by_id[wid]
                prefix = "/" + "/".join(str(part) for part in [*collection_path, idx])
                ops.append({"op": "replace" if field in widget else "add", "path": f"{prefix}/{field}", "value": value})
                affected_ids.append(wid)
                affected_indices.append(idx)
            if ops:
                self._commit_widget_cow_ops(
                    ops, affected_ids=affected_ids, affected_indices=affected_indices, record_history=True
                )
            return
        modes = {
            "left": ("x", "w", 0), "hcenter": ("x", "w", .5), "right": ("x", "w", 1),
            "top": ("y", "h", 0), "vcenter": ("y", "h", .5), "bottom": ("y", "h", 1),
            "hspace": ("x", "w", None), "vspace": ("y", "h", None),
        }
        mode = payload.get("mode")
        if mode not in modes:
            raise ValueError("未识别的对齐方式")
        axis, size, fraction = modes[mode]
        if len(roots) < (3 if fraction is None else 2):
            raise ValueError("对齐需要两个可自由移动的控件，等距分布需要三个")
        scene = self.build_preview_scene(spec, include_program=False)
        boxes = {node["id"]: node for node in scene["nodes"]}
        if fraction is None:
            roots.sort(key=lambda wid: boxes[wid][axis])
            first, last = boxes[roots[0]], boxes[roots[-1]]
            occupied = sum(boxes[wid][size] for wid in roots[:-1])
            gap = (last[axis] - first[axis] - occupied) / (len(roots) - 1)
            position = first[axis] + first[size] + gap
            positions = {}
            for wid in roots[1:-1]:
                positions[wid] = round(position)
                position += boxes[wid][size] + gap
        else:
            start = min(boxes[wid][axis] for wid in roots)
            end = max(boxes[wid][axis] + boxes[wid][size] for wid in roots)
            positions = {wid: round(start + fraction * (end - start - boxes[wid][size])) for wid in roots}
        ops = []
        affected_ids = []
        affected_indices = []
        for wid, position in positions.items():
            if position != boxes[wid][axis]:
                widget = by_id[wid]
                offset = widget.get(axis, 0)
                if isinstance(offset, str) and offset.endswith("%"):
                    parent = boxes.get(widget_parent_id(widget))
                    extent = parent[size] if parent else scene["screen"]["width" if axis == "x" else "height"]
                    offset = round(extent * float(offset[:-1]) / 100)
                new_val = int(offset) + position - boxes[wid][axis]
                candidate = {**widget, axis: new_val}
                validate_editable_widget_values(candidate, design_tokens=design_tokens)
                idx = index_by_id[wid]
                prefix = "/" + "/".join(str(part) for part in [*collection_path, idx])
                ops.append({"op": "replace" if axis in widget else "add", "path": f"{prefix}/{axis}", "value": new_val})
                affected_ids.append(wid)
                affected_indices.append(idx)
        if ops:
            self._commit_widget_cow_ops(
                ops, affected_ids=affected_ids, affected_indices=affected_indices, record_history=True
            )

    def align_widgets(self, mode: str | None = None) -> None:
        if self.run_mode:
            return
        spec = self.read_spec()
        widgets = self._selected_widgets(spec)
        if not widgets:
            raise ValueError("请先在控件列表中选择一个或多个控件")
        mode = mode or self._align_mode_key(str(self.align_mode_var.get()))
        ox = self._align_offset(self.align_offset_x)
        oy = self._align_offset(self.align_offset_y)
        self._push_history()
        movers, reference = self._align_movers_and_reference(spec, widgets)
        horizontal = mode in {"left", "hcenter", "right", "outside_left", "outside_right"}
        vertical = mode in {"top", "vcenter", "bottom", "outside_top", "outside_bottom"}
        all_widgets = self._active_widgets(spec)
        for widget in movers:
            ax, ay = widget_abs_xy(widget, all_widgets)
            abs_widget = dict(widget)
            abs_widget["x"], abs_widget["y"] = ax, ay
            abs_ref = dict(reference)
            if reference.get("id"):
                rx, ry = widget_abs_xy(reference, all_widgets)
                abs_ref["x"], abs_ref["y"] = rx, ry
            nx, ny = aligned_widget_xy(abs_widget, abs_ref, mode, ox, oy)
            if not (horizontal or ox):
                nx = ax
            if not (vertical or oy):
                ny = ay
            self._set_abs_xy(widget, all_widgets, nx, ny)
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

    def _align_movers_and_reference(self, spec: dict, widgets: list[dict]) -> tuple[list[dict], dict]:
        screen = spec["screen"]
        screen_box = {"x": 0, "y": 0, "width": int(screen["width"]), "height": int(screen["height"])}
        target = str(self.align_target_var.get())
        if target in {"屏幕", "Screen", localized_text("屏幕", str(self.language_var.get()))}:
            return widgets, screen_box
        reference = next((item for item in self._active_widgets(spec) if str(item.get("id")) == target), None)
        if reference is None:
            raise ValueError("请选择对齐参照控件")
        movers = [item for item in widgets if item.get("id") != reference.get("id")]
        if not movers:
            raise ValueError("请另选一个控件作为要对齐的对象；参照物本身不会移动")
        return movers, reference

    def nudge(self, keysym: str, state: int = 0) -> str | None:
        event = type("Event", (), {"keysym": keysym, "state": state, "widget": self.canvas})()
        return self._nudge_selected(event)

    def _nudge_selected(self, event: Any | None = None) -> str | None:
        if self.run_mode or event is None or not (self.selected_ids or self.selected_widget):
            return "break" if self.run_mode else None
        if getattr(event.widget, "winfo_class", lambda: "")() in {"Text", "Entry", "TEntry", "TCombobox", "Combobox"}:
            return None
        delta = {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}.get(event.keysym)
        if delta is None:
            return None
        # 方向键 1px；Shift×10；启用网格时按网格步长。
        step = self._grid_size() if self.grid_enabled.get() else 1
        if int(getattr(event, "state", 0)) & 0x0001:
            step *= 10
        dx, dy = delta[0] * step, delta[1] * step
        spec = self._document.spec
        self._active_widgets(spec)
        collection_path = self._active_collection_path(spec)
        if collection_path is None:
            return None
        movers = self._selected_widgets(spec)
        if not movers:
            return None
        index_by_id = self._active_widget_indices
        by_id = self._active_widget_by_id
        selection = tuple(str(widget["id"]) for widget in movers)
        roots, skipped = absolute_move_targets(selection, by_id)
        if skipped:
            self._set_status("未移动已锁定或由 Flex/Grid 排列的控件：" + "、".join(skipped))
        if not roots:
            return "break"
        ops: list[dict[str, Any]] = []
        affected_ids: list[str] = []
        affected_indices: list[int] = []
        for wid in roots:
            widget = by_id[wid]
            idx = index_by_id[wid]
            prefix = "/" + "/".join(str(part) for part in [*collection_path, idx])
            # Relative translation does not require re-resolving the entire tree.
            axis, amount = ("x", dx) if dx else ("y", dy)
            ops.append({"op": "replace" if axis in widget else "add", "path": f"{prefix}/{axis}",
                        "value": int(widget.get(axis, 0)) + amount})
            affected_ids.append(wid)
            affected_indices.append(idx)
        now = time.monotonic()
        context = (self._resources.token, self.current_page, (self._edit_scope or {}).get("name"), selection, self._run_epoch)
        group = self._nudge_group
        record_history = (group is None or group[0] != context or group[1] != self._document.revision
                          or now > group[2] + 0.4)
        self._commit_widget_cow_ops(
            ops,
            affected_ids=affected_ids,
            affected_indices=affected_indices,
            record_history=record_history,
        )
        self._nudge_group = (context, self._document.revision, now)
        return "break"

    def _apply_canvas_geometry_intent(self, intent: dict) -> None:
        widget_id = str(intent.get("id") or "")
        if self.run_mode or not widget_id:
            return
        spec = self._document.spec
        widgets = self._active_widgets(spec)
        collection_path = self._active_collection_path(spec)
        by_id = self._active_widget_by_id
        widget = by_id.get(widget_id)
        if widget is None or collection_path is None:
            return
        kind = str(intent.get("type"))
        # The canvas filters locked widgets too, but the kernel is the authority:
        # any other client (automation, a stale page) must not move them either.
        holder = locked_widget_holder(widget_id, by_id)
        if holder is not None:
            self._set_status(f"{widget_id} 已锁定，请先解锁再移动或调整尺寸" if holder == widget_id
                             else f"{widget_id} 位于已锁定的 {holder} 中，请先解锁")
            return
        parent = by_id.get(str(widget_parent_id(widget) or ""))
        parent_layout = parent.get("layout") if isinstance(parent, dict) and isinstance(parent.get("layout"), dict) else {}
        layout_managed = str(parent_layout.get("type") or "absolute") in {"flex", "grid"}
        if kind == "resize":
            if layout_managed:
                self._set_status("Flex/Grid 子控件尺寸由布局管理")
                return
            candidate = dict(widget)
            self._set_resize_geometry(candidate, widgets, intent)
            patch = {key: candidate[key] for key in ("x", "y", "width", "height") if key in candidate}
            if self._apply_hot_widget_patch_cow(patch, [widget_id], record_history=True) is not None:
                return
        if kind == "move":
            if layout_managed:
                self._set_status("Flex/Grid 子控件请用拖动重排，不能写绝对坐标")
                return
            old_x, old_y = (widget_abs_xy(widget, widgets) if parent else
                            (int(widget.get("x", 0)), int(widget.get("y", 0))))
            abs_x = int(intent.get("x", old_x))
            abs_y = int(intent.get("y", old_y))
            if (abs_x, abs_y) == (old_x, old_y):
                return
            # Sizes may be "50%" or "content"; only those need the page layout.
            raw_w, raw_h = widget.get("width"), widget.get("height")
            if isinstance(raw_w, int) and isinstance(raw_h, int):
                width_px, height_px = float(raw_w), float(raw_h)
            else:
                width_px, height_px = self._layout_widget_size(widget, widgets)
            cx = abs_x + max(1.0, width_px) / 2
            cy = abs_y + max(1.0, height_px) / 2
            host = None
            if self._active_container_ids:
                exclude = descendant_ids(widget_id, widgets) if widget_id in self._active_parent_ids else {widget_id}
                host = self._deepest_container_at(widgets, cx, cy, exclude=exclude)
            new_parent = str(host.get("id")) if host else None
            old_parent = widget.get("parent") or None
            candidate = dict(widget)
            if new_parent:
                candidate["parent"] = new_parent
            else:
                candidate.pop("parent", None)
            if self.grid_enabled.get():
                abs_x = self._snap(abs_x)
                abs_y = self._snap(abs_y)
            self._set_abs_xy(candidate, widgets, abs_x, abs_y)
            changes = diff_docs(widget, candidate)
            if not changes:
                return
            idx = self._active_widget_indices.get(widget_id)
            if idx is not None:
                prefix = "/" + "/".join(str(part) for part in [*collection_path, idx])
                for ch in changes:
                    ch["path"] = prefix + ch["path"]
                self._commit_widget_cow_ops(
                    changes,
                    affected_ids=[widget_id],
                    affected_indices=[idx],
                    record_history=True,
                    structural=(new_parent != old_parent),
                )
                return
        self._push_history()
        full_spec = self.read_spec()
        full_widgets = self._active_widgets(full_spec)
        full_widget = widgets_by_id(full_widgets).get(widget_id)
        if full_widget is None:
            return
        self._set_resize_geometry(full_widget, full_widgets, intent)
        validate_spec(full_spec)
        self._write_project_page_widgets(full_spec, full_widgets)
        self._write_spec_to_editor(full_spec)
        self.render_preview(full_spec)

    def _set_resize_geometry(self, widget: dict, widgets: list, intent: dict) -> None:
        if "x" in intent or "y" in intent:
            self._set_abs_xy(widget, widgets, int(intent.get("x", widget.get("x", 0))),
                             int(intent.get("y", widget.get("y", 0))))
        # Only sizes the gesture supplies are rewritten; "50%" or "content" stay as they are.
        if "width" in intent:
            widget["width"] = max(1, int(intent["width"]))
        if "height" in intent:
            widget["height"] = max(1, int(intent["height"]))

    def _apply_canvas_move_many(self, intent: dict[str, Any]) -> None:
        """一次手势提交多控件移动，只生成一个 revision 和一个撤销记录。"""
        items = [item for item in (intent.get("items") or []) if isinstance(item, dict) and item.get("id")]
        if not items or self.run_mode:
            return
        spec = self._document.spec
        self._active_widgets(spec)
        collection_path = self._active_collection_path(spec)
        if collection_path is None:
            return
        index_by_id = self._active_widget_indices
        by_id = self._active_widget_by_id
        ops: list[dict[str, Any]] = []
        affected_ids: list[str] = []
        affected_indices: list[int] = []
        moves = {str(item["id"]): item for item in items}
        roots, skipped = absolute_move_targets(moves, by_id)
        for wid in roots:
            widget, item, idx = by_id[wid], moves[wid], index_by_id[wid]
            old_x, old_y = int(widget.get("x", 0)), int(widget.get("y", 0))
            parent = by_id.get(widget_parent_id(widget))
            while parent:
                old_x += int(parent.get("x", 0))
                old_y += int(parent.get("y", 0))
                parent = by_id.get(widget_parent_id(parent))
            abs_x = int(item.get("x", old_x))
            abs_y = int(item.get("y", old_y))
            if (abs_x, abs_y) == (old_x, old_y):
                continue
            if self.grid_enabled.get():
                abs_x = self._snap(abs_x)
                abs_y = self._snap(abs_y)
            prefix = "/" + "/".join(str(part) for part in [*collection_path, idx])
            changed_any = False
            for axis, delta in (("x", abs_x - old_x), ("y", abs_y - old_y)):
                if delta:
                    ops.append({"op": "replace" if axis in widget else "add", "path": f"{prefix}/{axis}",
                                "value": int(widget.get(axis, 0)) + delta})
                    changed_any = True
            if changed_any:
                affected_ids.append(wid)
                affected_indices.append(idx)
        if ops:
            self._commit_widget_cow_ops(
                ops,
                affected_ids=affected_ids,
                affected_indices=affected_indices,
                record_history=True,
            )
        if skipped:
            self._set_status("未移动已锁定或由 Flex/Grid 排列的控件：" + "、".join(skipped))

    def _apply_canvas_layout_move(self, intent: dict[str, Any]) -> None:
        """Flex 通过顺序移动，Grid 通过交换 cell；不写入伪造的绝对坐标。"""
        widget_id = str(intent.get("id") or "")
        target_id = str(intent.get("target_id") or "")
        if self.run_mode or not widget_id or not target_id or widget_id == target_id:
            return
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        by_id = widgets_by_id(widgets)
        widget = by_id.get(widget_id)
        target = by_id.get(target_id)
        if widget is None or target is None or widget_parent_id(widget) != widget_parent_id(target):
            return
        parent = by_id.get(widget_parent_id(widget)) or {}
        layout = (parent.get("layout") or {}).get("type")
        if layout not in {"flex", "grid"} or intent.get("layout", layout) != layout:
            self._set_status("布局已改变，请重新拖动")
            return
        if locked_widget_holder(widget_id, by_id) or locked_widget_holder(target_id, by_id):
            self._set_status("已锁定的控件不能重排，请先解锁")
            return
        if layout == "grid":
            old_cell = copy.deepcopy(widget.get("grid"))
            target_cell = copy.deepcopy(target.get("grid"))
            if target_cell is not None:
                widget["grid"] = target_cell
            else:
                widget.pop("grid", None)
            if old_cell is not None:
                target["grid"] = old_cell
            else:
                target.pop("grid", None)
        else:
            moving_index = widgets.index(widget)
            target_index = widgets.index(target)
            widgets.pop(moving_index)
            if moving_index < target_index:
                target_index -= 1
            widgets.insert(target_index, widget)
        self._write_project_page_widgets(spec, widgets)
        if spec == self._document.spec:
            return
        validate_spec(spec)
        self._push_history()
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

    def _canvas_double_click(self, _event: Any) -> str:
        if self.run_mode:
            return "break"
        return "break"

    def _canvas_press(self, event: Any) -> None:
        if self.run_mode:
            return
        additive = bool(int(getattr(event, "state", 0)) & 1)
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        hit = None
        for widget in reversed(list(ordered_widgets(widgets))):
            ax, ay = widget_abs_xy(widget, widgets)
            w, h = self._layout_widget_size(widget, widgets)
            if ax <= event.x <= ax + w and ay <= event.y <= ay + h:
                hit = str(widget.get("id"))
                break
        if hit:
            if additive and hit not in self.selected_ids:
                self.selected_ids.append(hit)
            else:
                self.selected_ids = [hit]
            self.selected_widget = hit

    def _canvas_widget_at_pointer(self, event: Any) -> str | None:
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        scale, ox, oy = self._canvas_transform
        x = (event.x - ox) / max(scale, 0.001)
        y = (event.y - oy) / max(scale, 0.001)
        for widget in reversed(list(ordered_widgets(widgets))):
            ax, ay = widget_abs_xy(widget, widgets)
            w, h = float(widget.get("width") or 0), float(widget.get("height") or 0)
            if ax <= x <= ax + w and ay <= y <= ay + h:
                return str(widget.get("id"))
        return None

    def _begin_inline_text_edit(self, widget: dict) -> None:
        self._inline_edit = {"id": widget.get("id"), "entry": DummyEntry(str(widget.get("text") or ""))}

    def _close_inline_text_edit(self, commit: bool = True) -> None:
        if not self._inline_edit:
            return
        if commit:
            spec = self.read_spec()
            widget = next(item for item in self._active_widgets(spec) if item.get("id") == self._inline_edit["id"])
            widget["text"] = self._inline_edit["entry"].get()
            self._write_spec_to_editor(spec)
            self.render_preview(spec)
        self._inline_edit = None

    def _layout_alignment_report(self, actual: Any, spec: dict) -> tuple[list[dict], dict]:
        if Image is None:
            return [], {"matched": 0}
        image = actual.convert("RGB")
        width, height = image.size
        pixels = image.load()
        widgets = self._active_widgets(spec)

        def box_of(widget: dict):
            clip = self._widget_clip_rect(widget, widgets)
            if clip is None:
                return None
            return (max(0, int(clip[0])), max(0, int(clip[1])), min(width, int(clip[2])), min(height, int(clip[3])))

        boxes = {str(item.get("id", "")): box_of(item) for item in widgets}
        samples = []
        step = max(1, min(width, height) // 20)
        for y in range(0, height, step):
            for x in range(0, width, step):
                if not any(box and box[0] <= x < box[2] and box[1] <= y < box[3] for box in boxes.values()):
                    samples.append(pixels[x, y])
        if not samples:
            samples = [pixels[0, 0]]
        background = tuple(sum(sample[channel] for sample in samples) // len(samples) for channel in range(3))

        def is_content(pixel: tuple) -> bool:
            return max(abs(pixel[channel] - background[channel]) for channel in range(3)) > 28

        findings = []
        matched = 0
        for wid, box in boxes.items():
            if not box:
                continue
            left, top, right, bottom = box
            content_rows = [y for y in range(top, bottom) if any(is_content(pixels[x, y]) for x in range(left, right, max(1, (right - left) // 8)))]
            if not content_rows:
                findings.append({"id": wid, "type": "布局偏移"})
                continue
            expected_mid = (top + bottom) / 2
            actual_mid = (content_rows[0] + content_rows[-1]) / 2
            if abs(actual_mid - expected_mid) > 8:
                findings.append({"id": wid, "type": "布局偏移"})
            else:
                matched += 1
        return findings, {"matched": matched}

    @staticmethod
    def _image_has_visible_pixels(image: object) -> bool:
        return image_has_visible_pixels(image)

    def _canvas_drag(self, _event: Any) -> None:
        return None
