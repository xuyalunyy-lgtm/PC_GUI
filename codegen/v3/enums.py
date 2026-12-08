#!/usr/bin/env python3
"""Strong enums for Generator API v3 (shared by C + PreviewProgram)."""
from __future__ import annotations

from enum import Enum, auto


class WidgetKind(Enum):
    LABEL = "label"
    BUTTON = "button"
    SLIDER = "slider"
    IMAGE = "image"
    CONTAINER = "container"
    CUSTOM_CONTAINER = "custom_container"
    COMPONENT = "component"
    SWITCH = "switch"
    CHECKBOX = "checkbox"
    BAR = "bar"
    ARC = "arc"
    DROPDOWN = "dropdown"
    ROLLER = "roller"
    TEXTAREA = "textarea"
    KEYBOARD = "keyboard"
    LIST = "list"
    TABLE = "table"
    TABVIEW = "tabview"
    TILEVIEW = "tileview"
    CHART = "chart"
    SCALE = "scale"
    METER = "meter"
    SPINNER = "spinner"
    LED = "led"
    SPINBOX = "spinbox"
    LINE = "line"
    SPANGROUP = "spangroup"


class BindingKind(Enum):
    TEXT = "text"
    VALUE = "value"
    CHECKED = "checked"
    VISIBLE = "visible"
    OPTIONS = "options"
    ENABLED = "enabled"
    ASSET = "asset"
    BG_COLOR = "bg_color"
    TEXT_COLOR = "text_color"


class StylePart(Enum):
    MAIN = "main"
    INDICATOR = "indicator"
    KNOB = "knob"
    ITEMS = "items"
    SELECTED = "selected"
    CURSOR = "cursor"
    SCROLLBAR = "scrollbar"


class StyleState(Enum):
    DEFAULT = "default"
    PRESSED = "pressed"
    FOCUSED = "focused"
    CHECKED = "checked"
    DISABLED = "disabled"
    EDITED = "edited"


class EventKind(Enum):
    CLICKED = "clicked"
    PRESSED = "pressed"
    RELEASED = "released"
    VALUE_CHANGED = "value_changed"
    READY = "ready"
    CANCEL = "cancel"
    FOCUSED = "focused"
    DEFOCUSED = "defocused"
    SCROLL = "scroll"
    GESTURE = "gesture"


class EventAction(Enum):
    NAVIGATE = "navigate"
    BACK = "back"
    SET = "set"
    TOGGLE = "toggle"
    SHOW = "show"
    HIDE = "hide"
    CALLBACK = "callback"
    COMMAND = "command"


class LayoutKind(Enum):
    ABSOLUTE = "absolute"
    FLEX = "flex"
    GRID = "grid"


class FlexFlow(Enum):
    ROW = "row"
    ROW_WRAP = "row_wrap"
    ROW_REVERSE = "row_reverse"
    ROW_WRAP_REVERSE = "row_wrap_reverse"
    COLUMN = "column"
    COLUMN_WRAP = "column_wrap"
    COLUMN_REVERSE = "column_reverse"
    COLUMN_WRAP_REVERSE = "column_wrap_reverse"


class FlexAlign(Enum):
    START = "start"
    END = "end"
    CENTER = "center"
    SPACE_EVENLY = "space_evenly"
    SPACE_AROUND = "space_around"
    SPACE_BETWEEN = "space_between"


class GridAlign(Enum):
    START = "start"
    END = "end"
    CENTER = "center"
    STRETCH = "stretch"
    SPACE_EVENLY = "space_evenly"
    SPACE_AROUND = "space_around"
    SPACE_BETWEEN = "space_between"


class ValueSource(Enum):
    DEFAULT = auto()
    THEME = auto()
    COMPONENT = auto()
    STYLE = auto()
    STYLES_RULE = auto()
    DSL = auto()
    EDITOR_ONLY = auto()


class PreviewOpcode(Enum):
    """PreviewProgram opcodes declared alongside C emitters."""
    RESET = "reset"
    CREATE = "create"
    ATTACH = "attach"
    SET_GEOMETRY = "set_geometry"
    SET_TEXT = "set_text"
    SET_VALUE = "set_value"
    SET_OPTIONS = "set_options"
    SET_CHART_SERIES = "set_chart_series"
    SET_TABS = "set_tabs"
    SET_TABLE = "set_table"
    SET_STATE = "set_state"
    APPLY_STYLE = "apply_style"
    CONFIGURE_FLEX = "configure_flex"
    CONFIGURE_GRID = "configure_grid"
    REGISTER_EVENT = "register_event"
    LOAD_IMAGE = "load_image"
    LOAD_FONT = "load_font"
    SHOW = "show"
    HIDE = "hide"
    DELETE = "delete"
    COMMIT = "commit"
