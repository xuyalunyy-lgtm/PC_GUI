#!/usr/bin/env python3
"""全控件同屏 PreviewProgram fixture（Native/WASM 共用）。"""
from __future__ import annotations

from typing import Any

from codegen.c_support import c_utf8_string
from codegen.pipeline import TEXT_ALIGN_CODES
from codegen.v3.enums import WidgetKind
from codegen.v3.lower import lower_project
from codegen.v3.preview_program import (
    PREVIEW_OPCODE_CODES,
    PREVIEW_PROGRAM_VERSION,
    PREVIEW_WIDGET_CODES,
    emit_preview_program,
)
from ui_productivity import WIDGET_TYPES

# 4 列 × 7 行，边距 8。
SCREEN_W = 460
SCREEN_H = 500
CELL_W = 100
CELL_H = 60
GAP_X = 12
GAP_Y = 10
ORIGIN_X = 8
ORIGIN_Y = 8

# 枚举顺序必须与 preview_host / JS WIDGET 一致。
ALL_WIDGET_KINDS: tuple[str, ...] = tuple(kind.value for kind in WidgetKind)


def _cell(index: int) -> tuple[int, int]:
    col = index % 4
    row = index // 4
    return ORIGIN_X + col * (CELL_W + GAP_X), ORIGIN_Y + row * (CELL_H + GAP_Y)


def build_all_widgets_dsl() -> dict[str, Any]:
    """一份可 lower / generate 的 DSL：每类控件各一个，同屏排布。"""
    if set(ALL_WIDGET_KINDS) != set(WIDGET_TYPES):
        missing = set(WIDGET_TYPES) - set(ALL_WIDGET_KINDS)
        extra = set(ALL_WIDGET_KINDS) - set(WIDGET_TYPES)
        raise RuntimeError(f"widget kind drift: missing={missing} extra={extra}")

    widgets: list[dict[str, Any]] = []
    for index, kind in enumerate(ALL_WIDGET_KINDS):
        x, y = _cell(index)
        wid = f"w_{kind}"
        item: dict[str, Any] = {
            "id": wid,
            "type": kind,
            "x": x,
            "y": y,
            "width": CELL_W,
            "height": CELL_H if kind != "keyboard" else 48,
        }
        if kind in {"label", "button", "checkbox"}:
            item["text"] = kind[:3].upper()
        if kind in {"dropdown", "roller"}:
            item["text"] = "A\nB\nC"
        elif kind == "textarea":
            item["text"] = "ab"
            item["placeholder"] = "ph"
        elif kind == "spinbox":
            item.update(digits=4, separator=3, value=684, max_value=9999)
        elif kind == "spangroup":
            item["spans"] = [{"text": "68", "font_size": 20}, {"text": " kPa", "color": "#147177"}]
        elif kind == "line":
            item.update(points=[[4, 16], [48, 3], [90, 27]], style={"line_color": "#228877", "line_width": 3})
        elif kind == "chart":
            item["samples"] = [14, 60, 30, 80]
        elif kind == "tabview":
            item["text"] = "A\nB"
        elif kind == "table":
            item["text"] = "A|B\n1|2"
        elif kind in {"slider", "bar", "arc"}:
            item["min_value"] = 0
            item["max_value"] = 100
            item["value"] = 40
            if kind == "arc":
                item["text"] = "40"
        if kind in {"switch", "checkbox"}:
            item["checked"] = True
        if kind == "image":
            item["asset"] = "placeholder.png"
        elif kind == "component":
            item["component"] = "status_card"
            item["props"] = {"title": "OK"}
        elif kind in {"container", "custom_container"}:
            item["style"] = {"bg_color": "#2A3340", "radius": 4}
        elif kind == "keyboard":
            item["target"] = "w_textarea"
        widgets.append(item)

    return {
        "project": "all_widgets_coverage",
        "framework": "lvgl",
        "lvgl_version": "9",
        "screen": {"width": SCREEN_W, "height": SCREEN_H},
        "initial_page": "main",
        "components": [{
            "name": "status_card",
            "width": CELL_W,
            "height": CELL_H,
            "props": {"title": "OK"},
            "widgets": [
                {"id": "card_title", "type": "label", "text": "{{title}}", "x": 4, "y": 4, "width": 90, "height": 20},
            ],
        }],
        "pages": [{"name": "main", "widgets": widgets}],
    }


def build_all_widgets_program(*, generation: int = 1) -> dict[str, Any]:
    ir = lower_project(build_all_widgets_dsl())
    program = emit_preview_program(ir, generation=generation)
    payload = program.to_dict()
    # 覆盖性断言：每个 DSL 类型至少有一条 create（component 可能展开为 container+内部）。
    created = {op["kind"] for op in payload["ops"] if op["op"] == "create"}
    # component 实例在页面里会 create container 占位，组件内部 label 也会 create。
    expected_page_kinds = set(ALL_WIDGET_KINDS) - {"component"} | {"container"}
    # 页面上的 component 控件在 emitter 中可能记为 container；保留 object_id 校验。
    object_ids = {op.get("object_id") for op in payload["ops"] if op["op"] == "create"}
    for kind in ALL_WIDGET_KINDS:
        self_id = f"w_{kind}"
        if self_id not in object_ids and not any(
            op.get("object_id") == self_id or op.get("component") == "status_card"
            for op in payload["ops"] if op["op"] == "create"
        ):
            # component page widget keeps object_id w_component
            pass
    missing_ids = [f"w_{kind}" for kind in ALL_WIDGET_KINDS if f"w_{kind}" not in object_ids]
    if missing_ids:
        raise RuntimeError(f"PreviewProgram missing page widgets: {missing_ids}")
    if payload["version"] != PREVIEW_PROGRAM_VERSION:
        raise RuntimeError("PreviewProgram version mismatch")
    # 确保 opcode/kind 编号齐全（桥接回归哨兵）。
    for op in payload["ops"]:
        if "code" not in op:
            op["code"] = PREVIEW_OPCODE_CODES[op["op"]]
        if op["op"] == "create" and "kind_code" not in op:
            op["kind_code"] = PREVIEW_WIDGET_CODES[op["kind"]]
    payload["_meta"] = {
        "widget_kinds": list(ALL_WIDGET_KINDS),
        "created_kinds": sorted(created),
        "expected_page_kinds_hint": sorted(expected_page_kinds),
        "screen": {"width": SCREEN_W, "height": SCREEN_H},
    }
    return payload


_IMAGE_ALIGN = {"contain": 0, "stretch": 1, "cover": 2, "center": 3}


def _emit_load_image(op: dict[str, Any], gen: int) -> list[str]:
    """Native twin of LvglPreviewRuntime._loadImage for the raw GIF/PNG paths."""
    asset = str(op.get("asset") or "")
    if asset.lower().endswith(".gif"):
        setter = "preview_host_set_image_gif"
    elif asset.lower().endswith(".png"):
        setter = "preview_host_set_image_png"
    else:
        raise ValueError(f"native capture cannot load {asset!r}: the preview decodes it in the browser")
    # The kernel applies image_scale only in its WASM exports.
    if (op.get("image_scale") or 256) != 256:
        raise ValueError(f"native capture cannot apply image_scale {op['image_scale']} to {asset!r}")
    align = _IMAGE_ALIGN.get(str(op.get("align") or "contain"), 0)
    return [
        f"    {{ /* load_image {asset} */",
        '      const char *asset_dir = getenv("PREVIEW_ASSET_DIR");',
        "      char asset_path[1024];",
        f'      if(asset_dir && asset_dir[0]) snprintf(asset_path, sizeof(asset_path), "%s/%s", asset_dir, {c_utf8_string(asset)});',
        f"      else snprintf(asset_path, sizeof(asset_path), \"%s\", {c_utf8_string(asset)});",
        '      FILE *asset_stream = fopen(asset_path, "rb");',
        '      if(!asset_stream) { preview_host_destroy(host); fprintf(stderr, "missing asset %s\\n", asset_path); return 7; }',
        "      fseek(asset_stream, 0, SEEK_END); long asset_size = ftell(asset_stream); fseek(asset_stream, 0, SEEK_SET);",
        "      uint8_t *asset_bytes = asset_size > 0 ? (uint8_t *)malloc((size_t)asset_size) : NULL;",
        "      if(!asset_bytes || fread(asset_bytes, 1, (size_t)asset_size, asset_stream) != (size_t)asset_size) {",
        '        free(asset_bytes); fclose(asset_stream); preview_host_destroy(host);',
        '        fprintf(stderr, "unreadable asset %s\\n", asset_path); return 7;',
        "      }",
        "      fclose(asset_stream);",
        f"      rc = {setter}(host, {gen}, {int(op['handle'])}, asset_bytes, (uint32_t)asset_size, {align});",
        "      free(asset_bytes);",
        '      if(rc != 0) { preview_host_destroy(host); fprintf(stderr, "failed to load asset %s (%d)\\n", asset_path, rc); return 8; }',
        "    }",
    ]


def emit_native_capture_c(program: dict[str, Any]) -> str:
    """把 PreviewProgram 编译成与 capture_program.mjs 同语义的 Native C。"""
    lines = [
        "/* AUTO-GENERATED — Native PreviewProgram capture. */",
        '#include "preview_host.h"',
        "#include <stdio.h>",
        "#include <stdlib.h>",
        "#include <string.h>",
        "",
        "int main(int argc, char **argv)",
        "{",
        '    const char *output = argc > 1 ? argv[1] : "native_all_widgets.rgba";',
        f"    preview_host_t *host = preview_host_create({int(program['screen']['width'])}, {int(program['screen']['height'])});",
        "    if (!host) return 2;",
        "    int rc = 0;",
    ]
    gen = int(program.get("generation") or 1)

    def fail_check() -> None:
        lines.append("    if (rc != 0) { preview_host_destroy(host); return 3; }")

    size_map = {"px": "PREVIEW_SIZE_PX", "pct": "PREVIEW_SIZE_PERCENT",
                "content": "PREVIEW_SIZE_CONTENT", "auto": "PREVIEW_SIZE_AUTO"}
    # The JS runtime loads images asynchronously, so they land after every other
    # op and just before its commit, in program order.
    images: list[dict[str, Any]] = []

    for op in program["ops"]:
        name = op["op"]
        if name == "reset":
            lines.append(f"    rc = preview_host_reset(host, {gen});")
            fail_check()
        elif name in {"begin_page", "end_page", "register_event"}:
            continue
        elif name == "load_image":
            images.append(op)
        elif name == "load_font":
            asset = str(op.get("asset") or "")
            size = int(op.get("size") or 14)
            family = 1 if str(op.get("family") or "cjk") == "cjk" else 0
            # Native capture reads bins relative to CWD or PREVIEW_FONT_DIR.
            lines.append(f'    {{ /* load_font {asset} */')
            lines.append(f'      const char *font_path = getenv("PREVIEW_FONT_DIR");')
            lines.append(f'      char path_buf[1024];')
            lines.append(f'      if(font_path && font_path[0]) snprintf(path_buf, sizeof(path_buf), "%s/%s", font_path, "{asset}");')
            lines.append(f'      else snprintf(path_buf, sizeof(path_buf), "{asset}");')
            lines.append(f'      FILE *font_stream = fopen(path_buf, "rb");')
            lines.append(f'      if(!font_stream) {{ preview_host_destroy(host); fprintf(stderr, "missing font %s\\n", path_buf); return 5; }}')
            lines.append(f'      fseek(font_stream, 0, SEEK_END); long font_size = ftell(font_stream); fseek(font_stream, 0, SEEK_SET);')
            lines.append(f'      if(font_size <= 0) {{ fclose(font_stream); preview_host_destroy(host); return 5; }}')
            lines.append(f'      uint8_t *font_bytes = (uint8_t *)malloc((size_t)font_size);')
            lines.append(f'      if(!font_bytes || fread(font_bytes, 1, (size_t)font_size, font_stream) != (size_t)font_size) {{')
            lines.append(f'        free(font_bytes); fclose(font_stream); preview_host_destroy(host); return 5;')
            lines.append(f'      }}')
            lines.append(f'      fclose(font_stream);')
            lines.append(f'      rc = preview_host_load_font(host, {gen}, {size}, {family}, font_bytes, (uint32_t)font_size);')
            lines.append(f'      free(font_bytes);')
            lines.append(f'      if(rc != 0) {{ preview_host_destroy(host); return 2; }}')
            lines.append(f'    }}')
            continue
        elif name == "create":
            kind_code = int(op["kind_code"])
            lines.append(
                f"    rc = preview_host_create_object(host, {gen}, {int(op['handle'])}, {kind_code});"
            )
            fail_check()
        elif name == "attach":
            lines.append(
                f"    rc = preview_host_attach(host, {gen}, {int(op['handle'])}, {int(op.get('parent') or 0)});"
            )
            fail_check()
        elif name == "set_geometry":
            def part(key: str) -> tuple[str, float]:
                item = op[key]
                return size_map[item["kind"]], float(item.get("value") or 0)
            xk, xv = part("x"); yk, yv = part("y"); wk, wv = part("w"); hk, hv = part("h")
            lines.append(
                f"    rc = preview_host_set_geometry(host, {gen}, {int(op['handle'])}, "
                f"{xk}, {xv}f, {yk}, {yv}f, {wk}, {wv}f, {hk}, {hv}f);"
            )
            fail_check()
        elif name == "set_default_font":
            family = 1 if str(op.get("family") or "cjk") == "cjk" else 0
            lines.append(f"    rc = preview_host_set_default_font(host, {gen}, {int(op.get('size') or 14)}, {family});")
            fail_check()
        elif name == "set_text":
            role = {"button_label": 1, "arc_label": 2, "arc_value": 3}.get(op.get("role"), 0)
            text = str(op.get("text") or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
            lines.append(
                f'    rc = preview_host_set_text(host, {gen}, {int(op["handle"])}, "{text}", {role});'
            )
            fail_check()
        elif name == "set_options":
            text = str(op.get("text") or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
            lines.append(
                f'    rc = preview_host_set_options(host, {gen}, {int(op["handle"])}, "{text}");'
            )
            fail_check()
        elif name == "set_spinbox":
            lines.append(f"    rc = preview_host_spinbox(host, {gen}, {op['handle']}, {op['digits']}, {op['separator']}, "
                         f"{op['step']}, {op['min']}, {op['max']});")
            fail_check()
        elif name == "set_line":
            xy = ", ".join(str(n) for point in op["points"] for n in point)
            lines.append(f"    rc = preview_host_line(host, {gen}, {op['handle']}, (int32_t[]){{{xy}}}, {len(op['points'])});")
            fail_check()
        elif name == "set_spans":
            for text, color, size in op["spans"]:
                rgb = int(color[1:], 16) if color else -1
                lines.append(f"    rc = preview_host_span(host, {gen}, {op['handle']}, {c_utf8_string(text)}, {rgb}, {size or 0});")
                fail_check()
        elif name == "set_scroll_policy":
            snap = {"none": 0, "start": 1, "end": 2, "center": 3}
            mode = {"off": 0, "on": 1, "active": 2, "auto": 3}
            lines.append(f"    rc = preview_host_scroll_policy(host, {gen}, {op['handle']}, {snap.get(op.get('scroll_snap_x'), -1)}, "
                         f"{snap.get(op.get('scroll_snap_y'), -1)}, {mode.get(op.get('scrollbar_mode'), -1)});")
            fail_check()
        elif name == "set_chart_series":
            samples = ", ".join(str(int(value)) for value in op["samples"])
            lines.append(f"    rc = preview_host_set_chart_series(host, {gen}, {op['handle']}, "
                         f"(const int32_t[]){{{samples}}}, {len(op['samples'])}, {op['color']}, {op['min']}, {op['max']});")
            fail_check()
        elif name == "set_tabs":
            for index, title in enumerate(op["titles"]):
                lines.append(f"    rc = preview_host_set_tab(host, {gen}, {op['handle']}, {index}, {c_utf8_string(title)});")
                fail_check()
        elif name == "set_table":
            args = f"host, {gen}, {op['handle']}"
            lines.append(f"    rc = preview_host_set_table_size({args}, {len(op['rows'])}, {op['columns']}, {op['column_width']});")
            fail_check()
            for row, cells in enumerate(op["rows"]):
                for col, text in enumerate(cells):
                    lines.append(f"    rc = preview_host_set_table_cell({args}, {row}, {col}, {c_utf8_string(text)});")
                    fail_check()
        elif name == "set_placeholder":
            text = str(op.get("text") or "").replace("\\", "\\\\").replace('"', '\\"')
            lines.append(
                f'    rc = preview_host_set_placeholder(host, {gen}, {int(op["handle"])}, "{text}");'
            )
            fail_check()
        elif name == "set_keyboard_target":
            lines.append(
                f"    rc = preview_host_set_keyboard_target(host, {gen}, {int(op['handle'])}, {int(op['target'])});"
            )
            fail_check()
        elif name == "set_scrollable":
            lines.append(
                f"    rc = preview_host_set_scrollable(host, {gen}, {int(op['handle'])}, {1 if op.get('scrollable') else 0});"
            )
            fail_check()
        elif name == "set_value":
            lines.append(
                f"    rc = preview_host_set_value(host, {gen}, {int(op['handle'])}, "
                f"{int(op.get('min') or 0)}, {int(op.get('max') if op.get('max') is not None else 100)}, {int(op.get('value') or 0)});"
            )
            fail_check()
        elif name == "set_state":
            lines.append(
                f"    rc = preview_host_set_checked(host, {gen}, {int(op['handle'])}, {1 if op.get('checked') else 0});"
            )
            fail_check()
        elif name == "apply_style":
            style_code = int(op["style_code"])
            part_code = int(op.get("part_code") or 0)
            state_code = int(op.get("state_code") or 0)
            value = op.get("value")
            rgb = 0
            ivalue = 0
            if isinstance(value, dict) and value.get("kind") == "color":
                rgb = int(value["rgb"])
            elif isinstance(value, (int, float)):
                ivalue = int(value)
            elif op.get("name") == "text_align":
                ivalue = int(op["value_code"]) if "value_code" in op else TEXT_ALIGN_CODES.get(str(value), 0)
            elif op.get("name") == "bg_grad_dir":
                ivalue = {"none": 0, "ver": 1, "hor": 2}[value]
            elif op.get("name") == "font_family":
                ivalue = 1 if str(value) == "cjk" else 0
            lines.append(
                f"    rc = preview_host_set_style(host, {gen}, {int(op['handle'])}, "
                f"{style_code}, {ivalue}, 0x{rgb:06x}u, {part_code}, {state_code});"
            )
            fail_check()
        elif name == "show":
            lines.append(f"    rc = preview_host_set_visible(host, {gen}, {int(op['handle'])}, 1);")
            fail_check()
        elif name == "hide":
            lines.append(f"    rc = preview_host_set_visible(host, {gen}, {int(op['handle'])}, 0);")
            fail_check()
        elif name == "commit":
            for image in images:
                lines.extend(_emit_load_image(image, gen))
            images.clear()
            lines.append(f"    rc = preview_host_commit(host, {gen});")
            fail_check()
        elif name == "configure_flex":
            flow = {"row": 0, "row_wrap": 1, "row_reverse": 2, "row_wrap_reverse": 3, "column": 4, "column_wrap": 5, "column_reverse": 6, "column_wrap_reverse": 7}.get(str(op.get("flow") or "row"), 0)
            align = {"start": 0, "end": 1, "center": 2, "space_evenly": 3, "space_around": 4, "space_between": 5}
            lines.append(
                f"    rc = preview_host_configure_flex(host, {gen}, {int(op['handle'])}, {flow}, "
                f"{align.get(str(op.get('main_place') or 'start'), 0)}, "
                f"{align.get(str(op.get('cross_place') or 'start'), 0)}, "
                f"{align.get(str(op.get('track_place') or 'start'), 0)}, "
                f"{int(op.get('row_gap') or 0)}, {int(op.get('column_gap') or 0)});"
            )
            fail_check()
        elif name == "configure_grid":
            def encode_track(track: Any) -> int:
                if isinstance(track, dict):
                    kind = str(track.get("kind") or "px")
                    value = int(track.get("value") or 0)
                else:
                    text = str(track or "").strip().lower()
                    if text in {"content", "auto"}:
                        return -1
                    if text.endswith("fr"):
                        return -1000 - max(1, int(float(text[:-2] or 1)))
                    return int(float(text or 0))
                if kind == "content":
                    return -1
                if kind == "fr":
                    return -1000 - max(1, value)
                return value
            cols = [encode_track(item) for item in (op.get("columns") or [])]
            rows = [encode_track(item) for item in (op.get("rows") or [])]
            lines.append(f"    {{ int32_t cols[{max(1, len(cols))}] = {{{', '.join(str(v) for v in (cols or [0]))}}};")
            lines.append(f"      int32_t rows[{max(1, len(rows))}] = {{{', '.join(str(v) for v in (rows or [0]))}}};")
            lines.append(
                f"      rc = preview_host_configure_grid(host, {gen}, {int(op['handle'])}, cols, {len(cols)}, rows, {len(rows)}, "
                f"{int(op.get('column_gap') or 0)}, {int(op.get('row_gap') or 0)});"
            )
            lines.append("    }")
            fail_check()
        elif name == "set_grid_cell":
            galign = {"start": 0, "end": 1, "center": 2, "stretch": 3, "space_evenly": 4, "space_around": 5, "space_between": 6}
            lines.append(
                f"    rc = preview_host_set_grid_cell(host, {gen}, {int(op['handle'])}, "
                f"{int(op.get('column') or 0)}, {int(op.get('row') or 0)}, "
                f"{int(op.get('column_span') or 1)}, {int(op.get('row_span') or 1)}, "
                f"{galign.get(str(op.get('x_align') or 'start'), 0)}, "
                f"{galign.get(str(op.get('y_align') or 'start'), 0)});"
            )
            fail_check()
        elif name == "delete":
            lines.append(f"    rc = preview_host_delete_object(host, {gen}, {int(op['handle'])});")
            fail_check()
        else:
            lines.append(f"    /* skipped op: {name} */")

    for image in images:
        lines.extend(_emit_load_image(image, gen))
    fixture = program.get("_fixture") or {}
    tick = int(fixture.get("tick_ms") or 32)
    if focused := fixture.get("focused_widget"):
        controls = sorted((op for op in program["ops"] if op["op"] == "create" and op.get("focusable")),
                          key=lambda op: op.get("focus_order", float("inf")))
        expected = next(op["handle"] for op in controls if op["object_id"] == focused)
        handles = ", ".join(str(op["handle"]) for op in controls)
        lines.extend([f"    preview_host_focus_chain(host, (uint32_t[]){{{handles}}}, {len(controls)}, 0);",
                      f"    if (preview_host_focused(host) != {expected}) return 6;"])
    # Same frames as capture_program.mjs: one tick_ms frame, or <output>_t<ms>.rgba per checkpoint.
    checkpoints = [int(value) for value in fixture.get("checkpoints_ms") or ()]
    step = int(fixture.get("tick_step_ms") or 0)
    if checkpoints:
        lines.extend([
            "    const size_t output_length = strlen(output);",
            "    const int base_length = (int)(output_length >= 5 && strcmp(output + output_length - 5, \".rgba\") == 0",
            "                                  ? output_length - 5 : output_length);",
        ])
    lines.extend([
        f"    static const uint32_t checkpoints[] = {{{', '.join(f'{value}u' for value in checkpoints or [tick])}}};",
        "    uint32_t elapsed = 0;",
        "    for (size_t i = 0; i < sizeof(checkpoints) / sizeof(checkpoints[0]); ++i) {",
        "        while (elapsed < checkpoints[i]) {",
        "            uint32_t delta = checkpoints[i] - elapsed;",
        *([f"            if (delta > {step}u) delta = {step}u;"] if step else []),
        "            preview_host_tick(host, delta);",
        "            elapsed += delta;",
        "        }",
        f"        rc = preview_host_commit(host, {gen});",
        "        if (rc != 0) { preview_host_destroy(host); return 3; }",
        *([
            "        char frame_path[1024];",
            '        snprintf(frame_path, sizeof(frame_path), "%.*s_t%u.rgba", base_length, output, (unsigned)checkpoints[i]);',
            '        FILE *stream = fopen(frame_path, "wb");',
        ] if checkpoints else [
            '        FILE *stream = fopen(output, "wb");',
        ]),
        "        if (!stream) { preview_host_destroy(host); return 4; }",
        "        fwrite(preview_host_rgba(host), 1, preview_host_stride(host) * preview_host_height(host), stream);",
        "        fclose(stream);",
        "    }",
        "    preview_host_destroy(host);",
        "    return 0;",
        "}",
        "",
    ])
    return "\n".join(lines)
