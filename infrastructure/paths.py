"""Separate packaged resources, installation files and writable user data.

Importing this module never creates directories. Entry points explicitly call
``ensure_user_data`` before loading a bundled example or constructing a session.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


SOURCE_ROOT = Path(__file__).resolve().parents[1]
FROZEN = bool(getattr(sys, "frozen", False))
APP_ROOT = Path(sys.executable).resolve().parent if FROZEN else SOURCE_ROOT
RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", APP_ROOT)).resolve() if FROZEN else SOURCE_ROOT
_USER_ROOT = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("HOME") or str(Path.home())) / "LVGLGui"
_DATA_OVERRIDE = os.environ.get("AGENT_GUI_DATA_DIR")
DATA_ROOT = Path(_DATA_OVERRIDE).expanduser().resolve() if _DATA_OVERRIDE else (_USER_ROOT if FROZEN else SOURCE_ROOT)

# ROOT remains a resource-location compatibility alias. Writable destinations
# must use DATA_ROOT or one of the explicit locations below.
ROOT = RESOURCE_ROOT
EXAMPLE = RESOURCE_ROOT / "examples" / "dashboard.json"
CONTROL_GALLERY_EXAMPLE = RESOURCE_ROOT / "examples" / "lvgl_control_gallery.json"
FONT_DIR = RESOURCE_ROOT / "fonts"
BUNDLED_IMAGE_DIR = RESOURCE_ROOT / "images"
IMAGE_DIR = DATA_ROOT / "images"
LVGL_ASSET_DIR = DATA_ROOT / "lvgl_assets"
LOG_PATH = DATA_ROOT / "ui_productivity_gui.log"
SETTINGS_PATH = DATA_ROOT / "ui_productivity_settings.json"
RUNTIME_DIR = DATA_ROOT / "runtime"
PREVIEW_DIR = RUNTIME_DIR / "preview"
PREVIEW_CACHE_DIR = DATA_ROOT / ".ui_preview_cache"
DEFAULT_GENERATED_DIR = DATA_ROOT / "build" / "generated"
RECOVERY_ROOT = (DATA_ROOT if FROZEN or _DATA_OVERRIDE else _USER_ROOT) / "recovery"


def runtime_search_roots() -> tuple[Path, ...]:
    """Search a release sidecar, bundled runtime, then downloaded user tools."""
    return tuple(dict.fromkeys((APP_ROOT / "runtime", RESOURCE_ROOT / "runtime", RUNTIME_DIR)))


def ensure_user_data() -> None:
    """Create writable folders and copy missing bundled images without overwrite."""
    for path in (DATA_ROOT, IMAGE_DIR, LVGL_ASSET_DIR, PREVIEW_CACHE_DIR):
        path.mkdir(parents=True, exist_ok=True)
    if BUNDLED_IMAGE_DIR == IMAGE_DIR or not BUNDLED_IMAGE_DIR.is_dir():
        return
    for source in BUNDLED_IMAGE_DIR.rglob("*"):
        if not source.is_file():
            continue
        target = IMAGE_DIR / source.relative_to(BUNDLED_IMAGE_DIR)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            # Another running instance, or a user edit, always wins over seeds.
            with target.open("xb") as output, source.open("rb") as input_file:
                shutil.copyfileobj(input_file, output)
        except FileExistsError:
            continue
