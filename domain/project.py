"""Framework-neutral project DSL rules shared by editor, diagnostics and generators."""
from __future__ import annotations

import copy
from functools import lru_cache
import marshal
import math
import re
from typing import Any, Iterator

from domain.identifiers import c_ident, image_symbol, reserved_name_problem
from domain.generator_versions import parse_api_version
from domain.lvgl_targets import project_target
from domain.presentation import GRADIENTS, SNAP, SCROLLBARS, color_ref, validate_presentation
from domain.widget_schema import ALL_WIDGET_TYPES, WIDGET_SCHEMAS


WIDGET_TYPES = ALL_WIDGET_TYPES


EVENT_CODES = {
    "clicked": "LV_EVENT_CLICKED", "pressed": "LV_EVENT_PRESSED", "released": "LV_EVENT_RELEASED",
    "value_changed": "LV_EVENT_VALUE_CHANGED", "ready": "LV_EVENT_READY", "cancel": "LV_EVENT_CANCEL",
    "focused": "LV_EVENT_FOCUSED", "defocused": "LV_EVENT_DEFOCUSED", "scroll": "LV_EVENT_SCROLL",
    "gesture": "LV_EVENT_GESTURE",
}


STYLE_PARTS = {"main", "indicator", "knob", "items", "selected", "cursor", "scrollbar"}


STYLE_STATES = {"default", "pressed", "focused", "checked", "disabled", "edited"}


FLEX_FLOWS = {"row", "row_wrap", "row_reverse", "row_wrap_reverse", "column", "column_wrap", "column_reverse", "column_wrap_reverse"}


FLEX_ALIGNS = {"start", "end", "center", "space_evenly", "space_around", "space_between"}


GRID_ALIGNS = {"start", "end", "center", "stretch", "space_evenly", "space_around", "space_between"}


STYLE_PROPERTIES = {
    "bg_color", "text_color", "border_color", "border_width", "radius", "opa", "pad_all",
    "pad_top", "pad_bottom", "pad_left", "pad_right", "text_align", "text_letter_space",
    "text_line_space", "shadow_width", "shadow_opa", "outline_width", "outline_opa",
    "transform_rotation", "transform_scale", "transform_scale_x", "transform_scale_y", "font_size", "font_family", "font_id",
    "outline_color", "shadow_color", "bg_grad_color", "bg_grad_dir", "line_color", "line_width",
}


DEFAULT_FONT_SIZE = 14


MIN_FONT_SIZE = 8


MAX_FONT_SIZE = 128


def external_control_properties(widget_type: str) -> tuple[str, ...]:
    """Return the explicit, stable UI properties that can have generated APIs."""
    schema = WIDGET_SCHEMAS.get(widget_type)
    extra = schema.external_control_extra if schema else ()
    return ("visible", "enabled", "bg_color", "text_color", *extra)


def selected_external_control_properties(widget: dict[str, Any]) -> tuple[str, ...]:
    """Resolve the single supported explicit external-control selection."""
    config = widget.get("external_control")
    supported = external_control_properties(str(widget.get("type") or ""))
    if isinstance(config, dict) and isinstance(config.get("properties"), list):
        selected = set(config["properties"])
        return tuple(prop for prop in supported if prop in selected)
    return ()


def _normalize_font_size(value: Any, label: str = "font_size") -> int:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be an integer from {MIN_FONT_SIZE} to {MAX_FONT_SIZE}")
    try:
        numeric = float(value)
        size = int(numeric)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be an integer from {MIN_FONT_SIZE} to {MAX_FONT_SIZE}")
    if numeric != size or not MIN_FONT_SIZE <= size <= MAX_FONT_SIZE:
        raise ValueError(f"{label} must be an integer from {MIN_FONT_SIZE} to {MAX_FONT_SIZE}")
    return size


def project_font_symbol(size: int) -> str:
    return f"ui_project_font_{int(size)}"


def project_default_font_size(spec: dict[str, Any]) -> int:
    screen = spec.get("screen", {}) if isinstance(spec.get("screen", {}), dict) else {}
    if "font_size" in screen:
        return _normalize_font_size(screen["font_size"], "screen.font_size")
    return DEFAULT_FONT_SIZE


def widget_style_groups(widget: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    """A widget's style declarations merged into one group per ``(part, state)``.

    The v2, v3 and v4 emitters resolve fonts per merged group (see
    codegen/v3/lower.py ``_style_props``): ``style`` is the main/default group,
    apart from the legacy indicator/knob colours, and each ``styles`` entry adds
    its props to its selector's group, a later declaration replacing an earlier
    one.  A ``font_id`` in ``style`` and a ``font_size`` in a main/default rule
    therefore make one symbol.  Only the validated list form of ``styles``
    reaches the emitters, so other shapes add nothing.
    """
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    style = widget.get("style")
    if isinstance(style, dict):
        for name, value in style.items():
            if name in ("indicator_color", "knob_color"):
                groups.setdefault((name.split("_")[0], "default"), {})["bg_color"] = value
            else:
                groups.setdefault(("main", "default"), {})[name] = value
    styles = widget.get("styles")
    for entry in styles if isinstance(styles, list) else ():
        if isinstance(entry, dict) and isinstance(entry.get("props"), dict):
            selector = (str(entry.get("part") or "main"), str(entry.get("state") or "default"))
            groups.setdefault(selector, {}).update(entry["props"])
    return groups


def _collect_widget_font_sizes(widget: dict[str, Any], sizes: set[int]) -> None:
    if widget.get("type") == "spangroup":
        for span in widget.get("spans", ()):
            if "font_size" in span:
                sizes.add(_normalize_font_size(span["font_size"]))
    # A size a later declaration of the same selector replaces is never referenced.
    # A size that goes with a font_id still counts: the WASM preview draws that
    # group with the project font at this size when it cannot show the named
    # font (state rules, a missing font file).
    for props in widget_style_groups(widget).values():
        if "font_size" in props:
            sizes.add(_normalize_font_size(props["font_size"]))


def named_font_symbol(font_id: str, size: int) -> str:
    return f"ui_font_{font_id}_{int(size)}"


def project_named_fonts(spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return mapping of registered named project fonts by id."""
    result: dict[str, dict[str, Any]] = {}
    for entry in spec.get("project_fonts") or []:
        if isinstance(entry, dict) and entry.get("id") and entry.get("source"):
            result[str(entry["id"])] = dict(entry)
    return result


def resolve_named_font(props: dict[str, Any], *, default_size: int, registered: Any = None) -> tuple[str, int] | None:
    """Return ``(font_id, size)`` for one style group, or None when it names no usable font.

    Font conversion, the generated header and every emitter share this rule, so
    a widget only ever references a symbol that was generated: a group without
    its own ``font_size`` uses the project default size. ``registered`` limits
    the result to known ids; None accepts any id.
    """
    fid = str(props.get("font_id") or "").strip()
    if not fid or (registered is not None and fid not in registered):
        return None
    raw_size = props.get("font_size")
    return fid, (_normalize_font_size(raw_size) if raw_size is not None else default_size)


def project_named_font_pairs(spec: dict[str, Any]) -> dict[str, list[int]]:
    """Return ``{font_id: sorted_sizes}`` actually referenced by widgets/components.

    Resolved per merged style group, like the emitters, so every symbol the
    generated code names is converted and declared, and no other.
    """
    registered = project_named_fonts(spec)
    if not registered:
        return {}
    default_size = project_default_font_size(spec)
    used: dict[str, set[int]] = {}
    project = normalize_project(spec, copy_data=False)
    for scope_key in ("pages", "components"):
        for scope in project.get(scope_key) or []:
            if not isinstance(scope, dict):
                continue
            for widget in scope.get("widgets") or []:
                if not isinstance(widget, dict):
                    continue
                for props in widget_style_groups(widget).values():
                    resolved = resolve_named_font(props, default_size=default_size, registered=registered)
                    if resolved is not None:
                        used.setdefault(resolved[0], set()).add(resolved[1])
    return {fid: sorted(sizes) for fid, sizes in sorted(used.items())}


def project_font_sizes(spec: dict[str, Any]) -> list[int]:
    """Return every bitmap size the generator must emit, always including 14px."""
    sizes = {DEFAULT_FONT_SIZE, project_default_font_size(spec)}
    project = normalize_project(spec, copy_data=False)
    for page in project.get("pages") or []:
        for widget in page.get("widgets") or []:
            if isinstance(widget, dict):
                _collect_widget_font_sizes(widget, sizes)
    for component in project.get("components") or []:
        for widget in (component.get("widgets") or []) if isinstance(component, dict) else []:
            if isinstance(widget, dict):
                _collect_widget_font_sizes(widget, sizes)
    return sorted(sizes)


def is_project_spec(data: dict[str, Any]) -> bool:
    return isinstance(data, dict) and isinstance(data.get("pages"), list)


def requires_data_port(project: dict[str, Any]) -> bool:
    """Whether a project needs the v3 portable device-data runtime.

    Legacy string model bindings retain the established v2 output unless the
    author opts into a declared contract.  Object bindings and declared points
    are intentional device integration work, so generation must never silently
    fall back to a backend that cannot emit ``ui_data_port_t``.
    """
    contract = project.get("data_contract")
    if isinstance(contract, dict) and bool(contract.get("points")):
        return True
    if isinstance(contract, dict) and bool(contract.get("commands")):
        return True
    for collection_name in ("pages", "components"):
        for scope in project.get(collection_name) or []:
            if not isinstance(scope, dict):
                continue
            for widget in scope.get("widgets") or []:
                binding = widget.get("binding") if isinstance(widget, dict) else None
                if isinstance(binding, dict) and any(isinstance(value, dict) for value in binding.values()):
                    return True
    if any(isinstance(component, dict) and component.get("data_ports") for component in project.get("components") or []):
        return True
    return False


def requires_data_port_v4(project: dict[str, Any]) -> bool:
    """Whether data-contract v2 semantics require stable UI endpoint APIs."""
    contract = project.get("data_contract")
    if isinstance(contract, dict) and int(contract.get("version", 1) or 1) >= 2:
        return True
    # Public component ports are a v2 contract feature.  A legacy project
    # that happens to carry a similarly named extension must keep the v3
    # generator/output until its data contract is explicitly migrated; this
    # preserves the promised no-diff behaviour for untouched v1 projects.
    return False


def normalize_project(data: dict[str, Any], *, copy_data: bool = True) -> dict[str, Any]:
    """Return the project form while keeping legacy page specs readable.

    Published editor revisions are immutable.  Scene/layout readers may opt
    into a shallow project view with ``copy_data=False`` to avoid cloning all
    pages before every canvas delta; mutation-capable callers retain the safe
    deep-copy default.
    """
    if "lvgl_release" in data and "lvgl_version" not in data:
        data = {**data, "lvgl_version": project_target(data).major}
    if is_project_spec(data):
        project = copy.deepcopy(data) if copy_data else dict(data)
        project.setdefault("schema_version", 2)
        project.setdefault("model", {})
        return project
    return {
        "schema_version": 2,
        "project": str(data.get("page", "project")),
        "framework": data.get("framework"),
        "qt_version": str(data.get("qt_version", "6")),
        "lvgl_version": str(data.get("lvgl_version", "8")),
        "screen": copy.deepcopy(data.get("screen", {"width": 320, "height": 240})),
        "initial_page": str(data.get("page", "main")),
        "components": copy.deepcopy(data.get("components", [])),
        "model": copy.deepcopy(data.get("model", {})),
        **({"data_contract": copy.deepcopy(data["data_contract"])} if "data_contract" in data else {}),
        **({"generator_api_version": data["generator_api_version"]} if "generator_api_version" in data else {}),
        **{key: copy.deepcopy(data[key]) for key in ("display_target", "image_variants", "lvgl_release", "lvgl8_gif_mode", "translations", "resource_budget", "image_format", "image_formats", "project_font", "data_presets", "board_target", "design_tokens", "themes", "default_theme", "overlays") if key in data},
        "pages": [{"name": data.get("page", "main"), "widgets": copy.deepcopy(data.get("widgets", [])),
                   **({"timelines": copy.deepcopy(data["timelines"])} if "timelines" in data else {})}],
        "_legacy": True,
    }


def _validate_event(widget: dict[str, Any], event_name: str, event: Any, page_names: set[str], targets: dict[str, dict[str, Any]]) -> None:
    if event_name not in EVENT_CODES:
        raise ValueError(f"{widget.get('id')}.events has unsupported event: {event_name}")
    if not isinstance(event, dict) or event.get("action") not in {"navigate", "back", "set", "toggle", "show", "hide", "callback", "command"}:
        raise ValueError(f"{widget.get('id')}.events.{event_name} has an unsupported action")
    if event.get("action") == "command":
        command = event.get("command")
        if not isinstance(command, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.:/-]*", command):
            raise ValueError(f"{widget.get('id')}.events.{event_name}.command requires a valid command ID")
        return
    if event.get("action") == "navigate":
        target = event.get("page")
        if not isinstance(target, str) or target not in page_names:
            raise ValueError(f"{widget.get('id')} navigates to unknown page: {target}")
    if "transition" in event or "duration_ms" in event:
        if event["action"] != "navigate" or event.get("transition") not in {"fade", "move_left", "move_right", "over_left", "over_right"}:
            raise ValueError("transition 需要 navigate 动作及有效转场")
        _duration(event.get("duration_ms", 250))
    if event.get("action") in {"set", "toggle", "show", "hide"}:
        target = event.get("target")
        if not isinstance(target, str) or target not in targets:
            raise ValueError(f"{widget.get('id')}.events.{event_name} references an unknown target: {target}")
    if event.get("action") == "set" and "value" not in event:
        raise ValueError(f"{widget.get('id')}.events.{event_name}.set requires a value")
    if event.get("action") == "set" and event.get("property", "opa") not in {"opa", "visible", "checked", "value", "text"}:
        raise ValueError(f"{widget.get('id')}.events.{event_name}.set has an unsupported property")
    if event.get("action") == "set":
        prop = str(event.get("property", "opa"))
        value = event.get("value")
        if prop in {"visible", "checked"} and not isinstance(value, bool):
            raise ValueError(f"{widget.get('id')}.events.{event_name}.set {prop} requires a boolean value")
        if prop in {"value", "opa"} and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise ValueError(f"{widget.get('id')}.events.{event_name}.set {prop} requires a numeric value")
        if prop == "opa" and not 0 <= int(value) <= 255:
            raise ValueError(f"{widget.get('id')}.events.{event_name}.set opa must be between 0 and 255")
        if prop == "text" and not isinstance(value, str):
            raise ValueError(f"{widget.get('id')}.events.{event_name}.set text requires a string value")
    if event.get("action") in {"set", "toggle"}:
        target_type = targets[str(event["target"])].get("type")
        prop = "checked" if event.get("action") == "toggle" else event.get("property", "opa")
        allowed = {
            "checked": {"switch", "checkbox"},
            "value": {"slider", "bar", "arc", "spinbox"},
            "text": {"label", "checkbox", "dropdown", "roller", "textarea"},
        }
        if prop in allowed and target_type not in allowed[prop]:
            raise ValueError(f"{widget.get('id')}.events.{event_name} cannot set {prop} on {target_type}")
    if event.get("action") == "callback":
        if not _IDENT_RE.fullmatch(str(event.get("name", ""))):
            raise ValueError(f"{widget.get('id')}.events.{event_name}.callback requires a valid name")
        if problem := reserved_name_problem(str(event["name"]), "callback"):
            raise ValueError(f"{widget.get('id')}.events.{event_name}: {problem}")


def _validate_project_page(page_data, page_names):
    validate_spec(page_data, _skip_events=True)
    targets = {str(widget["id"]): widget for widget in page_data["widgets"]}
    for widget in page_data["widgets"]:
        events = widget.get("events", {})
        if events:
            if not isinstance(events, dict):
                raise ValueError(f"{widget['id']}.events must be an object")
            for event_name, event in events.items():
                _validate_event(widget, str(event_name), event, page_names, targets)


@lru_cache(maxsize=32)
def _validate_page_snapshot(snapshot: bytes, page_names: frozenset[str]) -> None:
    # Only in-process bytes produced directly below. Preserve container and numeric
    # types so invalid Python callers cannot hit a successful JSON-shaped entry.
    _validate_project_page(marshal.loads(snapshot), page_names)


def _target_major(data: dict[str, Any]) -> str:
    """The LVGL major a spec generates for (see ``normalize_project``).

    A project spec without a version targets the default release; only a legacy
    page spec without ``lvgl_version`` or ``lvgl_release`` keeps LVGL 8.
    """
    if "lvgl_version" in data:
        return str(data["lvgl_version"])
    return project_target(data).major if is_project_spec(data) or "lvgl_release" in data else "8"


def validate_project(data: dict[str, Any]) -> None:
    if not isinstance(data, dict) or not is_project_spec(data):
        raise ValueError("project spec must contain a pages array")
    if data.get("generator_api_version") is not None:
        parse_api_version(data["generator_api_version"])
    from domain.asset_settings import validate_asset_settings
    validate_asset_settings(data)
    if "display_target" in data or "image_variants" in data:
        from domain.display_profile import validate_display_settings
        validate_display_settings(data)
    if data.get("framework") not in {"qt", "lvgl"}:
        raise ValueError("framework must be 'qt' or 'lvgl'")
    if str(data.get("qt_version", "6")) not in {"5", "6"}:
        raise ValueError("qt_version must be '5' or '6'")
    project_target(data)
    if "project_id" in data and (not isinstance(data["project_id"], str) or not data["project_id"].strip()):
        raise ValueError("project_id must be a non-empty string")
    if "schema_version" in data and (not isinstance(data["schema_version"], int) or data["schema_version"] < 1):
        raise ValueError("schema_version must be a positive integer")
    if "model" in data and not isinstance(data["model"], dict):
        raise ValueError("model must be an object")
    if "translations" in data:
        from domain.translations import validate_translations
        validate_translations(data["translations"])
    if "resource_budget" in data:
        budget = data["resource_budget"]
        if (not isinstance(budget, dict) or set(budget) - {"flash_kb", "ram_kb"}
                or any(type(v) is not int or v <= 0 for v in budget.values())):
            raise ValueError("resource_budget：flash_kb / ram_kb 必须是正整数（KiB）")
    for key in ("width", "height"):
        if not _finite_number(data.get("screen", {}).get(key)) or data["screen"][key] <= 0:
            raise ValueError(f"screen.{key} must be a positive number")
    screen_bg = data.get("screen", {}).get("bg_color")
    if screen_bg is not None and not color_ref(screen_bg):
        raise ValueError("screen.bg_color must be a #RRGGBB color")
    page_names = set()
    for page in data["pages"]:
        if isinstance(page, dict) and page.get("style") is not None:
            pstyle = page.get("style")
            if not isinstance(pstyle, dict):
                raise ValueError("page.style must be an object")
            pbg = pstyle.get("bg_color")
            if pbg is not None and not color_ref(pbg):
                raise ValueError("page.style.bg_color must be a #RRGGBB color")
        name = page.get("name") if isinstance(page, dict) else None
        if not isinstance(name, str) or not _IDENT_RE.fullmatch(name):
            raise ValueError("each page name must be a valid identifier")
        if problem := reserved_name_problem(name, "page name"):
            raise ValueError(problem)
        if name in page_names:
            raise ValueError(f"duplicate page name: {name}")
        page_names.add(name)
    initial = data.get("initial_page")
    if not isinstance(initial, str) or initial not in page_names:
        raise ValueError(f"initial_page must reference an existing page: {initial}")
    base = {"framework": data["framework"], "screen": data["screen"], "lvgl_version": _target_major(data),
            "components": data.get("components", [])}
    for page in data["pages"]:
        page_data = {**base, "page": page["name"], "widgets": page.get("widgets", [])}
        if isinstance(page_data["widgets"], list) and len(page_data["widgets"]) >= 32:
            _validate_page_snapshot(marshal.dumps(page_data, 2), frozenset(page_names))
        else:
            _validate_project_page(page_data, page_names)
    validate_presentation(data)
    # Imported lazily so this low-level module remains usable by the data
    # contract itself without a circular import.
    from domain.data_contract import validate_data_contract
    validate_data_contract(data)
    if "data_presets" in data:
        from domain.data_contract import validate_data_presets
        validate_data_presets(data)


def _duration(value: Any) -> None:
    if type(value) is not int or not 1 <= value <= 10000:
        raise ValueError("动效时长必须是 1–10000 毫秒的整数")


_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_HEX_COLOR_RE = re.compile(r"#[0-9A-Fa-f]{6}")
_STYLE_COLORS = frozenset({"bg_color", "text_color", "border_color", "indicator_color", "knob_color", "outline_color", "shadow_color", "bg_grad_color", "line_color"})
_STYLE_NUMBERS = {"border_width": (0, 255), "radius": (0, 32767), "opa": (0, 255),
                  "pad_all": (0, 32767), "line_width": (0, 32767), "font_size": (MIN_FONT_SIZE, MAX_FONT_SIZE),
                  "shadow_width": (0, 64), "outline_width": (0, 64), "transform_scale": (1, 4096),
                  "shadow_opa": (0, 255), "outline_opa": (0, 255)}
_ALLOWED_STYLE_KEYS = frozenset(STYLE_PROPERTIES) | frozenset({"indicator_color", "knob_color"})
_ANIM_ALLOWED_KEYS = frozenset({"entry", "duration_ms", "delay_ms", "easing", "value_ms"})
_ANIM_EASINGS = frozenset({"ease_out", "ease_in", "ease_in_out", "linear", "overshoot", "bounce"})
_ANIM_ENTRIES = frozenset({"fade", "slide_left", "slide_right"})
_RANGE_WIDGET_TYPES = frozenset({"slider", "bar", "arc"})
_IMAGE_ALIGNS = frozenset({"contain", "stretch", "cover", "center"})
_FONT_FAMILIES = frozenset({"cjk", "latin", "montserrat"})
_CONTENT_SIZE_TOKENS = frozenset({"content", "auto"})
TEXT_ALIGNS = frozenset({"auto", "left", "center", "right"})
_CHECKED_TYPES = frozenset({"switch", "checkbox", "led"})


def _style_problems(props: dict[str, Any], label: str, path: str, *, rule: bool,
                    design_tokens: dict | None, lvgl_major: str | None) -> Iterator[tuple[str, str]]:
    """One rule set for ``style`` and every ``styles[].props``: what the generators accept."""
    allowed = STYLE_PROPERTIES if rule else _ALLOWED_STYLE_KEYS
    unsupported = sorted(set(props) - allowed)
    if unsupported:
        yield path, f"{label} has unsupported properties: {', '.join(unsupported)}"
    for key, value in props.items():
        if key not in allowed:
            continue
        where, at = f"{label}.{key}", f"{path}/{key}"
        if key in _STYLE_COLORS:
            if not color_ref(value):
                yield at, f"{where} must be a #RRGGBB color"
            elif design_tokens is not None and value.startswith("$") and value[1:] not in design_tokens:
                yield at, f"{where}: unknown design token {value}"
        elif key == "text_align":
            if value not in TEXT_ALIGNS:
                yield at, f"{where} must be left, center, right, or auto"
        elif key == "bg_grad_dir":
            if value not in GRADIENTS:
                yield at, f"{where}: expected none / ver / hor"
        elif key == "font_family":
            if value not in _FONT_FAMILIES:
                yield at, f"{where} must be cjk, latin, or montserrat"
        elif key == "font_size":
            try:
                _normalize_font_size(value, where)
            except ValueError as exc:
                yield at, str(exc)
        elif key == "font_id":
            # An empty id means "no named font"; the editor stores it when a field is cleared.
            if not isinstance(value, str):
                yield at, f"{where} must be a project font id"
        else:
            # Every other style property is an integer LVGL style value.
            low, high = _STYLE_NUMBERS.get(key, (None, None))
            if type(value) is not int or (low is not None and not low <= value <= high):
                yield at, f"{where} must be an integer" + (f" from {low} to {high}" if low is not None else "")
    if str(lvgl_major) == "8" and props.get("transform_scale_x", 256) != props.get("transform_scale_y", 256):
        yield f"{path}/transform_scale_x", f"{label}: LVGL 8 仅支持等比缩放，请使用 transform_scale"


def widget_value_problems(widget: dict[str, Any], *, design_tokens: dict | None = None,
                          lvgl_major: str | None = None) -> list[tuple[str, str]]:
    """Every invalid style, state or size value of one widget as ``(path below the widget, message)``.

    validate_editable_widget_values raises the first one; editor diagnostics
    report all of them at their DSL path.
    """
    wid = widget.get("id")
    problems: list[tuple[str, str]] = []
    style = widget.get("style")
    if style is not None:
        if not isinstance(style, dict):
            problems.append(("style", f"{wid}.style must be an object"))
        else:
            problems.extend(_style_problems(style, f"{wid}.style", "style", rule=False,
                                            design_tokens=design_tokens, lvgl_major=lvgl_major))
    styles = widget.get("styles", [])
    if styles and not isinstance(styles, list):
        problems.append(("styles", f"{wid}.styles must be an array"))
        styles = []
    for index, entry in enumerate(styles or ()):
        path = f"styles/{index}"
        if not isinstance(entry, dict) or entry.get("part", "main") not in STYLE_PARTS or entry.get("state", "default") not in STYLE_STATES:
            problems.append((path, f"{wid}.styles entries require a supported part and state"))
            continue
        props = entry.get("props", {})
        if not isinstance(props, dict):
            problems.append((f"{path}/props", f"{wid}.styles has unsupported properties"))
            continue
        problems.extend(_style_problems(props, f"{wid}.styles", f"{path}/props", rule=True,
                                        design_tokens=design_tokens, lvgl_major=lvgl_major))
    if widget.get("type") in _CHECKED_TYPES and "checked" in widget and not isinstance(widget["checked"], bool):
        problems.append(("checked", f"{wid}.checked must be true or false"))
    for key in ("x", "y", "width", "height"):
        value = widget.get(key, 0)
        if _finite_number(value):
            if (key == "width" or key == "height") and value < 0:
                problems.append((key, f"{wid} dimensions cannot be negative"))
        elif isinstance(value, str) and (_is_percent(value) or
                                         (key in ("width", "height") and value in _CONTENT_SIZE_TOKENS)):
            continue
        else:
            problems.append((key, f"{wid}.{key} must be numeric, a percentage, or content"))
    return problems


def _finite_number(value: Any) -> bool:
    return type(value) in (int, float) and -2147483648 <= value <= 2147483647 and math.isfinite(value)


def _is_percent(value: str) -> bool:
    if not value.endswith("%"):
        return False
    try:
        number = float(value[:-1])
    except ValueError:
        return False
    return math.isfinite(number) and -1000 <= number <= 1000


def _valid_track(track: Any) -> bool:
    if _finite_number(track):
        return int(track) == track and 0 <= track <= 32000
    if not isinstance(track, str):
        return False
    text = track.lower()
    if text in {"auto", "content", "fr"}:
        return True
    if re.fullmatch(r"[0-9]{1,3}fr", text):
        return 1 <= int(text[:-2]) <= 100
    return bool(re.fullmatch(r"[0-9]{1,5}", text)) and int(text) <= 32000


def _check_component_cycles(components: list[dict]) -> None:
    # Also check definitions unreachable from any page, without recursive descent.
    from graphlib import CycleError, TopologicalSorter
    dependencies = TopologicalSorter()
    for component in components:
        refs = [item["component"] for item in component.get("widgets", [])
                if isinstance(item, dict) and isinstance(item.get("component"), str)]
        dependencies.add(component["name"], *refs)
    try:
        dependencies.prepare()
    except CycleError as err:
        raise ValueError("组件循环引用: " + " → ".join(err.args[1])) from err


def validate_widget_range(widget: dict[str, Any], lvgl_major: str | None = None) -> None:
    wtype, wid = widget.get("type"), widget.get("id", "?")
    if wtype in _RANGE_WIDGET_TYPES:
        minimum = widget.get("min_value", 0)
        maximum = widget.get("max_value", 100)
        value = widget.get("value", minimum)
        if (not all(_finite_number(n) and int(n) == n for n in (minimum, maximum, value))
                or not minimum <= value <= maximum or minimum >= maximum
                or maximum - minimum > 2147483647):
            raise ValueError(f"{wid} slider range/value is invalid")
        if wtype == "arc" and str(lvgl_major).split(".")[0] == "8" and not -32768 <= minimum < maximum <= 32767:
            raise ValueError(f"{wid} LVGL 8 arc range must fit signed 16-bit values (-32768..32767)")


def validate_editable_widget_values(widget: dict[str, Any], *, design_tokens: dict | None = None,
                                    lvgl_major: str | None = None) -> None:
    """Widget-local invariants shared by full preflight and incremental edits."""
    wid = widget.get("id")
    wtype = widget.get("type")
    for key, options in (("scroll_snap_x", SNAP), ("scroll_snap_y", SNAP), ("scrollbar_mode", SCROLLBARS)):
        if key in widget and widget[key] not in options:
            raise ValueError(f"{wid}.{key}: expected {' / '.join(options)}")
    if "animation" in widget:
        anim = widget["animation"]
        if not isinstance(anim, dict) or not _ANIM_ALLOWED_KEYS.issuperset(anim):
            raise ValueError(f"{wid}.animation：不支持的动效字段")
        if "entry" in anim or "duration_ms" in anim:
            if anim.get("entry") not in _ANIM_ENTRIES:
                raise ValueError(f"{wid}.animation.entry 必须是 fade / slide_left / slide_right")
            _duration(anim.get("duration_ms", 250))
        if "value_ms" in anim:
            if wtype not in {"bar", "slider"}:
                raise ValueError("仅进度条和滑块支持数值缓动")
            _duration(anim["value_ms"])
        if "delay_ms" in anim:
            delay = anim["delay_ms"]
            if isinstance(delay, bool) or not isinstance(delay, int) or not (0 <= delay <= 60000):
                raise ValueError(f"{wid}.animation.delay_ms 必须是 0–60000 的整数毫秒")
        if "easing" in anim and anim["easing"] not in _ANIM_EASINGS:
            raise ValueError(f"{wid}.animation.easing 必须是 {' / '.join(sorted(_ANIM_EASINGS))}")
    if wtype == "image" and widget.get("image_align", "contain") not in _IMAGE_ALIGNS:
        raise ValueError(f"{wid}.image_align must be contain, stretch, cover, or center")
    validate_widget_range(widget, lvgl_major)
    for _path, message in widget_value_problems(widget, design_tokens=design_tokens, lvgl_major=lvgl_major):
        raise ValueError(message)
    if wtype in {"chart", "table", "spinbox", "line", "spangroup"}:
        from domain.widget_content import widget_content
        widget_content(widget)


def validate_spec(data: dict[str, Any], _skip_events: bool = False) -> None:
    if not isinstance(data, dict):
        raise ValueError("spec must be an object")
    if data.get("generator_api_version") is not None:
        parse_api_version(data["generator_api_version"])
    if is_project_spec(data):
        validate_project(data)
        return
    if any(k in data for k in ("image_format", "image_formats", "project_font")):
        from domain.asset_settings import validate_asset_settings
        validate_asset_settings(data)
    if "data_presets" in data:
        from domain.data_contract import validate_data_presets
        validate_data_presets(normalize_project(data))
    if "display_target" in data or "image_variants" in data:
        from domain.display_profile import validate_display_settings
        validate_display_settings(data)
    if data.get("framework") not in {"qt", "lvgl"}:
        raise ValueError("framework must be 'qt' or 'lvgl'")
    if str(data.get("qt_version", "6")) not in {"5", "6"}:
        raise ValueError("qt_version must be '5' or '6'")
    project_target(data)
    if not _IDENT_RE.fullmatch(str(data.get("page", ""))):
        raise ValueError("page must be a valid C/C++ identifier")
    if not isinstance(data.get("widgets", []), list):
        raise ValueError("widgets must be an array")
    screen = data.get("screen", {"width": 320, "height": 240})
    if not isinstance(screen, dict):
        raise ValueError("screen must be an object")
    for key in ("width", "height"):
        if not _finite_number(screen.get(key)) or screen[key] <= 0:
            raise ValueError(f"screen.{key} must be a positive number")
    if "font_size" in screen:
        _normalize_font_size(screen.get("font_size"), "screen.font_size")
    if screen.get("bg_color") is not None and not color_ref(screen["bg_color"]):
        raise ValueError("screen.bg_color must be a #RRGGBB color")
    allowed = WIDGET_TYPES
    ids = set()
    image_symbols: dict[str, tuple[str, str]] = {}
    for widget in data["widgets"]:
        wid = widget.get("id")
        if not isinstance(wid, str) or not _IDENT_RE.fullmatch(wid):
            raise ValueError("each widget id must be a valid identifier")
        if wid in ids:
            raise ValueError(f"duplicate widget id: {wid}")
        ids.add(wid)
        if widget.get("type") not in allowed:
            raise ValueError(f"unsupported widget type: {widget.get('type')}")
        if "simulator_data" in widget:
            from domain.simulator_data import series_problem
            sequences = widget["simulator_data"]
            if not isinstance(sequences, dict) or not sequences:
                raise ValueError(f"{wid}.simulator_data 需要按属性配置模拟数据")
            if "text" in sequences and "options" in sequences:
                raise ValueError(f"{wid} 的文字和选项不能同时轮播")
            for prop, series in sequences.items():
                if problem := series_problem(widget, prop, series):
                    raise ValueError(f"{wid}.simulator_data.{prop} · {problem}")
        if widget.get("type") == "component" and not widget.get("component"):
            raise ValueError(f"{wid} of type component requires a component name")
        if "component" in widget and not isinstance(widget["component"], str):
            raise ValueError(f"{wid}.component must be a string")
        if widget.get("type") == "image":
            from domain.asset_names import normalize_asset_name
            location = f"{data['page']}.{wid}.asset"
            try:
                asset = normalize_asset_name(widget.get("asset"))
            except ValueError as exc:
                raise ValueError(f"{location} must be a relative asset path: {exc}") from exc
            if data["framework"] == "lvgl":
                symbol = image_symbol(asset)
                old_asset, old_location = image_symbols.setdefault(symbol, (asset, location))
                if old_asset != asset:
                    raise ValueError(f"{location} ({asset}) collides with {old_location} ({old_asset}): duplicate LVGL image symbol {symbol}")
        validate_editable_widget_values(widget, lvgl_major=_target_major(data))
        layout = widget.get("layout")
        if layout is not None:
            if not isinstance(layout, dict) or layout.get("type") not in {"flex", "grid"}:
                raise ValueError(f"{wid}.layout.type must be flex or grid")
            if layout.get("type") == "flex":
                if layout.get("flow", "row_wrap") not in FLEX_FLOWS:
                    raise ValueError(f"{wid}.layout.flow is unsupported")
                for key in ("main_place", "cross_place", "track_place"):
                    if layout.get(key, "start") not in FLEX_ALIGNS:
                        raise ValueError(f"{wid}.layout.{key} is unsupported")
            if layout.get("type") == "grid":
                for key in ("columns", "rows", "col_dsc", "row_dsc"):
                    if key in layout and (not isinstance(layout[key], list) or not layout[key]):
                        raise ValueError(f"{wid}.layout.{key} must be a non-empty array")
                    if not all(_valid_track(track) for track in layout.get(key, [])):
                        raise ValueError(f"{wid}.layout.{key} invalid grid track: use pixels, content or 1fr..100fr")
        grid = widget.get("grid")
        if grid is not None and (not isinstance(grid, dict) or not all(key in {"column", "row", "column_span", "row_span", "x_align", "y_align"} for key in grid)):
            raise ValueError(f"{wid}.grid has unsupported properties")
        if isinstance(grid, dict):
            for key in ("column", "row", "column_span", "row_span"):
                if key in grid and (type(grid[key]) is not int or not int(key.endswith("_span")) <= grid[key] <= 32767):
                    raise ValueError(f"{wid}.grid.{key} is invalid")
            for key in ("x_align", "y_align"):
                if grid.get(key, "stretch") not in GRID_ALIGNS:
                    raise ValueError(f"{wid}.grid.{key} is unsupported")
        binding = widget.get("binding")
        if binding is not None and (
            not isinstance(binding, dict)
            or not all(isinstance(key, str) and isinstance(value, (str, dict)) for key, value in binding.items())
        ):
            raise ValueError(f"{wid}.binding must map properties to model keys or binding objects")
        if "text_key" in widget and not isinstance(widget["text_key"], str):
            raise ValueError(f"{wid}.text_key must be a string")
        if "focus_order" in widget and (not isinstance(widget["focus_order"], int) or widget["focus_order"] < 0):
            raise ValueError(f"{wid}.focus_order must be a non-negative integer")
        if "focusable" in widget and not isinstance(widget["focusable"], bool):
            raise ValueError(f"{wid}.focusable must be a boolean")
        if "external_control" in widget:
            external = widget["external_control"]
            if not isinstance(external, dict):
                raise ValueError(f"{wid}.external_control must be an explicit property selection")
            unknown = set(external) - {"properties"}
            if unknown:
                raise ValueError(f"{wid}.external_control contains unknown fields: {', '.join(sorted(unknown))}")
            properties = external.get("properties")
            if not isinstance(properties, list) or not properties:
                raise ValueError(f"{wid}.external_control.properties must be a non-empty list")
            if any(not isinstance(item, str) for item in properties) or len(set(properties)) != len(properties):
                raise ValueError(f"{wid}.external_control.properties must contain unique property names")
            supported = set(external_control_properties(str(widget.get("type") or "")))
            invalid = [item for item in properties if item not in supported]
            if invalid:
                raise ValueError(f"{wid}.external_control properties are not supported: {', '.join(invalid)}")
        if "scrollable" in widget:
            if widget.get("type") not in {"container", "custom_container"}:
                raise ValueError(f"{wid}.scrollable is only valid on containers")
            if not isinstance(widget.get("scrollable"), bool):
                raise ValueError(f"{wid}.scrollable must be a boolean")
    # Code generation normalizes reserved names (for example, ``page`` becomes
    # ``page_widget``) and gives containers an extra ``__visual`` object. Both
    # transformations must remain one-to-one or a valid-looking DSL document
    # emits duplicate C declarations.
    generated_symbols: dict[str, str] = {}
    for widget in data["widgets"]:
        wid = str(widget["id"])
        symbols = [c_ident(wid)]
        if widget.get("type") == "container":
            symbols.append(f"{c_ident(wid)}__visual")
        for symbol in symbols:
            other = generated_symbols.get(symbol)
            if other is not None:
                raise ValueError(f"widget ids {other} and {wid} generate the same C identifier: {symbol}")
            generated_symbols[symbol] = wid
    _validate_widget_parents(data["widgets"])
    targets = {str(widget["id"]): widget for widget in data["widgets"]}
    for index, widget in enumerate(data["widgets"]):
        if widget.get("type") == "keyboard" and widget.get("target"):
            target = widget["target"]
            if not isinstance(target, str) or target not in targets or targets[target].get("type") != "textarea":
                raise ValueError(f"{widget['id']}.target must reference a textarea")
        if not _skip_events:
            events = widget.get("events", {})
            if events:
                if not isinstance(events, dict):
                    raise ValueError(f"{widget['id']}.events must be an object")
                for event_name, event in events.items():
                    _validate_event(widget, str(event_name), event, {str(data["page"])}, targets)
    components = data.get("components", [])
    if not isinstance(components, list):
        raise ValueError("components must be an array")
    component_names = set()
    component_props: dict[str, set[str]] = {}
    for component in components:
        name = component.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError("each component name must be a valid identifier")
        if name in component_names:
            raise ValueError(f"duplicate component name: {name}")
        component_names.add(name)
        props = component.get("props", {})
        if not isinstance(props, dict) or not all(isinstance(prop, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", prop) and isinstance(default, str) for prop, default in props.items()):
            raise ValueError(f"{name}.props must map valid names to string defaults")
        for prop in props:
            if problem := reserved_name_problem(prop, "component property"):
                raise ValueError(f"{name}.props: {problem}")
        component_props[name] = set(props)
        if "prop_bindings" in component:
            from domain.component_props import validate_visual_props
            validate_visual_props(component)
        for key in ("width", "height"):
            if not _finite_number(component.get(key, 0)) or component.get(key, 0) < 0:
                raise ValueError(f"{name}.{key} must be a non-negative number")
    for widget in data["widgets"]:
        if "component" in widget and widget["component"] not in component_names:
            raise ValueError(f"{widget['id']} references unknown component: {widget['component']}")
        if "props" in widget:
            if widget.get("type") != "component" or not isinstance(widget["props"], dict) or not all(isinstance(key, str) and isinstance(value, str) for key, value in widget["props"].items()):
                raise ValueError(f"{widget['id']}.props is only valid for component string properties")
            unknown_props = set(widget["props"]) - component_props.get(str(widget.get("component")), set())
            if unknown_props:
                raise ValueError(f"{widget['id']} uses unknown component properties: {', '.join(sorted(unknown_props))}")
            definition = next(c for c in components if c["name"] == widget["component"])
            for key, binding in definition.get("prop_bindings", {}).items():
                if key in widget["props"]:
                    from domain.component_props import validate_visual_value
                    validate_visual_value(binding["type"], widget["props"][key])
    # Components use the same node grammar as pages; validating their tree here
    # prevents a library component from becoming a hidden codegen failure.
    for component in components:
        nested = component.get("widgets", [])
        if not isinstance(nested, list):
            raise ValueError(f"{component['name']}.widgets must be an array")
        if nested:
            component_refs = [{key: value for key, value in item.items() if key != "widgets"} for item in components]
            validate_spec({"page": f"component_{component['name']}", "framework": data["framework"], "lvgl_version": _target_major(data), "screen": {"width": component.get("width", 1) or 1, "height": component.get("height", 1) or 1}, "components": component_refs, "widgets": nested})
    if any("widgets" in item for item in components):
        _check_component_cycles(components)


CONTAINER_TYPES = frozenset({"container", "custom_container", "list", "table", "tabview", "tileview"})


def locked_widget_holder(widget_id: str, by_id: dict[str, dict[str, Any]]) -> str | None:
    """Return the id of the locked widget that pins ``widget_id`` (itself or an ancestor), if any."""
    seen: set[str] = set()
    current = by_id.get(str(widget_id))
    while current is not None:
        current_id = str(current.get("id") or "")
        if current_id in seen:
            return None
        seen.add(current_id)
        if current.get("locked"):
            return current_id
        current = by_id.get(widget_parent_id(current))
    return None


def widget_parent_id(widget: dict[str, Any] | None) -> str:
    if not widget:
        return ""
    parent = widget.get("parent")
    if not isinstance(parent, str) or not parent.strip():
        return ""
    return parent


def widgets_by_id(widgets: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(widget.get("id")): widget for widget in widgets if widget.get("id")}


def ordered_widgets(widgets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Parents before children; sibling order follows the original list."""
    children: dict[str, list[dict[str, Any]]] = {}
    roots: list[dict[str, Any]] = []
    for widget in widgets:
        parent = widget_parent_id(widget)
        if parent:
            children.setdefault(parent, []).append(widget)
        else:
            roots.append(widget)
    if not children:
        return roots
    result: list[dict[str, Any]] = []

    def walk(nodes: list[dict[str, Any]]) -> None:
        for node in nodes:
            result.append(node)
            walk(children.get(str(node.get("id")), []))

    walk(roots)
    if len(result) != len(widgets):
        seen = {id(item) for item in result}
        result.extend(item for item in widgets if id(item) not in seen)
    return result


def widget_abs_xy(widget: dict[str, Any], widgets: list[dict[str, Any]],
                  screen: dict | None = None, *, by_id: dict | None = None) -> tuple[int, int]:
    """Resolve authored offsets against each immediate parent, including nested percentages."""
    chain, seen = [], set()
    node = widget
    while node is not None:
        chain.append(node)
        parent = widget_parent_id(node)
        if not parent or parent in seen:
            break
        seen.add(parent)
        if by_id is None:
            by_id = widgets_by_id(widgets)
        node = by_id.get(parent)
    if any(isinstance(item.get(axis), str) for item in chain for axis in ("x", "y")):
        from domain.layout_engine import resolve_page_layout
        page = {"name": "geometry", "widgets": widgets}
        project = {"framework": "lvgl", "pages": [page], "screen": screen or {"width": 320, "height": 240}}
        geometry = resolve_page_layout(project, page, copy_data=False).widgets[str(widget["id"])]
        return geometry.x, geometry.y
    return sum(int(w.get("x", 0)) for w in chain), sum(int(w.get("y", 0)) for w in chain)


def descendant_ids(widget_id: str, widgets: list[dict[str, Any]]) -> set[str]:
    ids = {widget_id}
    changed = True
    while changed:
        changed = False
        for widget in widgets:
            wid = str(widget.get("id", ""))
            if wid and widget_parent_id(widget) in ids and wid not in ids:
                ids.add(wid)
                changed = True
    return ids


def _validate_widget_parents(widgets: list[dict[str, Any]]) -> None:
    by_id = widgets_by_id(widgets)
    for widget in widgets:
        wid = str(widget.get("id", ""))
        parent = widget.get("parent")
        if parent is None or parent == "":
            continue
        if not isinstance(parent, str):
            raise ValueError(f"{wid}.parent must be a widget id")
        if parent == wid:
            raise ValueError(f"{wid} cannot parent itself")
        if parent not in by_id:
            raise ValueError(f"{wid} parent does not exist: {parent}")
        if by_id[parent].get("type") not in CONTAINER_TYPES:
            raise ValueError(f"{wid} parent must be a container")
        seen: set[str] = set()
        current = parent
        while current:
            if current == wid or current in seen:
                raise ValueError(f"{wid} parent cycle")
            seen.add(current)
            current = widget_parent_id(by_id.get(current))


def keyboard_for_textarea(widgets: list[dict[str, Any]], textarea_id: str | None) -> dict[str, Any] | None:
    """Keyboard that should appear for this textarea: explicit target, else the page keyboard."""
    if not textarea_id:
        return None
    tid = str(textarea_id)
    keyboards = [item for item in widgets if item.get("type") == "keyboard"]
    if not keyboards:
        return None
    claimed = next((item for item in keyboards if str(item.get("target") or "") == tid), None)
    return claimed or keyboards[0]


def textarea_for_keyboard(widgets: list[dict[str, Any]], keyboard: dict[str, Any], focus_id: str | None = None) -> dict[str, Any] | None:
    if focus_id:
        bound = keyboard_for_textarea(widgets, focus_id)
        if bound is not None and str(bound.get("id")) == str(keyboard.get("id")):
            focused = next((item for item in widgets if str(item.get("id")) == str(focus_id) and item.get("type") == "textarea"), None)
            if focused:
                return focused
    target = str(keyboard.get("target") or "")
    if target:
        hit = next((item for item in widgets if str(item.get("id")) == target and item.get("type") == "textarea"), None)
        if hit:
            return hit
    return next((item for item in widgets if item.get("type") == "textarea"), None)


def link_keyboard_and_textarea(widgets: list[dict[str, Any]], widget: dict[str, Any]) -> None:
    """Fill keyboard.target when a textarea and keyboard share a page and the link is still empty."""
    wtype = widget.get("type")
    if wtype == "keyboard" and not str(widget.get("target") or ""):
        textarea = next((item for item in reversed(widgets) if item.get("type") == "textarea" and item is not widget), None)
        if textarea:
            widget["target"] = str(textarea.get("id"))
    elif wtype == "textarea":
        keyboard = next((item for item in widgets if item.get("type") == "keyboard" and not str(item.get("target") or "")), None)
        if keyboard:
            keyboard["target"] = str(widget.get("id"))


def ensure_page_keyboard_links(widgets: list[dict[str, Any]]) -> None:
    for widget in widgets:
        link_keyboard_and_textarea(widgets, widget)
