"""Separate packaged resources, installation files and writable user data.

Importing this module never creates directories. Entry points explicitly call
``ensure_user_data`` before loading a bundled example or constructing a session.
"""
from __future__ import annotations

import os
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
# A source checkout keeps drafts in the user profile so they survive a clean
# checkout. AGENT_GUI_RECOVERY_DIR moves them; the test suite points it at a
# temporary folder so tests never add sessions to the real one.
_RECOVERY_OVERRIDE = os.environ.get("AGENT_GUI_RECOVERY_DIR")
if FROZEN or _DATA_OVERRIDE:
    RECOVERY_ROOT = DATA_ROOT / "recovery"
elif _RECOVERY_OVERRIDE:
    RECOVERY_ROOT = Path(_RECOVERY_OVERRIDE).expanduser().resolve()
else:
    RECOVERY_ROOT = _USER_ROOT / "recovery"


def runtime_search_roots() -> tuple[Path, ...]:
    """Search a release sidecar, bundled runtime, then downloaded user tools."""
    return tuple(dict.fromkeys((APP_ROOT / "runtime", RESOURCE_ROOT / "runtime", RUNTIME_DIR)))


def ensure_user_data() -> None:
    """Create writable folders without populating the legacy shared images."""
    for path in (DATA_ROOT, IMAGE_DIR, LVGL_ASSET_DIR, PREVIEW_CACHE_DIR):
        path.mkdir(parents=True, exist_ok=True)
