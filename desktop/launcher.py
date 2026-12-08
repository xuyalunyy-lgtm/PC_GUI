"""Windowed release entry point, including a machine-readable package self-test."""
from __future__ import annotations

import argparse
import ctypes
import multiprocessing
from pathlib import Path
import sys
import traceback


if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    from infrastructure.paths import DATA_ROOT, ensure_user_data

    ensure_user_data()
    # PyInstaller's windowed bootloader has no stdout/stderr. Keep startup and
    # subprocess diagnostics available instead of failing on a missing stream.
    if sys.stdout is None:
        sys.stdout = (DATA_ROOT / "launcher.log").open("a", encoding="utf-8", buffering=1)
    if sys.stderr is None:
        sys.stderr = sys.stdout
    if sys.argv[1:2] in (["generate"], ["pack"], ["unpack"]):
        from ui_productivity import main as cli_main
        return cli_main()
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--self-test-json", type=Path)
    args, remaining = parser.parse_known_args()
    if args.self_test_json is not None:
        from application.package_diagnostics import run_self_test
        return run_self_test(args.self_test_json)
    from ui_editor import main as editor_main
    result = editor_main(remaining)
    if result and "--automation-result" not in remaining:
        ctypes.windll.user32.MessageBoxW(
            None,
            "应用启动失败。请确认完整解压应用目录且系统已安装 Microsoft Edge WebView2 Runtime。\n"
            f"详细日志：{DATA_ROOT / 'ui_productivity_gui.log'}",
            "LVGL GUI", 0x10,
        )
    return result


if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        raise SystemExit(main())
    except Exception:
        detail = traceback.format_exc()
        try:
            from infrastructure.paths import DATA_ROOT
            DATA_ROOT.mkdir(parents=True, exist_ok=True)
            (DATA_ROOT / "startup-error.log").write_text(detail, encoding="utf-8")
        except Exception:
            pass
        if sys.argv[1:2] not in (["generate"], ["pack"], ["unpack"]) and "--self-test-json" not in sys.argv and "--automation-result" not in sys.argv:
            ctypes.windll.user32.MessageBoxW(None, detail, "LVGL GUI 启动错误", 0x10)
        raise SystemExit(1)
