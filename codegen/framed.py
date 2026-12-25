"""Framed containers: shared rules for Generator API v2 and v3/v4.

A container that holds children and draws a border or padding is two sibling
LVGL objects (``domain.widget_schema.container_needs_visual_frame``): a themed
frame that draws the card, and a style-less content object, the widget's public
handle, that holds the children at the container's outer origin.  Both
emitters split styles and route runtime changes with the helpers below so the
two generators cannot drift apart again.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from codegen.cwriter import CWriter

# Main-part properties that belong to the content object: LVGL passes the text
# ones on to the children, and per-side padding insets the children exactly as
# it does on an unframed container.  Everything else (background, border,
# radius, opacity, shadow, outline, transform, gradient, pad_all) draws the frame.
FRAME_TEXT_PROPS = frozenset({
    "font_size", "font_id", "font_symbol", "text_color", "text_align", "text_letter_space", "text_line_space",
})
FRAME_SIDE_PADDING = frozenset({"pad_top", "pad_bottom", "pad_left", "pad_right"})
FRAME_CONTENT_PROPS = FRAME_TEXT_PROPS | FRAME_SIDE_PADDING
# Opacity and transforms act on an object together with its children, so both
# objects take them; with the same coordinates and pivot the card and its
# children fade and turn as one unframed container would.
FRAME_SHARED_PROPS = frozenset({"opa", "transform_rotation", "transform_scale", "transform_scale_x", "transform_scale_y"})


def sides_before_pad_all(names: Sequence[str]) -> frozenset[int]:
    """Positions of per-side padding in one style group that a later ``pad_all`` replaces.

    The rule ``split_frame_props`` applies to the content object; v2 (pooled
    ``pad_all``, local sides) and the preview program use it to keep DSL order.
    """
    last = max((index for index, name in enumerate(names) if name == "pad_all"), default=0)
    return frozenset(index for index, name in enumerate(names[:last]) if name in FRAME_SIDE_PADDING)


def split_frame_props(props: Iterable[tuple[str, Any]] | Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Split one main-part style group of a framed container into ``(frame, content)``.

    ``props`` is in DSL order.  A later ``pad_all`` overrides earlier per-side
    padding on a single object, so it also removes that padding from the content.
    """
    items = props.items() if isinstance(props, Mapping) else props
    frame: dict[str, Any] = {}
    content: dict[str, Any] = {}
    for name, value in items:
        if name in FRAME_CONTENT_PROPS or name in FRAME_SHARED_PROPS:
            content[name] = value
            if name in FRAME_CONTENT_PROPS:
                continue
        if name == "pad_all":
            for side in FRAME_SIDE_PADDING:
                content.pop(side, None)
        frame[name] = value
    return frame, content


FOLLOW_STATE_CALLBACK = "ui_frame_follow_state"


def emit_follow_state_callback(source: CWriter, lvgl_version: str) -> None:
    """Static callback that copies the content object's interaction state to its frame.

    The content object receives input and state changes; the frame draws the
    container's pressed/checked/focused/disabled looks.  LVGL 9 reports every
    state change; LVGL 8 only the input events, so v2 also sets the frame's
    checked/disabled state where it changes the content's.
    """
    source.comment("A framed container's content object takes input; its frame draws the state styles.")
    source.begin_block(f"static void {FOLLOW_STATE_CALLBACK}(lv_event_t *e)")
    if str(lvgl_version) == "8":
        source.line("lv_event_code_t code = lv_event_get_code(e);")
        source.line("if (code != LV_EVENT_PRESSED && code != LV_EVENT_RELEASED && code != LV_EVENT_PRESS_LOST")
        source.line("    && code != LV_EVENT_FOCUSED && code != LV_EVENT_DEFOCUSED) return;")
    source.line("lv_obj_t *content = (lv_obj_t *)lv_event_get_current_target(e);")
    source.line("lv_obj_t *frame = (lv_obj_t *)lv_event_get_user_data(e);")
    source.line("const lv_state_t mask = LV_STATE_CHECKED | LV_STATE_FOCUSED | LV_STATE_FOCUS_KEY | LV_STATE_EDITED"
                " | LV_STATE_PRESSED | LV_STATE_DISABLED;")
    source.line("lv_state_t state = lv_obj_get_state(content) & mask;")
    source.line("lv_obj_add_state(frame, state);")
    source.line("lv_obj_remove_state(frame, (lv_state_t)(mask & ~state));")
    source.end_block()
    source.blank()


def follow_state_registration(content: str, frame: str, lvgl_version: str) -> str:
    code = "LV_EVENT_ALL" if str(lvgl_version) == "8" else "LV_EVENT_STATE_CHANGED"
    return f"lv_obj_add_event_cb({content}, {FOLLOW_STATE_CALLBACK}, {code}, {frame});"


def frame_objects(obj: str, frame: str | None) -> tuple[str, ...]:
    """Objects a visibility or opacity change must reach: the content object and its frame."""
    return (obj, frame) if frame else (obj,)
