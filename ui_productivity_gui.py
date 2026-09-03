#!/usr/bin/env python3
"""Desktop editor entry: WebView2 shell (no Tk)."""
from __future__ import annotations

from editor_core import (
    CONTROL_GALLERY_EXAMPLE,
    EXAMPLE,
    IMAGE_DIR,
    LANGUAGE_PAIRS,
    LOG_PATH,
    LVGL_ASSET_DIR,
    PAGE_PARENT_LABEL,
    PreviewSession,
    ProjectDocument,
    WIDGET_TYPE_LABELS,
    add_image_widget,
    aligned_widget_xy,
    analyze_project_issues,
    english_asset_name,
    localized_text,
    rename_image_asset,
)
from editor_service import EditorService as UiProductivityApp
from editor_service import Image, ImageDraw, ImageTk
from lvgl_simulator import LIVE_GEOMETRY_FIELDS, live_hot_fields_for, lvgl_structure_key
from ui_editor import main as _editor_main
from webview2_embed import WebView2Host, repair_webview2

__all__ = [
    "CONTROL_GALLERY_EXAMPLE",
    "EXAMPLE",
    "IMAGE_DIR",
    "LANGUAGE_PAIRS",
    "LOG_PATH",
    "LVGL_ASSET_DIR",
    "PAGE_PARENT_LABEL",
    "PreviewSession",
    "ProjectDocument",
    "UiProductivityApp",
    "WIDGET_TYPE_LABELS",
    "LIVE_GEOMETRY_FIELDS",
    "live_hot_fields_for",
    "lvgl_structure_key",
    "add_image_widget",
    "aligned_widget_xy",
    "analyze_project_issues",
    "english_asset_name",
    "localized_text",
    "rename_image_asset",
    "repair_webview2",
    "Image",
    "ImageDraw",
    "ImageTk",
]


if __name__ == "__main__":
    raise SystemExit(_editor_main())
